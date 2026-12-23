#!/usr/bin/env python3
"""Export and validate the FastAPI OpenAPI 3.1 schema without touching workbench.db.

Modes:
- --check             Validate schema version, non-empty paths, and zero duplicate operationIds (read-only).
- --stdout            Print formatted OpenAPI JSON to stdout.
- --out <path>        Write OpenAPI JSON to <path> (default: backend/data/gate/openapi.json when
                      neither --check nor --stdout is given).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

DEFAULT_OUT_REL = "backend/data/gate/openapi.json"
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "options", "head", "trace"})


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "backend").is_dir():
            return cand
    return Path.cwd().resolve()


def load_openapi_schema(repo_root: Path) -> dict[str, Any]:
    backend_dir = str((repo_root / "backend").resolve())
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    saved_db_url = os.environ.get("DATABASE_URL")
    injected = False
    if "app.main" not in sys.modules and not saved_db_url:
        os.environ["DATABASE_URL"] = "sqlite:///:memory:"
        injected = True
    try:
        from app.main import app
        return app.openapi()
    finally:
        if injected:
            os.environ.pop("DATABASE_URL", None)


def validate_openapi_schema(schema: dict[str, Any]) -> dict[str, Any]:
    version = str(schema.get("openapi") or "")
    paths = schema.get("paths") or {}
    errors: list[str] = []

    if not version.startswith("3."):
        errors.append(f"Expected OpenAPI 3.x version, got {version!r}")
    if not isinstance(paths, dict) or len(paths) == 0:
        errors.append("OpenAPI schema contains no paths")

    op_ids: list[str] = []
    op_locations: dict[str, list[str]] = {}
    if isinstance(paths, dict):
        for path_key, methods in paths.items():
            if not isinstance(methods, dict):
                continue
            for method, spec in methods.items():
                if method.lower() not in HTTP_METHODS or not isinstance(spec, dict):
                    continue
                op_id = str(spec.get("operationId") or "").strip()
                if not op_id:
                    errors.append(f"Missing operationId at {method.upper()} {path_key}")
                    continue
                op_ids.append(op_id)
                op_locations.setdefault(op_id, []).append(f"{method.upper()} {path_key}")

    duplicates = {
        op_id: op_locations[op_id]
        for op_id, cnt in Counter(op_ids).items()
        if cnt > 1
    }
    if duplicates:
        for op_id, locs in sorted(duplicates.items()):
            errors.append(f"Duplicate operationId '{op_id}' at {', '.join(locs)}")

    return {
        "ok": len(errors) == 0,
        "openapi_version": version,
        "path_count": len(paths) if isinstance(paths, dict) else 0,
        "operation_count": len(op_ids),
        "duplicates": duplicates,
        "errors": errors,
    }


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export and validate FastAPI OpenAPI 3.1 schema")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--check", action="store_true", help="Validate schema without writing files")
    p.add_argument("--stdout", action="store_true", help="Print OpenAPI JSON to stdout")
    p.add_argument("--out", type=Path, help=f"Write OpenAPI JSON to path (default: {DEFAULT_OUT_REL})")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()

    try:
        schema = load_openapi_schema(repo_root)
    except Exception as exc:
        print(f"[FAIL] OpenAPI load error: {exc}", file=sys.stderr)
        return 1

    report = validate_openapi_schema(schema)
    if args.check:
        if report["ok"]:
            print(
                f"[PASS] OpenAPI {report['openapi_version']}: "
                f"{report['path_count']} paths, {report['operation_count']} operations, 0 duplicate operationIds"
            )
        else:
            print(f"[FAIL] OpenAPI check failed ({len(report['errors'])} error(s)):")
            for err in report["errors"]:
                print(f"  - {err}")
        if args.out and report["ok"]:
            out_path = args.out.resolve()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0 if report["ok"] else 1

    serialized = json.dumps(schema, ensure_ascii=False, indent=2) + "\n"
    if args.stdout:
        sys.stdout.write(serialized)
        return 0 if report["ok"] else 1

    out_path = (args.out or (repo_root / DEFAULT_OUT_REL)).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(serialized, encoding="utf-8")
    print(
        f"[PASS] OpenAPI {report['openapi_version']} exported to {out_path} "
        f"({report['path_count']} paths, {report['operation_count']} operations)"
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
