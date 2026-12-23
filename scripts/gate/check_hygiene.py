#!/usr/bin/env python3
"""Read-only repository hygiene and hardcoded absolute path gate.

Checks:
1. git ls-files contains no forbidden files (seed-reference/, .env*, backend/data/, *.db, node_modules/).
2. backend/app/**/*.py (excluding config.py) contains no hardcoded E:\\, E:/, or /home/lxc
   path literals in executable code strings (AST-based; comments and docstrings are excluded).
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

FORBIDDEN_TRACKED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("seed-reference", re.compile(r"(^|/)seed-reference(/|$)")),
    ("env-file", re.compile(r"(^|/)\.env($|\.)")),
    ("backend-data", re.compile(r"(^|/)backend/data(/|$)")),
    ("sqlite-db", re.compile(r"\.(db|db-shm|db-wal|sqlite|sqlite3)$", re.IGNORECASE)),
    ("node-modules", re.compile(r"(^|/)node_modules(/|$)")),
)

HARDCODED_PATH_RE = re.compile(r"(?i)(?:E:\\|E:/|/home/lxc)")


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "backend").is_dir():
            return cand
    return Path.cwd().resolve()


def list_tracked_files(repo_root: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {proc.stderr.strip()}")
    return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]


def check_tracked_files(tracked_files: list[str]) -> list[dict[str, str]]:
    violations: list[dict[str, str]] = []
    for rel in tracked_files:
        norm = rel.replace("\\", "/")
        for rule_name, pattern in FORBIDDEN_TRACKED_PATTERNS:
            if pattern.search(norm):
                violations.append({"file": norm, "rule": rule_name})
                break
    return violations


def _collect_docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                val = node.body[0].value
                if isinstance(val, ast.Constant) and isinstance(val.value, str):
                    ids.add(id(val))
    return ids


def scan_python_file_for_abs_paths(path: Path, rel_label: str) -> list[dict[str, Any]]:
    source = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(source, filename=rel_label)
    except SyntaxError as exc:
        return [{"file": rel_label, "line": exc.lineno or 1, "snippet": f"SyntaxError: {exc.msg}"}]

    doc_ids = _collect_docstring_node_ids(tree)
    findings: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in doc_ids:
                continue
            m = HARDCODED_PATH_RE.search(node.value)
            if m:
                snippet = node.value.replace("\n", "\\n")
                if len(snippet) > 80:
                    snippet = snippet[:77] + "..."
                findings.append(
                    {
                        "file": rel_label,
                        "line": getattr(node, "lineno", 1),
                        "match": m.group(0),
                        "snippet": snippet,
                    }
                )
    return findings


def scan_hardcoded_paths(repo_root: Path, app_dir_rel: str = "backend/app") -> tuple[int, list[dict[str, Any]]]:
    app_dir = (repo_root / app_dir_rel).resolve()
    if not app_dir.is_dir():
        return 0, []
    scanned = 0
    findings: list[dict[str, Any]] = []
    for py_file in sorted(app_dir.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        rel = py_file.relative_to(repo_root.resolve()).as_posix()
        if py_file.name == "config.py" and py_file.parent == app_dir:
            continue
        scanned += 1
        findings.extend(scan_python_file_for_abs_paths(py_file, rel))
    return scanned, findings


def run_hygiene_check(repo_root: Path, *, skip_git: bool = False) -> dict[str, Any]:
    tracked_violations: list[dict[str, str]] = []
    tracked_count = 0
    git_error = ""
    if not skip_git:
        try:
            tracked = list_tracked_files(repo_root)
            tracked_count = len(tracked)
            tracked_violations = check_tracked_files(tracked)
        except Exception as exc:
            git_error = str(exc)

    py_scanned, path_violations = scan_hardcoded_paths(repo_root)
    ok = (not git_error) and len(tracked_violations) == 0 and len(path_violations) == 0
    return {
        "ok": ok,
        "git_error": git_error,
        "tracked_count": tracked_count,
        "tracked_violations": tracked_violations,
        "python_files_scanned": py_scanned,
        "path_violations": path_violations,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only repo hygiene and hardcoded path checker")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--skip-git", action="store_true", help="Skip git ls-files check (for isolated unit tests)")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()
    result = run_hygiene_check(repo_root, skip_git=args.skip_git)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(
            f"[PASS] Hygiene: {result['tracked_count']} tracked file(s) clean, "
            f"{result['python_files_scanned']} backend/app/*.py free of hardcoded absolute paths"
        )
    else:
        print("[FAIL] Hygiene violations detected:")
        if result["git_error"]:
            print(f"  - git error: {result['git_error']}")
        for v in result["tracked_violations"]:
            print(f"  - forbidden tracked file [{v['rule']}]: {v['file']}")
        for v in result["path_violations"]:
            print(f"  - hardcoded path {v['file']}:{v['line']} -> {v['snippet']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
