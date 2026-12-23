from __future__ import annotations

import ast
import os
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from app.services.cockpit_metrics import FINANCE_ADDITIVE_COLS, validate_finance_tree_conservation


def _assert_no_forbidden_keys(obj, path: str = "$") -> None:
    """静态/动态断言：响应中严禁出现任何 balance / 广告余额 / *_usd 字段。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            assert "balance" not in kl, f"Forbidden key containing balance at {path}.{k}"
            assert not kl.endswith("_usd"), f"Forbidden _usd key at {path}.{k}"
            assert "广告余额" not in str(k), f"Forbidden 广告余额 key at {path}.{k}"
            _assert_no_forbidden_keys(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_no_forbidden_keys(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        assert "广告余额" not in obj, f"Forbidden text 广告余额 at {path}: {obj}"


def _seed_synthetic_base_db(db) -> dict:
    """构建 100% 合成的组织、35 天发货（海外仓 + 国内仓）与货盘数据，不含任何真实姓名/订单号/品名。"""
    from app.models import (
        Department,
        ShipmentDailyMetric,
        SkuPalletRecord,
        UpstreamHealth,
        User,
        WorkBatch,
        WorkItem,
        utcnow,
    )
    from app.security import hash_password

    pwd_hash = hash_password("SynthPass123")
    dept_root = Department(
        dingtalk_dept_id=9100, parent_dingtalk_dept_id=None, name="合成事业部", depth=0, dept_path="合成事业部"
    )
    db.add(dept_root)
    db.flush()
    dept_a = Department(
        dingtalk_dept_id=9101, parent_dingtalk_dept_id=9100, name="合成一部", depth=1, dept_path="合成事业部-合成一部"
    )
    dept_b = Department(
        dingtalk_dept_id=9102, parent_dingtalk_dept_id=9100, name="合成二部", depth=1, dept_path="合成事业部-合成二部"
    )
    db.add_all([dept_a, dept_b])
    db.flush()

    mgr = User(
        login_name="经理甲",
        display_name="经理甲",
        role="manager",
        department_id=dept_root.id,
        is_admin=True,
        position_title="经理",
        dingtalk_userid="syn_ck_mgr",
        password_hash=pwd_hash,
    )
    sup_a = User(
        login_name="主管甲",
        display_name="主管甲",
        role="supervisor",
        department_id=dept_a.id,
        position_title="主管",
        dingtalk_userid="syn_ck_sup_a",
        password_hash=pwd_hash,
    )
    sup_b = User(
        login_name="主管乙",
        display_name="主管乙",
        role="supervisor",
        department_id=dept_b.id,
        position_title="主管",
        dingtalk_userid="syn_ck_sup_b",
        password_hash=pwd_hash,
    )
    db.add_all([mgr, sup_a, sup_b])
    db.flush()

    op_a1 = User(
        login_name="运营甲",
        display_name="运营甲",
        role="operator",
        department_id=dept_a.id,
        supervisor_id=sup_a.id,
        position_title="运营",
        dingtalk_userid="syn_ck_op_a1",
        password_hash=pwd_hash,
    )
    op_a2 = User(
        login_name="运营丙",
        display_name="运营丙",
        role="operator",
        department_id=dept_a.id,
        supervisor_id=sup_a.id,
        position_title="运营",
        dingtalk_userid="syn_ck_op_a2",
        password_hash=pwd_hash,
    )
    op_b1 = User(
        login_name="运营乙",
        display_name="运营乙",
        role="operator",
        department_id=dept_b.id,
        supervisor_id=sup_b.id,
        position_title="运营",
        dingtalk_userid="syn_ck_op_b1",
        password_hash=pwd_hash,
    )
    db.add_all([op_a1, op_a2, op_b1])
    db.flush()

    # 固定锚点日 2026-12-13，生成连续 35 天（2026-11-09 ~ 2026-12-13）
    anchor = date(2026, 12, 13)
    shops = [
        # (shop, plat, ctry, wh, tier, dept, sup, op, base_rev, base_dead_margin)
        ("SYN-SH-TH-01", "Shopee", "TH", "海外仓", "纯小货", "合成一部", "主管甲", "运营甲", 4200.0, 0.12),
        ("SYN-SH-TH-02", "Shopee", "TH", "国内仓", "纯小货", "合成一部", "主管甲", "运营甲", 1800.0, 0.08),
        ("SYN-TT-PH-03", "TikTok", "PH", "海外仓", "大货(15+16部)", "合成一部", "主管甲", "运营丙", 3100.0, -0.05),
        ("SYN-LZ-MY-04", "Lazada", "MY", "国内仓", "深圳小货(17部)", "合成二部", "主管乙", "运营乙", 2600.0, 0.10),
        ("SYN-TM-VN-05", "Temu", "VN", "海外仓", "纯小货", "合成二部", "主管乙", "运营乙", 2100.0, 0.06),
        # 噪点低收入店（revenue = 50 < 100，用于校验一毛率极值排除）
        ("SYN-NOISE-06", "Shopee", "TH", "国内仓", "纯小货", "合成一部", "主管甲", "运营甲", 50.0, 0.60),
    ]

    ship_rows: list[ShipmentDailyMetric] = []
    for day_offset in range(0, 35):
        d = anchor - timedelta(days=day_offset)
        biz_date = d.isoformat()
        iso_year, iso_week, _ = d.isocalendar()
        wk = f"{iso_year}-W{iso_week:02d}"

        for shop_name, plat, ctry, wh, tier, dept, sup, op, base_rev, base_m in shops:
            rev = round(base_rev * (1.0 + ((day_offset % 5) - 2) * 0.03), 2) if base_rev > 100 else base_rev
            # 让 SYN-TT-PH-03 在部分天亏损、部分天正盈利、某天为 0（验证 LOSS 组正盈利不标红）
            if shop_name == "SYN-TT-PH-03":
                if day_offset == 0:
                    dead = -320.0
                elif day_offset == 1:
                    dead = 260.0  # 正盈利天
                elif day_offset == 2:
                    dead = 0.0    # 零毛利天
                elif day_offset == 3:
                    dead = -180.0
                else:
                    dead = round(rev * 0.05, 2)
            else:
                dead = round(rev * base_m, 2)

            gross = round(dead + rev * 0.01, 2)
            online = round(dead + rev * 0.02, 2)
            plat_fee = round(rev * 0.12, 2)
            ad_fee = round(rev * 0.08, 2)
            refund = round(rev * 0.04, 2)
            orders = max(1, int(rev / 45.0)) if rev >= 45.0 else 1
            qty = max(1, int(orders * 1.2))

            ship_rows.append(
                ShipmentDailyMetric(
                    scope_profile="F01",
                    biz_date=biz_date,
                    week_label=wk,
                    country=ctry,
                    platform=plat,
                    goods_tier=tier,
                    warehouse_type=wh,
                    inventory_bucket="正常货盘",
                    age_bucket="old_60",
                    unit_name=dept,
                    supervisor_name=sup,
                    operator_name=op,
                    shop_name=shop_name,
                    order_cnt=orders,
                    shipped_qty=qty,
                    revenue_cny=rev,
                    cost_cny=round(rev * 0.35, 2),
                    platform_fee_cny=plat_fee,
                    first_leg_fee_cny=round(rev * 0.07, 2),
                    ad_fee_cny=ad_fee,
                    refund_cny=refund,
                    shipping_fee_cny=round(rev * 0.08, 2),
                    gross_profit_cny=gross,
                    deadstock_profit_cny=dead,
                    online_profit_cny=online,
                )
            )
    db.add_all(ship_rows)

    # 少量合成货盘 SKU
    db.add_all(
        [
            SkuPalletRecord(
                country="TH", platform="Shopee", shop_name="SYN-SH-TH-01", sku="SYN-SKU-A1",
                goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", plm_position="利润款",
                unit_name="合成一部", supervisor_name="主管甲", operator_name="运营甲",
                listing_days=90, stock_age_days=80, daily_sales=2.0, sales_30d_qty=60,
                overseas_available_qty=50, stock_value_cny=500.0,
            ),
            SkuPalletRecord(
                country="PH", platform="TikTok", shop_name="SYN-TT-PH-03", sku="SYN-SKU-B1",
                goods_tier="大货(15+16部)", warehouse_type="海外仓", inventory_bucket="正常货盘", plm_position="平销款",
                unit_name="合成一部", supervisor_name="主管甲", operator_name="运营丙",
                listing_days=90, stock_age_days=80, daily_sales=1.5, sales_30d_qty=45,
                overseas_available_qty=40, stock_value_cny=800.0,
            ),
        ]
    )

    # 预置 1 条既有待办（供旧库补种不碰存量验证）
    legacy_batch = WorkBatch(
        module_type="adhoc", title="存量测试批次", batch_date="2026-12-12", status="executing", created_by=mgr.id
    )
    db.add(legacy_batch)
    db.flush()
    legacy_item = WorkItem(
        batch_id=legacy_batch.id,
        item_type="adhoc_task",
        source_category="manual",
        business_key="legacy:keep:1",
        shop_name="SYN-SH-TH-01",
        title="存量历史待办不应被补种修改",
        assignee_id=op_a1.id,
        original_assignee_name="运营甲",
        supervisor_id=sup_a.id,
        status="pending",
    )
    db.add(legacy_item)

    db.add(
        UpstreamHealth(
            source_key="syn_ck_f01",
            source_code="F01",
            category="warehouse",
            source_name="合成发货主表",
            status="ready",
            critical_for_release=True,
            last_sync_at=utcnow(),
        )
    )
    db.commit()

    return {
        "anchor": anchor.isoformat(),
        "mgr_id": mgr.id,
        "sup_a_id": sup_a.id,
        "op_a1_id": op_a1.id,
        "legacy_item_id": legacy_item.id,
    }


@pytest.fixture(scope="module", autouse=True)
def _guard_test_env(tmp_path_factory):
    """确保在本模块任何测试导入 app.config / app.database 之前先锁定测试隔离环境变量。"""
    guard_dir = tmp_path_factory.mktemp("wb_cockpit_guard")
    default_db = guard_dir / "default_guard.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(default_db).as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


@pytest.fixture(scope="module")
def cockpit_env(tmp_path_factory, _guard_test_env):
    tmp_dir = tmp_path_factory.mktemp("wb_cockpit_api")

    from app.database import build_engine, get_db, init_db
    from app.models import OrderDailyMetric, ShipmentDailyMetric, SkuDailySaleMetric
    from app.routers import auth, cockpit, dashboard, tasks
    from app.services.cockpit_seed import ensure_cockpit_seed

    db_path = tmp_dir / "cockpit_test.db"
    eng = build_engine(f"sqlite:///{Path(db_path).as_posix()}")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestSession() as db:
        meta = _seed_synthetic_base_db(db)
        seed_res = ensure_cockpit_seed(db, enabled=True)
        assert seed_res["order_daily"] > 0
        assert seed_res["sku_daily"] > 0
        assert seed_res["finance_monthly"] > 0

        anchor = meta["anchor"]
        # 注入高退款边界测试 SKU：
        # 1) revenue=0, refund=80 -> refund_rate_pct is None，排在末尾
        # 2) revenue=50 (<100 噪点), refund=25 -> 必须被排除
        # 3) revenue=400 (>=100), refund=200 -> 50% 高退款，排最前
        db.add_all(
            [
                SkuDailySaleMetric(
                    biz_date=anchor, platform="Shopee", country="TH", warehouse_type="海外仓",
                    goods_tier="纯小货", inventory_bucket="清仓淘汰盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SH-TH-01",
                    sku="SYN-REF-ZERO-REV", product_name="家居收纳·款91", category_l1="家居收纳",
                    shipped_qty=0, order_cnt=0, revenue_cny=0.0, refund_cny=80.0,
                    gross_profit_cny=-80.0, deadstock_profit_cny=-80.0, data_origin="synthetic",
                ),
                SkuDailySaleMetric(
                    biz_date=anchor, platform="Shopee", country="TH", warehouse_type="海外仓",
                    goods_tier="纯小货", inventory_bucket="清仓淘汰盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SH-TH-01",
                    sku="SYN-REF-NOISE-50", product_name="家居收纳·款92", category_l1="家居收纳",
                    shipped_qty=1, order_cnt=1, revenue_cny=50.0, refund_cny=25.0,
                    gross_profit_cny=-10.0, deadstock_profit_cny=-10.0, data_origin="synthetic",
                ),
                SkuDailySaleMetric(
                    biz_date=anchor, platform="Shopee", country="TH", warehouse_type="海外仓",
                    goods_tier="纯小货", inventory_bucket="清仓淘汰盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SH-TH-01",
                    sku="SYN-REF-HIGH-50PCT", product_name="厨房用品·款93", category_l1="厨房用品",
                    shipped_qty=10, order_cnt=8, revenue_cny=400.0, refund_cny=200.0,
                    gross_profit_cny=-50.0, deadstock_profit_cny=-60.0, data_origin="synthetic",
                ),
            ]
        )

        # 注入明确的订单激增与骤减信号（确保 surge / drop 均有稳定命中）
        db.add_all(
            [
                # 激增店：仅锚点日有 40 单，前 7 天无单（baseline=0 -> delta_pct=None）
                OrderDailyMetric(
                    biz_date=anchor, platform="Shopee", country="TH", warehouse_type="国内仓",
                    goods_tier="纯小货", inventory_bucket="正常货盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SWING-SURGE-NEW",
                    order_cnt=40, order_amount_cny=2000.0, revised_profit_cny=200.0,
                    loss_order_cnt=1, loss_amount_cny=-5.0, data_origin="synthetic",
                ),
                # 激增店（有基期）：基期前 7 天日均 20，锚点日 90（+350%）
                OrderDailyMetric(
                    biz_date=anchor, platform="Shopee", country="TH", warehouse_type="海外仓",
                    goods_tier="纯小货", inventory_bucket="正常货盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SWING-SURGE-BASE",
                    order_cnt=90, order_amount_cny=4500.0, revised_profit_cny=450.0,
                    loss_order_cnt=2, loss_amount_cny=-10.0, data_origin="synthetic",
                ),
                # 骤减店：基期前 7 天日均 40，锚点日 8（-80%）
                OrderDailyMetric(
                    biz_date=anchor, platform="Shopee", country="TH", warehouse_type="海外仓",
                    goods_tier="纯小货", inventory_bucket="正常货盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SWING-DROP-BASE",
                    order_cnt=8, order_amount_cny=400.0, revised_profit_cny=40.0,
                    loss_order_cnt=1, loss_amount_cny=-5.0, data_origin="synthetic",
                ),
            ]
        )
        anchor_dt = date.fromisoformat(anchor)
        for off in range(1, 8):
            d_str = (anchor_dt - timedelta(days=off)).isoformat()
            db.add_all(
                [
                    OrderDailyMetric(
                        biz_date=d_str, platform="Shopee", country="TH", warehouse_type="海外仓",
                        goods_tier="纯小货", inventory_bucket="正常货盘", unit_name="合成一部",
                        supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SWING-SURGE-BASE",
                        order_cnt=20, order_amount_cny=1000.0, revised_profit_cny=100.0,
                        loss_order_cnt=1, loss_amount_cny=-3.0, data_origin="synthetic",
                    ),
                    OrderDailyMetric(
                        biz_date=d_str, platform="Shopee", country="TH", warehouse_type="海外仓",
                        goods_tier="纯小货", inventory_bucket="正常货盘", unit_name="合成一部",
                        supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SWING-DROP-BASE",
                        order_cnt=40, order_amount_cny=2000.0, revised_profit_cny=200.0,
                        loss_order_cnt=1, loss_amount_cny=-4.0, data_origin="synthetic",
                    ),
                ]
            )

        # 注入零分母测试日（2026-10-01，基期 2026-09-30 均为 0 收入/0 订单）
        for z_date, ord_c, amt_c in (("2026-09-30", 0, 0.0), ("2026-10-01", 0, 0.0)):
            db.add(
                OrderDailyMetric(
                    biz_date=z_date, platform="Shopee", country="TH", warehouse_type="海外仓",
                    goods_tier="纯小货", inventory_bucket="正常货盘", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-ZERO-SHOP",
                    order_cnt=ord_c, order_amount_cny=amt_c, revised_profit_cny=0.0,
                    loss_order_cnt=0, loss_amount_cny=0.0, data_origin="synthetic",
                )
            )
            db.add(
                ShipmentDailyMetric(
                    scope_profile="F01", biz_date=z_date, week_label="2026-W40",
                    country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
                    inventory_bucket="正常货盘", age_bucket="old_60", unit_name="合成一部",
                    supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-ZERO-SHOP",
                    order_cnt=0, shipped_qty=0, revenue_cny=0.0, gross_profit_cny=0.0,
                    deadstock_profit_cny=0.0, online_profit_cny=0.0,
                )
            )
        db.commit()

    test_app = FastAPI()
    test_app.include_router(auth.router)
    test_app.include_router(dashboard.router)
    test_app.include_router(cockpit.router)
    test_app.include_router(tasks.router)

    def _override_get_db():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()

    test_app.dependency_overrides[get_db] = _override_get_db

    with TestClient(test_app) as client:
        yield client, meta, TestSession

    eng.dispose()


def _login_as(client: TestClient, login_name: str) -> dict:
    r = client.post("/api/auth/login", json={"login_name": login_name, "password": "SynthPass123"})
    assert r.status_code == 200, r.text
    return r.json()["user"]
