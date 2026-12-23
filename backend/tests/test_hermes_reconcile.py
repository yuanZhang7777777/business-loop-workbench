"""M5-04 层 1 对账引擎单元测试（包 vs 权威基准 · CLI 退出码 0 / 1 · 零真实 PII）。"""
from __future__ import annotations

import gzip
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.hermes_extractor import extract_hermes_bundle
from app.services.hermes_reconcile import format_reconcile_table, reconcile_bundle
from tests.hermes_extract_fixtures import build_synthetic_hermes_root


@pytest.fixture(scope="module", autouse=True)
def _guard_test_env(tmp_path_factory):
    """确保在本模块首次触发 app.config 导入前锁定测试隔离环境变量。"""
    guard_dir = tmp_path_factory.mktemp("wb_recon_guard")
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(guard_dir / 'guard.db').as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def _build_bundle_and_bench(tmp_path: Path) -> tuple[Path, Path, dict]:
    fx = build_synthetic_hermes_root(tmp_path / "hermes_root")
    bundle_path = tmp_path / "syn_bundle.jsonl.gz"
    extract_hermes_bundle(
        hermes_root=fx["root"],
        dest=bundle_path,
        transition_owners=("过渡主管丙",),
        excluded_platforms=("temu",),
    )
    bench_path = tmp_path / "syn_benchmarks.json"
    bench_path.write_text(json.dumps(fx["benchmarks"], ensure_ascii=False, indent=2), encoding="utf-8")
    return bundle_path, bench_path, fx["benchmarks"]


def test_reconcile_bundle_pass_and_cli_exit_zero(tmp_path: Path):
    bundle_path, bench_path, _ = _build_bundle_and_bench(tmp_path)
    report = reconcile_bundle(bundle_path, bench_path, tolerance=0.01)

    assert report["status"] == "pass"
    assert report["benchmark_loaded"] is True
    assert report["passed_days"] == 3
    assert report["failed_days"] == 0
    assert report["dates_checked"] == ["2026-12-13", "2026-12-12", "2026-12-11"]
    assert report["max_abs_diff_cny"] <= 0.01
    for day in report["days"]:
        assert day["status"] == "pass"
        assert day["has_benchmark"] is True
        assert len(day["metrics"]) == 9
        assert all(m["db_cny"] is None for m in day["metrics"])

    table_text = format_reconcile_table(report)
    assert "PASS" in table_text
    assert "2026-12-13" in table_text

    backend_dir = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.hermes_reconcile",
            "--bundle",
            str(bundle_path),
            "--benchmarks",
            str(bench_path),
            "--dates",
            "2026-12-11,2026-12-12,2026-12-13",
            "--json",
        ],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cli_obj = json.loads(proc.stdout)
    assert cli_obj["status"] == "pass"
    assert cli_obj["passed_days"] == 3


def test_reconcile_bundle_fail_on_diff_gt_tolerance_and_cli_exit_one(tmp_path: Path):
    bundle_path, bench_path, bench = _build_bundle_and_bench(tmp_path)
    # 故意把 2026-12-12 的总营销费调偏 0.05（超过 0.01 容差）
    bad_bench = json.loads(json.dumps(bench))
    bad_bench["days"]["2026-12-12"]["marketing_fee_cny"] += 0.05
    bad_bench_path = tmp_path / "bad_benchmarks.json"
    bad_bench_path.write_text(json.dumps(bad_bench, ensure_ascii=False), encoding="utf-8")

    report = reconcile_bundle(bundle_path, bad_bench_path, tolerance=0.01)
    assert report["status"] == "fail"
    assert report["passed_days"] == 2
    assert report["failed_days"] == 1
    assert report["max_abs_diff_cny"] == 0.05

    day_12 = next(d for d in report["days"] if d["biz_date"] == "2026-12-12")
    assert day_12["status"] == "fail"
    mkt_m = next(m for m in day_12["metrics"] if m["key"] == "marketing_fee_cny")
    assert mkt_m["pass"] is False
    assert mkt_m["diff_cny"] == 0.05

    backend_dir = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.hermes_reconcile",
            "--bundle",
            str(bundle_path),
            "--benchmarks",
            str(bad_bench_path),
            "--json",
        ],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    cli_obj = json.loads(proc.stdout)
    assert cli_obj["status"] == "fail"


def test_reconcile_edge_cases_missing_date_truncated_and_no_benchmark(tmp_path: Path):
    bundle_path, bench_path, _ = _build_bundle_and_bench(tmp_path)

    # 1) 指定一个 bundle 中不存在的日期 → 失败
    rep_missing = reconcile_bundle(bundle_path, bench_path, dates=["2026-12-19"], tolerance=0.01)
    assert rep_missing["status"] == "fail"
    assert rep_missing["failed_days"] == 1

    # 2) 不传基准文件 → 按最近 3 日做结构与快照校验（has_benchmark=False）
    rep_nobench = reconcile_bundle(bundle_path, benchmark_path=None, tolerance=0.01)
    assert rep_nobench["status"] == "pass"
    assert rep_nobench["benchmark_loaded"] is False
    assert len(rep_nobench["days"]) == 3
    assert all(d["has_benchmark"] is False for d in rep_nobench["days"])

    # 3) 截断包（无 footer）→ 拒收 fail
    trunc = tmp_path / "truncated.jsonl.gz"
    with gzip.open(trunc, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps({"kind": "header", "schema_version": "hermes_bundle.v1", "extracted_at": "2026-12-15T00:00:00+08:00", "manifest": {}}) + "\n")
    rep_trunc = reconcile_bundle(trunc, bench_path)
    assert rep_trunc["status"] == "fail"
    assert "footer" in rep_trunc["message"] or "校验失败" in rep_trunc["message"]
