#!/usr/bin/env python3
"""Read-only upstream contract validator for SCWP v2 meta.json and Hermes A1-A6 receipts.

Pure Python standard library. Never modifies any upstream file or cache.
Exits 0 when all checked contracts are healthy, non-zero otherwise.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DATE10_RE = re.compile(r"^(20\d{2}-\d{2}-\d{2})$")
DATE8_RE = re.compile(r"(20\d{6})")
RUN_TS_RE = re.compile(r"(20\d{6})_(\d{6})")


def read_json_tolerant(path: Path) -> Any:
    """Parse strict JSON, falling back to raw_decode from the first '{' or '[' for log-wrapped receipts."""
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for ch in ("{", "["):
            idx = text.find(ch)
            if idx >= 0:
                obj, _ = json.JSONDecoder().raw_decode(text[idx:])
                return obj
        raise ValueError(f"Unparseable JSON payload in {path.name}")


def _extract_date8(name: str) -> str:
    m = DATE8_RE.search(name)
    return m.group(1) if m else ""


def _safe_child_exists(base_dir: Path, raw_rel: str) -> tuple[bool, str]:
    rel = str(raw_rel or "").strip()
    if not rel or ".." in rel or "\\" in rel or "\x00" in rel:
        return False, f"unsafe file reference: {rel!r}"
    name = Path(rel).name
    if not name or name in {".", ".."}:
        return False, f"empty filename: {rel!r}"
    root = base_dir.resolve()
    raw_cand = (root / name).resolve()
    gz_cand = (root / f"{name}.gz").resolve()
    if not raw_cand.is_relative_to(root) or not gz_cand.is_relative_to(root):
        return False, f"path traversal rejected: {rel!r}"
    if raw_cand.is_file() or gz_cand.is_file():
        return True, name
    return False, f"missing {name} (and {name}.gz)"


def _parse_schema_major(val: Any) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        s = val.strip().lower().lstrip("v")
        if s.isdigit():
            return int(s)
    return None


def check_scwp_contract(data_dir: Path) -> dict[str, Any]:
    """Validate SCWP v2 meta.json (schemaVersion, financeSchemaVersion, files existence)."""
    result: dict[str, Any] = {
        "name": "SCWP_v2",
        "path": str(data_dir),
        "ok": False,
        "errors": [],
        "details": {},
    }
    meta_path = data_dir / "meta.json"
    if not meta_path.is_file():
        result["errors"].append("meta.json not found")
        return result

    try:
        meta = read_json_tolerant(meta_path)
    except Exception as exc:
        result["errors"].append(f"meta.json JSON parse failed: {exc}")
        return result

    if not isinstance(meta, dict):
        result["errors"].append("meta.json root must be a JSON object")
        return result

    sv = meta.get("schemaVersion")
    sv_num = _parse_schema_major(sv)
    if sv_num is None or sv_num < 2:
        result["errors"].append(f"schemaVersion must be >= 2 (got {sv!r})")

    fsv = meta.get("financeSchemaVersion")
    fsv_num = _parse_schema_major(fsv)
    if fsv_num is None or fsv_num < 1:
        result["errors"].append(f"financeSchemaVersion must be >= 1 (got {fsv!r})")

    files = meta.get("files")
    checked_files: dict[str, str] = {}
    if not isinstance(files, dict):
        result["errors"].append("files section missing or not an object")
    else:
        if not files.get("core"):
            result["errors"].append("files.core is required")
        for kind in ("core", "trend", "finance"):
            val = files.get(kind)
            if not val:
                if kind == "core":
                    continue
                continue
            ok, info = _safe_child_exists(data_dir, str(val))
            if ok:
                checked_files[kind] = info
            else:
                result["errors"].append(f"files.{kind}: {info}")

    result["details"] = {
        "schemaVersion": sv,
        "financeSchemaVersion": fsv,
        "latestDay": meta.get("latestDay"),
        "rowCount": meta.get("rowCount"),
        "verifiedFiles": checked_files,
    }
    result["ok"] = len(result["errors"]) == 0
    return result


def _pick_latest_file(folder: Path, pattern: str) -> Path | None:
    if not folder.is_dir():
        return None
    files = [p for p in folder.glob(pattern) if p.is_file() and not p.name.startswith("~$")]
    if not files:
        return None
    return max(files, key=lambda p: (_extract_date8(p.name), -len(p.name), p.stat().st_mtime_ns))


def _check_a1(root: Path) -> tuple[Path | None, str]:
    runs_dir = root / "v2_daily_blank_runtime" / "runs"
    if not runs_dir.is_dir():
        return None, "missing directory v2_daily_blank_runtime/runs"
    cands: list[tuple[tuple[str, str, int], Path]] = []
    for d in runs_dir.iterdir():
        if d.is_dir() and d.name.endswith("_apply"):
            sp = d / "summary.json"
            if sp.is_file():
                m = RUN_TS_RE.search(d.name)
                ts_key = f"{m.group(1)}_{m.group(2)}" if m else _extract_date8(d.name)
                cands.append(((ts_key, d.name, int(sp.stat().st_mtime_ns)), sp))
    if not cands:
        return None, "no *_apply/summary.json found"
    return max(cands, key=lambda x: x[0])[1], ""


def _check_a2(root: Path) -> tuple[Path | None, str]:
    p = _pick_latest_file(root / "v2_weekly_runtime" / "weekly_receipts", "pos_done_*.json")
    return (p, "") if p else (None, "missing v2_weekly_runtime/weekly_receipts/pos_done_*.json")


def _check_a3(root: Path) -> tuple[Path | None, str]:
    p = _pick_latest_file(root / "v2_weekly_runtime" / "weekly_receipts", "reprice_done_*.json")
    return (p, "") if p else (None, "missing v2_weekly_runtime/weekly_receipts/reprice_done_*.json")


def _check_a4(root: Path) -> tuple[Path | None, str]:
    p = _pick_latest_file(root / "shopee_reprice_big_goods" / "sheet_20d_sync" / "receipts", "sync_receipt_*.json")
    return (p, "") if p else (None, "missing shopee_reprice_big_goods/sheet_20d_sync/receipts/sync_receipt_*.json")


def _check_a5(root: Path) -> tuple[Path | None, str]:
    p = root / "aibp00704_active_strategies_registry.json"
    return (p, "") if p.is_file() else (None, "missing aibp00704_active_strategies_registry.json")


def _check_a6(root: Path) -> tuple[Path | None, str]:
    base = root / "aibp00704_shipped_daily"
    if not base.is_dir():
        return None, "missing directory aibp00704_shipped_daily"
    for d in sorted(base.iterdir(), key=lambda x: x.name, reverse=True):
        if not d.is_dir() or not DATE10_RE.match(d.name):
            continue
        manifests = [
            sub / "shipped_run_manifest.json"
            for sub in d.iterdir()
            if sub.is_dir() and sub.name.startswith("run_") and (sub / "shipped_run_manifest.json").is_file()
        ]
        if (d / "shipped_run_manifest.json").is_file():
            manifests.append(d / "shipped_run_manifest.json")
        if manifests:
            return max(manifests, key=lambda mp: (mp.parent.name, mp.stat().st_mtime_ns)), ""
    return None, "no YYYY-MM-DD/(run_*/)?shipped_run_manifest.json found"


def check_automation_contracts(automation_dir: Path) -> list[dict[str, Any]]:
    """Validate Hermes A1-A6 key receipt directories and JSON parsability."""
    specs = (
        ("A1", "daily_blank", _check_a1, (dict,)),
        ("A2", "weekly_positioning", _check_a2, (dict,)),
        ("A3", "monday_reprice", _check_a3, (dict,)),
        ("A4", "big_goods_20d", _check_a4, (dict,)),
        ("A5", "strategy_registry", _check_a5, (dict, list)),
        ("A6", "shipped_loss_daily", _check_a6, (dict,)),
    )
    results: list[dict[str, Any]] = []
    for code, key, finder, expected_types in specs:
        item: dict[str, Any] = {
            "name": f"{code}:{key}",
            "ok": False,
            "file": "",
            "errors": [],
        }
        if not automation_dir.is_dir():
            item["errors"].append(f"automation root does not exist: {automation_dir}")
            results.append(item)
            continue
        path, err = finder(automation_dir)
        if path is None:
            item["errors"].append(err)
            results.append(item)
            continue
        item["file"] = path.relative_to(automation_dir).as_posix()
        try:
            parsed = read_json_tolerant(path)
            if not isinstance(parsed, expected_types):
                item["errors"].append(f"unexpected JSON root type: {type(parsed).__name__}")
            else:
                item["ok"] = True
        except Exception as exc:
            item["errors"].append(f"JSON parse failed: {exc}")
        results.append(item)
    return results


def run_contract_check(
    *,
    sku_panel_dir: Path | None = None,
    automation_dir: Path | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    if root is not None:
        if sku_panel_dir is None:
            for cand in (
                root / "sku_country_panel_web" / "public" / "data",
                root / "plugins" / "sku_panel" / "data",
                root,
            ):
                if (cand / "meta.json").is_file():
                    sku_panel_dir = cand
                    break
            if sku_panel_dir is None:
                sku_panel_dir = root / "sku_country_panel_web" / "public" / "data"
        if automation_dir is None:
            for cand in (root / "output", root / "hermes_automation", root):
                if cand.is_dir() and any(
                    (cand / sub).exists()
                    for sub in ("v2_daily_blank_runtime", "v2_weekly_runtime", "aibp00704_shipped_daily")
                ):
                    automation_dir = cand
                    break
            if automation_dir is None:
                automation_dir = root / "output"

    checks: list[dict[str, Any]] = []
    if sku_panel_dir is not None:
        checks.append(check_scwp_contract(sku_panel_dir))
    if automation_dir is not None:
        checks.extend(check_automation_contracts(automation_dir))

    if not checks:
        return {"ok": False, "passed": 0, "failed": 1, "checks": [], "error": "No target directory specified"}

    passed = sum(1 for c in checks if c["ok"])
    failed = len(checks) - passed
    return {"ok": failed == 0, "passed": passed, "failed": failed, "checks": checks}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Read-only validator for SCWP v2 meta.json and Hermes A1-A6 receipt contracts",
    )
    p.add_argument("--sku-panel-dir", type=Path, help="Directory containing SCWP v2 meta.json & binaries")
    p.add_argument("--automation-dir", type=Path, help="Directory containing A1-A6 automation receipts")
    p.add_argument("--root", type=Path, help="Combined root directory (auto-locates SCWP data & A1-A6 output)")
    p.add_argument("--json", action="store_true", help="Emit structured JSON report")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.sku_panel_dir is None and args.automation_dir is None and args.root is None:
        print("[FAIL] Specify at least one of --sku-panel-dir, --automation-dir, or --root", file=sys.stderr)
        return 2

    report = run_contract_check(
        sku_panel_dir=args.sku_panel_dir,
        automation_dir=args.automation_dir,
        root=args.root,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=== Upstream Contract Health Report ===")
        for chk in report["checks"]:
            tag = "[PASS]" if chk["ok"] else "[FAIL]"
            extra = chk.get("file") or (
                f"schemaVersion={chk.get('details', {}).get('schemaVersion')}, "
                f"financeSchemaVersion={chk.get('details', {}).get('financeSchemaVersion')}"
                if "details" in chk
                else ""
            )
            if chk["ok"]:
                print(f"  {tag} {chk['name']:<24} {extra}")
            else:
                print(f"  {tag} {chk['name']:<24} {'; '.join(chk['errors'])}")
        print(f"Summary: {report['passed']} passed, {report['failed']} failed")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
