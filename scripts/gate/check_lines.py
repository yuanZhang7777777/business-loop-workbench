#!/usr/bin/env python3
"""Read-only source file line-count ratchet gate.

Rules:
- Normal source files (.py/.ts/.tsx/.css under configured roots) must be < 800 lines.
- The 4 historical legacy large files must not exceed their line count in <base_ref>
  (ratchet: refactoring shorter is allowed; growing longer fails). If absent in
  <base_ref>, the strict < 800 limit applies.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_LIMIT = 800
DEFAULT_EXTENSIONS = frozenset({".py", ".ts", ".tsx", ".css"})
DEFAULT_ROOTS = ("backend/app", "frontend/src", "scripts")
SKIP_DIRS = frozenset({"__pycache__", "node_modules", "dist", ".venv", "venv", ".pytest_cache", ".git"})
LEGACY_LARGE_FILES = (
    "backend/app/services/real_data_ingestor.py",
    "backend/app/routers/dashboard.py",
    "backend/app/routers/tasks.py",
    "backend/app/seed_loader.py",
)


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "backend").is_dir():
            return cand
    return Path.cwd().resolve()


def resolve_default_base_ref(repo_root: Path) -> str | None:
    proc = subprocess.run(
        ["git", "tag", "--list", "v1.0-m*", "--sort=-creatordate"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode == 0:
        tags = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        if tags:
            return tags[0]
    for fallback in ("HEAD~1", "HEAD"):
        chk = subprocess.run(
            ["git", "rev-parse", "--verify", fallback],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if chk.returncode == 0:
            return fallback
    return None


def count_lines(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    return len(text.splitlines())


def get_git_file_lines(repo_root: Path, base_ref: str | None, rel_posix: str) -> int | None:
    if not base_ref:
        return None
    proc = subprocess.run(
        ["git", "show", f"{base_ref}:{rel_posix}"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        return None
    return len(proc.stdout.splitlines())


def iter_source_files(
    repo_root: Path,
    roots: tuple[str, ...] = DEFAULT_ROOTS,
    extensions: frozenset[str] = DEFAULT_EXTENSIONS,
) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for rel_root in roots:
        base = (repo_root / rel_root).resolve()
        if not base.exists():
            continue
        if base.is_file():
            if base.suffix.lower() in extensions:
                rel = base.relative_to(repo_root.resolve()).as_posix()
                if rel not in seen:
                    seen.add(rel)
                    found.append((rel, base))
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            if p.suffix.lower() not in extensions:
                continue
            rel = p.relative_to(repo_root.resolve()).as_posix()
            if rel not in seen:
                seen.add(rel)
                found.append((rel, p))
    return found


def check_lines(
    repo_root: Path,
    *,
    base_ref: str | None = None,
    limit: int = DEFAULT_LIMIT,
    roots: tuple[str, ...] = DEFAULT_ROOTS,
    legacy_files: tuple[str, ...] = LEGACY_LARGE_FILES,
) -> dict[str, Any]:
    resolved_ref = base_ref if base_ref is not None else resolve_default_base_ref(repo_root)
    legacy_set = {f.replace("\\", "/").lstrip("./") for f in legacy_files}

    files = iter_source_files(repo_root, roots=roots)
    violations: list[dict[str, Any]] = []
    legacy_report: list[dict[str, Any]] = []

    for rel, path in files:
        cur = count_lines(path)
        if rel in legacy_set:
            base_cnt = get_git_file_lines(repo_root, resolved_ref, rel)
            if base_cnt is None:
                ok = cur < limit
                entry = {
                    "file": rel,
                    "lines": cur,
                    "baseline": None,
                    "rule": f"legacy(absent in {resolved_ref or 'git'}) < {limit}",
                    "ok": ok,
                }
            else:
                ok = cur <= base_cnt
                entry = {
                    "file": rel,
                    "lines": cur,
                    "baseline": base_cnt,
                    "delta": cur - base_cnt,
                    "rule": f"ratchet <= {base_cnt} ({resolved_ref})",
                    "ok": ok,
                }
            legacy_report.append(entry)
            if not ok:
                violations.append(entry)
        else:
            if cur >= limit:
                violations.append(
                    {
                        "file": rel,
                        "lines": cur,
                        "limit": limit,
                        "rule": f"< {limit}",
                        "ok": False,
                    }
                )

    return {
        "ok": len(violations) == 0,
        "base_ref": resolved_ref,
        "limit": limit,
        "scanned_count": len(files),
        "legacy": legacy_report,
        "violations": violations,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only source line-count and legacy ratchet gate")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--base-ref", help="Git ref for legacy ratchet baseline (default: latest v1.0-m* tag or HEAD~1)")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Strict upper bound for normal files (default: 800)")
    p.add_argument("--roots", nargs="+", default=list(DEFAULT_ROOTS), help="Relative source roots to scan")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()
    result = check_lines(
        repo_root,
        base_ref=args.base_ref,
        limit=args.limit,
        roots=tuple(args.roots),
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(
            f"[PASS] Line ratchet: {result['scanned_count']} source file(s) checked "
            f"(limit < {result['limit']}, base_ref={result['base_ref'] or 'none'}, "
            f"legacy={len(result['legacy'])})"
        )
    else:
        print(
            f"[FAIL] Line ratchet: {len(result['violations'])} violation(s) "
            f"(limit < {result['limit']}, base_ref={result['base_ref'] or 'none'}):"
        )
        for v in result["violations"]:
            print(f"  - {v['file']}: {v['lines']} lines (rule: {v['rule']})")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
