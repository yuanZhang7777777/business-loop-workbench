"""合成组织、快照与真实任务路由。"""
import json

import pytest
from sqlalchemy import select

from test_admin_ops import _auth_headers, _build_env


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'guard.db').as_posix()}")
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(tmp_path))
    engine, sessions, client, ids = _build_env(tmp_path)
    from app.routers import tasks
    from app.services import routine_todos as routine
    from app.time_utils import bj_today
    day = bj_today().isoformat()
    client.app.include_router(tasks.router)
    source = [{"operator_raw": "OP1_ERP_ALIAS", "status": state, "sku_row_key": "bg:syn"}
              for state in ("failed", "not_entered", "pending", "unknown")]
    source.append({"owner_user_id": ids["resigned"], "status": "failed"})
    row = {"owner_user_id": ids["op1"], "pending_orders": 2, "row_key": "unshipped:exc:syn"}
    shifts = [{"exception_owners": [row], "void_shops": [row, dict(row, pending_orders=0)],
               "shift_key": "am", "run_day": day}, {"void_shops": [row]}]
    latest = {"ship_date": day, "items": {"failed": [dict(row, row_key="shipped_reprice:2026-12-20:test:sku")], "auto_ok": [row]}}
    monkeypatch.setattr(routine, "get_big_goods_exec_snapshot", lambda: {
        "source_meta": {"status": "fresh", "generated_at": day}, "payload": {"exception_rows": source}})
    monkeypatch.setattr(routine, "get_unshipped_snapshot", lambda: {
        "source_meta": {"status": "fresh"}, "payload": {"shifts": shifts}})
    monkeypatch.setattr(routine, "get_shipped_loss_snapshot", lambda: {
        "source_meta": {"status": "fresh"}, "payload": {"latest_date": day, "by_date": {"old": {}, day: latest}}})
    try:
        yield sessions, client, ids, source
    finally:
        client.close()
        engine.dispose()


def test_daily_aggregation_quiet_idempotent_and_reversible(env, tmp_path):
    from app.models import WorkItem, NotificationLog
    from app.services.routine_todos import sync_daily_routine_todos
    from app.time_utils import bj_today

    sessions, client, ids, source = env
    _auth_headers(client, "syn_op1")
    path = "/api/tasks/floating-summary"
    first = client.get(path).json()
    assert first["today_progress"] == {"completed_today": 0, "total_today": 3, "remaining_today": 3}
    cards = first["my_todo_tasks"]
    assert len(cards) == 3
    assert {i["source_category"]: i["metrics"]["item_count"] for i in cards} == {
        "reprice_failed": 2, "unshipped_loss": 2, "loss_order": 1}
    for card in cards:
        assert card["can_quick_done"] and card["is_daily_routine"] and not card["can_undo"]
        assert card["business_key"] == f"auto_routine:{bj_today()}:{card['source_category']}:u{ids['op1']}"
        assert card["data_link"]["highlight"] and card["data_link"]["scene"]
    item = next(i for i in cards if i["source_category"] == "reprice_failed")
    source.append(source[0])
    (tmp_path / "big_goods_exec.json").touch()
    assert any("3 条" in i["title"] for i in client.get(path).json()["my_todo_tasks"])
    url = f"/api/tasks/items/{item['id']}"
    assert client.post(url + "/quick-done").json()["status"] == "verified"
    assert client.post(url + "/quick-done").status_code == 409
    source.append(source[0])
    with sessions() as db:
        assert sync_daily_routine_todos(db) == 0
        assert len(list(db.scalars(select(WorkItem)))) == 3
        assert "3 条" in db.get(WorkItem, item["id"]).title
        assert db.scalar(select(NotificationLog)) is None
    assert client.get("/api/tasks/review-stats").json()["kpis"]["total"] == 0
    assert client.get(path).json()["today_progress"]["completed_today"] == 1
    assert client.post(url + "/undo").json()["status"] == "pending"
    assert client.get(path).json()["today_progress"] == first["today_progress"]
    batch = client.post("/api/tasks/items/batch-action", json={
        "action": "quick_done", "item_ids": [i["id"] for i in cards]})
    assert len(batch.json()["updated_ids"]) == 3
    assert client.get(path).json()["today_progress"] == {"completed_today": 3, "total_today": 3, "remaining_today": 0}
    with sessions() as db:
        wi = db.get(WorkItem, item["id"])
        metrics = json.loads(wi.metrics_json)
        metrics["_quick_done"]["day"] = "2000-01-01"
        wi.metrics_json = json.dumps(metrics)
        db.commit()
    assert client.post(url + "/undo").status_code == 409


def test_batch_scope_and_review_guards(env):
    from app.models import WorkBatch, WorkItem, WorkItemEvent, NotificationLog

    sessions, client, ids, _ = env
    with sessions() as db:
        batch = WorkBatch(module_type="adhoc", title="合成批次", batch_date="2026-12-20")
        db.add(batch)
        db.flush()
        for i, (owner, sup, state) in enumerate([
            ("op1", "sup1", "pending"), ("op2", "sup2", "submitted"),
            ("sup1", "mgr", "submitted"), ("op1", "op1", "pending"),
        ], 1):
            db.add(WorkItem(id=i, batch_id=batch.id, item_type="adhoc_task" if i == 4 else "report_followup",
                            business_key=f"syn:{i}", title="合成测试", status=state,
                            assignee_id=ids[owner], supervisor_id=ids[sup]))
        db.commit()

    def act(action, *items):
        return client.post("/api/tasks/items/batch-action", json={"item_ids": list(items), "action": action}).json()

    url = "/api/tasks/items/1/"
    _auth_headers(client, "syn_op2")
    assert client.post(url + "quick-done").status_code == 403
    _auth_headers(client, "syn_op1")
    assert act("quick_done", 1, 1, 2, 4)["updated_ids"] == [1, 4]
    assert not act("verify", 1)["updated_ids"]
    with sessions() as db:
        assert db.get(WorkItem, 4).status == "verified"
        assert db.get(WorkItem, 1).status == "submitted"
        assert db.scalar(select(NotificationLog)) is not None
    assert client.post(url + "undo").json()["status"] == "pending"
    assert client.post(url + "quick-done").json()["status"] == "submitted"
    _auth_headers(client, "syn_sup1")
    assert client.post(url + "undo").status_code == 403
    result = act("verify", 1, 2, 3)
    assert result["updated_ids"] == [1] and len(result["skipped"]) == 2
    _auth_headers(client, "syn_op1")
    assert client.post(url + "undo").status_code == 409
    with sessions() as db:
        assert list(db.scalars(select(WorkItemEvent.action).where(WorkItemEvent.work_item_id == 1)
                               .order_by(WorkItemEvent.id))) == ["submitted", "undone", "submitted", "verified"]


@pytest.mark.parametrize("role", ["op1", "sup1", "mgr", "admin"])
def test_formal_assignee_never_verifies_own_work(env, role):
    from app.models import WorkBatch, WorkItem

    sessions, client, ids, _ = env
    with sessions() as db:
        batch = WorkBatch(module_type="dashboard_dispatch", title="合成批次", batch_date="2026-12-20")
        db.add(batch)
        db.flush()
        wi = WorkItem(batch_id=batch.id, item_type="report_followup", business_key="syn:formal", title="合成正式单",
                      assignee_id=ids[role], supervisor_id=ids[role], status="returned")
        db.add(wi)
        db.commit()
        item_id = wi.id
    _auth_headers(client, f"syn_{role}")
    url = f"/api/tasks/items/{item_id}/"
    assert client.post(url + "quick-done").json()["status"] == "submitted"
    summary = client.get("/api/tasks/floating-summary").json()
    card = next(i for i in summary["open_tasks"] if i["id"] == item_id)
    assert "verify" not in card["allowed_actions"] and card["can_undo"]
    assert client.post(url + "status", json={"status": "verified"}).status_code == 403
    result = client.post("/api/tasks/items/batch-action", json={"action": "verify", "item_ids": [item_id]}).json()
    assert not result["updated_ids"] and len(result["skipped"]) == 1
    assert client.post(url + "undo").json()["status"] == "returned"


def test_source_day_replay_outage_and_clear(env, monkeypatch):
    from datetime import timedelta
    from app.models import WorkItem
    from app.services import routine_todos as rt
    from app.time_utils import bj_today

    sessions, client, ids, _ = env
    today = bj_today()
    _auth_headers(client, "syn_op1")
    path = "/api/tasks/floating-summary"
    cards = client.get(path).json()["my_todo_tasks"]
    assert len(cards) == 3
    snapshots = [rt.get_big_goods_exec_snapshot(), rt.get_unshipped_snapshot(), rt.get_shipped_loss_snapshot()]
    for getter, snap in zip(("get_big_goods_exec_snapshot", "get_unshipped_snapshot", "get_shipped_loss_snapshot"), snapshots):
        snap["source_meta"]["status"] = "stale"
        monkeypatch.setattr(rt, getter, lambda s=snap: s)
    tomorrow = today + timedelta(days=1)
    monkeypatch.setattr(rt, "bj_today", lambda: tomorrow)
    assert client.get(path).json()["my_todo_count"] == 3
    s2, s3, a6 = snapshots
    s2["payload"]["exception_rows"] = []
    s3["payload"]["shifts"][0].update(exception_owners=[], void_shops=[])
    latest = a6["payload"]["by_date"][today.isoformat()]
    latest["items"]["failed"] = []
    with sessions() as db:
        for status in ("missing", "error"):
            for snap in snapshots:
                snap["source_meta"].update(status=status, generated_at=tomorrow.isoformat())
            assert rt.sync_daily_routine_todos(db) == 0
        assert client.get(path).json()["my_todo_count"] == 3
        for snap in snapshots:
            snap["source_meta"]["status"] = "fresh"
        s2["source_meta"]["generated_at"] = (today - timedelta(days=1)).isoformat()
        s3["payload"]["shifts"][0]["run_day"] = tomorrow.isoformat()
        latest["ship_date"] = tomorrow.isoformat()
        assert rt.sync_daily_routine_todos(db) == 2
        assert client.get(path).json()["my_todo_count"] == 1
        s2["source_meta"]["generated_at"] = tomorrow.isoformat()
        assert rt.sync_daily_routine_todos(db) == 1
        assert rt.sync_daily_routine_todos(db) == 0
        assert list(db.scalars(select(WorkItem.status))) == ["failed_archived"] * 3
        assert client.get(path).json()["today_progress"] == {
            "completed_today": 0, "remaining_today": 0, "total_today": 0}
        s2["source_meta"]["generated_at"] = today.isoformat()
        s2["payload"]["exception_rows"] = [{"owner_user_id": ids["op2"], "status": "failed"}]
        assert rt.sync_daily_routine_todos(db) == 0


def test_same_day_new_shift_clears_only_missing_owner_and_reuses_archived_card(env, monkeypatch):
    from app.models import WorkItem
    from app.services import routine_todos as rt
    from app.time_utils import bj_today

    sessions, _, ids, _ = env
    snap = rt.get_unshipped_snapshot()
    monkeypatch.setattr(rt, "get_unshipped_snapshot", lambda: snap)
    shift = snap["payload"]["shifts"][0]
    shift["generated_at"] = f"{bj_today()}T08:00:00+08:00"
    shift["void_shops"].append({"owner_user_id": ids["op2"], "pending_orders": 1})
    with sessions() as db:
        assert rt.sync_daily_routine_todos(db) == 4
        query = select(WorkItem).where(WorkItem.source_category == "unshipped_loss")
        by_user = {wi.assignee_id: wi for wi in db.scalars(query)}
        original_id = by_user[ids["op2"]].id
        row = shift["void_shops"].pop()
        shift["generated_at"] = f"{bj_today()}T10:00:00+08:00"
        assert rt.sync_daily_routine_todos(db) == 1
        assert by_user[ids["op1"]].status == "pending"
        assert by_user[ids["op2"]].status == "failed_archived"
        shift["void_shops"].append(row)
        shift["generated_at"] = f"{bj_today()}T09:00:00+08:00"
        assert rt.sync_daily_routine_todos(db) == 0
        shift["generated_at"] = f"{bj_today()}T11:00:00+08:00"
        assert rt.sync_daily_routine_todos(db) == 1
        assert db.get(WorkItem, original_id).status == "pending"
        assert len(list(db.scalars(query))) == 2


@pytest.mark.parametrize("handoff", [{"exception_orders": 1}, {"void_shops": 1}, {"void_orders": 1}, {}])
def test_nonzero_summary_without_details_preserves_pending_and_versions(env, monkeypatch, handoff):
    from app.models import WorkBatch, WorkItem
    from app.services import routine_todos as rt
    from app.time_utils import bj_today

    sessions, _, _, _ = env
    s2, s3, a6 = rt.get_big_goods_exec_snapshot(), rt.get_unshipped_snapshot(), rt.get_shipped_loss_snapshot()
    monkeypatch.setattr(rt, "get_big_goods_exec_snapshot", lambda: s2)
    monkeypatch.setattr(rt, "get_unshipped_snapshot", lambda: s3)
    monkeypatch.setattr(rt, "get_shipped_loss_snapshot", lambda: a6)
    with sessions() as db:
        assert rt.sync_daily_routine_todos(db) == 3
        versions = db.scalar(select(WorkBatch.summary_json))
        for snap in (s2, s3, a6):
            snap["source_meta"]["generated_at"] = f"{bj_today()}T13:00:00+08:00"
        s2["payload"].update(exception_rows=[], status_counts={"failed": 1, "not_entered": 1})
        s3["payload"]["shifts"][0].update(exception_owners=[], void_shops=[],
                                          routes=[{"key": "manual_handoff", "stats": handoff}],
                                          row_counts={} if handoff else {"exception_owners": 1})
        latest = a6["payload"]["by_date"][bj_today().isoformat()]
        latest.update(items={"failed": []}, workbook_summary={"failed_manual_count": 1})
        assert rt.sync_daily_routine_todos(db) == 0
        assert list(db.scalars(select(WorkItem.status))) == ["pending"] * 3
        assert db.scalar(select(WorkBatch.summary_json)) == versions


def test_first_empty_snapshot_blocks_older_replay(env, monkeypatch):
    from app.models import WorkBatch, WorkItem
    from app.services import routine_todos as rt

    sessions, client, _, source = env
    snap = rt.get_big_goods_exec_snapshot()
    monkeypatch.setattr(rt, "get_big_goods_exec_snapshot", lambda: snap)
    monkeypatch.setattr(rt, "get_unshipped_snapshot", lambda: {})
    monkeypatch.setattr(rt, "get_shipped_loss_snapshot", lambda: {})
    snap["source_meta"]["generated_at"] = "2026-12-21"
    snap["payload"]["exception_rows"] = []
    with sessions() as db:
        assert rt.sync_daily_routine_todos(db) == 0
        snap["source_meta"].update(status="stale", generated_at="2026-12-20")
        snap["payload"]["exception_rows"] = source
        assert rt.sync_daily_routine_todos(db) == 0
        assert db.scalar(select(WorkItem)) is None
        versions = json.loads(db.scalar(select(WorkBatch.summary_json)))["source_versions"]
        assert versions["reprice_failed"][0] == "2026-12-21"
    _auth_headers(client, "syn_op1")
    assert client.get("/api/tasks/floating-summary").json()["today_progress"]["remaining_today"] == 0
