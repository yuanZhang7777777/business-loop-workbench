#!/usr/bin/env python3
"""Read-only Mixpanel Scheme A forbidden style scanner for frontend/src/.

Enforces AGENTS.md E13: forbids linear/radial/conic gradients, backdrop-filter / backdropFilter
and >10px large border radius in frontend/src/**/*.{css,ts,tsx}, while safely ignoring legal comments.
Pill / dot shapes (>= 99px or percentage radius) are allowed for semantic capsules and status dots.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_ROOTS = ("frontend/src",)
DEFAULT_EXTENSIONS = frozenset({".css", ".ts", ".tsx"})
SKIP_DIRS = frozenset({"node_modules", "dist", ".git"})

FORBIDDEN_STYLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("linear-gradient", re.compile(r"linear-gradient\s*\(", re.IGNORECASE)),
    ("radial-conic-gradient", re.compile(r"(?:radial|conic)-gradient\s*\(", re.IGNORECASE)),
    ("backdrop-filter", re.compile(r"backdrop-filter|backdropFilter", re.IGNORECASE)),
)

# 每条规则的可执行修复指引（/correct：报错必须告诉人改成什么）
RULE_HINTS: dict[str, str] = {
    "linear-gradient": "主色必须纯平：改用 `background: var(--wb-primary)` 或纯色 `#5c4ce6`（AGENTS §E13）",
    "radial-conic-gradient": "禁止任何渐变装饰：改用纯色背景 + `1px solid #e8eaef` 细描边（AGENTS §E13）",
    "backdrop-filter": "禁止玻璃拟态：改用不透明纯白 `#ffffff` 背景 + `1px solid #e8eaef` 描边（AGENTS §E13）",
    "large-border-radius": "圆角上限 10px：卡片/弹层用 `border-radius: 8px`（或 6px）；胶囊/圆点语义才用 `99px` / `50%`（AGENTS §E13）",
}

RADIUS_MAX_PX = 10.0
PILL_MIN_PX = 99.0
_CSS_RADIUS_RE = re.compile(r"border(?:-(?:top|bottom|start|end)-(?:left|right|start|end))?-radius\s*:\s*([^;\n}]+)", re.IGNORECASE)
_JS_RADIUS_RE = re.compile(r"\b(?:border\w*Radius\w*)\s*:\s*(['\"`]?)([^,}\n]+)")
_LENGTH_RE = re.compile(r"(?<![\w.#-])(\d+(?:\.\d+)?)(px|rem|em|%)?(?![\w.])", re.IGNORECASE)


def _length_px(value: float, unit: str) -> float | None:
    unit = unit.lower()
    if unit == "%":
        return None  # 百分比圆角（50% 圆点）放行
    if unit in ("rem", "em"):
        return value * 16.0
    return value


def find_large_radius(line: str, *, is_css: bool) -> list[str]:
    """返回该行中 >10px 且 <99px 的圆角取值片段（CSS 声明与 TSX/TS 内联样式 / 主题 token 均覆盖）。"""
    values: list[str] = [m.group(1) for m in _CSS_RADIUS_RE.finditer(line)]
    if not is_css:
        for m in _JS_RADIUS_RE.finditer(line):
            quoted, raw = m.group(1), m.group(2)
            raw = raw.strip()
            if not quoted and not re.fullmatch(r"\d+(?:\.\d+)?", raw):
                continue  # 变量 / token 引用无法静态判定，放行
            values.append(raw.strip("'\"` "))
    hits: list[str] = []
    for raw in values:
        if "var(" in raw or "calc(" in raw:
            continue
        for num, unit in _LENGTH_RE.findall(raw):
            px = _length_px(float(num), unit or "px")
            if px is not None and RADIUS_MAX_PX < px < PILL_MIN_PX:
                hits.append(raw.strip())
                break
    return hits


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "frontend").is_dir():
            return cand
    return Path.cwd().resolve()


def strip_comments_preserve_lines(source: str, *, allow_line_comments: bool) -> str:
    """Strip /* ... */ and optional // ... comments while keeping exact line numbers."""
    out: list[str] = []
    i = 0
    n = len(source)
    in_quote: str | None = None

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        if in_quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue

        if ch in ("'", '"', "`"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue

        if ch == "/" and nxt == "*":
            i += 2
            while i < n:
                if source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    i += 2
                    break
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            continue

        if allow_line_comments and ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def scan_forbidden_styles(
    repo_root: Path,
    *,
    roots: tuple[str, ...] = DEFAULT_ROOTS,
) -> dict[str, Any]:
    root_resolved = repo_root.resolve()
    scanned_files = 0
    findings: list[dict[str, Any]] = []

    for rel_root in roots:
        base = (root_resolved / rel_root).resolve()
        if not base.exists():
            continue
        candidates = [base] if base.is_file() else sorted(base.rglob("*"))
        for p in candidates:
            if not p.is_file() or any(part in SKIP_DIRS for part in p.parts):
                continue
            ext = p.suffix.lower()
            if ext not in DEFAULT_EXTENSIONS:
                continue
            scanned_files += 1
            raw = p.read_text(encoding="utf-8", errors="replace")
            cleaned = strip_comments_preserve_lines(raw, allow_line_comments=(ext != ".css"))
            rel = p.relative_to(root_resolved).as_posix()
            for lineno, line in enumerate(cleaned.splitlines(), 1):
                for rule_name, pat in FORBIDDEN_STYLE_PATTERNS:
                    if pat.search(line):
                        findings.append(
                            {
                                "file": rel,
                                "line": lineno,
                                "rule": rule_name,
                                "snippet": line.strip()[:100],
                                "hint": RULE_HINTS[rule_name],
                            }
                        )
                if find_large_radius(line, is_css=(ext == ".css")):
                    findings.append(
                        {
                            "file": rel,
                            "line": lineno,
                            "rule": "large-border-radius",
                            "snippet": line.strip()[:100],
                            "hint": RULE_HINTS["large-border-radius"],
                        }
                    )

    return {
        "ok": len(findings) == 0,
        "scanned_files": scanned_files,
        "findings": findings,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only Mixpanel forbidden CSS/TSX style checker")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--roots", nargs="+", default=list(DEFAULT_ROOTS), help="Relative roots to scan")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()
    result = scan_forbidden_styles(repo_root, roots=tuple(args.roots))

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(f"[PASS] Forbidden styles: {result['scanned_files']} frontend file(s) clean")
    else:
        print(f"[FAIL] Forbidden styles: {len(result['findings'])} violation(s) found:")
        for f in result["findings"]:
            print(f"  - {f['file']}:{f['line']} [{f['rule']}] {f['snippet']}")
            print(f"      -> 改用: {f['hint']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
