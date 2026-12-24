"""F01 明细分页与可见订单净亏损回归，全部在隔离 SQLite 上运行。"""
from __future__ import annotations

import pytest
from sqlalchemy.orm import Session


@pytest.fixture()
def losses(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'losses.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    from app.database import build_engine, init_db
    from app.models import LossOrderDetail
    from app.query_filters import DashboardFilters
    from app.scope import DataScope
    from app.services.dashboard_losses import get_dashboard_losses

    engine = build_engine(url)
    init_db(engine)
    try:
        with Session(engine) as db:
            def add(order, sku, profit, *, day="2026-12-12", supervisor="S1",
                    operator="O1", shop="SYN-店铺", clearance=False):
                db.add(LossOrderDetail(
                    order_id=order, sku=sku, gross_profit_cny=profit, biz_date=day,
                    country="TH", platform="Shopee", goods_tier="纯小货",
                    supervisor_name=supervisor, operator_name=operator, shop_name=shop,
                    inventory_bucket="清仓淘汰盘" if clearance else "正常货盘",
                    exempt_label="海外仓清仓/淘汰免涨" if clearance else "建议提至3%",
                ))

            def query(*, names=None, days=7, bucket="all", **kwargs):
                scope = DataScope("all" if names is None else "team", "合成", "合成",
                                  None, names, 2, 1)
                return get_dashboard_losses(db, scope, DashboardFilters(days=days),
                                            bucket_filter=bucket, **kwargs)

            yield db, add, query
    finally:
        engine.dispose()


def test_statistics_shared_across_pages_and_sort_orders(losses, monkeypatch):
    from unittest.mock import Mock
    from app.services import dashboard_losses
    db, add, query = losses
    add("SYN-SPLIT", "A", -2.005001)
    add("SYN-SPLIT", "B", 1.000001, supervisor="S2", operator="O2", clearance=True)
    for i in range(13):
        add(f"SYN-{i}", str(i), -1)
    db.commit()
    totals = Mock(wraps=dashboard_losses.order_loss_totals)
    monkeypatch.setattr(dashboard_losses, "order_loss_totals", totals)
    pages = [query(page=i, page_size=5) for i in (1, 2, 3)]
    assert len({row["id"] for p in pages for row in p["items"]}) == 15
    for result in [*pages, query(page_size=9, sort_dir="desc")]:
        assert result["bucket_counts"] == {"all": 15, "clearance_loss": 1, "normal_loss": 14, "exempt_new": 0}
        assert result["summary"] == {"total_orders": 14, "total_loss_cny": 14.01,
                                     "top_drivers": pages[0]["summary"]["top_drivers"]}
        assert sum(d["count"] for d in result["summary"]["top_drivers"]) == 15
        assert [s["loss_cny"] for s in result["supervisor_ranking"]] == [15.01, 0.0]
    assert totals.call_count == 1
    assert query(names={"O1"})["summary"]["total_loss_cny"] == 15.01
    assert query(search="SYN-SPLIT")["summary"]["total_loss_cny"] == 1.01
    assert totals.call_count == 3


def test_split_order_preserves_lines_and_nets_profit_before_paging(losses):
    db, add, query = losses
    add("SYN-SPLIT", "SYN-1", 5, day="2026-12-11")
    add("SYN-SPLIT", "SYN-2", -18)
    for i in range(4):
        add(f"SYN-OTHER-{i}", f"SYN-{i + 3}", -1)
    db.commit()

    first = query(page_size=5)
    second = query(page_size=5, page=2)
    assert first["total"] == first["bucket_counts"]["all"] == 6
    assert first["summary"]["total_orders"] == 5
    assert first["summary"]["total_loss_cny"] == 17
    assert first["supervisor_ranking"] == [{"supervisor_name": "S1", "order_count": 5, "loss_cny": 17}]
    assert second["summary"] == first["summary"]
    assert [row["gross_profit_cny"] for row in second["items"]] == [5]
    assert query(search="SYN-SPLIT")["summary"]["total_loss_cny"] == 13
    assert query(search="SYN-1")["summary"]["total_loss_cny"] == 0


def test_scope_bucket_and_supervisor_are_applied_before_order_netting(losses):
    db, add, query = losses
    add("SYN-A", "SYN-1", -18)
    add("SYN-A", "SYN-2", 5, clearance=True, supervisor="S2", operator="O2")
    add("SYN-B", "SYN-3", -2, supervisor="S2", operator="O2")
    db.commit()

    all_rows = query()
    assert all_rows["summary"]["total_orders"] == 2
    assert all_rows["summary"]["total_loss_cny"] == 15
    assert all_rows["supervisor_ranking"] == [
        {"supervisor_name": "S1", "order_count": 1, "loss_cny": 18},
        {"supervisor_name": "S2", "order_count": 2, "loss_cny": 2},
    ]
    assert query(names={"O1"})["summary"]["total_loss_cny"] == 18
    assert query(names={"O2"})["summary"]["total_loss_cny"] == 2
    assert query(bucket="normal_loss")["summary"]["total_loss_cny"] == 20
    assert query(bucket="clearance_loss")["summary"]["total_loss_cny"] == 0
    assert query(names=set())["total"] == 0


def test_yesterday_uses_last_shipment_even_if_that_day_had_no_loss(losses):
    from app.models import ShipmentDailyMetric

    db, add, query = losses
    add("SYN-A", "SYN-1", -10)
    db.add(ShipmentDailyMetric(
        biz_date="2026-12-13", week_label="W50", country="TH", platform="Shopee",
        goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", unit_name="SYN",
        supervisor_name="S1", operator_name="O1", shop_name="SYN-1",
    ))
    db.commit()
    latest = query(days=1)
    assert latest["total"] == latest["bucket_counts"]["all"] == 0
    assert latest["summary"]["total_loss_cny"] == latest["summary"]["total_orders"] == 0
    assert latest["supervisor_ranking"] == latest["items"] == []
    assert query(days=2)["total"] == 1


def test_unicode_search_and_literal_like_characters(losses):
    db, add, query = losses
    add("SYN-A", "SYN-1", -1, shop="SYN-SÃO PAULO")
    add("SYN-B", "SYN-2", -1, shop="SYN-ĐÀ NẴNG")
    add("SYN-C", "SYN-3", -1, shop=r"合成店铺100%_\A")
    add("SYN-D", "SYN-4", -1, shop=r"合成店铺100XX\A")
    db.commit()
    for text, expected in (("São Paulo", "SYN-A"), ("ĐÀ NẴNG", "SYN-B"), (r"店铺100%_\a", "SYN-C")):
        assert [r["order_id"] for r in query(search=text)["items"]] == [expected]


@pytest.fixture()
def split_shipment(losses):
    from app.models import ShipmentDailyMetric, User
    from app.query_filters import DashboardFilters

    db, add, query = losses
    manager = User(login_name="SYN-M", display_name="SYN-M", role="manager", password_hash="-")
    db.add(manager)
    for i, day in [(1, "2026-12-12"), (2, "2026-12-11")]:
        db.add(ShipmentDailyMetric(
            biz_date=day, week_label="W50", country="TH", platform="Shopee", goods_tier="纯小货",
            warehouse_type="海外仓", inventory_bucket="正常货盘", unit_name="SYN",
            supervisor_name=f"S{i}", operator_name=f"O{i}", shop_name="SYN-店铺", revenue_cny=100,
        ))
    add("SYN-A", "SYN-1", -18)
    add("SYN-A", "SYN-2", 5, day="2026-12-11", supervisor="S2", operator="O2")
    add("SYN-B", "SYN-3", -4)
    add("SYN-B", "SYN-4", 1, clearance=True)
    db.commit()
    return db, manager, DashboardFilters(days=2), query


def test_overview_matches_visible_f01_orders_without_adding_group_losses(split_shipment):
    from app.routers.dashboard import dashboard_overview

    db, manager, filters, query = split_shipment
    overview = dashboard_overview(filters, user=manager, db=db)
    kpis = overview["kpis"]
    assert kpis["normal_loss_count"] == 2
    assert kpis["normal_loss_cny"] == query(days=2, bucket="normal_loss")["summary"]["total_loss_cny"] == 17
    assert kpis["total_loss_cny"] == query(days=2)["summary"]["total_loss_cny"] == 16
    assert kpis["normal_loss_share_pct"] == 8.5
    assert {r["supervisor_name"]: r["normal_loss_cny"] for r in overview["supervisor_summary"]} == {"S1": 22, "S2": 0}
    assert {r["operator_name"]: r["loss_cny"] for r in overview["team_leaderboard"]} == {"O1": 22, "O2": 0}


def test_shops_counts_orders_and_nets_normal_rows_only(split_shipment):
    from app.routers.dashboard import dashboard_shops

    db, manager, filters, query = split_shipment
    shops = dashboard_shops(filters, scene="all", search="", user=manager, db=db)
    shop, = shops["items"]
    assert shop["loss_count"] == 2
    assert shop["normal_loss_cny"] == query(days=2, bucket="normal_loss")["summary"]["total_loss_cny"] == 17


def test_shop_drill_uses_exact_f01_period_shop_and_visible_operator(losses):
    from fastapi import HTTPException
    from app.models import ShipmentDailyMetric, User
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_shops

    db, add, _ = losses
    manager = User(login_name="syn-m", display_name="SYN-M", role="manager", password_hash="-")
    owner = User(login_name="syn-o", display_name="O1", role="operator", password_hash="-")
    db.add_all([manager, owner])
    for i, (day, shop, operator, rev, gp) in enumerate([
        ("11", "SHOP-X", "O1", 80, 15), ("12", "SHOP-X", "O1", 100, -20),
        ("12", "SHOP-X", "O2", 230, 25), ("13", "SHOP-X", "O1", 300, 60),
        ("12", "SHOP-X1", "O1", 400, 10), ("05", "SHOP-X", "O1", 600, 70),
    ]):
        db.add(ShipmentDailyMetric(
            scope_profile="F01", biz_date=f"2026-12-{day}", week_label="W50", shop_name=shop,
            country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
            inventory_bucket="正常货盘", unit_name="SYN", operator_name=operator, supervisor_name="S1",
            revenue_cny=rev, deadstock_profit_cny=gp, order_cnt=1,
        ))
        add(f"SYN-{i}", "SYN-A", -i - 1, day=f"2026-12-{day}", operator=operator, shop=shop)
    db.commit()

    def drill(days=1, op="O1", user=manager, anchor="2026-12-12", shop="SHOP-X"):
        return dashboard_shops(DashboardFilters(days=days), "all", "SHOP-X", user, db,
                               anchor_date=anchor, operator=op, exact_shop=shop)

    daily = drill()
    assert daily["start_date"] == daily["end_date"] == "2026-12-12"
    row, = daily["items"]
    assert (row["revenue_cny"], row["real_profit_cny"], row["deadstock_margin_pct"]) == (100, -20, -20)
    assert (row["loss_count"], row["normal_loss_cny"]) == (1, 2)
    assert not row["has_listing_snapshot"] and not row["is_zero_order_7d"]
    weekly = drill(7)
    assert weekly["start_date"] == "2026-12-06"
    assert weekly["items"][0]["real_profit_cny"] == -5
    assert weekly["items"][0]["normal_loss_cny"] == 3
    assert drill(op="O2")["items"][0]["revenue_cny"] == 230
    assert not row["multiple_operators"]
    combined, = drill(op=None)["items"]
    assert combined["revenue_cny"] == 330 and combined["multiple_operators"]
    assert combined["operator_name"] == "多人"

    from app.scope import resolve_data_scope
    from app.services.cockpit_insights import CockpitFilters, get_cockpit_insights

    stats = get_cockpit_insights(db, manager, resolve_data_scope(db, manager),
                                  CockpitFilters(), "2026-12-12", "day")
    same = next(r for r in stats["shops"]["ranking"]["revenue"] if r["shop_name"] == "SHOP-X")
    assert same["multiple_operators"] and same["owner_name"] == "多人"
    assert same["real_profit_cny"] == combined["real_profit_cny"]
    assert drill(op="O2", user=owner)["items"] == []
    assert drill(shop="SHOP-X1")["items"][0]["revenue_cny"] == 400
    assert drill(anchor="2026-12-13")["items"][0]["real_profit_cny"] == 60
    assert drill(7, op=None, anchor=None, shop=None)["total"] == 2
    with pytest.raises(HTTPException) as exc:
        drill(anchor="2026-02-31")
    assert exc.value.status_code == 422


@pytest.mark.parametrize("terminal", ["verified", "failed_archived"])
def test_archived_dispatch_is_hidden_without_rewriting_legacy_rows(losses, terminal):
    from sqlalchemy import select
    from app.models import LossOrderDetail
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_skus
    from app.routers.pallet import get_pallet_health
    from test_effect_recheck import _add_item, _add_pallet, _seed_ctx

    db, add, query = losses
    ctx = _seed_ctx(db)
    task = _add_item(db, ctx, sku="SYN-OLD", status=terminal)
    pallet = _add_pallet(db, task.sku, dispatched_item_id=task.id, listing_days=45, turnover_days=350)
    add("SYN-HIST", task.sku, -10)
    db.flush()
    loss = db.scalar(select(LossOrderDetail))
    loss.dispatched_item_id = task.id
    db.commit()

    f = DashboardFilters()
    for _ in range(2):  # 首次查询及缓存回查
        sku = dashboard_skus(f, "all", "", "stock_value", 1, 20, ctx["mgr"], db)["items"][0]
        assert sku["dispatched_item_id"] is None
        assert query()["items"][0]["dispatched_item_id"] is None
        warning = get_pallet_health(f, 20, ctx["mgr"], db)["pre_warning_top"]
        assert warning and warning[0]["dispatched_item_id"] is None
    db.expire_all()
    assert pallet.dispatched_item_id == loss.dispatched_item_id == task.id
