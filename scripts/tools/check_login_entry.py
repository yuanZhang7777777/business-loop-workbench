#!/usr/bin/env python3
"""QA-11: check the Vite login page and its eager assets after npm run build."""
import argparse
import gzip
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit


LIMIT = 15 * 1024
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
# Follow Vite's static imports, not import(...) calls or its lazy chunk map.
STATIC_IMPORT = re.compile(
    r"""(?:^|[;}])\s*(?:import\s*|(?:import|export)\s*[^;'"()]*?\bfrom\s*|@import\s*)['"]([^'"]+)['"]""",
    re.MULTILINE,
)


class LoginPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []
        self.fields = set()
        self.in_form = False
        self.disabled_group = False
        self.has_submit = False
        self.has_module = False
        self.has_mode = False
        self.errors = []

    def handle_starttag(self, tag, attrs):
        a = {key: value or "" for key, value in attrs}
        # serve_spa replaces this literal on the server before returning the page.
        if tag == "html":
            self.has_mode = 'data-entry="auto"' in self.get_starttag_text()
        if tag == "base" and "href" in a:
            self.errors.append("base href can redirect the login action")
        if tag == "script":
            if a.get("type") == "module":
                self.has_module = True
            if "src" in a:
                self.assets.append(a["src"])
        if tag == "link" and {"modulepreload", "preload", "stylesheet"} & set(a.get("rel", "").lower().split()):
            self.assets.append(a.get("href", ""))
        if tag == "form" and a.get("id") == "entry-form":
            self.in_form = True
            if a.get("method", "").lower() != "post" or a.get("action") != "/api/auth/login?cookie_only=true":
                self.errors.append("login must POST to the same-origin cookie-only endpoint")
        if self.in_form and tag == "fieldset":
            self.disabled_group = "disabled" in a
        if self.in_form and tag == "input":
            if not self.disabled_group or a.get("form", "entry-form") != "entry-form":
                self.errors.append("login fields must be disabled and belong to the login form")
            self.fields.add((a.get("name"), a.get("type", "text").lower()))
        if self.in_form or a.get("form") == "entry-form":
            if "formaction" in a or "formmethod" in a:
                self.errors.append("submit controls must not override login action or method")
            if tag == "button" and a.get("type", "submit").lower() == "submit":
                self.has_submit = True
                if "disabled" not in a:
                    self.errors.append("submit must stay disabled until the login handler is ready")

    def handle_endtag(self, tag):
        if tag == "fieldset":
            self.disabled_group = False
        if tag == "form":
            self.in_form = False


def check(dist: Path) -> int:
    dist = dist.resolve()
    index = dist / "index.html"
    page = LoginPage()
    page.feed(index.read_text(encoding="utf-8"))
    if not page.has_mode:
        page.errors.append("missing server entry-mode placeholder")
    if not page.has_module:
        page.errors.append("missing login module")
    if not page.has_submit or not {("login_name", "text"), ("password", "password")} <= page.fields:
        page.errors.append("initial HTML is missing the login fields or submit button")

    pending = [(dist, url) for url in page.assets]
    files = {index}
    while pending:
        base, url = pending.pop()
        parts = urlsplit(url)
        if parts.netloc or parts.scheme or not parts.path:
            raise ValueError(f"expected a local asset: {url}")
        path = parts.path
        asset = ((dist if path.startswith("/") else base) / path.lstrip("/")).resolve()
        if not asset.is_relative_to(dist) or not asset.is_file():
            raise ValueError(f"invalid build asset: {path}")
        if asset in files:
            continue
        files.add(asset)
        if asset.suffix in {".js", ".mjs", ".css"}:
            pending.extend((asset.parent, ref) for ref in STATIC_IMPORT.findall(asset.read_text(encoding="utf-8")))

    size = sum(len(gzip.compress(p.read_bytes(), compresslevel=6, mtime=0)) for p in files)
    print(f"Login entry: {len(files)} files, gzip(6) {size:,} / {LIMIT:,} bytes")
    if size > LIMIT:
        page.errors.append("login entry exceeds budget; keep application code off the initial load path")
    for error in page.errors:
        print(f"[FAIL] {error}")
    return int(bool(page.errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=DIST)
    try:
        raise SystemExit(check(parser.parse_args().dist))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"[FAIL] {exc}") from exc
