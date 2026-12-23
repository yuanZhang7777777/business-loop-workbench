from __future__ import annotations

import gzip
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.hermes_bundle_schema import (
    BUNDLE_TO_DB_TABLE,
    CORE_METRIC_KEYS,
    CORE_METRICS,
    SCHEMA_VERSION,
    TABLE_COLUMNS,
    TABLE_NAMES,
    BundleValidationError,
    compare_core_metrics,
    iter_bundle,
    load_benchmarks,
    sum_core_metrics,
    write_bundle,
)


def _sample_header() -> dict:
    return {
        "kind": "header",
        "schema_version": SCHEMA_VERSION,
        "extractor_version": "m5.1",
        "extracted_at": "2026-12-15T10:00:00+08:00",
        "params": {"f01_full_months": 4, "sku_days": 35, "loss_days": 30, "jiti_days": 15},
        "manifest": {
            "sources": [],
            "dept_owner_map": {"Shopee测试部": "主管甲"},
            "transition_owners": ["主管过渡"],
            "excluded_platforms": ["temu"],
            "missing_fields": {},
        },
    }


def test_schema_contract_tables_and_metrics():
    assert len(TABLE_NAMES) == 10
    assert set(TABLE_NAMES) == set(BUNDLE_TO_DB_TABLE.keys())
    assert len(CORE_METRICS) == 9
    assert CORE_METRIC_KEYS[0] == "revenue_cny"
    assert CORE_METRIC_KEYS[-1] == "gross_profit_cny"
    assert "marketing_fee_cny" in TABLE_COLUMNS["shipment_daily"]
    assert "product_ad_fee_cny" in TABLE_COLUMNS["shipment_daily"]
    assert "unit_cost_cny" in TABLE_COLUMNS["sku_pallet"]


def test_write_and_iter_bundle_roundtrip(tmp_path: Path):
    bundle_path = tmp_path / "syn_bundle.jsonl.gz"
    ship_row = {col: 0 for col in TABLE_COLUMNS["shipment_daily"]}
    ship_row.update(
        {
            "biz_date": "2026-12-11",
            "shop_name": "SYN-TH-01",
            "platform": "Shopee",
            "country": "TH",
            "warehouse_type": "海外仓",
            "goods_tier": "纯小货",
            "inventory_bucket": "正常货盘",
            "age_bucket": "old_60",
            "is_accrual": False,
            "dept_name": "测试部",
            "biz_owner": "主管甲",
            "salesperson_raw": "运营甲(Shopee)",
            "is_transition_dept": False,
            "order_cnt": 10,
            "shipped_qty": 12,
            "revenue_cny": 1000.123456,
            "cost_cny": 400.0,
            "platform_fee_cny": 200.0,
            "first_leg_fee_cny": 50.0,
            "shipping_fee_cny": 30.0,
            "product_ad_fee_cny": 40.0,
            "marketing_fee_cny": 80.0,
            "refund_cny": 20.0,
            "gross_profit_cny": 150.0,
            "deadstock_profit_cny": 70.0,
            "online_profit_cny": 250.0,
        }
    )

    counts = write_bundle(
        bundle_path,
        _sample_header(),
        {"shipment_daily": [ship_row, ship_row]},
        reconciliation_snapshot={"days": {"2026-12-11": sum_core_metrics([ship_row, ship_row])}},
        chunk_size=1,
    )
    assert counts["shipment_daily"] == 2
    assert counts["order_daily"] == 0

    events = list(iter_bundle(bundle_path))
    kinds = [k for k, _ in events]
    assert kinds[0] == "header"
    assert kinds[-1] == "footer"
    row_events = [p for k, p in events if k == "rows"]
    assert len(row_events) == 2
    assert row_events[0][0] == "shipment_daily"
    assert len(row_events[0][2]) == 1


def test_iter_bundle_rejects_truncated_missing_footer(tmp_path: Path):
    bundle_path = tmp_path / "truncated.jsonl.gz"
    with gzip.open(bundle_path, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps(_sample_header(), ensure_ascii=False) + "\n")
        gz.write(
            json.dumps(
                {"kind": "columns", "table": "jiti_trends", "columns": list(TABLE_COLUMNS["jiti_trends"])},
                ensure_ascii=False,
            )
            + "\n"
        )
    with pytest.raises(BundleValidationError, match="footer"):
        list(iter_bundle(bundle_path))


def test_iter_bundle_rejects_bad_schema_and_bad_columns(tmp_path: Path):
    bad_ver = tmp_path / "bad_ver.jsonl.gz"
    hdr = _sample_header()
    hdr["schema_version"] = "hermes_bundle.v999"
    with gzip.open(bad_ver, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps(hdr) + "\n")
    with pytest.raises(BundleValidationError, match="schema_version"):
        list(iter_bundle(bad_ver))

    bad_col = tmp_path / "bad_col.jsonl.gz"
    with gzip.open(bad_col, "wt", encoding="utf-8") as gz:
        gz.write(json.dumps(_sample_header()) + "\n")
        gz.write(json.dumps({"kind": "columns", "table": "jiti_trends", "columns": ["biz_date"]}) + "\n")
    with pytest.raises(BundleValidationError, match="列清单"):
        list(iter_bundle(bad_col))


def test_sum_and_compare_core_metrics_both_layers(tmp_path: Path):
    rows = [
        SimpleNamespace(
            revenue_cny=100.004,
            refund_cny=5.0,
            cost_cny=40.0,
            platform_fee_cny=20.0,
            marketing_fee_cny=10.0,
            ad_fee_cny=4.0,
            first_leg_fee_cny=6.0,
            deadstock_profit_cny=12.0,
            gross_profit_cny=18.0,
        ),
        {
            "revenue_cny": 200.004,
            "refund_cny": 10.0,
            "cost_cny": 80.0,
            "platform_fee_cny": 40.0,
            "marketing_fee_cny": 20.0,
            "product_ad_fee_cny": 8.0,
            "first_leg_fee_cny": 12.0,
            "deadstock_profit_cny": 24.0,
            "gross_profit_cny": 36.0,
        },
    ]
    total = sum_core_metrics(rows)
    assert total["revenue_cny"] == pytest.approx(300.008)
    assert total["product_ad_fee_cny"] == pytest.approx(12.0)

    bench_file = tmp_path / "bench.json"
    bench_payload = {
        "days": {
            "2026-12-11": {
                "revenue_cny": 300.01,
                "refund_cny": 15.0,
                "cost_cny": 120.0,
                "platform_fee_cny": 60.0,
                "marketing_fee_cny": 30.0,
                "product_ad_fee_cny": 12.0,
                "first_leg_fee_cny": 18.0,
                "deadstock_profit_cny": 36.0,
                "gross_profit_cny": 54.0,
            }
        }
    }
    bench_file.write_text(json.dumps(bench_payload), encoding="utf-8")
    loaded = load_benchmarks(bench_file)
    assert "2026-12-11" in loaded

    # 层 1：包 vs 基准（在 0.01 容差内通过）
    res1 = compare_core_metrics(total, loaded["2026-12-11"], tol=0.01)
    assert res1["status"] == "pass"
    assert res1["max_abs_diff_cny"] <= 0.01
    assert all(m["db_cny"] is None for m in res1["metrics"])

    # 层 2：库 vs 包 vs 基准（故意差 0.05 触发 fail）
    bad_db = dict(total)
    bad_db["revenue_cny"] = 300.06
    res2 = compare_core_metrics(bad_db, loaded["2026-12-11"], tol=0.01, bundle_values=total)
    assert res2["status"] == "fail"
    assert res2["max_abs_diff_cny"] == 0.05
    assert res2["metrics"][0]["pass"] is False
