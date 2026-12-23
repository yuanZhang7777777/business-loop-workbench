from __future__ import annotations

import csv
import io
import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker


def _seed_synthetic_db(db) -> dict[str, int]:
    """构建 100% 合成的组织、发货日表与货盘数据，严禁包含任何真实员工姓名或订单号。"""
    from app.models import (
        Department,
        ShipmentDailyMetric,
        SkuPalletRecord,
        UpstreamHealth,
        User,
        utcnow,
    )
    from app.security import hash_password
    from app.time_utils import bj_today

    pwd_hash = hash_password("SynthPass123")
    dept_root = Department(dingtalk_dept_id=9000, parent_dingtalk_dept_id=None, name="合成事业部", depth=0, dept_path="合成事业部")
    db.add(dept_root)
    db.flush()
    dept_a = Department(dingtalk_dept_id=9001, parent_dingtalk_dept_id=9000, name="合成一部", depth=1, dept_path="合成事业部-合成一部")
    dept_b = Department(dingtalk_dept_id=9002, parent_dingtalk_dept_id=9000, name="合成二部", depth=1, dept_path="合成事业部-合成二部")
    db.add_all([dept_a, dept_b])
    db.flush()

    mgr = User(
        login_name="经理甲",
        display_name="经理甲",
        role="manager",
        department_id=dept_root.id,
        is_admin=True,
        position_title="经理",
        dingtalk_userid="syn_mgr",
        password_hash=pwd_hash,
    )
    sup_a = User(
        login_name="主管甲",
        display_name="主管甲",
        role="supervisor",
        department_id=dept_a.id,
        position_title="主管",
        dingtalk_userid="syn_sup_a",
        password_hash=pwd_hash,
    )
    sup_b = User(
        login_name="主管乙",
        display_name="主管乙",
        role="supervisor",
        department_id=dept_b.id,
        position_title="主管",
        dingtalk_userid="syn_sup_b",
        password_hash=pwd_hash,
    )
    db.add_all([mgr, sup_a, sup_b])
    db.flush()

    op_a = User(
        login_name="运营甲",
        display_name="运营甲",
        role="operator",
        department_id=dept_a.id,
        supervisor_id=sup_a.id,
        position_title="运营",
        dingtalk_userid="syn_op_a",
        password_hash=pwd_hash,
    )
    op_b = User(
        login_name="运营乙",
        display_name="运营乙",
        role="operator",
        department_id=dept_b.id,
        supervisor_id=sup_b.id,
        position_title="运营",
        dingtalk_userid="syn_op_b",
        password_hash=pwd_hash,
    )
    db.add_all([op_a, op_b])
    db.flush()

    today = bj_today()
    # 连续 32 天发货数据（1..30 天进入固定 30 天收入窗；31..32 天在 30 天窗外）
    ship_rows: list[ShipmentDailyMetric] = []
    for offset in range(1, 33):
        d = today - timedelta(days=offset)
        biz_date = d.strftime("%Y-%m-%d")
        iso_year, iso_week, _ = d.isocalendar()
        wk = f"{iso_year}-W{iso_week:02d}"

        # 主管甲 / 运营甲：最近 1 天营销费率暴涨 +6pp，导致上线毛利大幅拖累（-1500 CNY）
        if offset == 1:
            rev_a, cost_a, plat_a, fl_a, ad_a, ref_a, shp_a = 10000.0, 3500.0, 1200.0, 700.0, 1800.0, 300.0, 800.0
            dead_a, online_a = 1700.0, 1900.0
        else:
            rev_a, cost_a, plat_a, fl_a, ad_a, ref_a, shp_a = 10000.0, 3500.0, 1200.0, 700.0, 1200.0, 300.0, 800.0
            dead_a, online_a = 2300.0, 2500.0

        ship_rows.append(
            ShipmentDailyMetric(
                scope_profile="F01",
                biz_date=biz_date,
                week_label=wk,
                country="TH",
                platform="Shopee",
                goods_tier="纯小货",
                warehouse_type="海外仓",
                inventory_bucket="正常货盘",
                age_bucket="old_60",
                unit_name="合成一部",
                supervisor_name="主管甲",
                operator_name="运营甲",
                shop_name="SH-TH-S1",
                order_cnt=100,
                shipped_qty=120,
                revenue_cny=rev_a,
                cost_cny=cost_a,
                platform_fee_cny=plat_a,
                first_leg_fee_cny=fl_a,
                ad_fee_cny=ad_a,
                refund_cny=ref_a,
                shipping_fee_cny=shp_a,
                gross_profit_cny=dead_a,
                deadstock_profit_cny=dead_a,
                online_profit_cny=online_a,
            )
        )

        # 主管乙 / 运营乙：最近 1 天盈利改善（+400 CNY），不应进入拖累排行
        if offset == 1:
            rev_b, ad_b, online_b = 5000.0, 300.0, 1400.0
        else:
            rev_b, ad_b, online_b = 5000.0, 500.0, 1000.0
        ship_rows.append(
            ShipmentDailyMetric(
                scope_profile="F01",
                biz_date=biz_date,
                week_label=wk,
                country="PH",
                platform="TikTok",
                goods_tier="大货(15+16部)",
                warehouse_type="海外仓",
                inventory_bucket="正常货盘",
                age_bucket="old_60",
                unit_name="合成二部",
                supervisor_name="主管乙",
                operator_name="运营乙",
                shop_name="TT-PH-S2",
                order_cnt=50,
                shipped_qty=60,
                revenue_cny=rev_b,
                cost_cny=1800.0,
                platform_fee_cny=600.0,
                first_leg_fee_cny=350.0,
                ad_fee_cny=ad_b,
                refund_cny=150.0,
                shipping_fee_cny=400.0,
                gross_profit_cny=online_b - 100.0,
                deadstock_profit_cny=online_b - 100.0,
                online_profit_cny=online_b,
            )
        )
    db.add_all(ship_rows)

    # 6 条确定性合成 SKU：覆盖四色桶与排序边界
    sku_rows = [
        # 1) provision: 主管甲/运营甲，61天, 0.1单销, 在库15, 货值150 -> prov=60
        SkuPalletRecord(
            country="TH", platform="Shopee", shop_name="SH-TH-S1", sku="SYN-PROV-001",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", plm_position="平销款",
            unit_name="合成一部", supervisor_name="主管甲", operator_name="运营甲",
            listing_days=61, stock_age_days=55, daily_sales=0.1, sales_30d_qty=3,
            overseas_available_qty=10, public_pool_qty=5, local_overseas_qty=0, overseas_in_transit_qty=0,
            stock_value_cny=150.0, turnover_days=150.0, margin_rate=5.0, is_accrual=False,
        ),
        # 2) slow_warning: 主管甲/运营甲，60天, 0.1单销, 在库15, 货值150 -> pre=60, days_left=1
        SkuPalletRecord(
            country="TH", platform="Shopee", shop_name="SH-TH-S1", sku="SYN-PRE-002",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", plm_position="平销款",
            unit_name="合成一部", supervisor_name="主管甲", operator_name="运营甲",
            listing_days=60, stock_age_days=50, daily_sales=0.1, sales_30d_qty=3,
            overseas_available_qty=15, public_pool_qty=0, local_overseas_qty=0, overseas_in_transit_qty=0,
            stock_value_cny=150.0, turnover_days=150.0, margin_rate=6.0, is_accrual=False,
        ),
        # 3) new_le60: 主管甲/运营甲，25天, 0单销, 在库30, 货值300 -> prov=0, pre=False
        SkuPalletRecord(
            country="TH", platform="Shopee", shop_name="SH-TH-S1", sku="SYN-NEW-003",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", plm_position="引流款",
            unit_name="合成一部", supervisor_name="主管甲", operator_name="运营甲",
            listing_days=25, stock_age_days=20, daily_sales=0.0, sales_30d_qty=0,
            overseas_available_qty=30, public_pool_qty=0, local_overseas_qty=0, overseas_in_transit_qty=0,
            stock_value_cny=300.0, turnover_days=999.0, margin_rate=10.0, is_accrual=False,
        ),
        # 4) provision: 主管乙/运营乙，90天, 0.3单销, 在库100, 货值1000 -> retain=45, excess=55, prov=550
        SkuPalletRecord(
            country="PH", platform="TikTok", shop_name="TT-PH-S2", sku="SYN-PROV-004",
            goods_tier="大货(15+16部)", warehouse_type="海外仓", inventory_bucket="清仓淘汰盘", plm_position="清仓款",
            unit_name="合成二部", supervisor_name="主管乙", operator_name="运营乙",
            listing_days=90, stock_age_days=80, daily_sales=0.3, sales_30d_qty=9,
            overseas_available_qty=80, public_pool_qty=10, local_overseas_qty=10, overseas_in_transit_qty=0,
            stock_value_cny=1000.0, turnover_days=300.0, margin_rate=2.0, is_accrual=True,
        ),
        # 5) slow_warning: 主管乙/运营乙，45天, 0.2单销, 在库30, 货值300 -> retain=18, pre=120, days_left=16
        SkuPalletRecord(
            country="PH", platform="TikTok", shop_name="TT-PH-S2", sku="SYN-PRE-005",
            goods_tier="大货(15+16部)", warehouse_type="海外仓", inventory_bucket="正常货盘", plm_position="平销款",
            unit_name="合成二部", supervisor_name="主管乙", operator_name="运营乙",
            listing_days=45, stock_age_days=40, daily_sales=0.2, sales_30d_qty=6,
            overseas_available_qty=30, public_pool_qty=0, local_overseas_qty=0, overseas_in_transit_qty=0,
            stock_value_cny=300.0, turnover_days=150.0, margin_rate=9.0, is_accrual=False,
        ),
        # 6) healthy: 主管乙/运营乙，国内仓 200天, 0单销, 50件, 货值500 -> healthy
        SkuPalletRecord(
            country="PH", platform="TikTok", shop_name="TT-PH-S2", sku="SYN-DOM-006",
            goods_tier="大货(15+16部)", warehouse_type="国内仓", inventory_bucket="正常货盘", plm_position="利润款",
            unit_name="合成二部", supervisor_name="主管乙", operator_name="运营乙",
            listing_days=200, stock_age_days=180, daily_sales=0.0, sales_30d_qty=0,
            overseas_available_qty=50, public_pool_qty=0, local_overseas_qty=0, overseas_in_transit_qty=0,
            stock_value_cny=500.0, turnover_days=999.0, margin_rate=15.0, is_accrual=False,
        ),
    ]
    db.add_all(sku_rows)

    db.add(
        UpstreamHealth(
            source_key="syn_wh_1",
            source_code="F01",
            category="warehouse",
            source_name="合成数仓主表",
            status="ready",
            critical_for_release=True,
            last_sync_at=utcnow(),
        )
    )
    db.commit()

    return {
        "mgr_id": mgr.id,
        "sup_a_id": sup_a.id,
        "sup_b_id": sup_b.id,
        "op_a_id": op_a.id,
        "op_b_id": op_b.id,
        "pre_sku_id": sku_rows[1].id,
    }


@pytest.fixture(scope="module")
def synth_env(tmp_path_factory):
    # 若尚未加载 app.database，先把默认 DATABASE_URL 指向临时目录，绝不污染 backend/data/workbench.db
    tmp_dir = tmp_path_factory.mktemp("wb_pallet_api")
    default_db = tmp_dir / "default_guard.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(default_db).as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")

    from app.database import build_engine, get_db, init_db
    from app.routers import auth, dashboard, pallet, tasks

    synth_db_path = tmp_dir / "synth_pallet.db"
    eng = build_engine(f"sqlite:///{Path(synth_db_path).as_posix()}")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestSession() as db:
        ids = _seed_synthetic_db(db)

    test_app = FastAPI()
    test_app.include_router(auth.router)
    test_app.include_router(dashboard.router)
    test_app.include_router(pallet.router)
    test_app.include_router(tasks.router)

    def _override_get_db():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()

    test_app.dependency_overrides[get_db] = _override_get_db

    with TestClient(test_app) as client:
        yield client, ids

    eng.dispose()


def _login_as(client: TestClient, login_name: str) -> dict:
    r = client.post("/api/auth/login", json={"login_name": login_name, "password": "SynthPass123"})
    assert r.status_code == 200, r.text
    return r.json()["user"]


def test_pallet_health_api_and_role_clipping(synth_env):
    client, _ = synth_env
    _login_as(client, "经理甲")

    r_7d = client.get("/api/pallet/health?days=7")
    assert r_7d.status_code == 200
    body = r_7d.json()

    assert body["rule"]["version"] == "mgr-2026-12-11"
    summary = body["summary"]
    assert summary["sku_count"] == 6
    assert summary["total_stock_value_cny"] == 2400.0
    # 仅海外仓 5 个 SKU：150 + 150 + 300 + 1000 + 300 = 1900（不含国内仓 500）
    assert summary["overseas_onhand_value_cny"] == 1900.0
    # 计提 = 60 + 550 = 610；准计提 = 60 + 120 = 180
    assert summary["prov_amount_cny"] == 610.0
    assert summary["prov_sku_count"] == 2
    assert summary["pre_warning_sku_count"] == 2
    assert summary["pre_warning_amount_cny"] == 180.0
    # 固定近 30 天收入 = 30 * (10000 + 5000) = 450000
    assert summary["revenue_30d_cny"] == 450000.0
    assert summary["prov_to_revenue_pct"] == 0.14  # 610 / 450000 * 100 = 0.1355.. -> 0.14%
    assert summary["prov_to_stock_pct"] == 32.11  # 610 / 1900 * 100 = 32.105.. -> 32.11%
    assert summary["revenue_target_status"] == "pass"
    assert summary["stock_target_status"] == "breach"
    assert summary["overall_status"] == "red"

    # 收入窗口不受 days=1 影响
    r_1d = client.get("/api/pallet/health?days=1")
    assert r_1d.status_code == 200
    assert r_1d.json()["summary"]["revenue_30d_cny"] == 450000.0
    assert r_1d.json()["summary"]["prov_to_revenue_pct"] == 0.14

    # 四色健康结构守恒
    hs = body["health_structure"]
    assert [s["key"] for s in hs] == ["healthy", "new_le60", "slow_warning", "provision"]
    assert abs(sum(s["stock_value_cny"] for s in hs) - summary["total_stock_value_cny"]) <= 0.01
    assert sum(s["sku_count"] for s in hs) == summary["sku_count"]

    # teams 守恒与排序（主管乙 550 > 主管甲 60）
    teams = body["teams"]
    assert [t["supervisor_name"] for t in teams] == ["主管乙", "主管甲"]
    assert abs(sum(t["total_stock_value_cny"] for t in teams) - summary["total_stock_value_cny"]) <= 0.01
    assert abs(sum(t["overseas_onhand_value_cny"] for t in teams) - summary["overseas_onhand_value_cny"]) <= 0.01
    assert abs(sum(t["prov_amount_cny"] for t in teams) - summary["prov_amount_cny"]) <= 0.01
    assert abs(sum(t["revenue_30d_cny"] for t in teams) - summary["revenue_30d_cny"]) <= 0.01
    assert len(teams[0]["operators"]) == 1
    assert teams[0]["operators"][0]["operator_name"] == "运营乙"

    # pre_warning_top 排序与 pre_top 截断（SYN-PRE-005 预估 120 > SYN-PRE-002 预估 60）
    assert [p["sku"] for p in body["pre_warning_top"]] == ["SYN-PRE-005", "SYN-PRE-002"]
    r_top1 = client.get("/api/pallet/health?pre_top=1").json()
    assert [p["sku"] for p in r_top1["pre_warning_top"]] == ["SYN-PRE-005"]

    # data_freshness & data_scope
    assert body["data_freshness"]["ready"] is True
    assert body["data_scope"]["level"] == "all"

    # 主管登录只看本团队
    _login_as(client, "主管甲")
    sup_body = client.get("/api/pallet/health").json()
    assert [t["supervisor_name"] for t in sup_body["teams"]] == ["主管甲"]
    assert sup_body["summary"]["prov_amount_cny"] == 60.0

    # 一线运营登录时 teams 必须返回空数组 []
    _login_as(client, "运营甲")
    op_body = client.get("/api/pallet/health").json()
    assert op_body["teams"] == []
    assert op_body["summary"]["sku_count"] == 3
    assert op_body["summary"]["prov_amount_cny"] == 60.0
    assert [p["sku"] for p in op_body["pre_warning_top"]] == ["SYN-PRE-002"]


def test_dashboard_skus_provision_scenes_sort_and_csv(synth_env):
    client, _ = synth_env
    _login_as(client, "经理甲")

    # 默认全量：检查 scene_counts 与 11 个新增字段
    r_all = client.get("/api/dashboard/skus?page=1&page_size=20")
    assert r_all.status_code == 200
    data = r_all.json()
    assert data["scene_counts"]["prov_accrued"] == 2
    assert data["scene_counts"]["prov_pre_warning"] == 2

    required_fields = {
        "overseas_onhand_qty",
        "unit_cost_cny",
        "prov_eligible",
        "prov_retain_days",
        "prov_retain_qty",
        "prov_excess_qty",
        "prov_amount_cny",
        "prov_pre_warning",
        "prov_pre_amount_cny",
        "days_to_threshold",
        "health_bucket",
    }
    assert required_fields.issubset(set(data["items"][0].keys()))

    # 按 prov_amount 降序 + prov_accrued 场景
    r_prov = client.get("/api/dashboard/skus?scene=prov_accrued&sort=prov_amount").json()
    assert r_prov["total"] == 2
    assert [x["sku"] for x in r_prov["items"]] == ["SYN-PROV-004", "SYN-PROV-001"]
    assert [x["prov_amount_cny"] for x in r_prov["items"]] == [550.0, 60.0]

    # 按 pre_amount 降序 + prov_pre_warning 场景
    r_pre = client.get("/api/dashboard/skus?scene=prov_pre_warning&sort=pre_amount").json()
    assert r_pre["total"] == 2
    assert [x["sku"] for x in r_pre["items"]] == ["SYN-PRE-005", "SYN-PRE-002"]
    assert [x["days_to_threshold"] for x in r_pre["items"]] == [16, 1]

    # CSV 导出检查 9 个新增中文列与内容一致性
    exp = client.get("/api/dashboard/skus/export?scene=prov_accrued&sort=prov_amount")
    assert exp.status_code == 200
    csv_text = exp.text.lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(csv_text)))
    headers = rows[0]
    for col in ("海外在库", "单位成本", "保留天数", "保留件数", "超储件数", "月度计提金额", "准计提预估", "距门槛天数", "健康分类"):
        assert col in headers, f"缺少 CSV 列 {col}"
    assert len(rows) == 3  # 1 header + 2 prov_accrued rows
    assert rows[1][headers.index("子SKU")] == "SYN-PROV-004"
    assert rows[1][headers.index("月度计提金额")] == "550.0"
    assert rows[1][headers.index("健康分类")] == "计提清仓盘"


def test_dashboard_overview_pallet_provision_and_margin_drag(synth_env):
    client, _ = synth_env
    _login_as(client, "经理甲")

    ov = client.get("/api/dashboard/overview?days=1").json()
    health_summary = client.get("/api/pallet/health?days=1").json()["summary"]

    # kpis.pallet_provision 与 /api/pallet/health 同口径完全一致
    pp = ov["kpis"]["pallet_provision"]
    assert pp == {
        "prov_amount_cny": health_summary["prov_amount_cny"],
        "prov_to_revenue_pct": health_summary["prov_to_revenue_pct"],
        "prov_to_stock_pct": health_summary["prov_to_stock_pct"],
        "overall_status": health_summary["overall_status"],
        "pre_warning_amount_cny": health_summary["pre_warning_amount_cny"],
    }

    # margin_drag_ranking：只取 delta_profit_cny < 0，且主因识别为营销费率飙升 +6.0pp
    drag = ov["margin_drag_ranking"]
    assert drag["basis"] == "online_profit"
    assert drag["compare"] == "latest_vs_prev3_avg"
    assert drag["total_drag_cny"] == -600.0
    assert len(drag["items"]) == 1
    top = drag["items"][0]
    assert top["supervisor_name"] == "主管甲"
    assert top["platform"] == "Shopee"
    assert top["country"] == "TH"
    assert top["profit_latest_cny"] == 1900.0
    assert top["profit_base_avg_cny"] == 2500.0
    assert top["delta_profit_cny"] == -600.0
    assert top["delta_margin_pp"] == -6.0
    assert top["main_driver"] == "营销费率 +6.0pp"


def test_dispatch_ref_key_dedup_extra_limit_and_tasks_data_link(synth_env):
    client, _ = synth_env
    _login_as(client, "经理甲")

    # 1) extra 超 4KB 应返回 400
    too_big = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "loss.unshipped",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": "运营甲",
                    "title": "超长扩展测试",
                    "source_category": "unshipped_loss",
                    "ref_key": "unshipped:exc:2026-12-12:too-big",
                    "extra": {"blob": "x" * 5000},
                }
            ],
        },
    )
    assert too_big.status_code == 400

    # 2) 批量派发 4 条新来源待办（涵盖 3 个新 source_category + 显式/推导 data_link）
    disp = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "pallet.repricing",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": "运营甲",
                    "title": "处理大货调价失败 SYN-PROV-001",
                    "source_category": "reprice_failed",
                    "sku": "SYN-PROV-001",
                    "country": "TH",
                    "ref_key": "bg:20261212:SYN-PROV-001:TH",
                    "data_page": "pallet.repricing",
                    "highlight_key": "bg:20261212:SYN-PROV-001:TH",
                    "extra": {"failed_links": 3, "top_reason": "5倍限价"},
                },
                {
                    "assignee_name": "主管甲",
                    "title": "重亏未发货待确认作废 SH-TH-S1",
                    "source_category": "unshipped_loss",
                    "shop_name": "SH-TH-S1",
                    "country": "TH",
                    "ref_key": "unshipped:void:2026-12-12:SH-TH-S1",
                    "extra": {"order_cnt": 12, "shift": "evening"},
                },
                {
                    "assignee_name": "运营甲",
                    "title": "30天准计提预警去化 SYN-PRE-002",
                    "source_category": "pallet_accrual",
                    "sku": "SYN-PRE-002",
                    "country": "TH",
                    "ref_key": "prov:SYN-PRE-002:TH",
                },
                {
                    "assignee_name": "主管乙",
                    "title": "团队月度死库计提超线整改",
                    "source_category": "pallet_accrual",
                    "ref_key": "prov:team:主管乙",
                },
            ],
        },
    )
    assert disp.status_code == 200, disp.text
    res = disp.json()
    assert res["created_count"] == 4
    assert res["skipped_duplicates"] == []
    item_ids = res["item_ids"]

    # 3) 同一 ref_key 重复派单自动跳过并回写 ref_key；不同 ref_key 的同店同人不误判重复
    disp2 = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "loss.unshipped",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": "主管甲",
                    "title": "晚班再次出现同店重亏",
                    "source_category": "unshipped_loss",
                    "shop_name": "SH-TH-S1",
                    "ref_key": "unshipped:void:2026-12-12:SH-TH-S1",
                },
                {
                    "assignee_name": "主管甲",
                    "title": "同店不同异常类型跟进",
                    "source_category": "unshipped_loss",
                    "shop_name": "SH-TH-S1",
                    "ref_key": "unshipped:exc:2026-12-12:主管甲:库存不足",
                },
            ],
        },
    )
    assert disp2.status_code == 200
    assert disp2.json()["created_count"] == 1
    assert disp2.json()["skipped_duplicates"] == ["unshipped:void:2026-12-12:SH-TH-S1"]

    # 4) 回查 /api/tasks/items 校验新标签、business_key、metrics 与 data_link.page / highlight
    all_tasks = client.get("/api/tasks/items").json()["items"]
    by_id = {x["id"]: x for x in all_tasks}

    t_reprice = by_id[item_ids[0]]
    assert t_reprice["business_key"] == "snap:bg:20261212:SYN-PROV-001:TH"
    assert t_reprice["source_category_label"] == "调价失败/锁价兜底"
    assert t_reprice["data_link"]["page"] == "pallet.repricing"
    assert t_reprice["data_link"]["highlight"] == "bg:20261212:SYN-PROV-001:TH"
    assert t_reprice["data_link"]["scene"] == "open"
    assert t_reprice["data_link"]["tab"] == "skus"
    assert t_reprice["metrics"]["extra"]["failed_links"] == 3

    t_unshipped = by_id[item_ids[1]]
    assert t_unshipped["source_category_label"] == "未发货重亏/异常跟进"
    assert t_unshipped["data_link"]["page"] == "loss.unshipped"
    assert t_unshipped["data_link"]["highlight"] == "unshipped:void:2026-12-12:SH-TH-S1"
    assert t_unshipped["data_link"]["run_day"] == "2026-12-12"
    assert t_unshipped["data_link"]["shift"] == "evening"
    assert t_unshipped["data_link"]["tab"] == "losses"

    t_prov_sku = by_id[item_ids[2]]
    assert t_prov_sku["source_category_label"] == "死库计提预警"
    assert t_prov_sku["data_link"]["page"] == "pallet.skus"
    assert t_prov_sku["data_link"]["scene"] == "prov_pre_warning"
    assert t_prov_sku["data_link"]["search"] == "SYN-PRE-002"

    t_prov_team = by_id[item_ids[3]]
    assert t_prov_team["source_category_label"] == "死库计提预警"
    assert t_prov_team["data_link"]["page"] == "pallet.health"
    assert t_prov_team["data_link"]["search"] == "主管乙"

    # 5) 校验 /api/pallet/health 的 pre_warning_top 通过 ref_key 回填了 dispatched_item_id
    health_after = client.get("/api/pallet/health").json()
    pre_item = next(p for p in health_after["pre_warning_top"] if p["sku"] == "SYN-PRE-002")
    assert pre_item["dispatched_item_id"] == item_ids[2]

    # 6) 按新 source_category 筛选 + review-stats 新中文标签
    only_reprice = client.get("/api/tasks/items?source_category=reprice_failed").json()["items"]
    assert len(only_reprice) == 1
    assert only_reprice[0]["id"] == item_ids[0]

    stats = client.get("/api/tasks/review-stats").json()
    cat_labels = {c["category"]: c["label"] for c in stats["by_category"]}
    assert cat_labels["reprice_failed"] == "调价失败/锁价兜底"
    assert cat_labels["unshipped_loss"] == "未发货重亏/异常跟进"
    assert cat_labels["pallet_accrual"] == "死库计提预警"
