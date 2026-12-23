"""M5 层 1 对账引擎（数仓包 vs 权威基准 · 9 项核心指标 ≤ ¥0.01）。

对账流程见 docs/ARCHITECTURE.md §4.4：
- 仅标准库 + app.config + hermes_bundle_schema（严禁 import models / database / fastapi / sqlalchemy）
- 复用 hermes_bundle_schema.{iter_bundle, compare_core_metrics, load_benchmarks}，绝不重复实现比对逻辑
- CLI 任一指标超差（|diff| > tolerance）或校验失败时退出码返回 1，全部通过返回 0
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

from .hermes_bundle_schema import (
    BundleValidationError,
    CORE_METRICS,
    compare_core_metrics,
    iter_bundle,
    load_benchmarks,
)

_BJ_TZ = timezone(timedelta(hours=8))


def _checked_at_iso() -> str:
    return datetime.now(_BJ_TZ).replace(microsecond=0).isoformat()


def _parse_dates_arg(raw: str | Sequence[str] | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",") if p.strip()]
    else:
        parts = [str(p).strip() for p in raw if str(p).strip()]
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


def reconcile_bundle(
    bundle_path: Path | str,
    benchmark_path: Path | str | None = None,
    dates: Sequence[str] | None = None,
    tolerance: float = 0.01,
) -> dict[str, Any]:
    """执行层 1 对账（数仓包 reconciliation_snapshot vs 权威基准 JSON）。

    不触碰数据库，所有指标 `db_cny` 为 None。
    """
    bpath = Path(bundle_path)
    tol = max(0.0, float(tolerance))
    checked_at = _checked_at_iso()

    if not bpath.is_file():
        return {
            "status": "fail",
            "bundle_file_name": bpath.name,
            "tolerance_cny": tol,
            "checked_at": checked_at,
            "benchmark_loaded": False,
            "dates_checked": [],
            "passed_days": 0,
            "failed_days": 0,
            "max_abs_diff_cny": 0.0,
            "message": f"数仓包文件不存在：{bpath.name}",
            "days": [],
        }

    header: dict[str, Any] | None = None
    footer: dict[str, Any] | None = None
    try:
        for kind, payload in iter_bundle(bpath):
            if kind == "header":
                header = payload
            elif kind == "footer":
                footer = payload
    except BundleValidationError as exc:
        return {
            "status": "fail",
            "bundle_file_name": bpath.name,
            "tolerance_cny": tol,
            "checked_at": checked_at,
            "benchmark_loaded": False,
            "dates_checked": [],
            "passed_days": 0,
            "failed_days": 0,
            "max_abs_diff_cny": 0.0,
            "message": f"数仓包完整性校验失败：{exc}",
            "days": [],
        }

    recon_snap = (footer or {}).get("reconciliation_snapshot") or {}
    snapshot_days = recon_snap.get("days") if isinstance(recon_snap.get("days"), dict) else {}
    benchmarks = load_benchmarks(benchmark_path)
    requested_dates = _parse_dates_arg(dates)

    if requested_dates:
        target_dates = sorted(requested_dates, reverse=True)
    elif benchmarks:
        target_dates = sorted(set(snapshot_days.keys()) & set(benchmarks.keys()), reverse=True)
        if not target_dates:
            return {
                "status": "fail",
                "bundle_file_name": bpath.name,
                "schema_version": (header or {}).get("schema_version", ""),
                "tolerance_cny": tol,
                "checked_at": checked_at,
                "benchmark_loaded": True,
                "dates_checked": [],
                "passed_days": 0,
                "failed_days": 0,
                "max_abs_diff_cny": 0.0,
                "message": "数仓包与权威基准无共同发货日，无法完成对账",
                "days": [],
            }
    else:
        target_dates = sorted(snapshot_days.keys(), reverse=True)[:3]
        if not target_dates:
            return {
                "status": "fail",
                "bundle_file_name": bpath.name,
                "schema_version": (header or {}).get("schema_version", ""),
                "tolerance_cny": tol,
                "checked_at": checked_at,
                "benchmark_loaded": False,
                "dates_checked": [],
                "passed_days": 0,
                "failed_days": 0,
                "max_abs_diff_cny": 0.0,
                "message": "数仓包缺少每日对账快照（reconciliation_snapshot.days 为空）",
                "days": [],
            }

    day_results: list[dict[str, Any]] = []
    max_abs_diff = 0.0
    passed_days = 0
    failed_days = 0

    for d in target_dates:
        bundle_day = snapshot_days.get(d)
        bench_day = benchmarks.get(d)
        if not isinstance(bundle_day, dict):
            failed_days += 1
            day_results.append(
                {
                    "biz_date": d,
                    "status": "fail",
                    "has_benchmark": bench_day is not None,
                    "max_abs_diff_cny": 0.0,
                    "error": "数仓包缺少该日对账快照",
                    "metrics": [
                        {
                            "key": key,
                            "label": label,
                            "benchmark_cny": round(bench_day[key], 2) if bench_day and key in bench_day else None,
                            "bundle_cny": None,
                            "db_cny": None,
                            "diff_cny": 0.0,
                            "pass": False,
                        }
                        for key, label in CORE_METRICS
                    ],
                }
            )
            continue

        cmp_res = compare_core_metrics(bundle_day, bench_day, tol=tol, bundle_values=bundle_day)
        day_entry = {"biz_date": d, **cmp_res}
        day_results.append(day_entry)
        if cmp_res["status"] == "pass":
            passed_days += 1
        else:
            failed_days += 1
        if cmp_res["max_abs_diff_cny"] > max_abs_diff:
            max_abs_diff = cmp_res["max_abs_diff_cny"]

    overall_status = "pass" if failed_days == 0 and len(day_results) > 0 else "fail"
    msg = (
        f"层 1 对账通过：{passed_days}/{len(day_results)} 天全部在容差 ¥{tol:.2f} 内（最大误差 ¥{max_abs_diff:.2f}）"
        if overall_status == "pass"
        else f"层 1 对账未通过：{failed_days}/{len(day_results)} 天存在超差或缺失（最大误差 ¥{max_abs_diff:.2f}）"
    )

    return {
        "status": overall_status,
        "bundle_file_name": bpath.name,
        "schema_version": (header or {}).get("schema_version", ""),
        "tolerance_cny": tol,
        "checked_at": checked_at,
        "benchmark_loaded": bool(benchmarks),
        "dates_checked": target_dates,
        "passed_days": passed_days,
        "failed_days": failed_days,
        "max_abs_diff_cny": round(max_abs_diff, 2),
        "message": msg,
        "days": day_results,
    }


def format_reconcile_table(report: dict[str, Any]) -> str:
    """将层 1 对账报告格式化为终端易读表格。"""
    lines = [
        f"=== Hermes 数仓包层 1 对账报告 ({report.get('bundle_file_name', '')}) ===",
        f"结论: {str(report.get('status', '')).upper()} | {report.get('message', '')}",
    ]
    for day in report.get("days") or []:
        lines.append(
            f"\n[{day['biz_date']}] status={day['status']} has_benchmark={day['has_benchmark']} max_diff={day['max_abs_diff_cny']:.2f}"
        )
        if day.get("error"):
            lines.append(f"  ERROR: {day['error']}")
        lines.append(f"  {'指标':<12} {'基准(¥)':>14} {'数仓包(¥)':>14} {'差值(¥)':>10} {'结论':>6}")
        for m in day.get("metrics") or []:
            bench_s = f"{m['benchmark_cny']:,.2f}" if m.get("benchmark_cny") is not None else "-"
            bundle_s = f"{m['bundle_cny']:,.2f}" if m.get("bundle_cny") is not None else "-"
            diff_s = f"{m['diff_cny']:.2f}"
            ok_s = "PASS" if m.get("pass") else "FAIL"
            lines.append(f"  {m['label']:<12} {bench_s:>14} {bundle_s:>14} {diff_s:>10} {ok_s:>6}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    from ..config import load_settings

    cfg = load_settings()
    parser = argparse.ArgumentParser(description="M5 层 1 对账 CLI（数仓包 vs 权威基准）")
    parser.add_argument("--bundle", default=str(cfg.hermes_sync_bundle_path), help="待校验的 .jsonl.gz 数仓包路径")
    parser.add_argument("--benchmarks", default=None, help="权威基准 JSON 路径（省略时自动使用配置默认路径）")
    parser.add_argument("--dates", default="", help="指定对账日期（逗号分隔，如 2026-12-11,2026-12-12,2026-12-13）")
    parser.add_argument("--tolerance", type=float, default=cfg.hermes_reconcile_tolerance_cny, help="允许误差上限（CNY）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出对账报告")
    args = parser.parse_args(list(argv) if argv is not None else None)

    bench_path: Path | None
    if args.benchmarks is not None:
        bench_path = Path(args.benchmarks)
        if not bench_path.is_file():
            err = {"status": "fail", "message": f"指定的基准文件不存在：{bench_path.name}"}
            print(json.dumps(err, ensure_ascii=False, indent=2) if args.as_json else err["message"], file=sys.stderr)
            return 1
    else:
        default_bp = cfg.hermes_reconcile_benchmark_path
        bench_path = default_bp if default_bp.is_file() else None

    date_list = _parse_dates_arg(args.dates)
    report = reconcile_bundle(
        bundle_path=Path(args.bundle),
        benchmark_path=bench_path,
        dates=date_list or None,
        tolerance=args.tolerance,
    )
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_reconcile_table(report))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
