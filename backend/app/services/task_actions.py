"""待办写操作共用权限、行锁、事件和通知。"""
import json
from datetime import datetime, time, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..models import User, WorkItem, WorkItemEvent, utcnow
from ..notifications import queue_notification
from ..scope import DataScope, resolve_data_scope
from ..security import is_supervisor_plus
from ..time_utils import BJ_TZ, bj_today
from .effect_evidence import reset_verified_effect, task_metrics
from .response_cache import CLOSED_WORK_ITEM_STATUSES, bump_data_version
from .routine_todos import accepted_versions, lock_routines, routine_day
from .task_closure import capture_task_links, lock_work_item, release_closed_task, restore_task_links

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"in_progress", "submitted"},
    "in_progress": {"submitted"},
    "returned": {"in_progress", "submitted"},
    "submitted": {"verified", "returned"},
    "verified": set(),
    "failed_archived": set(),
}


def today_progress(db: Session, user: User, remaining: int) -> dict:
    start = datetime.combine(bj_today(), time.min, BJ_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    done = db.scalar(select(func.count()).select_from(WorkItem).where(
        WorkItem.assignee_id == user.id, WorkItem.status.in_(("submitted", "verified")),
        WorkItem.id.in_(select(WorkItemEvent.work_item_id).where(
            WorkItemEvent.actor_id == user.id, WorkItemEvent.action.in_(("quick_done", "submitted", "verified")),
            WorkItemEvent.created_at >= start, WorkItemEvent.created_at < start + timedelta(days=1),
        )),
    )) or 0
    return {"completed_today": done, "remaining_today": remaining, "total_today": done + remaining}


def _personal(wi: WorkItem, creator: int | None) -> bool:
    return wi.item_type == "adhoc_task" and wi.assignee_id == (creator or wi.supervisor_id)


def _creator(db: Session, wi: WorkItem) -> int | None:
    if wi.item_type != "adhoc_task":
        return None
    return db.scalar(select(WorkItemEvent.actor_id).where(
        WorkItemEvent.work_item_id == wi.id, WorkItemEvent.action == "created"
    ).order_by(WorkItemEvent.id).limit(1))


def can_verify(wi: WorkItem, user: User, creator: int | None) -> bool:
    if wi.assignee_id == user.id:
        return _personal(wi, creator)
    return is_supervisor_plus(user)


def action_flags(wi: WorkItem, user: User | None, metrics: dict, creator: int | None) -> dict:
    mine = user is not None and wi.assignee_id == user.id
    daily = wi.item_type == "daily_routine"
    direct = daily or _personal(wi, creator)
    marker = metrics.get("_quick_done") or {}
    return {
        "is_daily_routine": daily,
        "can_quick_done": mine and (direct or wi.item_type == "report_followup")
                          and wi.status in {"pending", "in_progress", "returned"},
        "can_undo": mine and marker.get("previous_status") in {"pending", "in_progress", "returned"}
                    and marker.get("actor") == wi.assignee_id and marker.get("day") == bj_today().isoformat()
                    and wi.status == ("verified" if direct else "submitted"),
    }


def _locked(db: Session, scope: DataScope, item_id: int) -> WorkItem:
    wi = lock_work_item(db, item_id)
    if not wi:
        raise HTTPException(status_code=404, detail="待办事项不存在")

    if scope.user_ids is not None and wi.assignee_id not in scope.user_ids and wi.supervisor_id not in scope.user_ids:
        raise HTTPException(status_code=403, detail="无权操作权限范围外的待办")

    return wi


def change_status(db: Session, user: User, wi: WorkItem, target: str, note: str):
    if wi.item_type == "daily_routine" and target == "submitted":
        raise HTTPException(400, "每日自动待办请直接勾选完成")
    allowed_next = ALLOWED_TRANSITIONS.get(wi.status, set())
    if target not in allowed_next:
        raise HTTPException(status_code=400, detail=f"当前状态「{wi.status}」不允许直接流转为「{target}」")

    is_assignee = wi.assignee_id == user.id

    if target in {"in_progress", "submitted"} and not is_assignee:
        raise HTTPException(status_code=403, detail="仅责任人本人可开始处理或提交验收")
    if target == "verified" and not can_verify(wi, user, _creator(db, wi)):
        raise HTTPException(403, "正式整改单须由其他主管或管理层验收")
    if target == "returned" and (not is_supervisor_plus(user) or is_assignee):
        raise HTTPException(403, "仅其他主管或管理层可退回待办")

    clean_note = note.strip()
    if target in {"submitted", "returned"} and len(clean_note) < 3:
        raise HTTPException(status_code=400, detail="请填写至少 3 个字的处理说明或退回原因")

    metrics = task_metrics(wi)
    if metrics.pop("_quick_done", None):
        wi.metrics_json = json.dumps(metrics, ensure_ascii=False)
    _apply(db, user, wi, target, clean_note)


def _apply(db: Session, user: User, wi: WorkItem, target: str, clean_note: str, action: str = ""):
    wi.status = target
    if clean_note and action != "undone":
        wi.note = clean_note
    if target == "verified":
        wi.resolved_at = utcnow()
        reset_verified_effect(wi)
    if target in CLOSED_WORK_ITEM_STATUSES:
        release_closed_task(db, wi.id)

    action_name = action or {
        "in_progress": "started",
        "submitted": "submitted",
        "verified": "verified",
        "returned": "returned",
    }.get(target, target)

    db.add(
        WorkItemEvent(
            work_item_id=wi.id,
            actor_id=user.id,
            actor_name=user.display_name,
            action=action_name,
            note=clean_note or ("已开始处理" if target == "in_progress" else "已验收闭环"),
        )
    )

    if target == "submitted" and wi.supervisor_id and wi.supervisor_id != user.id:
        sup = db.get(User, wi.supervisor_id)
        if sup:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=sup.display_name,
                recipient_user=sup,
                title=f"待验收：{user.display_name} 提交了整改结果",
                content=f"事项：{wi.title}\n处理说明：{clean_note}",
                deep_link=f"#/tasks/{wi.id}",
            )
    elif target in {"returned", "verified"} and wi.assignee_id and wi.assignee_id != user.id:
        op = db.get(User, wi.assignee_id)
        if op:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=op.display_name,
                recipient_user=op,
                title=f"待办已{'退回重办' if target == 'returned' else '验收闭环'}：{wi.title[:36]}",
                content=f"审核人：{user.display_name}\n说明：{clean_note or '已通过验收'}",
                deep_link=f"#/tasks/{wi.id}",
            )

    write_audit(db, user, action or "task_status_update", "work_item", wi.id, {"status": target, "note": clean_note[:120]})


def _execute(db: Session, user: User, scope: DataScope, item_id: int, action: str, note: str):
    if action == "undo":
        lock_routines(db)
    wi = _locked(db, scope, item_id)
    if action == "verify":
        if not is_supervisor_plus(user):
            raise HTTPException(403, "不能验收该待办")
        change_status(db, user, wi, "verified", note)
        return wi
    if wi.assignee_id != user.id:
        raise HTTPException(403, "仅责任人本人可以勾选或撤销")
    creator = _creator(db, wi)
    metrics = task_metrics(wi)
    flags = action_flags(wi, user, metrics, creator)
    direct = flags["is_daily_routine"] or _personal(wi, creator)
    if action == "undo":
        if not flags["can_undo"]:
            raise HTTPException(409, "仅可撤销本人当日勾选且尚未被验收的待办")
        if flags["is_daily_routine"] and routine_day(wi) < accepted_versions(db).get(wi.source_category, [""])[0]:
            raise HTTPException(409, "该自动待办已被更新业务日替代，不能撤销")
        marker = metrics.pop("_quick_done")
        wi.note = marker["previous_note"]
        if direct:
            restore_task_links(db, wi.id, marker)
            wi.effect_status, wi.current_metric_value, wi.effect_summary = marker["previous_effect"]
            if marker.get("verified_effect_day"):
                metrics["verified_effect_day"] = marker["verified_effect_day"]
        wi.metrics_json = json.dumps(metrics, ensure_ascii=False)
        wi.resolved_at = None
        _apply(db, user, wi, marker["previous_status"], "已撤销勾选", "undone")
    else:
        if not flags["can_quick_done"]:
            raise HTTPException(409, "当前待办不可一键勾选")
        marker = {"actor": user.id, "day": bj_today().isoformat(),
                  "previous_note": wi.note, "previous_status": wi.status}
        if direct:
            marker.update(capture_task_links(db, wi.id, metrics.get("_record_identity")))
            marker["previous_effect"] = [wi.effect_status, wi.current_metric_value, wi.effect_summary]
            marker["verified_effect_day"] = metrics.get("verified_effect_day")
        metrics["_quick_done"] = marker
        wi.metrics_json = json.dumps(metrics, ensure_ascii=False)
        _apply(db, user, wi, "verified" if direct else "submitted",
               note.strip() or ("一键勾选已完成" if direct else "已完成处理"),
               "quick_done" if direct else "submitted")
    return wi


def single_action(db, user, item_id, action, note=""):
    scope = resolve_data_scope(db, user)
    if action in ("quick_done", "undo"):
        wi = _execute(db, user, scope, item_id, action, note)
    else:
        wi = _locked(db, scope, item_id)
        change_status(db, user, wi, action, note)
    db.commit()
    bump_data_version()
    return {"ok": True, "id": wi.id, "status": wi.status}


def batch_action(db, user, ids, action, note):
    scope = resolve_data_scope(db, user)
    updated, skipped = [], []
    for item_id in sorted(set(ids)):
        try:
            _execute(db, user, scope, item_id, action, note)
        except HTTPException as exc:
            skipped.append({"id": item_id, "reason": exc.detail})
        else:
            updated.append(item_id)
    db.commit()
    if updated:
        bump_data_version()
    return {"ok": True, "updated_ids": updated, "skipped": skipped}
