"""推广前验收，全部使用隔离合成组织和临时数据库。"""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from test_admin_ops import SYNTH_PWD, _auth_headers, _build_env


@pytest.fixture
def rollout(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'guard.db').as_posix()}")
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    engine, sessions, client, ids = _build_env(tmp_path)
    try:
        yield sessions, client, ids
    finally:
        client.close()
        engine.dispose()


def test_initial_password_allows_business_and_rotates_sessions(rollout):
    from app.models import User

    sessions, client, ids = rollout
    with sessions() as db:
        db.get(User, ids["op1"]).must_change_password = True
        db.commit()
    prior = _auth_headers(client, "syn_op1")
    assert client.get("/api/auth/me").json()["user"]["must_change_password"]
    assert client.get("/api/portal/links").status_code == 200
    assert client.post("/api/auth/mark-guide-seen").status_code == 200
    with TestClient(client.app, base_url="https://testserver") as other:
        login = other.post("/api/auth/login?cookie_only=true", json={"login_name": "syn_op1", "password": SYNTH_PWD})
        assert login.status_code == 200
        assert login.json()["token"] is None
        cookie = login.headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
        change = other.post("/api/auth/change-password", json={
            "old_password": SYNTH_PWD, "new_password": "OnlyForTest_934",
        })
        assert change.status_code == 200
        assert "secure" in change.headers["set-cookie"].lower()
        assert other.get("/api/portal/links").status_code == 200
        assert not other.get("/api/auth/me").json()["user"]["must_change_password"]
        assert client.get("/api/auth/me", headers=prior).status_code == 401
        assert other.post("/api/auth/logout").status_code == 200
        assert other.get("/api/auth/me").status_code == 401


def test_rollout_window_team_and_empty_samples(rollout, monkeypatch):
    from app.models import User, WorkBatch, WorkItem
    from app.routers import admin

    sessions, client, ids = rollout
    now = datetime(2026, 12, 19, 18, 30)  # 北京 12 月 20 日，首日为 14 日
    first = datetime(2026, 12, 13, 16)
    monkeypatch.setattr(admin, "utcnow", lambda: now)
    with sessions() as db:
        db.get(User, ids["sup1"]).last_login_at = first - timedelta(seconds=1)
        db.get(User, ids["op1"]).last_login_at = first
        batch = WorkBatch(module_type="adhoc", title="合成试点", batch_date="2026-12-14")
        db.add(batch)
        db.flush()
        for i, (owner, created) in enumerate([
            ("op1", first - timedelta(seconds=1)), ("op1", first), ("op2", first),
        ]):
            db.add(WorkItem(batch_id=batch.id, title="合成", business_key=f"syn:{i}",
                            assignee_id=ids[owner], created_at=created,
                            deadline_at=now - timedelta(days=1), effect_status="improved"))
        db.commit()
    headers = _auth_headers(client, "syn_mgr")
    api = "/api/admin/rollout/metrics"
    all_time = client.get(api, headers=headers).json()
    assert all_time["total_task_count"] == 3
    assert all_time["effect_improved_count"] == 0
    params = {"period": "7d", "supervisor_id": ids["sup1"]}
    view = client.get(api, params=params, headers=headers).json()
    assert view["active_user_count"] == 2
    assert view["logged_in_count"] == 1 and view["login_rate_pct"] == 50
    assert view["total_task_count"] == view["overdue_count"] == 1
    assert view["effect_checked_count"] == 0 and view["effect_improved_rate_pct"] is None
    assert client.get(api, params={"period": "8d"}, headers=headers).status_code == 422
    assert client.get(api, params={"supervisor_id": ids["mgr"]}, headers=headers).status_code == 422
    assert client.get(api, params=params, headers=_auth_headers(client, "syn_op1")).status_code == 403


def test_unassigned_shipment_hint_is_read_only(rollout):
    from app.models import ShipmentDailyMetric, User

    sessions, client, ids = rollout
    with sessions() as db:
        op = db.get(User, ids["op1"])
        op.supervisor_id = None
        for day in ("2026-12-13", "2026-12-14"):
            db.add(ShipmentDailyMetric(scope_profile="F01", biz_date=day, week_label="2026-W50",
                platform="Shopee", country="TH", goods_tier="纯小货", warehouse_type="海外仓",
                inventory_bucket="正常货盘", unit_name="合成部", shop_name="SYN-SHOP",
                supervisor_name="合成主管甲", operator_name=op.display_name, order_cnt=1))
        db.commit()
    res = client.get("/api/admin/org/tree?unassigned_only=true", headers=_auth_headers(client, "syn_mgr"))
    assert res.status_code == 200
    assert len(res.json()["users"]) == 1
    row = res.json()["users"][0]
    assert row["shipment_hint"] == {"shop_count": 1, "last_date": "2026-12-14"}
    with sessions() as db:
        assert db.get(User, ids["op1"]).supervisor_id is None


@pytest.mark.parametrize("login", ["syn_mgr", "syn_hr"])
@pytest.mark.parametrize("action", ["supervisor", "deactivate"])
def test_admin_account_is_protected_on_org_actions(rollout, login, action):
    from app.models import User

    sessions, client, ids = rollout
    headers = _auth_headers(client, login)
    url = f"/api/admin/org/users/{ids['admin2']}/{action}"
    if action == "supervisor":
        response = client.patch(url, json={"supervisor_id": ids["sup1"]}, headers=headers)
    else:
        response = client.post(url, json={"employment_status": "resigned"}, headers=headers)
    assert response.status_code == 403
    with sessions() as db:
        target = db.get(User, ids["admin2"])
        assert target.employment_status == "active" and target.supervisor_id is None
