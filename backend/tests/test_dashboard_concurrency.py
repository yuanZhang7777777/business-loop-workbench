"""独立合成库。覆盖真实 HTTP 鉴权、实际 UPDATE 查询计划与并发热读。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier, Lock
from time import sleep
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event

from test_effect_recheck import _make_db, _seed_ctx, _add_pallet
from test_query_performance import _populate


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    from app.services.response_cache import response_cache

    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(tmp_path / "snap"))
    engine, sessions = _make_db(tmp_path / "dashboard.db")
    try:
        with sessions() as db:
            ctx = _seed_ctx(db)
            db.commit()
            yield db, ctx, sessions
    finally:
        response_cache.clear()
        engine.dispose()


def test_token_throttle_and_immediate_revocation(sandbox, monkeypatch):
    from app import security
    from app.database import get_db
    from app.models import SessionToken
    from app.routers import auth

    db, ctx, sessions = sandbox
    now = security.utcnow()
    monkeypatch.setattr(security, "utcnow", lambda: now)
    token = SessionToken(user_id=ctx["op"].id, token_hash=security.hash_secret("synthetic"),
                         last_seen_at=now - timedelta(seconds=301), expires_at=now + timedelta(days=1))
    db.add(token)
    db.commit()
    app = FastAPI()
    app.include_router(auth.router)

    def session():
        with sessions() as current:
            yield current

    app.dependency_overrides[get_db] = session
    updates = []

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def capture(conn, cursor, sql, params, context, many):
        if sql.startswith("UPDATE session_tokens SET last_seen_at"):
            updates.append(sql)

    with TestClient(app, headers={"Authorization": "Bearer synthetic"}) as client:
        for _ in range(10):
            now += timedelta(seconds=1)
            assert client.get("/api/auth/me").status_code == 200
        assert len(updates) == 1
        now += timedelta(seconds=301)
        assert client.get("/api/auth/me").status_code == 200
        assert len(updates) == 2
        for state in ("handover", "resigned", "transferred_out", "disabled"):
            ctx["op"].employment_status = state
            db.commit()
            assert client.get("/api/auth/me").status_code == 401
        assert client.post("/api/auth/login", json={
            "login_name": ctx["op"].login_name, "password": "SynthPass123",
        }).status_code == 401
        ctx["op"].employment_status = "active"
        token.expires_at = now
        db.commit()
        assert client.get("/api/auth/me").status_code == 401
        token.expires_at = now + timedelta(days=1)
        db.commit()
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").status_code == 401
        assert len(updates) == 2


def test_release_uses_partial_indexes(sandbox):
    from app.database import init_db
    from app.services.task_closure import release_closed_task

    db, _, _ = sandbox
    init_db(db.get_bind())
    plans = {}

    @event.listens_for(db.get_bind(), "before_cursor_execute")
    def capture(conn, cursor, sql, params, context, many):
        if sql.startswith(("UPDATE sku_pallet_records ", "UPDATE loss_order_details ")):
            plans[sql.split()[1]] = [r[-1] for r in cursor.execute("EXPLAIN QUERY PLAN " + sql, params)]

    release_closed_task(db, 42)
    print(plans)
    for table, index in (("sku_pallet_records", "ix_sku_dispatched"), ("loss_order_details", "ix_loss_dispatched")):
        assert any(f"SEARCH {table} USING INDEX {index} (dispatched_item_id=?)" in plan.replace("COVERING ", "")
                   for plan in plans[table])
        assert not any("SCAN" in plan for plan in plans[table])
        ddl = db.connection().exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql LIKE '%dispatched_item_id%'",
            (table,),
        ).scalar_one()
        assert "WHERE dispatched_item_id IS NOT NULL" in ddl


def test_task_overlay_keeps_three_role_aggregates_hot(sandbox):
    from app.query_filters import DashboardFilters
    from app.routers import dashboard, tasks
    from app.services.response_cache import get_data_version, get_task_version, invalidate_all

    db, ctx, _ = sandbox
    _populate(db, ctx, shops=9)
    row = _add_pallet(db, "SYN-SKU", shop_name="SYN-0")
    db.commit()
    filters = DashboardFilters()
    version = get_data_version(db)

    def check(active):
        for role, count in (("mgr", 9), ("sup", 6), ("op", 3)):
            user = ctx[role]
            assert dashboard.dashboard_overview(filters, user, db)["kpis"]["order_cnt"] == count * 14
            shops = dashboard.dashboard_shops(filters, "all", "", user, db)
            assert shops["total"] == count
            shop = next(r for r in shops["items"] if r["shop_name"] == "SYN-0")
            assert shop["active_task_id"] == active
            assert shop["active_task_status"] == ("pending" if active else None)
            skus = dashboard.dashboard_skus(filters, "all", "", "stock_value", 1, 20, user, db)
            assert skus["items"][0]["dispatched_item_id"] == active
        assert get_data_version(db) == version

    check(None)
    with patch.object(dashboard, "overview_order_losses", wraps=dashboard.overview_order_losses) as overview, \
            patch.object(dashboard, "_build_shop_summary", wraps=dashboard._build_shop_summary) as shops:
        before = get_task_version()
        payload = dashboard.BatchDispatchRequest(targets=[dashboard.DispatchTarget(
            assignee_name=ctx["op"].display_name, title="合成任务", source_category="inventory_alert",
            shop_name=row.shop_name, country=row.country, sku=row.sku, sku_record_id=row.id)])
        item_id, = dashboard.dispatch_from_dashboard(payload, ctx["op"], db)["item_ids"]
        assert get_task_version() > before
        check(item_id)
        before = get_task_version()
        assert tasks.quick_done(item_id, user=ctx["op"], db=db)["status"] == "verified"
        assert get_task_version() > before
        check(None)
        assert tasks.undo(item_id, ctx["op"], db)["status"] == "pending"
        check(item_id)
        assert overview.call_count == shops.call_count == 0
        invalidate_all()
        dashboard.dashboard_overview(filters, ctx["mgr"], db)
        dashboard.dashboard_shops(filters, "all", "", ctx["mgr"], db)
        assert overview.call_count == shops.call_count == 1


@pytest.mark.parametrize("fail", [False, True])
def test_single_flight_overview(sandbox, monkeypatch, fail):
    from app.models import User
    from app.query_filters import DashboardFilters
    from app.routers import dashboard

    db, ctx, sessions = sandbox
    _populate(db, ctx, shops=6)
    owner = ctx["op"].id
    start = Barrier(10)
    original = dashboard.overview_order_losses
    calls, lock = [], Lock()

    def measure(*args, **kwargs):
        with lock:
            calls.append(1)
        sleep(0.2)
        if fail:
            raise RuntimeError("synthetic failure")
        return original(*args, **kwargs)

    def request(_):
        with sessions() as current:
            user = current.get(User, owner)
            start.wait(timeout=10)
            return dashboard.dashboard_overview(DashboardFilters(), user, current)

    monkeypatch.setattr(dashboard, "overview_order_losses", measure)
    with ThreadPoolExecutor(max_workers=10) as pool:
        jobs = [pool.submit(request, i) for i in range(10)]
        for job in jobs:
            if fail:
                with pytest.raises(RuntimeError, match="synthetic failure"):
                    job.result(timeout=10)
            else:
                result = job.result(timeout=10)
                assert result["kpis"].pop("order_cnt") == 28
    assert len(calls) == 1
    monkeypatch.setattr(dashboard, "overview_order_losses", original)
    assert dashboard.dashboard_overview(DashboardFilters(), ctx["op"], db)["kpis"]["order_cnt"] == 28
