"""QA-28：验收与延期、派单引用的事务边界。只使用合成数据和临时库。"""
from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from test_effect_recheck import _add_item, _add_pallet, _make_db, _seed_ctx


@pytest.fixture()
def flow(tmp_path, monkeypatch):
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'guard.db').as_posix()}")
    engine, sessions = _make_db(tmp_path / "flow.db")
    from app.models import ExtensionRequest, utcnow
    from app.routers import tasks

    with sessions() as db:
        ctx = _seed_ctx(db)
        wi = _add_item(db, ctx, sku="SYN-WI", deadline_at=utcnow() - timedelta(days=1))
        req = tasks.CreateExtensionRequest(work_item_id=wi.id, extra_days=2, reason="合成延期申请")
        ext = db.get(ExtensionRequest, tasks.create_extension(req, ctx["op"], db)["id"])
        submit = tasks.UpdateTaskStatusRequest(status="submitted", note="合成处理说明")
        tasks.update_task_status(wi.id, submit, ctx["op"], db)
        yield db, sessions, ctx, wi, ext
    engine.dispose()


def _verify(db, ctx, wi):
    from app.routers import tasks

    tasks.update_task_status(wi.id, tasks.UpdateTaskStatusRequest(status="verified"), ctx["sup"], db)


@pytest.mark.parametrize("legacy", [None, "verified", "failed_archived"])
def test_terminal_extension_cannot_rewrite_deadline_or_inflate_review(flow, legacy):
    from app.models import NotificationLog, WorkItemEvent, utcnow
    from app.routers import tasks

    db, _, ctx, wi, ext = flow
    deadline = wi.deadline_at
    if legacy:
        wi.status, wi.resolved_at = legacy, utcnow()
        db.commit()
    else:
        _verify(db, ctx, wi)
    notifications = list(db.scalars(select(NotificationLog.id)))
    for decision in ("approved", "rejected"):
        with pytest.raises(HTTPException) as exc:
            tasks.decide_extension(ext.id, tasks.DecideExtensionRequest(decision=decision), ctx["sup"], db)
        assert exc.value.status_code in (404, 409)
        db.rollback()
    assert wi.deadline_at == deadline
    assert ext.status == ("pending" if legacy else "expired")
    assert ext.decided_by is None and ext.decided_at is None
    assert list(db.scalars(select(NotificationLog.id))) == notifications
    assert not db.scalar(select(WorkItemEvent.id).where(WorkItemEvent.action.in_(["extension_approved", "extension_rejected"])))
    review = tasks.get_flow_review_stats(ctx["sup"], db)
    assert review["kpis"]["on_time_rate_pct"] == (None if legacy == "failed_archived" else 0)
    assert review["kpis"]["pending_extension_count"] == 0
    assert review["extensions"][0]["status"] == "expired"
    assert not review["extensions"][0]["can_decide"]
    assert tasks.get_floating_todo_summary(ctx["sup"], db)["pending_extension_count"] == 0
    result = tasks.list_task_items("all", "all", False, "", ctx["sup"], db)
    assert result["summary"]["pending_extensions"] == 0
    assert not result["items"][0]["has_pending_extension"]


def test_verification_only_releases_its_own_references(flow):
    from app.models import LossOrderDetail
    from app.services.response_cache import get_epoch

    db, _, ctx, wi, _ = flow
    next_item = _add_item(db, ctx, sku="SYN-NEXT")
    pairs = []
    for item in (wi, next_item):
        pallet = _add_pallet(db, item.sku, dispatched_item_id=item.id)
        loss = LossOrderDetail(
            biz_date="2026-12-10", order_id=f"SYN-{item.id}", country="TH", platform="Shopee",
            goods_tier="纯小货", inventory_bucket="正常货盘", shop_name=item.shop_name,
            supervisor_name=ctx["sup"].display_name, operator_name=ctx["op"].display_name,
            sku=item.sku, gross_profit_cny=-12.5, dispatched_item_id=item.id,
        )
        db.add(loss)
        pairs.append((pallet, loss))
    db.commit()
    epoch, updated = get_epoch(), pairs[0][0].updated_at
    _verify(db, ctx, wi)
    db.expire_all()
    assert all(r.dispatched_item_id is None for r in pairs[0])
    assert all(r.dispatched_item_id == next_item.id for r in pairs[1])
    assert pairs[0][0].updated_at == updated and pairs[0][1].gross_profit_cny == -12.5
    assert get_epoch() > epoch


def test_stale_approval_after_verification_is_refused(flow):
    from app.models import ExtensionRequest, WorkItem
    from app.routers import tasks

    db, sessions, ctx, wi, ext = flow
    with sessions() as other:
        cached_item = other.get(WorkItem, wi.id)
        cached_ext = other.get(ExtensionRequest, ext.id)
        other.commit()
        _verify(db, ctx, wi)
        assert (cached_item.status, cached_ext.status) == ("submitted", "pending")
        with pytest.raises(HTTPException) as exc:
            tasks.decide_extension(ext.id, tasks.DecideExtensionRequest(decision="approved"), ctx["sup"], other)
        assert exc.value.status_code in (404, 409)


def test_approval_before_verification_is_preserved(flow):
    from app.routers import tasks

    db, _, ctx, wi, ext = flow
    assert tasks.get_floating_todo_summary(ctx["sup"], db)["pending_extension_count"] == 1
    tasks.decide_extension(ext.id, tasks.DecideExtensionRequest(decision="approved"), ctx["sup"], db)
    _verify(db, ctx, wi)
    db.expire_all()
    assert ext.status == "approved" and ext.decided_by == ctx["sup"].id
    assert wi.deadline_at == ext.new_deadline_at


def test_concurrent_approval_and_verification_are_serialized(flow):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.models import User
    from app.routers import tasks

    db, sessions, ctx, wi, ext = flow
    item_id, ext_id, sup_id, deadline = wi.id, ext.id, ctx["sup"].id, wi.deadline_at
    start = Barrier(2, timeout=10)

    def submit(action):
        with sessions() as worker:
            sup = worker.get(User, sup_id)
            start.wait()
            if action == "verify":
                return tasks.update_task_status(item_id, tasks.UpdateTaskStatusRequest(status="verified"), sup, worker)["status"]
            try:
                return tasks.decide_extension(ext_id, tasks.DecideExtensionRequest(decision="approved"), sup, worker)["status"]
            except HTTPException as exc:
                assert exc.status_code in (404, 409)
                return "expired"

    with ThreadPoolExecutor(max_workers=2) as pool:
        verified, decision = pool.map(submit, ("verify", "approve"))
    db.expire_all()
    assert wi.status == verified == "verified" and ext.status == decision
    assert wi.deadline_at == (ext.new_deadline_at if decision == "approved" else deadline)
    assert ext.decided_at <= wi.resolved_at if decision == "approved" else ext.decided_at is None
