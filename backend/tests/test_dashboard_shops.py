"""店铺列表复用同一权限和周期的汇总，回查在途任务时仍按用户 ID 鉴权。"""
from __future__ import annotations

import pytest
from sqlalchemy import event

from test_effect_recheck import _add_item, _make_db, _seed_ctx


@pytest.fixture
def shops(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    from app.models import ShipmentDailyMetric, ShopListingMetric
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_shops

    engine, sessions = _make_db(tmp_path / "shops.db")
    try:
        with sessions() as db:
            ctx = _seed_ctx(db)
            base = dict(unit_name="SYN", supervisor_name="SYN-S", country="TH",
                        platform="Shopee", goods_tier="纯小货")
            owner = ctx["op"].display_name
            db.add(ShopListingMetric(**base, operator_name=owner, shop_name="SYN-ZERO", is_zero_order_7d=True))
            for day, name, gp in [(1, owner, -5), (11, owner, 8), (13, owner, 10), (14, owner, 12),
                                  (15, owner, -30), (15, "SYN-SECOND", -4)]:
                db.add(ShipmentDailyMetric(
                    **base, operator_name=name, shop_name="SYN-SHOP", biz_date=f"2026-12-{day:02d}",
                    week_label="W50", inventory_bucket="正常货盘", warehouse_type="海外仓",
                    revenue_cny=100, deadstock_profit_cny=gp, order_cnt=1, shipped_qty=2,
                ))
            db.commit()

            def query(scene="all", search="", days=30, role="mgr", **drill):
                return dashboard_shops(DashboardFilters(days=days), scene, search, ctx[role], db, **drill)

            yield db, ctx, query
    finally:
        engine.dispose()


def test_scene_and_search_do_not_repeat_the_scoped_aggregation(shops):
    db, _, query = shops
    first = query()
    assert first["total"] == 2
    reads = []

    @event.listens_for(db.connection(), "before_cursor_execute")
    def observe(conn, cursor, statement, parameters, context, executemany):
        if any(t in statement for t in ("shipment_daily_metrics", "shop_listing_metrics", "loss_order_details")):
            reads.append(statement.split()[0])

    loss = query("loss_shop", " syn-second ")
    assert loss["items"] == [first["items"][0]]
    assert loss["items"][0]["multiple_operators"]
    assert loss["scene_counts"] == first["scene_counts"]
    assert query("zero_order_7d")["items"][0]["shop_name"] == "SYN-ZERO"
    assert query("all", "not-a-shop")["items"] == []
    assert query() == first
    assert reads == []


def test_period_clips_revenue_but_keeps_comparison_and_zero_order_shops(shops):
    _, _, query = shops
    for days, orders in [(1, 2), (7, 5), (15, 6), (30, 6)]:
        row, zero = query(days=days)["items"]
        assert (row["order_cnt"], row["shipped_qty"], row["revenue_cny"]) == (orders, orders * 2, orders * 100)
        assert row["margin_delta_3d_pp"] == -27
        assert zero["is_zero_order_7d"] and zero["order_cnt"] == 0
    earlier = query(days=1, anchor_date="2026-12-14", exact_shop="SYN-SHOP")
    row, = earlier["items"]
    assert row["order_cnt"] == 1 and row["real_profit_cny"] == 12
    assert row["margin_delta_3d_pp"] == 3  # 7 日雷达窗口内只有 11 日与 13 日可比较
    assert query(exact_shop="SYN-ZERO")["total"] == 0


def test_open_task_is_refreshed_and_same_name_does_not_leak_another_users_task(shops):
    from app.models import User

    db, ctx, query = shops
    assert query()["items"][0]["active_task_id"] is None
    other = User(login_name="synthetic-other", display_name=ctx["op"].display_name, role="operator", password_hash="-")
    db.add(other)
    ctx["other"] = other
    item = _add_item(db, ctx, shop_name="SYN-SHOP")
    db.commit()
    assert query("loss_shop")["items"][0]["active_task_id"] == item.id
    assert query(role="op")["items"][0]["active_task_id"] == item.id
    assert query(role="other")["items"][0]["active_task_id"] is None
    assert query(role="op", search="SYN-SECOND")["items"] == []
    item.status = "verified"
    db.commit()
    assert query("loss_shop")["items"][0]["active_task_id"] is None
