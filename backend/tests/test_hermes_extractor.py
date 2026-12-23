"""M5-01 / M5-02 / M5-03 单元测试：公式、维度归一化、全量抽取与边界安全（零真实 PII）。"""
from __future__ import annotations

import ast
import gzip
import io
import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture(scope="module", autouse=True)
def _guard_test_env(tmp_path_factory):
    """确保在本模块首次触发 app.config 导入前锁定测试隔离环境变量。"""
    guard_dir = tmp_path_factory.mktemp("wb_extract_guard")
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(guard_dir / 'guard.db').as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")

from app.services.hermes_bundle_schema import (
    SCHEMA_VERSION,
    TABLE_COLUMNS,
    TABLE_NAMES,
    iter_bundle,
    sum_core_metrics,
)
from app.services.hermes_extractor import compute_f01_window_start, extract_hermes_bundle
from app.services.hermes_formulas import (
    calc_deadstock_profit,
    calc_gross_profit,
    calc_marketing_fee,
    calc_online_profit,
    calc_platform_fee,
    calc_product_ad_fee,
    calc_refund,
    classify_age_bucket,
    classify_exempt_label,
    classify_goods_tier,
    classify_inventory_bucket,
    classify_loss_driver,
    normalize_country,
    normalize_platform,
    normalize_warehouse_type,
    parse_date_any,
    resolve_f01_header_map,
    safe_float,
)
from tests.hermes_extract_fixtures import build_synthetic_hermes_root


def _read_bundle_tables(path: Path) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]], dict[str, Any]]:
    header: dict[str, Any] = {}
    footer: dict[str, Any] = {}
    tables: dict[str, list[dict[str, Any]]] = {t: [] for t in TABLE_NAMES}
    for kind, payload in iter_bundle(path):
        if kind == "header":
            header = payload
        elif kind == "footer":
            footer = payload
        elif kind == "rows":
            tname, cols, rows = payload
            for r in rows:
                tables[tname].append(dict(zip(cols, r)))
    return header, tables, footer


# ============================================================================
# 1. M5-01 公式、表头回退与维度归一化
# ============================================================================


def test_f01_formulas_and_header_fallbacks():
    row_v3 = {
        "总收入": "200.50",
        "店铺广告返点": 2.5,
        "退款": 10.0,
        "刊登费": 1.0,
        "炒分费": 0.5,
        "VPS及平台专用": 0.5,
        "商品成本": 70.0,
        "平台费用": 20.0,
        "收款费用": 1.5,
        "产品广告费": 12.0,
        "店铺广告费": 5.0,
        "纠偏营销费": 3.0,
        "联盟营销费": 4.0,
        "VAT税": 1.0,
        "资金费用": 0.5,
        "修正运费": 8.0,
        "头程运费": 9.0,
        "sku加权Qc费": 0.4,
        "sku加权卸载费": 0.3,
        "sku加权上架费": 0.2,
        "批次包材费": 0.1,
        "仓储费": 0.6,
        "包材费用": 0.4,
        "海外仓出库费": 1.0,
        "修正毛利": 55.25,
    }
    # 死库前毛利 = (200.5 + 2.5) - (10+1+0.5+0.5+70+20+1.5+12+5+3+4+1+0.5+8+9+0.4+0.3+0.2+0.1+0.6+0.4+1.0) = 203 - 149 = 54.0
    assert calc_deadstock_profit(row_v3) == pytest.approx(54.0)
    # 上线毛利 = 200.5 - (70+20+8+9+0.4+0.3+0.2+0.1+1.0) = 200.5 - 109.0 = 91.5
    assert calc_online_profit(row_v3) == pytest.approx(91.5)
    # 总营销费 = 12 + 5 - 2.5 + 4 = 18.5（严格不含纠偏营销费 3.0）
    assert calc_marketing_fee(row_v3) == pytest.approx(18.5)
    assert calc_gross_profit(row_v3) == pytest.approx(55.25)
    assert calc_platform_fee(row_v3) == pytest.approx(20.0)
    assert calc_product_ad_fee(row_v3) == pytest.approx(12.0)
    assert calc_refund(row_v3) == pytest.approx(10.0)

    # 旧版表头回退：营销费用 → 纠偏营销费、计算营销费 → 联盟营销费
    row_legacy = dict(row_v3)
    row_legacy["营销费用"] = row_legacy.pop("纠偏营销费")
    row_legacy["计算营销费"] = row_legacy.pop("联盟营销费")
    assert calc_deadstock_profit(row_legacy) == pytest.approx(54.0)
    assert calc_marketing_fee(row_legacy) == pytest.approx(18.5)

    cmap, _ = resolve_f01_header_map(["总收入", "营销费用", "计算营销费", "退款", "SKU加权QC费"])
    assert cmap["correction_marketing_fee"] == 1
    assert cmap["config_marketing_fee"] == 2
    assert cmap["qc_fee"] == 4


def test_dimension_normalizers_and_date_parser():
    unk_p: dict[str, int] = {}
    unk_c: dict[str, int] = {}
    assert normalize_platform("shopee跨境") == "Shopee"
    assert normalize_platform("TikTok Shop") == "TikTok"
    assert normalize_platform("LAZADA") == "Lazada"
    assert normalize_platform("temu") == "Temu"
    assert normalize_platform("MysteryPlat", unknown_tracker=unk_p) == "MysteryPlat"
    assert unk_p["MysteryPlat"] == 1

    assert normalize_country("菲律宾") == "PH"
    assert normalize_country("泰国") == "TH"
    assert normalize_country("马来西亚") == "MY"
    assert normalize_country("越南") == "VN"
    assert normalize_country("巴西") == "BR"
    assert normalize_country("印度尼西亚") == "ID"
    assert normalize_country("新加坡") == "SG"
    assert normalize_country("VN") == "VN"
    assert normalize_country("", shop_name="Shopee-13004PH-3PF") == "PH"
    assert normalize_country("未知国", unknown_tracker=unk_c) == "未知国"
    assert unk_c["未知国"] == 1

    assert classify_goods_tier("开发15部") == "大货(15+16部)"
    assert classify_goods_tier("开发十六部") == "大货(15+16部)"
    assert classify_goods_tier("开发17部") == "深圳小货(17部)"
    assert classify_goods_tier("开发十七部") == "深圳小货(17部)"
    assert classify_goods_tier("开发3部") == "纯小货"
    assert classify_goods_tier("") == "纯小货"

    assert normalize_warehouse_type("直发") == "国内仓"
    assert normalize_warehouse_type("海外仓") == "海外仓"
    assert classify_inventory_bucket("国内仓", "淘汰款") == "正常货盘"
    assert classify_inventory_bucket("海外仓", "清仓款") == "清仓淘汰盘"
    assert classify_inventory_bucket("海外仓", "淘汰款") == "清仓淘汰盘"
    assert classify_inventory_bucket("海外仓", "利润款") == "正常货盘"

    assert classify_age_bucket(60) == "new_60"
    assert classify_age_bucket(61) == "old_60"
    assert classify_age_bucket(None) == "old_60"

    assert classify_exempt_label("海外仓", "清仓淘汰盘", False, False) == "海外仓清仓/淘汰免涨"
    assert classify_exempt_label("国内仓", "正常货盘", True, False) == "直发60天新店/新品免涨"
    assert classify_exempt_label("国内仓", "正常货盘", False, True) == "直发60天新店/新品免涨"
    assert classify_exempt_label("海外仓", "正常货盘", True, True) == "建议提至3%"

    assert classify_loss_driver(100, 35, 30, 10, 5, 12) == "营销费率飙升"
    assert classify_loss_driver(100, 10, 45, 10, 5, 12) == "商品成本偏高"
    assert classify_loss_driver(100, 5, 10, 5, 40, 12) == "退款率异常"

    assert parse_date_any(20261214.0) == "2026-12-14"
    assert parse_date_any("2026-12-14 08:30:00") == "2026-12-14"
    assert parse_date_any("2026/12/14") == "2026-12-14"
    assert parse_date_any(datetime(2026, 12, 14, 9, 0)) == "2026-12-14"
    assert parse_date_any(date(2026, 12, 14)) == "2026-12-14"
    assert parse_date_any(46370) == "2026-12-14"  # Excel serial date for 2026-12-14
    assert safe_float("1,234.56") == pytest.approx(1234.56)
    assert safe_float("-") == 0.0
    assert safe_float(None) == 0.0

    assert compute_f01_window_start("2026-12-13", 4) == "2026-08-01"
    assert compute_f01_window_start("2026-02-15", 4) == "2025-10-01"


# ============================================================================
# 2. M5-02 & M5-03 端到端抽取、守恒、去重、兜底与安全边界
# ============================================================================


def test_extract_hermes_bundle_end_to_end(tmp_path: Path):
    fx = build_synthetic_hermes_root(tmp_path / "hermes_root")
    out_path = tmp_path / "out" / "latest_bundle.jsonl.gz"

    summary = extract_hermes_bundle(
        hermes_root=fx["root"],
        dest=out_path,
        f01_full_months=4,
        sku_days=35,
        loss_days=30,
        jiti_days=15,
        with_pg=False,
        transition_owners=("过渡主管丙",),
        excluded_platforms=("temu",),
    )

    assert summary["schema_version"] == SCHEMA_VERSION
    assert summary["f01_window"] == ["2026-08-01", "2026-12-13"]
    assert out_path.is_file()

    # 安全红线：解包后绝不含本地/服务器绝对路径
    decompressed = gzip.decompress(out_path.read_bytes()).decode("utf-8")
    assert str(tmp_path) not in decompressed
    assert str(fx["root"]) not in decompressed

    header, tables, footer = _read_bundle_tables(out_path)
    manifest = header["manifest"]

    # F01 窗口排除 2026-07-15，保留 08-10 + 12-11/12/13 共 4 个发货日
    ship_dates = {r["biz_date"] for r in tables["shipment_daily"]}
    assert ship_dates == {"2026-08-10", "2026-12-11", "2026-12-12", "2026-12-13"}

    # Temu 与过渡部门 / 未映射部门均保留在 shipment_daily（带标记），但官方对账快照排除它们
    assert any(r["platform"] == "Temu" for r in tables["shipment_daily"])
    assert any(r["is_transition_dept"] for r in tables["shipment_daily"])

    # 验证开发部门决定大小货（不被 ERP 假列欺骗）
    row_clr1 = next(r for r in tables["shipment_daily"] if r["biz_date"] == "2026-12-11" and r["shop_name"] == "SYN-SP-TH-01")
    assert row_clr1["goods_tier"] == "大货(15+16部)"
    assert row_clr1["inventory_bucket"] == "清仓淘汰盘"  # 来自 P04 清仓款 + 海外仓
    assert row_clr1["is_accrual"] is True  # 来自 JT 最新日 SKU 集合

    # 3 天官方对账快照与手工核算逐分一致
    recon_days = footer["reconciliation_snapshot"]["days"]
    assert set(recon_days.keys()) == {"2026-08-10", "2026-12-11", "2026-12-12", "2026-12-13"}
    for d, expected in fx["benchmarks"]["days"].items():
        actual = recon_days[d]
        for k, exp_v in expected.items():
            assert round(actual[k], 2) == pytest.approx(exp_v, abs=0.01), f"{d} {k}: {actual[k]} vs {exp_v}"

    # finance_monthly 与 shipment_daily 同月守恒 + covered_days / is_partial + 维度冲突记录
    for mo in ("2026-08", "2026-12"):
        ship_mo = [r for r in tables["shipment_daily"] if r["biz_date"].startswith(mo)]
        fin_mo = [r for r in tables["finance_monthly"] if r["month"] == mo]
        assert round(sum(r["revenue_cny"] for r in fin_mo), 4) == pytest.approx(round(sum(r["revenue_cny"] for r in ship_mo), 4))
        assert sum(r["order_cnt"] for r in fin_mo) == sum(r["order_cnt"] for r in ship_mo)
        assert round(sum(r["marketing_fee_cny"] for r in fin_mo), 4) == pytest.approx(
            round(sum(r["marketing_fee_cny"] for r in ship_mo), 4)
        )
        assert round(sum(r["product_ad_fee_cny"] for r in fin_mo), 4) == pytest.approx(
            round(sum(r["product_ad_fee_cny"] for r in ship_mo), 4)
        )
    fin_aug = [r for r in tables["finance_monthly"] if r["month"] == "2026-08"]
    fin_dec = [r for r in tables["finance_monthly"] if r["month"] == "2026-12"]
    assert all(r["is_partial"] is False and r["covered_days"] == 1 for r in fin_aug)
    assert all(r["is_partial"] is True and r["covered_days"] == 3 for r in fin_dec)
    assert manifest["dim_conflicts"]["finance_monthly"] >= 1

    # O01 三表先到先得去重（主线 → 精品组 → 深圳）+ 跨日亏损归集 + 孤儿行补建
    assert manifest["o01_dedup"]["dropped_by_source"]["精品组"] == 1
    assert manifest["o01_dedup"]["dropped_by_source"]["深圳"] == 1
    assert manifest["o01_loss_orphan_rows"] == 1
    ord_by_key = {(r["biz_date"], r["shop_name"], r["warehouse_type"]): r for r in tables["order_daily"]}
    # 主线 2026-12-11 SYN-SP-TH-01 胜出（订单数 10，非精品组的 99）
    assert ord_by_key[("2026-12-11", "SYN-SP-TH-01", "海外仓")]["order_cnt"] == 10
    # 精品组 2026-12-11 SYN-TK-PH-02 直发→国内仓，胜出深圳（订单数 8，非 88），并合入 SYN-ORD-SPLIT 跨日亏损 (-13.0)
    tk_ord = ord_by_key[("2026-12-11", "SYN-TK-PH-02", "国内仓")]
    assert tk_ord["order_cnt"] == 8
    assert tk_ord["loss_order_cnt"] == 1
    assert tk_ord["loss_amount_cny"] == pytest.approx(-13.0)
    # 孤儿行 2026-12-10 SYN-LZ-BR-99
    orphan = ord_by_key[("2026-12-10", "SYN-LZ-BR-99", "海外仓")]
    assert orphan["order_cnt"] == 0
    assert orphan["loss_order_cnt"] == 1
    assert orphan["loss_amount_cny"] == pytest.approx(-15.0)
    # 20261214.0 日期正确归一
    assert ("2026-12-14", "SYN-SP-TH-01", "海外仓") in ord_by_key

    # loss_orders 保留跨日拆单的两条订单×子SKU明细 + 孤儿单
    loss_oids = {r["order_id"] for r in tables["loss_orders"]}
    assert loss_oids == {"SYN-ORD-SPLIT", "SYN-ORD-ORPHAN"}
    split_lines = [r for r in tables["loss_orders"] if r["order_id"] == "SYN-ORD-SPLIT"]
    assert len(split_lines) == 2
    # SYN-SKU-NEW1/NEW2 在 P04 中上架 <= 60 天且国内仓 → 直发60天新店/新品免涨
    assert all(r["exempt_label"] == "直发60天新店/新品免涨" for r in split_lines)
    orphan_line = next(r for r in tables["loss_orders"] if r["order_id"] == "SYN-ORD-ORPHAN")
    assert orphan_line["exempt_label"] == "海外仓清仓/淘汰免涨" or orphan_line["exempt_label"] == "建议提至3%"

    # P04：排除集团八部与僵尸行，仅保留 2 条；优先 本地海外仓库存；成本价+头程费用
    p04_by_sku = {r["sku"]: r for r in tables["sku_pallet"]}
    assert set(p04_by_sku.keys()) == {"SYN-SKU-CLR1", "SYN-SKU-NEW1"}
    clr = p04_by_sku["SYN-SKU-CLR1"]
    assert clr["local_overseas_qty"] == 15  # 未被 本地海外仓可发=999 覆盖
    assert clr["unit_cost_cny"] == pytest.approx(25.0)
    assert clr["listing_days"] == (date(2026, 12, 14) - date(2026, 9, 1)).days
    assert clr["is_accrual"] is True
    assert clr["sales_30d_qty"] == 4  # 12-11(3) + 12-12(1)
    new1 = p04_by_sku["SYN-SKU-NEW1"]
    assert new1["warehouse_type"] == "国内仓"
    assert new1["inventory_bucket"] == "正常货盘"
    assert new1["listing_days"] == 45  # 回退 海外仓库龄
    assert new1["dept_name"] == "TikTok测试二部"  # 组别未映射时回退 F01 近 30 天主部门

    # CT 清仓目标按 V6 聚合
    ct_by_sp = {r["salesperson_raw"]: r for r in tables["clearance_targets"]}
    assert ct_by_sp["测试运营甲(Shopee)"]["target_value_cny"] == pytest.approx(12000.0)
    assert ct_by_sp["测试运营甲(Shopee)"]["consumed_value_cny"] == pytest.approx(2200.0)
    assert ct_by_sp["测试运营甲(Shopee)"]["clearance_sales_cny"] == pytest.approx(3300.0)
    assert ct_by_sp["测试运营甲(Shopee)"]["accrual_sku_count"] == 1

    # JT 12.2 计提趋势：跳过 rejected_dates.json 的 2026-12-12 与非日期文件
    jt_dates = [r["biz_date"] for r in tables["jiti_trends"]]
    assert jt_dates == ["2026-12-11", "2026-12-13"]
    assert tables["jiti_trends"][-1]["daily_consumed_cny"] == pytest.approx(400.0)
    assert tables["jiti_trends"][-1]["zero_sales_count"] == 1

    # LS 小货 Listing：动态匹配最新 12.13 列 + 近 7 天利用率
    ls_by_shop = {r["shop_name"]: r for r in tables["shop_listing"]}
    th01 = ls_by_shop["SYN-SP-TH-01"]
    assert th01["hot_listings"] == 15
    assert th01["effective_listings"] == 140
    assert th01["new_listings_90d"] == 55
    assert th01["total_listings"] == 325
    assert th01["weekly_listing_target"] == 30
    assert th01["weekly_listing_actual"] == 26
    assert th01["is_zero_order_7d"] is False
    assert th01["utilization_7d_pct"] == pytest.approx(round(3 / 7 * 100, 1))
    assert ls_by_shop["SYN-SP-VN-3PF"]["is_vn3pf"] is True
    assert ls_by_shop["SYN-SP-VN-3PF"]["is_zero_order_7d"] is True

    # upstream_batches 文件级健康度
    up_by_key = {r["source_key"]: r for r in tables["upstream_batches"]}
    assert up_by_key["file:f01"]["critical_for_release"] is True
    assert up_by_key["file:f01"]["status"] == "ready"
    assert up_by_key["file:p04"]["critical_for_release"] is True


def test_p04_fallback_xlsx_and_openpyxl_equivalence(tmp_path: Path):
    fx = build_synthetic_hermes_root(tmp_path / "hermes_fb", p04_use_fallback_xlsx=True)
    b_cal = tmp_path / "cal.jsonl.gz"
    b_ox = tmp_path / "ox.jsonl.gz"

    extract_hermes_bundle(
        fx["root"],
        b_cal,
        transition_owners=("过渡主管丙",),
        prefer_calamine=True,
    )
    extract_hermes_bundle(
        fx["root"],
        b_ox,
        transition_owners=("过渡主管丙",),
        prefer_calamine=False,
    )
    _, t_cal, f_cal = _read_bundle_tables(b_cal)
    _, t_ox, f_ox = _read_bundle_tables(b_ox)

    assert len(t_cal["sku_pallet"]) == 2
    assert f_cal["reconciliation_snapshot"]["days"] == f_ox["reconciliation_snapshot"]["days"]
    assert len(t_cal["shipment_daily"]) == len(t_ox["shipment_daily"])
    assert sum_core_metrics(t_cal["shipment_daily"]) == sum_core_metrics(t_ox["shipment_daily"])


def test_cli_stdout_pipe_and_pg_graceful_degrade(tmp_path: Path):
    fx = build_synthetic_hermes_root(tmp_path / "hermes_cli")
    backend_dir = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.services.hermes_extractor",
            "--hermes-root",
            str(fx["root"]),
            "--out",
            "-",
            "--with-pg",
        ],
        cwd=str(backend_dir),
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="ignore")
    # stdout 必须是纯净可流式校验的 gzip JSONL（日志在 stderr）
    events = list(iter_bundle(io.BytesIO(proc.stdout)))
    assert events[0][0] == "header"
    assert events[-1][0] == "footer"
    assert any("PG16" in w for w in events[0][1]["manifest"]["warnings"])


def test_pg_readonly_session_and_batch_merge(tmp_path: Path, monkeypatch):
    """验证 --with-pg 会话首句强制只读事务，并正确合并 PG16 台账与店铺主档。"""
    fx = build_synthetic_hermes_root(tmp_path / "hermes_pg")
    executed_sqls: list[str] = []

    class _FakeCursor:
        def __init__(self):
            self._rows: list[tuple[Any, ...]] = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql: str, *args):
            sql_norm = " ".join(sql.split())
            executed_sqls.append(sql_norm)
            if "FROM meta.ingest_file_batch" in sql_norm:
                self._rows = [
                    ("erp", "ods.erp_shipment_sku_daily", "verified", "2026-12-13", 12345, "2026-12-14T03:18:00+08:00"),
                    ("plm", "ods.plm_inventory", "failed", "2026-12-10", 0, "2026-12-10T03:00:00+08:00"),
                ]
            elif "FROM information_schema.columns" in sql_norm:
                self._rows = [("shop_name",), ("platform",), ("country",), ("open_days",), ("shop_status",), ("is_3pf",)]
            elif "FROM dim.erp_shop_master_daily" in sql_norm:
                col_part = sql_norm.split("SELECT ", 1)[1].split(" FROM ", 1)[0]
                cols = [c.strip() for c in col_part.split(",")]
                rec = {
                    "shop_name": "SYN-SP-TH-01",
                    "platform": "Shopee",
                    "country": "TH",
                    "shop_status": "开启",
                    "open_days": 30,
                    "is_3pf": False,
                }
                self._rows = [tuple(rec.get(c) for c in cols)]
            else:
                self._rows = []

        def fetchall(self):
            return self._rows

    class _FakeConn:
        def cursor(self):
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    # 在合成目录中放一个 mock scripts/hermes_core_source_ingest.py
    scripts_dir = fx["root"] / "scripts"
    scripts_dir.mkdir(parents=True, exist_ok=True)
    (scripts_dir / "__init__.py").write_text("", encoding="utf-8")
    (scripts_dir / "hermes_core_source_ingest.py").write_text(
        'def load_pg_dsn():\n    return "postgresql://syn_ro:syn_secret@127.0.0.1:5432/syn_bi"\n',
        encoding="utf-8",
    )

    from app.services import hermes_extract_sources

    fake_psycopg = type(
        "_FakePsycopg",
        (),
        {"connect": staticmethod(lambda dsn, connect_timeout=8: _FakeConn())},
    )
    monkeypatch.setitem(sys.modules, "psycopg", fake_psycopg)

    out_path = tmp_path / "pg_bundle.jsonl.gz"
    extract_hermes_bundle(
        fx["root"],
        out_path,
        with_pg=True,
        transition_owners=("过渡主管丙",),
    )
    assert executed_sqls[0] == "SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY"

    # DSN 绝不进 bundle
    decompressed = gzip.decompress(out_path.read_bytes()).decode("utf-8")
    assert "syn_secret" not in decompressed
    assert "127.0.0.1:5432" not in decompressed

    _, tables, _ = _read_bundle_tables(out_path)
    up_by_key = {r["source_key"]: r for r in tables["upstream_batches"]}
    assert up_by_key["pg:ods.erp_shipment_sku_daily"]["status"] == "ready"
    assert up_by_key["pg:ods.erp_shipment_sku_daily"]["category"] == "warehouse"
    assert up_by_key["pg:ods.plm_inventory"]["status"] == "degraded"
    ls_by_shop = {r["shop_name"]: r for r in tables["shop_listing"]}
    assert ls_by_shop["SYN-SP-TH-01"]["open_days"] == 30
    assert hermes_extract_sources.PG_SUCCESS_STATUSES == frozenset({"ingested_rows", "verified"})


def test_stage1_modules_forbid_db_and_fastapi_imports():
    """硬性架构红线：Stage 1 与对账模块严禁 import models / database / fastapi / sqlalchemy。"""
    services_dir = Path(__file__).resolve().parent.parent / "app" / "services"
    forbidden = {"models", "database", "fastapi", "sqlalchemy"}
    for fname in (
        "hermes_formulas.py",
        "hermes_extractor.py",
        "hermes_extract_sources.py",
        "hermes_reconcile.py",
    ):
        tree = ast.parse((services_dir / fname).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{fname} 违规 import {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = (node.module or "").split(".")
                assert not (set(mod) & forbidden), f"{fname} 违规 from {node.module} import ..."
                for alias in node.names:
                    assert alias.name not in forbidden, f"{fname} 违规 import {alias.name}"


# ============================================================================
# 3. M7 回归测试：P04 四步主管映射 / O01 海外仓真毛利替代 / 12.2 计提 rows 数组
# ============================================================================


def test_plm_group_owner_fallback_env(monkeypatch):
    from app.services.hermes_extract_sources import _load_plm_group_owner_fallback as load
    key = "HERMES_PLM_GROUP_OWNER_FALLBACK"
    monkeypatch.delenv(key, raising=False)
    assert load() == {}
    for raw in ("", "{bad", "[]", "=空组，空人=;坏项,多=个=等号"):
        monkeypatch.setenv(key, raw)
        assert load() == {}
    monkeypatch.setenv(key, '{"合成海外仓三组":"合成主管丙","无效":null}')
    assert load() == {"合成海外仓三组": "合成主管丙"}


def test_m7_normalize_salesperson_key_and_p04_four_step_resolution(monkeypatch):
    from app.services import hermes_extract_sources as src_mod
    from app.services.hermes_formulas import normalize_salesperson_key

    assert normalize_salesperson_key("测试运营甲(Shopee)") == "测试运营甲"
    assert normalize_salesperson_key("测试运营乙（TikTok） ") == "测试运营乙"
    assert normalize_salesperson_key("  测试运营丙 (XH)(Lazada) ") == "测试运营丙"
    assert normalize_salesperson_key("") == ""

    # 使用合成兜底组别验证步骤③优先级（绝不在测试中出现真实员工姓名）
    monkeypatch.setitem(src_mod._PLM_GROUP_OWNER_FALLBACK, "合成海外仓兜底组", "合成旧主管")
    monkeypatch.setenv("HERMES_PLM_GROUP_OWNER_FALLBACK", "合成海外仓兜底组=合成兜底主管Z,Shopee测试一部=合成旧主管，合成二组=合成主管乙")

    dept_owner_map = {
        "Shopee测试一部": "测试主管甲",
        "TikTok测试二部": "测试主管乙",
    }
    core_owners = {"测试主管甲", "测试主管乙", "合成兜底主管Z"}
    # sp_primary_dept 包含规范名（由全窗口 F01 写入）
    sp_primary_dept = {
        "测试老运营(TikTok)": "TikTok测试二部",
        "测试老运营": "TikTok测试二部",
    }

    base_row = {
        "country": "TH", "goods_tier": "纯小货", "warehouse_type": "海外仓", "inventory_bucket": "正常货盘",
        "plm_position": "平销款", "listing_days": 90, "stock_age_days": 80, "daily_sales": 0.5,
        "overseas_available_qty": 20, "public_pool_qty": 0, "overseas_in_transit_qty": 0,
        "local_overseas_qty": 0, "domestic_real_qty": 0, "unit_cost_cny": 10.0,
    }
    active_raw = [
        # ① dept_group 命中 dept_owner_map（优先于同组别兜底表）
        {**base_row, "sku": "SYN-P04-STEP1", "dept_group": "Shopee测试一部", "salesperson_raw": "测试运营A(Shopee)"},
        # ② dept_group 未映射，按规范名命中全窗口 sp_primary_dept
        {**base_row, "sku": "SYN-P04-STEP2", "dept_group": "未知PLM组", "salesperson_raw": "测试老运营(Lazada)"},
        # ③ dept_group 未入 dept_owner_map 且无 F01 销售员记录，命中 PLM 组别兜底表
        {**base_row, "sku": "SYN-P04-STEP3", "dept_group": "合成海外仓兜底组", "salesperson_raw": "测试新运营X"},
        # ④ 无匹配组别与 F01 销售员，但本人规范名属于已知核心主管 → 直接认作本人
        {**base_row, "sku": "SYN-P04-STEP4", "dept_group": "", "salesperson_raw": "测试主管甲(Shopee)"},
        {**base_row, "sku": "SYN-P04-ENV", "dept_group": "", "salesperson_raw": "合成主管乙(Shopee)"},
    ]
    rows, _ = src_mod.build_p04_pallet_rows(
        active_raw,
        dept_owner_map=dept_owner_map,
        core_owners=core_owners,
        jiti_sku_set=set(),
        sku_country_30d={},
        sp_primary_dept=sp_primary_dept,
    )
    by_sku = {r["sku"]: r for r in rows}
    assert by_sku["SYN-P04-STEP1"]["biz_owner"] == "测试主管甲"
    assert by_sku["SYN-P04-STEP2"]["dept_name"] == "TikTok测试二部"
    assert by_sku["SYN-P04-STEP2"]["biz_owner"] == "测试主管乙"
    assert by_sku["SYN-P04-STEP3"]["biz_owner"] == "合成兜底主管Z"
    assert by_sku["SYN-P04-STEP4"]["biz_owner"] == "测试主管甲"
    assert by_sku["SYN-P04-ENV"]["biz_owner"] == "合成主管乙"
    assert [r["sku"] for r in rows if r["is_transition_dept"]] == ["SYN-P04-ENV"]


def test_m7_o01_overseas_true_profit_and_jiti_rows_array_and_full_window_sp(tmp_path: Path):
    from app.services.hermes_extract_sources import _parse_jiti_day_payload
    from tests.hermes_extract_fixtures import O01_HEADERS_V4, _save_xlsx

    # 1) 验证 _parse_jiti_day_payload 兼容 {"label": "12.15", "rows": [[单销, 在库, 周转, 货值], ...]}
    skus, cnt, qty, val, zcnt = _parse_jiti_day_payload(
        {
            "label": "12.15",
            "rows": [
                ["0.5", "100", "200.0", "2,500.50"],
                [0, 40, 999, 800.0],
                [0.25, "60", 240, "1200"],
            ],
        }
    )
    assert skus == set()
    assert cnt == 3
    assert qty == 200
    assert val == pytest.approx(4500.5)
    assert zcnt == 1

    # 空 rows 数组绝不误计为 1 条
    _, cnt_empty, qty_empty, val_empty, z_empty = _parse_jiti_day_payload({"label": "12.16", "rows": []})
    assert (cnt_empty, qty_empty, val_empty, z_empty) == (0, 0, 0.0, 0)

    # 2) 验证 O01 海外仓污染利润替换 + 国内仓优先 F01 缺省回退 O01 + 全窗口 sp_primary_dept + 9 项对账保持 ¥0.00
    fx = build_synthetic_hermes_root(tmp_path / "hermes_m7")
    # 改写主线 O01，给海外仓注入严重污染负利润（模拟外币成本未折算），并加一条 12-13 海外仓（有 F01 下单）与一条 12-14 国内仓（无 F01 下单）
    o01_main = fx["root"] / "_internal" / "bases" / "主线数据源基础表.xlsx"
    _save_xlsx(
        o01_main,
        [
            (
                "数据源",
                [
                    O01_HEADERS_V4,
                    # 海外仓 12-13：F01 中 SYN-ORD-1301 下单日 12-13 修正毛利 = 52.0；O01 污染利润 -88888.0 → 必须取 52.0
                    [20261213.0, "SYN-SP-TH-01", "主线", "泰国", 4, 250.5, 35.0, 95.0, 90000.0, 32.5, 0, 0, -88888.0, -354.8, "Shopee", "Shopee测试一部", "测试运营甲(Shopee)", "海外仓", "测试主管甲", "D"],
                    # 海外仓 12-14：无 F01 发货记录；O01 污染利润 -77777.0 → 海外仓一律取 0.0，绝不保留污染值
                    [20261214.0, "SYN-SP-TH-01", "主线", "泰国", 12, 620.0, 86.0, 240.0, 78000.0, 72.0, 0, 6, -77777.0, -125.4, "Shopee", "Shopee测试一部", "测试运营甲(Shopee)", "海外仓", "测试主管甲", "D"],
                    # 国内仓 12-14：无 F01 发货记录 → 国内仓保留 O01 原始利润 66.5
                    [20261214.0, "SYN-TK-PH-02", "主线", "菲律宾", 6, 300.0, 42.0, 110.0, 20.0, 35.0, 0, 3, 66.5, 0.22, "TikTok", "TikTok测试二部", "测试运营乙(Tiktok)", "直发", "测试主管乙", "D"],
                ],
            )
        ],
    )
    # 同时往 JT 目录写入 rows 格式的 12-14 快照
    jt_dir = fx["root"] / "clearance_target_tracking" / "jiti_history"
    (jt_dir / "2026-12-14.json").write_text(
        json.dumps({"label": "12.14", "rows": [[0.5, 70, 140, 1800.0], [0.0, 30, 999, 700.0]]}),
        encoding="utf-8",
    )

    out_path = tmp_path / "m7_bundle.jsonl.gz"
    extract_hermes_bundle(
        hermes_root=fx["root"],
        dest=out_path,
        transition_owners=("过渡主管丙",),
        excluded_platforms=("temu",),
    )
    _, tables, footer = _read_bundle_tables(out_path)

    # F01 三天对账依然 ¥0.00 误差
    recon_days = footer["reconciliation_snapshot"]["days"]
    for d, expected in fx["benchmarks"]["days"].items():
        for k, exp_v in expected.items():
            assert round(recon_days[d][k], 2) == pytest.approx(exp_v, abs=0.01)

    ord_by_key = {(r["biz_date"], r["shop_name"], r["warehouse_type"]): r for r in tables["order_daily"]}
    # 海外仓 12-13：取 F01 真毛利 52.0
    assert ord_by_key[("2026-12-13", "SYN-SP-TH-01", "海外仓")]["revised_profit_cny"] == pytest.approx(52.0)
    # 海外仓 12-14：无 F01 行，取 0.0（消除 -77777.0 污染）
    assert ord_by_key[("2026-12-14", "SYN-SP-TH-01", "海外仓")]["revised_profit_cny"] == pytest.approx(0.0)
    # 国内仓 12-11（有 F01 跨日拆单 SYN-ORD-SPLIT 总毛利 5.0 - 18.0 = -13.0）：优先 F01 真毛利 -13.0
    assert ord_by_key[("2026-12-11", "SYN-TK-PH-02", "国内仓")]["revised_profit_cny"] == pytest.approx(-13.0)
    # 国内仓 12-14（无 F01 行）：回退 O01 原始利润 66.5
    assert ord_by_key[("2026-12-14", "SYN-TK-PH-02", "国内仓")]["revised_profit_cny"] == pytest.approx(66.5)

    # JT 12-14 rows 格式成功解析
    jt_last = tables["jiti_trends"][-1]
    assert jt_last["biz_date"] == "2026-12-14"
    assert jt_last["sku_count"] == 2
    assert jt_last["overseas_avail_qty"] == 100
    assert jt_last["stock_value_cny"] == pytest.approx(2500.0)
    assert jt_last["zero_sales_count"] == 1
    # 12-13 总货值 2900 -> 12-14 总货值 2500，日消耗 400
    assert jt_last["daily_consumed_cny"] == pytest.approx(400.0)
