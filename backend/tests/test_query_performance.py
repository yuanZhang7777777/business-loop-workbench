"""实际路由的冷查询计划、跨角色金额及缓存回归。用 pytest -s 查看本机耗时。"""
import re
from time import perf_counter

import pytest
from sqlalchemy import event, insert

from test_effect_recheck import _make_db, _seed_ctx


@pytest.fixture
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    monkeypatch.setenv("REAL_SNAPSHOT_ENABLED", "false")
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("HERMES_AUTOMATION_ROOT", str(tmp_path / "automation"))
    engine, sessions = _make_db(tmp_path / "synthetic.db")
    try:
        with sessions() as db:
            ctx = _seed_ctx(db)
            db.commit()
            yield db, ctx
    finally:
        engine.dispose()


def _populate(db, ctx, shops=300):
    from app.models import (LossOrderDetail, OrderDailyMetric, ShipmentDailyMetric, User,
                            WorkItem, WorkItemEvent)

    outsider = User(login_name="synthetic-out", display_name="SYN-OUT", role="operator", password_hash="-")
    db.add(outsider)
    db.flush()
    owners = (ctx["op"], ctx["sup"], outsider)
    rows = [
        dict(shop_name=f"SYN-{i}", operator_name=owners[i % 3].display_name,
             supervisor_name=ctx["sup"].display_name if i % 3 != 2 else "SYN-OTHER",
             warehouse_type="海外仓" if i % 2 else "国内仓", unit_name="SYN", country="TH",
             platform="Shopee", goods_tier="纯小货", inventory_bucket="正常货盘")
        for i in range(shops)
    ]
    for day in range(1, 31):
        base = [dict(row, biz_date=f"2026-11-{day:02}") for row in rows]
        db.execute(insert(ShipmentDailyMetric), [
            dict(row, week_label="W", revenue_cny=day + 0.25, order_cnt=2, shipped_qty=3,
                 deadstock_profit_cny=day - 10, online_profit_cny=day - 11,
                 gross_profit_cny=day - 12, ad_fee_cny=1.25, marketing_fee_cny=1.5)
            for row in base])
        db.execute(insert(OrderDailyMetric), [
            dict(row, order_amount_cny=day + 0.5, order_cnt=3, revised_profit_cny=day - 5,
                 loss_order_cnt=1, loss_amount_cny=-0.25) for row in base])
        db.execute(insert(LossOrderDetail), [
            dict(row, order_id=f"SYN-{day}-{i}", sku="SYN", gross_profit_cny=-1.125)
            for i, row in enumerate(base)])
    db.execute(insert(WorkItem), [
        dict(batch_id=ctx["batch"].id, title="SYN", business_key=f"SYN-{i}",
             assignee_id=owners[i % 3].id, status=("pending", "submitted", "verified", "verified")[i % 4])
        for i in range(2400)])
    db.execute(insert(WorkItemEvent), [
        dict(work_item_id=i+1, actor_id=owners[i % 3].id, action="created")
        for i in range(2400)])
    db.commit()
    from app.database import optimize_sqlite_after_bulk_write
    optimize_sqlite_after_bulk_write(db.get_bind())


def _calls(db, user):
    from app.query_filters import DashboardFilters
    from app.routers.cockpit import cockpit_summary
    from app.routers.dashboard import dashboard_overview, dashboard_shops
    from app.routers.tasks import get_floating_todo_summary
    from app.services.cockpit_common import CockpitFilters

    return {
        "summary": lambda: cockpit_summary(None, "day", CockpitFilters(), user, db),
        "overview": lambda: dashboard_overview(DashboardFilters(), user, db),
        "floating": lambda: get_floating_todo_summary(user, db),
        "shops": lambda: dashboard_shops(DashboardFilters(), "all", "", user, db),
    }


def _measure(db, name, call):
    engine = db.get_bind()
    queries = []

    def capture(conn, cursor, sql, params, context, many):
        if sql.lstrip().startswith(("SELECT", "WITH")):
            queries.append((sql, params))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        start = perf_counter()
        result = call()
        elapsed = (perf_counter() - start) * 1000
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    plans = []
    for sql, params in queries:
        assert not re.search(r"NULLS (FIRST|LAST)|\bRETURNING\b|FILTER\s*\(", sql, re.I)
        plans.extend(row[-1] for row in db.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params))
    print(name, round(elapsed, 1), "ms", len(queries), "selects", plans)
    return result, plans, [q for q, _ in queries]


def test_hot_queries(database):
    from app.routers.cockpit import cockpit_summary
    from app.services.cockpit_common import CockpitFilters
    from app.services.response_cache import response_cache

    db, ctx = database
    _populate(db, ctx)
    for role, count in (("mgr", 300), ("sup", 200), ("op", 100)):
        user = ctx[role]
        calls = _calls(db, user)
        response_cache.clear()
        before_hits = response_cache.stats()["hits"]
        results = {name: _measure(db, name, call) for name, call in calls.items()}
        for name, (payload, plans, sql) in results.items():
            assert payload == calls[name]()
        orders = results["summary"][0]["orders"]["rows"][0]
        assert orders["order_amount_cny"]["value"] == 30.5 * count
        assert orders["loss_amount_cny"]["value"] == -0.25 * count
        assert orders["order_cnt"]["vs_prev"]["base"] == 3 * count
        ship = results["summary"][0]["shipments"]["rows"][0]
        assert ship["revenue_cny"]["vs_last_week"]["base"] == 23.25 * count
        assert ship["gross_profit_cny"]["value"] == 18 * count
        assert ship["ad_spend_cny"]["value"] == 1.25 * count
        week = cockpit_summary(None, "week", CockpitFilters(), user, db)
        assert week["orders"]["rows"][0]["order_amount_cny"]["vs_prev"]["base"] == 20.5 * count * 7
        assert week["shipments"]["rows"][1]["revenue_cny"]["value"] == 27.25 * count * 7 / 2
        kpis = results["overview"][0]["kpis"]
        assert kpis["revenue_cny"] == 27.25 * count * 7
        assert kpis["normal_loss_count"] == count * 7
        assert kpis["normal_loss_cny"] == kpis["total_loss_cny"] == 1.125 * count * 7
        shops = results["shops"][0]["items"]
        assert len(shops) == count
        assert all(row["revenue_cny"] == 27.25 * 7 and row["normal_loss_cny"] == 7.88 for row in shops)
        floating = results["floating"][0]
        assert floating["open_task_count"] == count * 4
        assert floating["my_todo_count"] == (0 if role == "mgr" else 200)
        assert floating["to_verify_count"] == {"mgr": 600, "sup": 200, "op": 0}[role]
        assert len(floating["open_tasks"]) == 40
        assert response_cache.stats()["hits"] == before_hits + 2
        assert any("COVERING INDEX ix_ship_scope_op_platform_sup" in p for p in results["summary"][1])
        assert any("SEARCH work_items USING INTEGER PRIMARY KEY" in p for p in results["floating"][1])
        assert len(floating["my_todo_tasks"]) == min(floating["my_todo_count"], 40)
        assert len(floating["to_verify_tasks"]) == min(floating["to_verify_count"], 40)
        assert all("verify" in item["allowed_actions"] for item in floating["to_verify_tasks"])
        assert floating["today_progress"]["remaining_today"] == floating["my_todo_count"]
        for name, table in (("summary", "order_daily_metrics"), ("summary", "shipment_daily_metrics"),
                            ("overview", "loss_order_details"), ("overview", "shipment_daily_metrics"),
                            ("shops", "shipment_daily_metrics"),
                            ("shops", "loss_order_details"), ("floating", "work_item_events")):
            plans = results[name][1]
            assert any(f"SEARCH {table} " in p for p in plans), plans
            assert not any(p.startswith(f"SCAN {table} ") and "COVERING INDEX" not in p for p in plans), plans
        for table in ("shipment_daily_metrics", "order_daily_metrics"):
            assert sum(f"FROM {table}" in q and "sum(" in q for q in results["summary"][2]) == 1
        assert sum("FROM loss_order_details" in q for q in results["overview"][2]) == 1


def test_shop_http_keeps_full_sortable_result(database):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.routers.dashboard import router
    from app.security import get_current_user

    db, ctx = database
    _populate(db, ctx, shops=24)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: ctx["mgr"]
    expected = _calls(db, ctx["mgr"])["shops"]()
    with TestClient(app) as client:
        response = client.get("/api/dashboard/shops?page=1&page_size=20")
    assert response.status_code == 200
    assert response.json() == expected
    assert len(expected["items"]) == expected["total"] == 24


def test_empty(database):
    db, ctx = database
    for role in ("op", "sup", "mgr"):
        calls = _calls(db, ctx[role])
        summary = calls["summary"]()
        assert summary["orders"]["rows"][0]["order_cnt"]["value"] is None
        assert summary["shipments"]["rows"][0]["revenue_cny"]["vs_prev"] is None
        assert calls["overview"]()["kpis"]["total_loss_cny"] == 0
        assert calls["floating"]()["open_task_count"] == 0
        assert calls["shops"]()["items"] == []


def test_overview_half_cent_before_and_after_index_upgrade(database):
    from app.database import init_db
    from app.models import ShipmentDailyMetric
    from app.services.response_cache import response_cache

    db, ctx = database
    engine = db.get_bind()
    # 仅回退临时合成库的新增索引，再通过正式升级路径重建。
    db.connection().exec_driver_sql("DROP INDEX ix_ship_scope_op_platform_sup")
    common = dict(biz_date="2026-11-30", week_label="W", operator_name=ctx["op"].display_name,
                  supervisor_name=ctx["sup"].display_name, country="TH", goods_tier="纯小货",
                  warehouse_type="海外仓", inventory_bucket="正常货盘", unit_name="SYN")
    db.execute(insert(ShipmentDailyMetric), [
        dict(common, shop_name=f"SYN-{platform}", platform=platform, revenue_cny=amount)
        for platform, amount in [("TikTok", 12.005), ("Lazada", 28.10), ("Shopee", 24.10)]
    ])
    db.commit()
    overview = _calls(db, ctx["op"])["overview"]
    for upgrade in (False, True):
        if upgrade:
            init_db(engine)
        # SQLite 可反向遍历没有显式排序的结果，稳定复现半分舍入漂移。
        for reverse in ("OFF", "ON"):
            db.connection().exec_driver_sql(f"PRAGMA reverse_unordered_selects={reverse}")
            response_cache.clear()
            payload = overview()
            tier = next(row for row in payload["goods_tier_buckets"] if row["tier"] == "纯小货")
            supervisor, = payload["supervisor_summary"]
            operator, = payload["team_leaderboard"]
            for row in (payload["kpis"], tier, supervisor, operator):
                assert row["revenue_cny"] == 64.21, (upgrade, reverse, row)
        db.connection().exec_driver_sql("PRAGMA reverse_unordered_selects=OFF")
        db.commit()


def test_unbound_operator_uses_stable_supervisor(database):
    from app.models import ShipmentDailyMetric

    db, ctx = database
    ctx["op"].supervisor_id = None
    db.execute(insert(ShipmentDailyMetric), [
        dict(biz_date="2026-11-30", week_label="W", operator_name=ctx["op"].display_name,
             supervisor_name=sup, country="TH", platform=platform, goods_tier="纯小货",
             warehouse_type="海外仓", inventory_bucket="正常货盘", unit_name="SYN", shop_name=sup)
        for sup, platform in [("SYN-Z", "Shopee"), ("SYN-A", "TikTok")]
    ])
    db.commit()
    options = _calls(db, ctx["op"])["summary"]()["meta"]["operator_options"]
    assert options == [{"name": ctx["op"].display_name, "supervisor_name": "SYN-A"}]
