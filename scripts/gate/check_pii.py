#!/usr/bin/env python3
"""Read-only PII and secret leakage scanner for backend/tests/ and scripts/tools/.

Never hardcodes real employee names in source code. Loads local sensitive terms from:
1. Environment variable WB_PII_DENYLIST (comma/semicolon/newline separated)
2. Git-ignored file backend/data/pii_denylist.txt (or --denylist <path>), one term per line.

Always runs built-in generic pattern checks (real DingTalk doc ID prefix, 11-digit mobile numbers,
private keys, inline secrets). If no local denylist is configured, emits [WARN] and still enforces
generic patterns.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_ROOTS = ("backend/tests", "scripts/tools")
DEFAULT_DENYLIST_REL = "backend/data/pii_denylist.txt"
SKIP_DIRS = frozenset({"__pycache__", ".pytest_cache", "node_modules", ".git"})
TEXT_EXTENSIONS = frozenset({
    ".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv",
    ".ts", ".tsx", ".js", ".css", ".html", ".ps1", ".sh",
})

# Built-in generic patterns (constructed without storing sensitive literals verbatim where helpful)
_REAL_DOC_PREFIX = "".join(("YMyQ", "A2dX"))
GENERIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("real-dingtalk-doc-id", re.compile(re.escape(_REAL_DOC_PREFIX))),
    ("cn-mobile-number", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("private-key-pem", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----")),
    (
        "inline-secret",
        re.compile(r"(?i)(?:app_secret|client_secret|pg_password|db_password)\s*[:=]\s*['\"][^'\"<>{}\s]{8,}['\"]"),
    ),
)


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "backend").is_dir():
            return cand
    return Path.cwd().resolve()


def mask_value(raw: str) -> str:
    s = raw.strip()
    if len(s) <= 2:
        return "*" * len(s)
    if len(s) <= 6:
        return s[0] + "*" * (len(s) - 2) + s[-1]
    return s[:2] + "***" + s[-2:]


def load_denylist(
    repo_root: Path,
    *,
    denylist_path: Path | None = None,
    env_value: str | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Return (terms, sources_loaded, warnings)."""
    terms: list[str] = []
    seen: set[str] = set()
    sources: list[str] = []
    warnings: list[str] = []

    raw_env = os.getenv("WB_PII_DENYLIST", "") if env_value is None else env_value
    if raw_env.strip():
        sources.append("env:WB_PII_DENYLIST")
        for token in re.split(r"[,;\r\n]+", raw_env):
            cleaned = token.strip()
            if cleaned and not cleaned.startswith("#") and cleaned not in seen:
                seen.add(cleaned)
                terms.append(cleaned)

    dl_file = denylist_path.resolve() if denylist_path is not None else (repo_root / DEFAULT_DENYLIST_REL).resolve()
    if dl_file.is_file():
        sources.append(str(dl_file))
        for line in dl_file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            cleaned = line.strip()
            if not cleaned or cleaned.startswith("#"):
                continue
            if cleaned not in seen:
                seen.add(cleaned)
                terms.append(cleaned)
    elif denylist_path is not None:
        warnings.append(f"Specified denylist file does not exist: {dl_file}")

    if not terms:
        warnings.append(
            f"No local PII denylist loaded ({DEFAULT_DENYLIST_REL} absent & WB_PII_DENYLIST empty); "
            "generic pattern checks still enforced."
        )
    return terms, sources, warnings


def scan_pii(
    repo_root: Path,
    *,
    roots: tuple[str, ...] = DEFAULT_ROOTS,
    denylist_path: Path | None = None,
    env_value: str | None = None,
) -> dict[str, Any]:
    terms, sources, warnings = load_denylist(
        repo_root,
        denylist_path=denylist_path,
        env_value=env_value,
    )
    term_re = (
        re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)))
        if terms
        else None
    )

    scanned_files = 0
    findings: list[dict[str, Any]] = []
    root_resolved = repo_root.resolve()

    for rel_root in roots:
        base = (root_resolved / rel_root).resolve()
        if not base.exists():
            continue
        candidates = [base] if base.is_file() else sorted(base.rglob("*"))
        for p in candidates:
            if not p.is_file():
                continue
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.suffix.lower() not in TEXT_EXTENSIONS:
                continue
            scanned_files += 1
            rel = p.relative_to(root_resolved).as_posix()
            text = p.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(text.splitlines(), 1):
                if term_re is not None:
                    for m in term_re.finditer(line):
                        findings.append(
                            {
                                "file": rel,
                                "line": lineno,
                                "rule": "denylist-term",
                                "masked": mask_value(m.group(0)),
                            }
                        )
                for rule_name, pat in GENERIC_PATTERNS:
                    for m in pat.finditer(line):
                        findings.append(
                            {
                                "file": rel,
                                "line": lineno,
                                "rule": rule_name,
                                "masked": mask_value(m.group(0)),
                            }
                        )

    return {
        "ok": len(findings) == 0,
        "scanned_files": scanned_files,
        "denylist_term_count": len(terms),
        "denylist_sources": sources,
        "warnings": warnings,
        "findings": findings,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only PII and secret scanner for tests and skills")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--roots", nargs="+", default=list(DEFAULT_ROOTS), help="Relative roots to scan")
    p.add_argument("--denylist", type=Path, help="Optional path to newline-delimited denylist file")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()
    result = scan_pii(
        repo_root,
        roots=tuple(args.roots),
        denylist_path=args.denylist,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for w in result["warnings"]:
            print(f"[WARN] PII: {w}")
        if result["ok"]:
            print(
                f"[PASS] PII: {result['scanned_files']} file(s) scanned "
                f"(denylist_terms={result['denylist_term_count']}, 0 matches)"
            )
        else:
            print(f"[FAIL] PII: {len(result['findings'])} sensitive match(es) detected:")
            for f in result["findings"]:
                print(f"  - {f['file']}:{f['line']} [{f['rule']}] ({f['masked']})")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
