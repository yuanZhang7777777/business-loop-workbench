"""试点待办、组织、派单权限回归；只使用隔离 SQLite 与合成账号。"""
import sqlite3
from datetime import datetime

import pytest
from sqlalchemy import func, select

from test_admin_ops import _auth_headers
from test_effect_recheck import _add_pallet
from test_todo_upgrades import env


@pytest.fixture()
def pilot(env, monkeypatch):
    from app.routers import dashboard
    from app.services import routine_todos as rt

    sessions, client, ids, _ = env
    client.app.include_router(dashboard.router)
    snap = {"source_meta": {"status": "fresh", "generated_at": "2026-12-23"},
            "payload": {"exception_rows": [{"owner_user_id": ids["op1"], "status": "failed"}]}}
    monkeypatch.setattr(rt, "get_big_goods_exec_snapshot", lambda: snap)
    monkeypatch.setattr(rt, "get_unshipped_snapshot", lambda: {})
    monkeypatch.setattr(rt, "get_shipped_loss_snapshot", lambda: {})
    return sessions, client, ids, snap


def _task(db, ids, **kw):
    from app.models import WorkBatch, WorkItem

    batch = WorkBatch(module_type="adhoc", batch_date="2026-12-23", title="合成批次")
    db.add(batch)
    db.flush()
    item = WorkItem(**{"batch_id": batch.id, "title": "正式整改测试", "business_key": "syn:manual",
                       "assignee_id": ids["op1"], "supervisor_id": ids["sup1"],
                       "original_assignee_name": "合成运营甲", **kw})
    db.add(item)
    db.flush()
    return item


def test_rollover_repairs_same_version_and_protects_unmatched(pilot):
    from app.models import WorkItem, WorkItemEvent
    from app.services import routine_todos as rt

    sessions, client, ids, snap = pilot
    _auth_headers(client, "syn_op1")
    with sessions() as db:
        rows = snap["payload"]["exception_rows"]
        rows.append(dict(rows[0], owner_user_id=ids["op2"]))
        assert rt.sync_daily_routine_todos(db) == 2
        old, other = db.scalars(select(WorkItem).order_by(WorkItem.id)).all()
        old.metrics_json = "{}"  # 旧卡仅有 business_key
        formal = _task(db, ids, source_category="reprice_failed")
        private = _task(db, ids, item_type="adhoc_task", source_category="reprice_failed")
        db.commit()
        rows[1] = {"status": "failed", "operator_raw": "SYN-UNKNOWN"}
        snap["source_meta"]["generated_at"] = "2026-12-24"
        assert rt.sync_daily_routine_todos(db) == 2
        assert old.status == "failed_archived" and old.resolved_at and "2026-12-24" in old.note
        assert "清零" not in old.note and other.status == formal.status == private.status == "pending"
        old.status, old.note, old.resolved_at = "pending", "", None
        db.commit()
        assert rt.sync_daily_routine_todos(db) == 1
        events = select(func.count()).select_from(WorkItemEvent)
        assert db.scalar(events) == 2
        assert rt.sync_daily_routine_todos(db) == 0 and db.scalar(events) == 2
        snap["source_meta"]["generated_at"] = "2026-12-23"
        assert rt.sync_daily_routine_todos(db) == 0
    assert client.get("/api/tasks/review-stats").json()["kpis"]["total"] == 2


def test_direct_list_rolls_and_cannot_undo_replaced_day(pilot):
    from app.models import WorkItem
    from app.services import routine_todos as rt

    sessions, client, ids, snap = pilot
    _auth_headers(client, "syn_op1")
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        old = db.scalar(select(WorkItem.id))
    url = f"/api/tasks/items/{old}"
    assert client.post(url + "/quick-done").status_code == 200
    snap["source_meta"]["generated_at"] = "2026-12-24"
    listing = client.get("/api/tasks/items?status_filter=open").json()["items"]
    assert [x["metrics"]["routine_date"] for x in listing] == ["2026-12-24"]
    assert "今日" not in listing[0]["title"]
    assert client.post(url + "/undo").status_code == 409
    assert not next(w for w in client.get("/api/tasks/items").json()["items"] if w["id"] == old)["can_undo"]
    assert client.get("/api/tasks/floating-summary").json()["my_todo_count"] == 1


def test_missing_owner_id_does_not_prove_clearance(pilot):
    from app.models import WorkItem
    from app.services import routine_todos as rt

    sessions, _, _, snap = pilot
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        snap["source_meta"]["generated_at"] = "2026-12-24"
        snap["payload"]["exception_rows"][0]["owner_user_id"] = 9999
        assert rt.sync_daily_routine_todos(db) == 0
        assert db.scalar(select(WorkItem.status)) == "pending"


def test_digest_with_unavailable_snapshot_does_not_resend_older_duplicate(pilot):
    from app.models import NotificationLog, WorkItem
    from app.services import routine_todos as rt
    from app.services.dingtalk_ops import enqueue_daily_digest

    sessions, _, ids, snap = pilot
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        previous = db.scalar(select(WorkItem))
        _task(db, ids, item_type="daily_routine", source_category=previous.source_category,
              business_key=f"auto_routine:2026-12-24:reprice_failed:u{ids['op1']}")
        db.commit()
        snap["source_meta"]["status"] = "missing"
        enqueue_daily_digest(db, force=True, dry_run=True)
        content = db.scalar(select(NotificationLog.content))
        assert content.count("#/tasks/") == 1 and "数据 2026-12-24" in content
        assert previous.status == "pending"


def test_undo_after_new_empty_day(pilot):
    from app.services import routine_todos as rt

    sessions, client, _, snap = pilot
    _auth_headers(client, "syn_op1")
    old = client.get("/api/tasks/floating-summary").json()["my_todo_tasks"][0]["id"]
    url = f"/api/tasks/items/{old}"
    assert client.post(url + "/quick-done").status_code == 200
    snap["source_meta"]["generated_at"] = "2026-12-24"
    snap["payload"]["exception_rows"].clear()
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
    assert client.post(url + "/undo").status_code == 409


def test_digest_rolls_before_grouping_and_keeps_daily_guard(pilot, monkeypatch):
    from app.models import NotificationLog, WorkItem
    from app.services import routine_todos as rt
    from app.services.dingtalk_ops import enqueue_daily_digest

    sessions, _, ids, snap = pilot
    monkeypatch.setenv("DINGTALK_TEST_ALLOWLIST", "")
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        old = db.scalar(select(WorkItem.id))
        _task(db, ids)
        db.commit()
        snap["source_meta"]["generated_at"] = "2026-12-24"
        assert enqueue_daily_digest(db, force=True, dry_run=True)["enqueued"] == 1
        msg = db.scalar(select(NotificationLog))
        assert msg.dry_run and "正式整改" in msg.content and "每日自动" in msg.content
        assert "2026-12-24" in msg.content and f"#/tasks/{old}" not in msg.content
        assert enqueue_daily_digest(db, force=True, dry_run=True)["skipped_existing"] == 1


@pytest.mark.parametrize("path,body", [
    ("/api/tasks/quick-create", {"title": "合成快派"}),
    ("/api/tasks/paste-split", {"raw_text": "OP1_ERP_ALIAS,SYN-STORE,SYN-SKU,整改测试"}),
    ("/api/dashboard/dispatch", {"targets": [{"assignee_name": "合成运营甲", "title": "合成看板"}]}),
])
def test_deadline_defaults(pilot, monkeypatch, path, body):
    from app.models import WorkItem
    from app.routers import dashboard, tasks
    from app.time_utils import bj_deadline_end_of_day

    sessions, client, _, _ = pilot
    _auth_headers(client, "syn_mgr")
    now = datetime(2026, 12, 23, 18)
    monkeypatch.setattr(tasks, "utcnow", lambda: now)
    monkeypatch.setattr(dashboard, "utcnow", lambda: now)
    for params, day in [({}, 25), ({"deadline_days": 2}, 26)]:
        res = client.post(path, json={**body, **params})
        assert res.status_code == 200, res.text
        with sessions() as db:
            assert db.scalar(select(WorkItem.deadline_at).order_by(WorkItem.id.desc())) == datetime(2026, 12, day, 15, 59)
    assert client.post(path, json={**body, "deadline_days": 0}).status_code == 422
    assert bj_deadline_end_of_day(base_utc=now) == datetime(2026, 12, 25, 15, 59)
    assert tasks.CreateExtensionRequest(work_item_id=1, reason="合成延期").extra_days == 2


@pytest.mark.parametrize("path,payload", [
    ("/api/tasks/quick-create", {"title": "  字 "}),
    ("/api/dashboard/dispatch", {"targets": [{"assignee_name": "合成运营甲", "title": "    "}]}),
    ("/api/tasks/extensions", {"work_item_id": 1, "reason": "   "}),
])
def test_strip_before_length(pilot, path, payload):
    _, client, _, _ = pilot
    _auth_headers(client, "syn_mgr")
    assert client.post(path, json=payload).status_code == 422


def test_offboard_keeps_history_and_archives_daily(pilot):
    from app.models import User, WorkItem, WorkItemEvent
    from app.scope import resolve_data_scope
    from app.services import routine_todos as rt

    sessions, client, ids, _ = pilot
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        formal = _task(db, ids)
        db.commit()
    _auth_headers(client, "syn_mgr")
    result = client.post(f"/api/admin/org/users/{ids['op1']}/deactivate", json={"handover_to_user_id": ids["op2"]})
    assert result.json()["handed_over_tasks"] == 1
    with sessions() as db:
        task = db.get(WorkItem, formal.id)
        assert task.assignee_id == ids["op2"] and task.original_assignee_name == "合成运营甲"
        assert task.supervisor_id == ids["sup2"]
        daily = db.scalar(select(WorkItem).where(WorkItem.item_type == "daily_routine"))
        assert daily.status == "failed_archived" and daily.assignee_id == ids["op1"] and daily.resolved_at
        assert {e.work_item_id for e in db.scalars(select(WorkItemEvent))} == {formal.id, daily.id}
        scope = resolve_data_scope(db, db.get(User, ids["sup1"]))
        assert (scope.subordinate_count, scope.visible_user_count) == (0, 1)
        assert "合成运营甲" in scope.display_names and ids["op1"] in scope.user_ids
    _auth_headers(client, "syn_sup1")
    assert client.get("/api/tasks/items?status_filter=open").json()["items"] == []
    assert client.get("/api/tasks/floating-summary").json()["open_task_count"] == 0
    _auth_headers(client, "syn_sup2")
    assert client.get("/api/tasks/floating-summary").json()["open_task_count"] == 1


def test_daily_only_offboard_requires_no_receiver(pilot):
    from app.models import WorkItem
    from app.services import routine_todos as rt

    sessions, client, ids, _ = pilot
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
    _auth_headers(client, "syn_mgr")
    result = client.post(f"/api/admin/org/users/{ids['op1']}/deactivate", json={})
    assert result.status_code == 200 and result.json()["handed_over_tasks"] == 0
    with sessions() as db:
        assert db.scalar(select(WorkItem.status)) == "failed_archived"
        assert rt.sync_daily_routine_todos(db) == 0


@pytest.mark.parametrize("receiver", ["op1", "op2", "sup2"])
def test_offboard_rejects_unqualified_receiver_or_descendant(pilot, receiver):
    from app.models import User

    sessions, client, ids, _ = pilot
    with sessions() as db:
        db.get(User, ids["sup2"]).supervisor_id = ids["sup1"]
        db.commit()
    _auth_headers(client, "syn_mgr")
    url = f"/api/admin/org/users/{ids['sup1']}"
    tree = client.get("/api/admin/org/tree").json()
    assert next(x for x in tree["users"] if x["id"] == ids["sup1"])["requires_management_handover"]
    assert client.post(url + "/deactivate", json={"handover_to_user_id": ids[receiver]}).status_code == 400
    assert client.patch(url + "/supervisor", json={"supervisor_id": ids[receiver]}).status_code == 400
    assert client.patch(url, json={"supervisor_id": ids[receiver]}).status_code == 400


def test_only_designated_approver_or_manager_can_decide(pilot):
    from app.models import User

    sessions, client, ids, _ = pilot
    with sessions() as db:
        db.get(User, ids["sup1"]).supervisor_id = ids["sup2"]
        item = _task(db, ids)
        db.commit()
    _auth_headers(client, "syn_op1")
    ext = client.post("/api/tasks/extensions", json={"work_item_id": item.id, "reason": "合成事由"}).json()
    _auth_headers(client, "syn_sup2")
    assert not client.get("/api/tasks/items").json()["extensions"][0]["can_decide"]
    url = f"/api/tasks/extensions/{ext['id']}/decide"
    assert client.post(url, json={"decision": "approved"}).status_code == 403
    _auth_headers(client, "syn_sup1")
    assert client.post(url, json={"decision": "approved"}).status_code == 200


def test_offboard_blocks_self_approval_and_transfers_management(pilot):
    from app.models import ExtensionRequest, User, WorkItem

    sessions, client, ids, _ = pilot
    with sessions() as db:
        item = _task(db, ids)
        ex = ExtensionRequest(work_item_id=item.id, applicant_id=ids["sup2"], approver_id=ids["sup1"],
                              reason="合成事由", new_deadline_at=datetime(2026, 12, 25))
        db.add(ex)
        db.commit()
    _auth_headers(client, "syn_admin")
    url = f"/api/admin/org/users/{ids['sup1']}/deactivate"
    assert client.post(url, json={"handover_to_user_id": ids["sup2"]}).status_code == 400
    assert client.post(url, json={"handover_to_user_id": ids["mgr"]}).status_code == 200
    with sessions() as db:
        assert db.get(ExtensionRequest, ex.id).approver_id == ids["mgr"]
        assert db.get(WorkItem, item.id).supervisor_id == ids["mgr"]
        assert db.get(User, ids["op1"]).supervisor_id == ids["mgr"]


@pytest.mark.parametrize("kind", ["sku_record_id", "loss_order_id"])
def test_dispatch_rejects_reused_or_out_of_scope_ids(pilot, kind):
    from app.models import LossOrderDetail, WorkItem

    sessions, client, ids, _ = pilot
    with sessions() as db:
        attrs = dict(shop_name="SYN-T", sku="SYN-K", country="TH", platform="Shopee")
        if kind == "sku_record_id":
            rec = _add_pallet(db, **attrs, operator_name="合成运营乙")
        else:
            rec = LossOrderDetail(**attrs, operator_name="合成运营乙", supervisor_name="合成主管乙",
                                  goods_tier="纯小货", inventory_bucket="正常货盘", order_id="SYN-ORDER", biz_date="2026-12-24")
            db.add(rec)
        db.commit()
        target = {**attrs, kind: rec.id, "title": "合成关联", "assignee_name": "合成运营甲",
                  "highlight_key": "SYN-ORDER" if kind == "loss_order_id" else "SYN-K",
                  "source_category": "loss_order" if kind == "loss_order_id" else "inventory_alert"}

    def send(**changes):
        return client.post("/api/dashboard/dispatch", json={"targets": [{**target, **changes}]})

    _auth_headers(client, "syn_op1")
    assert send().status_code == 409
    _auth_headers(client, "syn_mgr")
    assert send(**{kind: 999}).status_code == 409
    for key in ("sku", "country", "shop_name", "platform"):
        assert send(**{key: "SYN-WRONG"}).status_code == 409
    if kind == "loss_order_id":
        assert send(highlight_key="SYN-WRONG").status_code == 409
    result = send(assignee_name="合成运营乙").json()
    assert result["created_count"] == 1
    assert send(ref_key="different").status_code == 409
    with sessions() as db:
        assert db.get(type(rec), rec.id).dispatched_item_id == result["item_ids"][0]
        assert db.scalar(select(func.count()).select_from(WorkItem)) == 1


def test_events_under_sqlite_999_and_real_floating_count(pilot):
    from app.models import WorkItem, WorkItemEvent
    from app.routers import tasks

    sessions, client, ids, snap = pilot
    snap["payload"]["exception_rows"].clear()
    with sessions() as db:
        first = _task(db, ids)
        db.add_all(WorkItem(batch_id=first.batch_id, title="合成大批量", business_key=f"syn:{i}",
                            assignee_id=ids["op1"]) for i in range(1000))
        db.flush()
        db.add(WorkItemEvent(work_item_id=1001, action="created", actor_name="合成", note="末行"))
        db.commit()
        conn = db.connection().connection.driver_connection
        orig = conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
        try:
            assert tasks._load_events_map(db, list(range(1, 1002)))[1001][0]["note"] == "末行"
        finally:
            conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, orig)
    _auth_headers(client, "syn_op1")
    summary = client.get("/api/tasks/floating-summary").json()
    assert summary["my_todo_count"] == 1001 and len(summary["my_todo_tasks"]) == 40
    assert summary["truncated"]
