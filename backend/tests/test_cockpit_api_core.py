from __future__ import annotations

import ast
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import case, func, select
from sqlalchemy.orm import sessionmaker

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from cockpit_test_helpers import (
    _assert_no_forbidden_keys,
    _guard_test_env,
    _login_as,
    _seed_synthetic_base_db,
    cockpit_env,
)

def test_static_no_real_data_ingestor_import():
    """静态断言：cockpit_* 模块与 routers/cockpit.py 严禁 import real_data_ingestor。"""
    app_dir = Path(__file__).resolve().parent.parent / "app"
    targets = [
        app_dir / "services" / "cockpit_metrics.py",
        app_dir / "services" / "cockpit_service.py",
        app_dir / "services" / "cockpit_seed.py",
        app_dir / "routers" / "cockpit.py",
    ]
    for path in targets:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert "real_data_ingestor" not in alias.name, f"{path} imports real_data_ingestor"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert "real_data_ingestor" not in mod, f"{path} imports from real_data_ingestor"
                for alias in node.names:
                    assert "real_data_ingestor" not in alias.name, f"{path} imports real_data_ingestor"


def test_old_db_backfill_preserves_legacy_tables_and_conservation(tmp_path):
    """旧库补种：只建存量表 + 用户 + 待办 -> init_db + ensure_cockpit_seed -> 存量不动、新表守恒、二次跳过。"""
    from app.database import Base, build_engine, init_db
    from app.models import (
        FinanceMonthlyMetric,
        OrderDailyMetric,
        ShipmentDailyMetric,
        SkuDailySaleMetric,
        User,
        WorkItem,
    )
    from app.services.cockpit_seed import ensure_cockpit_seed

    old_db_path = tmp_path / "legacy_pre_m4.db"
    eng = build_engine(f"sqlite:///{old_db_path.as_posix()}")

    # 1) 仅建存量表（排除 M4 三张新表，模拟真实旧 SQLite 库）
    new_table_names = {"order_daily_metrics", "sku_daily_sale_metrics", "finance_monthly_metrics"}
    legacy_tables = [t for name, t in Base.metadata.tables.items() if name not in new_table_names]
    Base.metadata.create_all(bind=eng, tables=legacy_tables)

    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with SessionCls() as db:
        meta = _seed_synthetic_base_db(db)
        users_before = [(u.id, u.login_name, u.display_name, u.role) for u in db.scalars(select(User).order_by(User.id))]
        items_before = [(w.id, w.business_key, w.title, w.status) for w in db.scalars(select(WorkItem).order_by(WorkItem.id))]

    # 2) 升级建表 + 补种（禁用开关应全部跳过）
    init_db(eng)
    with SessionCls() as db:
        res_off = ensure_cockpit_seed(db, enabled=False)
        assert res_off == {
            "order_daily": 0,
            "sku_daily": 0,
            "finance_monthly": 0,
            "skipped": ["order_daily", "sku_daily", "finance_monthly"],
        }

        res1 = ensure_cockpit_seed(db, enabled=True)
        assert res1["order_daily"] > 0
        assert res1["sku_daily"] > 0
        assert res1["finance_monthly"] > 0
        assert res1["skipped"] == []

        # 存量 users / work_items 原封不动
        users_after = [(u.id, u.login_name, u.display_name, u.role) for u in db.scalars(select(User).order_by(User.id))]
        items_after = [(w.id, w.business_key, w.title, w.status) for w in db.scalars(select(WorkItem).order_by(WorkItem.id))]
        assert users_after == users_before
        assert items_after == items_before

        # SKU 同 (日, 店, 货盘) 与发货行逐分守恒
        ship_map = {
            (r.biz_date, r.shop_name, r.inventory_bucket): r
            for r in db.scalars(select(ShipmentDailyMetric)).all()
        }
        sku_agg = db.execute(
            select(
                SkuDailySaleMetric.biz_date,
                SkuDailySaleMetric.shop_name,
                SkuDailySaleMetric.inventory_bucket,
                func.sum(SkuDailySaleMetric.revenue_cny),
                func.sum(SkuDailySaleMetric.deadstock_profit_cny),
                func.sum(SkuDailySaleMetric.gross_profit_cny),
                func.sum(SkuDailySaleMetric.refund_cny),
                func.sum(SkuDailySaleMetric.shipped_qty),
                func.sum(SkuDailySaleMetric.order_cnt),
            ).group_by(
                SkuDailySaleMetric.biz_date,
                SkuDailySaleMetric.shop_name,
                SkuDailySaleMetric.inventory_bucket,
            )
        ).all()
        assert len(sku_agg) == len(ship_map)
        for bd, sn, bk, rev, dead, gross, ref, qty, ocnt in sku_agg:
            sr = ship_map[(bd, sn, bk)]
            assert abs(float(rev) - sr.revenue_cny) <= 0.01
            assert abs(float(dead) - sr.deadstock_profit_cny) <= 0.01
            assert abs(float(gross) - sr.gross_profit_cny) <= 0.01
            assert abs(float(ref) - sr.refund_cny) <= 0.01
            assert int(qty) == sr.shipped_qty
            assert int(ocnt) == sr.order_cnt

        # 月度财报：当月 MTD 与 shipment_daily_metrics 逐分一致，且含 3 个完整月
        months = db.execute(
            select(FinanceMonthlyMetric.month, func.max(case((FinanceMonthlyMetric.is_partial, 1), else_=0)))
            .group_by(FinanceMonthlyMetric.month)
            .order_by(FinanceMonthlyMetric.month.desc())
        ).all()
        assert len(months) == 4
        assert months[0][0] == meta["anchor"][:7] and bool(months[0][1]) is True
        assert all(bool(m[1]) is False for m in months[1:])

        mtd_month = months[0][0]
        fin_mtd = db.execute(
            select(
                func.sum(FinanceMonthlyMetric.revenue_cny),
                func.sum(FinanceMonthlyMetric.refund_cny),
                func.sum(FinanceMonthlyMetric.product_ad_fee_cny),
                func.sum(FinanceMonthlyMetric.gross_profit_cny),
                func.sum(FinanceMonthlyMetric.deadstock_profit_cny),
            ).where(FinanceMonthlyMetric.month == mtd_month)
        ).one()
        ship_mtd = db.execute(
            select(
                func.sum(ShipmentDailyMetric.revenue_cny),
                func.sum(ShipmentDailyMetric.refund_cny),
                func.sum(ShipmentDailyMetric.ad_fee_cny),
                func.sum(ShipmentDailyMetric.gross_profit_cny),
                func.sum(ShipmentDailyMetric.deadstock_profit_cny),
            ).where(ShipmentDailyMetric.biz_date.like(f"{mtd_month}-%"))
        ).one()
        for f_v, s_v in zip(fin_mtd, ship_mtd):
            assert abs(float(f_v) - float(s_v)) <= 0.01

        # 3) 二次启动全部跳过
        res2 = ensure_cockpit_seed(db, enabled=True)
        assert res2 == {
            "order_daily": 0,
            "sku_daily": 0,
            "finance_monthly": 0,
            "skipped": ["order_daily", "sku_daily", "finance_monthly"],
        }

    eng.dispose()


def test_summary_conservation_three_roles_zero_den_and_validation(cockpit_env):
    client, meta, _ = cockpit_env
    anchor = meta["anchor"]

    for role_user in ("经理甲", "主管甲", "运营甲"):
        _login_as(client, role_user)
        for gran in ("day", "week"):
            r = client.get(f"/api/dashboard/cockpit/summary?date={anchor}&granularity={gran}")
            assert r.status_code == 200, r.text
            body = r.json()
            _assert_no_forbidden_keys(body)

            assert body["period"]["granularity"] == gran
            if gran == "week":
                assert body["period"]["last_week"] is None
            else:
                assert body["period"]["last_week"] is not None

            # 板块 1 订单守恒：全量 = 海外仓 + 直发仓
            ord_by_k = {row["key"]: row for row in body["orders"]["rows"]}
            assert list(ord_by_k.keys()) == ["all", "overseas", "direct"]
            for field in ("order_cnt", "order_amount_cny", "revised_profit_cny", "loss_order_cnt", "loss_amount_cny"):
                all_v = ord_by_k["all"][field]["value"] or 0.0
                ov_v = ord_by_k["overseas"][field]["value"] or 0.0
                di_v = ord_by_k["direct"][field]["value"] or 0.0
                assert abs(all_v - (ov_v + di_v)) <= 0.01, f"{role_user}/{gran}/orders.{field}"
            assert (ord_by_k["all"]["loss_amount_cny"]["value"] or 0.0) <= 0.0
            assert ord_by_k["all"]["loss_amount_cny"]["direction"] == "up_bad"
            assert ord_by_k["all"]["loss_order_status"] in {"pass", "watch", "breach", "na"}
            assert ord_by_k["all"]["loss_amount_status"] in {"pass", "watch", "breach", "na"}

            # 板块 2 发货守恒：全量 = 海外仓 + 直发仓
            shp_by_k = {row["key"]: row for row in body["shipments"]["rows"]}
            assert list(shp_by_k.keys()) == ["all", "overseas", "direct"]
            for field in ("revenue_cny", "order_cnt", "gross_profit_cny", "ad_spend_cny", "real_profit_cny"):
                all_v = shp_by_k["all"][field]["value"] or 0.0
                ov_v = shp_by_k["overseas"][field]["value"] or 0.0
                di_v = shp_by_k["direct"][field]["value"] or 0.0
                assert abs(all_v - (ov_v + di_v)) <= 0.01, f"{role_user}/{gran}/shipments.{field}"
            assert shp_by_k["all"]["ad_spend_cny"]["direction"] == "neutral"

    # 校验忽略 days / warehouse_type / age_bucket / accrual_only
    _login_as(client, "经理甲")
    base = client.get(f"/api/dashboard/cockpit/summary?date={anchor}&granularity=day").json()
    with_ignored = client.get(
        f"/api/dashboard/cockpit/summary?date={anchor}&granularity=day"
        "&days=30&warehouse_type=海外仓&age_bucket=new_60&accrual_only=true"
    ).json()
    assert base["orders"] == with_ignored["orders"]
    assert base["shipments"] == with_ignored["shipments"]

    # 校验 date 非法返回 422
    assert client.get("/api/dashboard/cockpit/summary?date=2026-13-40").status_code == 422
    assert client.get("/api/dashboard/cockpit/summary?date=invalid").status_code == 422

    # 校验无数据日期（空态，不报错，金额与 Compare 为 None）
    empty_r = client.get("/api/dashboard/cockpit/summary?date=2020-01-01&granularity=day")
    assert empty_r.status_code == 200
    eb = empty_r.json()
    all_ord = eb["orders"]["rows"][0]
    assert all_ord["order_cnt"]["value"] is None
    assert all_ord["order_cnt"]["vs_prev"] is None
    assert all_ord["loss_order_status"] == "na"

    # 校验零分母日期（2026-10-01，基期 2026-09-30 均为 0）
    zero_r = client.get("/api/dashboard/cockpit/summary?date=2026-10-01&granularity=day")
    assert zero_r.status_code == 200
    zb = zero_r.json()
    z_ord = zb["orders"]["rows"][0]
    assert z_ord["order_cnt"]["value"] == 0
    assert z_ord["revised_margin_pct"]["value"] is None
    assert z_ord["avg_order_value_cny"]["value"] is None
    assert z_ord["loss_order_share_pct"]["value"] is None
    assert z_ord["loss_order_status"] == "na"
    assert z_ord["order_cnt"]["vs_prev"]["base"] == 0
    assert z_ord["order_cnt"]["vs_prev"]["delta_pct"] is None
    assert z_ord["order_cnt"]["vs_last_week"] is None  # 2026-09-24 无行 -> Compare 为 None


def test_insights_role_clipping_org_collapse_and_extremes(cockpit_env):
    client, meta, _ = cockpit_env
    anchor = meta["anchor"]

    # 1) 经理视角：org 可见（4 列），极值严格排除 revenue<=100 噪点店
    _login_as(client, "经理甲")
    r_mgr = client.get(f"/api/dashboard/cockpit/insights?date={anchor}&granularity=day")
    assert r_mgr.status_code == 200
    b_mgr = r_mgr.json()
    _assert_no_forbidden_keys(b_mgr)

    assert b_mgr["org"] is not None
    assert len(b_mgr["org"]["departments"]) == 2
    assert len(b_mgr["org"]["groups"]) == 2
    assert len(b_mgr["org"]["salespeople"]) == 3

    # 趋势 7 天升序，pos + neg == real_profit_cny，双轴 0 线对齐
    days = b_mgr["trend"]["days"]
    assert len(days) == 7
    assert [d["date"] for d in days] == sorted(d["date"] for d in days)
    for d in days:
        assert abs((d["real_profit_pos_cny"] + d["real_profit_neg_cny"]) - d["real_profit_cny"]) <= 0.01
    lax = b_mgr["trend"]["axis"]["left"]
    rax = b_mgr["trend"]["axis"]["right"]
    assert len(lax["ticks"]) == len(rax["ticks"])
    assert lax["ticks"].index(0.0) == rax["ticks"].index(0.0)
    assert len(set(rax["labels"])) == len(rax["labels"])

    # 一毛率极值严禁包含 SYN-NOISE-06（收入 50 <= 100）
    ext_top = b_mgr["countries"]["margin_extremes"]["top"]
    ext_bot = b_mgr["countries"]["margin_extremes"]["bottom"]
    all_ext = ext_top + ext_bot
    assert all(x["revenue_cny"] > 100.0 for x in all_ext)
    assert all(x["shop_name"] != "SYN-NOISE-06" for x in all_ext)
    assert not ({x["shop_name"] for x in ext_top} & {x["shop_name"] for x in ext_bot})

    # 亏损 TOP5 命中 SYN-TT-PH-03
    loss_names = [x["shop_name"] for x in b_mgr["shops"]["loss_top"]]
    assert "SYN-TT-PH-03" in loss_names

    # 经理指定单销售员 -> org 收拢为 None，summary layout.columns == 3
    r_mgr_op = client.get(f"/api/dashboard/cockpit/insights?date={anchor}&operator=运营甲")
    assert r_mgr_op.status_code == 200
    assert r_mgr_op.json()["org"] is None
    sum_mgr_op = client.get(f"/api/dashboard/cockpit/summary?date={anchor}&operator=运营甲").json()
    assert sum_mgr_op["meta"]["layout"]["columns"] == 3
    assert sum_mgr_op["meta"]["layout"]["org_column_visible"] is False

    # 2) 主管甲：仅见团队甲，越权指定 operator=运营乙 必须返回空结果且不泄漏
    _login_as(client, "主管甲")
    b_sup = client.get(f"/api/dashboard/cockpit/insights?date={anchor}").json()
    assert b_sup["org"] is not None
    assert [g["name"] for g in b_sup["org"]["groups"]] == ["主管甲"]
    assert all(s["supervisor_name"] == "主管甲" for s in b_sup["shops"]["ranking"]["revenue"])

    b_sup_unauth = client.get(f"/api/dashboard/cockpit/insights?date={anchor}&operator=运营乙").json()
    assert b_sup_unauth["org"] is None
    assert b_sup_unauth["shops"]["ranking"]["revenue"] == []
    assert all(d["revenue_cny"] is None for d in b_sup_unauth["trend"]["days"])

    # 3) 运营甲：仅见本人，org=None，columns=3，越权 operator=运营乙 空结果
    _login_as(client, "运营甲")
    sum_op = client.get(f"/api/dashboard/cockpit/summary?date={anchor}").json()
    assert sum_op["meta"]["layout"]["columns"] == 3
    assert sum_op["meta"]["layout"]["org_column_visible"] is False
    assert [o["name"] for o in sum_op["meta"]["operator_options"]] == ["运营甲"]

    b_op = client.get(f"/api/dashboard/cockpit/insights?date={anchor}").json()
    assert b_op["org"] is None
    assert all(s["owner_name"] == "运营甲" for s in b_op["shops"]["ranking"]["revenue"])

    b_op_unauth = client.get(f"/api/dashboard/cockpit/insights?date={anchor}&operator=运营乙").json()
    assert b_op_unauth["org"] is None
    assert b_op_unauth["shops"]["ranking"]["revenue"] == []
