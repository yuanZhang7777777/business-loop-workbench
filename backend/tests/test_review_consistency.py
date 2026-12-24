"""合成会话复现组织、待办、看板跨事务边界。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from test_admin_ops import _auth_headers
from test_dashboard_losses import losses
from test_effect_recheck import _add_item, _add_pallet
from test_pilot_effects import _dispatch, _ship, ledger
from test_pilot_hardening import _task, pilot
from test_todo_upgrades import env


def test_c01_concurrent_supervisor_cycle(pilot):
    from app.models import User
    from app.routers.admin import update_user_supervisor, UpdateSupervisorRequest

    sessions, _, ids, _ = pilot
    barrier = Barrier(2)

    def change(pair):
        with sessions() as db:
            users = {u.id: u for u in db.scalars(select(User))}
            barrier.wait(timeout=5)
            try:
                update_user_supervisor(ids[pair[0]], UpdateSupervisorRequest(supervisor_id=ids[pair[1]]),
                                       users[ids["mgr"]], db)
                return 200
            except HTTPException as exc:
                return exc.status_code

    with ThreadPoolExecutor(2) as pool:
        codes = list(pool.map(change, [("sup1", "sup2"), ("sup2", "sup1")]))
    with sessions() as db:
        assert not (db.get(User, ids["sup1"]).supervisor_id == ids["sup2"]
                    and db.get(User, ids["sup2"]).supervisor_id == ids["sup1"])
    assert sorted(codes) == [200, 400]


@pytest.mark.parametrize("entry", ["quick", "dashboard", "paste"])
def test_c01_dispatch_rechecks_after_parallel_offboarding(pilot, entry):
    from app.models import User, WorkItem
    from app.routers.admin import deactivate_user, DeactivateUserRequest
    from app.routers.dashboard import BatchDispatchRequest, dispatch_from_dashboard
    from app.routers import tasks

    sessions, _, ids, _ = pilot

    def leave():
        with sessions() as db:
            deactivate_user(ids["op1"], DeactivateUserRequest(), db.get(User, ids["mgr"]), db)

    with sessions() as db, ThreadPoolExecutor(1) as pool:
        actor, op = (db.get(User, ids[key]) for key in ("mgr", "op1"))
        target = dict(title="合成争用", assignee_name=op.display_name, source_category="risk_alert")
        pool.submit(leave).result(timeout=5)
        try:
            if entry == "quick":
                tasks.quick_create_task(tasks.QuickCreateTaskRequest(**target), actor, db)
            elif entry == "paste":
                tasks.paste_split_tasks(tasks.PasteSplitRequest(raw_text=op.display_name), actor, db)
            else:
                dispatch_from_dashboard(BatchDispatchRequest(targets=[target]), actor, db)
        except HTTPException as exc:
            assert exc.status_code in (400, 409)
        assert db.scalar(select(WorkItem.id).where(WorkItem.assignee_id == ids["op1"])) is None


@pytest.mark.parametrize("url_suffix", ["", "/supervisor"])
def test_c01_cannot_reparent_a_departed_target(pilot, url_suffix):
    _, client, ids, _ = pilot
    _auth_headers(client, "syn_mgr")
    result = client.patch(f"/api/admin/org/users/{ids['resigned']}{url_suffix}", json={"supervisor_id": ids["sup1"]})
    assert result.status_code == 400


@pytest.mark.parametrize("legacy", [False, True])
def test_c02_current_assignee_never_approves(pilot, legacy):
    from app.models import ExtensionRequest

    sessions, client, ids, _ = pilot
    with sessions() as db:
        wi = _task(db, ids)
        ex = ExtensionRequest(work_item_id=wi.id, applicant_id=ids["op1"], approver_id=ids["sup1"],
                              reason="合成延期", new_deadline_at=datetime(2026, 12, 26))
        db.add(ex)
        if legacy:
            wi.assignee_id = ids["sup1"]
        db.commit()
    if not legacy:
        _auth_headers(client, "syn_mgr")
        res = client.post(f"/api/admin/org/users/{ids['op1']}/deactivate", json={"handover_to_user_id": ids["sup1"]})
        assert res.status_code == 200
        with sessions() as db:
            assert db.get(ExtensionRequest, ex.id).approver_id != ids["sup1"]
    _auth_headers(client, "syn_sup1")
    assert not client.get("/api/tasks/items").json()["extensions"][0]["can_decide"]
    assert client.get("/api/tasks/floating-summary").json()["pending_extension_count"] == 0
    url = f"/api/tasks/extensions/{ex.id}/decide"
    assert client.post(url, json={"decision": "approved"}).status_code == 403
    if not legacy:
        _auth_headers(client, "syn_mgr")
        assert client.post(url, json={"decision": "approved"}).status_code == 200


def test_c03_reused_primary_keys_do_not_restore_other_owners(ledger):
    from app.models import LossOrderDetail
    from app.services.task_actions import single_action

    db, ctx = ledger
    wi = _add_item(db, ctx, item_type="adhoc_task", supervisor_id=ctx["op"].id)
    pallet = _add_pallet(db, "SYN-SKU", dispatched_item_id=wi.id)
    loss = LossOrderDetail(biz_date="2026-12-10", order_id="SYN-OLD", country="TH", platform="Shopee",
                           goods_tier="纯小货", inventory_bucket="正常货盘", shop_name=wi.shop_name,
                           supervisor_name="主管甲", operator_name="运营甲", sku=pallet.sku, dispatched_item_id=wi.id)
    db.add(loss)
    db.commit()
    single_action(db, ctx["op"], wi.id, "quick_done")
    pallet.operator_name, loss.order_id = "运营乙", "SYN-OTHER"
    db.commit()
    single_action(db, ctx["op"], wi.id, "undo")
    db.expire_all()
    assert pallet.dispatched_item_id is None and loss.dispatched_item_id is None


@pytest.mark.parametrize("when", ["before_close", "after_close", "unchanged"])
def test_c03_original_dispatch_identity_and_sync_revision(ledger, when):
    from app.models import SystemSetting
    from app.routers.dashboard import BatchDispatchRequest, dispatch_from_dashboard
    from app.services.task_actions import single_action

    db, ctx = ledger
    rec = _add_pallet(db, "SYN-K")
    db.commit()
    target = dict(sku=rec.sku, sku_record_id=rec.id, shop_name=rec.shop_name, country=rec.country,
                  assignee_name=rec.operator_name, title="合成自查", source_category="inventory_alert")
    item_id = dispatch_from_dashboard(BatchDispatchRequest(targets=[target]), ctx["op"], db)["item_ids"][0]
    if when == "before_close":
        rec.operator_name = "运营乙"
        db.commit()
    single_action(db, ctx["op"], item_id, "quick_done")
    if when == "after_close":
        db.merge(SystemSetting(key="warehouse_sync_status", updated_at=datetime(2026, 12, 24)))
        db.commit()
    single_action(db, ctx["op"], item_id, "undo")
    db.expire_all()
    assert rec.dispatched_item_id == (item_id if when == "unchanged" else None)


@pytest.mark.parametrize("extra", [{}, {"record_owner": ""}, {"record_owner": "运营乙"}])
def test_c04_explicit_reassignment_required(ledger, extra):
    db, ctx = ledger
    rec = _add_pallet(db, "SYN-K", operator_name="运营乙")
    db.commit()
    with pytest.raises(HTTPException) as exc:
        _dispatch(db, ctx, sku=rec.sku, source_category="inventory_alert", sku_record_id=rec.id, extra=extra)
    assert exc.value.status_code == 409


@pytest.mark.parametrize("kind", ["sku_record_id", "loss_order_id"])
def test_c04_manager_explicit_reassignment_and_old_client(pilot, kind):
    from app.models import LossOrderDetail

    sessions, client, ids, _ = pilot
    attrs = dict(sku="SYN-REASSIGN", shop_name="SYN-R", country="TH", platform="Shopee")
    with sessions() as db:
        if kind == "sku_record_id":
            rec = _add_pallet(db, **attrs, operator_name="合成运营乙")
        else:
            rec = LossOrderDetail(**attrs, operator_name="合成运营乙", supervisor_name="合成主管乙",
                                  goods_tier="纯小货", inventory_bucket="正常货盘", order_id="SYN-R", biz_date="2026-12-24")
            db.add(rec)
        db.commit()
        target = {**attrs, kind: rec.id, "title": "合成改派", "assignee_name": "合成运营甲",
                  "highlight_key": "SYN-R", "source_category": "loss_order" if kind == "loss_order_id" else "inventory_alert"}
    _auth_headers(client, "syn_mgr")
    url = "/api/dashboard/dispatch"
    assert client.post(url, json={"targets": [target]}).status_code == 409
    target["extra"] = {"record_owner": "合成运营乙", "record_reassigned": True}
    _auth_headers(client, "syn_sup1")
    assert client.post(url, json={"targets": [target]}).status_code == 409
    _auth_headers(client, "syn_mgr")
    assert client.post(url, json={"targets": [target]}).json()["created_count"] == 1


@pytest.mark.parametrize("status", ["verified", "failed_archived", "watermark"])
def test_c05_latest_closed_day_still_supersedes_old_reminders(pilot, status):
    from app.models import NotificationLog, WorkItem
    from app.services import routine_todos as rt
    from app.services.dingtalk_ops import enqueue_daily_digest

    sessions, _, ids, snap = pilot
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        old = db.scalar(select(WorkItem))
        if status == "watermark":
            from app.models import WorkBatch
            batch = db.get(WorkBatch, old.batch_id)
            batch.summary_json = batch.summary_json.replace("2026-12-23", "2026-12-24")
        else:
            _task(db, ids, item_type="daily_routine", source_category=old.source_category, status=status,
                  business_key=f"auto_routine:2026-12-24:reprice_failed:u{ids['op1']}")
        _task(db, ids, source_category=old.source_category)
        db.commit()
        snap["source_meta"]["status"] = "missing"
        enqueue_daily_digest(db, force=True, dry_run=True)
        content = db.scalar(select(NotificationLog.content))
        assert content.count("#/tasks/") == 1 and "正式整改测试" in content


def test_c06_all_historical_duplicates_archived_first_pass(pilot):
    from app.models import WorkItem
    from app.services import routine_todos as rt

    sessions, _, ids, snap = pilot
    with sessions() as db:
        rt.sync_daily_routine_todos(db)
        old = db.scalar(select(WorkItem))
        other = _task(db, ids, item_type="daily_routine", source_category=old.source_category,
                      business_key=old.business_key)
        db.commit()
        snap["source_meta"]["generated_at"] = "2026-12-24"
        rt.sync_daily_routine_todos(db)
        assert old.status == other.status == "failed_archived"


@pytest.mark.parametrize("owners,expected", [
    (["运营甲", "运营乙"], "improved"), (["运营乙"], "pending_check"), (["运营甲", "运营甲"], "pending_check"),
])
def test_c07_panel_only_unique_original_seller(ledger, owners, expected):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    for i, owner in enumerate(owners):
        _add_pallet(db, "SYN-K", operator_name=owner, turnover_days=60 if not i else 180,
                    updated_at=datetime(2026, 12, 11 + i))
    item = _dispatch(db, ctx, sku="SYN-K", source_category="inventory_alert", data_page="pallet.panel_trend",
                     ref_key="sku_panel:2026-12-10:G:SYN-K:TH", baseline_metric_label="在库周转",
                     baseline_metric_value="110天", extra={"seller": "运营甲", "latestTurnover": 110,
                                                         "latestDay": "2026-12-10"})
    recheck_pending_work_items(db)
    assert item.effect_status == expected


@pytest.mark.parametrize("seller,expected", [(None, "pending_check"), ("", "pending_check"), ("运营甲", "improved")])
def test_c07_panel_seller_independent_of_assignee(ledger, seller, expected):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    _add_pallet(db, "SYN-K", turnover_days=60)
    _add_pallet(db, "SYN-K", operator_name="主管甲", turnover_days=180)
    extra = {"latestTurnover": 110}
    if seller is not None:
        extra["seller"] = seller
    item = _dispatch(db, ctx, sku="SYN-K", assignee_name="主管甲", data_page="pallet.panel_trend",
                     baseline_metric_value="110天", extra=extra)
    recheck_pending_work_items(db)
    assert item.effect_status == expected


def test_c08_identical_unrounded_shop_profit_never_improves(ledger):
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_shops
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    amounts = dict(revenue_cny=10, deadstock_profit_cny=0.0149)
    _ship(db, "2026-12-10", **amounts)
    db.commit()
    row = dashboard_shops(DashboardFilters(days=1), "all", "", ctx["mgr"], db)["items"][0]
    baseline = f"{row['deadstock_margin_pct']:.2f}%"
    item = _dispatch(db, ctx, baseline_metric_label="死库前毛利率", baseline_metric_value=baseline,
                     extra={"board": "shop", "days": 1, "date": "2026-12-10"})
    _ship(db, "2026-12-11", **amounts)
    db.commit()
    recheck_pending_work_items(db)
    assert baseline == item.current_metric_value == "0.15%"


def test_c09_loss_page_retries_across_atomic_sync(losses, monkeypatch):
    from app.models import LossOrderDetail, SystemSetting
    from app.services import dashboard_losses as dl

    db, add, query = losses
    add("SYN-OLD", "A", -10)
    db.commit()
    engine = db.get_bind()
    original = dl._loss_statistics
    calls = []

    def replace():
        with Session(engine) as other:
            other.execute(delete(LossOrderDetail))
            for key, value in [("B", -60), ("C", -40)]:
                other.add(LossOrderDetail(order_id=key, sku=key, biz_date="2026-12-12", gross_profit_cny=value,
                                          country="TH", platform="Shopee", goods_tier="纯小货", shop_name="SYN",
                                          supervisor_name="S1", operator_name="O1", inventory_bucket="正常货盘"))
            other.merge(SystemSetting(key="warehouse_sync_status", updated_at=datetime(2026, 12, 24)))
            other.commit()

    def race(*args):
        result = original(*args)
        calls.append(1)
        if len(calls) == 1:
            with ThreadPoolExecutor(1) as pool:
                pool.submit(replace).result(timeout=5)
        return result

    monkeypatch.setattr(dl, "_loss_statistics", race)
    result = query()
    assert result["total"] == len(result["items"]) == 2
    assert result["summary"]["total_loss_cny"] == 100 and len(calls) == 2


def test_c09_repeated_sync_is_bounded(losses, monkeypatch):
    from app.services import dashboard_losses as dl

    db, add, query = losses
    add("SYN-OLD", "A", -10)
    db.commit()
    versions = iter(range(6))
    monkeypatch.setattr(dl, "get_data_version", lambda db: (next(versions),))
    with pytest.raises(HTTPException) as exc:
        query()
    assert exc.value.status_code == 503


@pytest.mark.parametrize("action", ["add", "edit"])
def test_c11_organization_writes_invalidate_server_views(pilot, action):
    from app.services.response_cache import get_data_version, get_task_version

    sessions, client, ids, _ = pilot
    _auth_headers(client, "syn_mgr")
    with sessions() as db:
        before = get_data_version(db), get_task_version()
    if action == "edit":
        result = client.patch(f"/api/admin/org/users/{ids['op1']}", json={"supervisor_id": ids["sup2"]})
    else:
        result = client.post("/api/admin/org/users", json={"display_name": "合成运营丙", "supervisor_id": ids["sup2"]})
    assert result.status_code == 200
    with sessions() as db:
        assert get_data_version(db) != before[0] and get_task_version() != before[1]
