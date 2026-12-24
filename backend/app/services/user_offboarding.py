"""组织关系校验和停用交接。由调用方在同一事务内吊销会话、审计并提交。"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ExtensionRequest, User, WorkItem, WorkItemEvent
from ..security import is_supervisor_plus
from .response_cache import CLOSED_WORK_ITEM_STATUSES
from .routine_todos import archive_routine
from .task_closure import pending_extension_clause


def validate_supervisor(db: Session, supervisor_id: int, target_id: int | None = None) -> User:
    supervisor = db.get(User, supervisor_id)
    if not supervisor or supervisor.employment_status != "active" or not is_supervisor_plus(supervisor):
        raise HTTPException(400, "直属主管或管理交接人必须为在职主管或管理层")
    seen = {target_id}
    current = supervisor
    while current:
        if current.id in seen:
            raise HTTPException(400, "不能选择本人或下属形成组织环路")
        seen.add(current.id)
        current = db.get(User, current.supervisor_id) if current.supervisor_id else None
    return supervisor


def management_owners(db: Session) -> set[int]:
    reports = select(User.supervisor_id).where(User.employment_status == "active")
    oversight = select(WorkItem.supervisor_id).where(
        WorkItem.status.notin_(CLOSED_WORK_ITEM_STATUSES),
        (WorkItem.assignee_id.is_(None) | (WorkItem.assignee_id != WorkItem.supervisor_id)))
    approvals = select(ExtensionRequest.approver_id).where(pending_extension_clause())
    return set(db.scalars(reports.union(oversight, approvals))) - {None}


def handover_tasks(db: Session, target: User, receiver_id: int | None, actor: User) -> dict:
    items = list(db.scalars(select(WorkItem).where(
        (WorkItem.assignee_id == target.id) | (WorkItem.supervisor_id == target.id),
        WorkItem.status.notin_(CLOSED_WORK_ITEM_STATUSES),
    ).order_by(WorkItem.id).with_for_update()))
    daily = [w for w in items if w.assignee_id == target.id and w.item_type == "daily_routine"]
    assigned = [w for w in items if w.assignee_id == target.id and w.item_type != "daily_routine"]
    supervised = [w for w in items if w.supervisor_id == target.id and w.assignee_id != target.id]
    approvals = list(db.scalars(select(ExtensionRequest).where(
        ExtensionRequest.approver_id == target.id, pending_extension_clause()).with_for_update()))
    reports = list(db.scalars(select(User).where(
        User.supervisor_id == target.id, User.employment_status == "active")))
    managing = bool(supervised or approvals or reports)
    if (managing or assigned) and not receiver_id:
        raise HTTPException(400, f"请指定接手人交接 {len(assigned)} 件待办、{len(supervised)} 件督办、"
                                 f"{len(approvals)} 件待批延期和 {len(reports)} 名直属下属")
    if receiver_id is not None:
        receiver = db.get(User, receiver_id)
        if not receiver or receiver.employment_status != "active" or receiver.id == target.id:
            raise HTTPException(400, "接手人必须为本人以外的在职员工")
        if managing:
            validate_supervisor(db, receiver.id, target.id)
            if any(e.applicant_id == receiver.id for e in approvals) or any(w.assignee_id == receiver.id for w in supervised):
                raise HTTPException(400, "交接后不得由接手人审批或督办本人事项")
        for sub in reports:
            sub.supervisor_id = receiver.id
        for ex in approvals:
            ex.approver_id = receiver.id
        for wi in assigned:
            wi.original_assignee_name = wi.original_assignee_name or target.display_name
            wi.assignee_id = receiver.id
            if wi.supervisor_id in (None, target.id, target.supervisor_id, receiver.id):
                wi.supervisor_id = receiver.supervisor_id
        for wi in supervised:
            wi.supervisor_id = receiver.id
        for wi in assigned + supervised:
            db.add(WorkItemEvent(work_item_id=wi.id, action="handover", actor_id=actor.id,
                                 actor_name=actor.display_name,
                                 note=f"{'责任人' if wi.assignee_id == receiver.id else '督办人'}交接："
                                      f"{target.display_name} → {receiver.display_name}"))
    for wi in daily:
        archive_routine(db, wi, "责任人停用，每日自动待办独立归档")
    return {"handed_over_tasks": len(assigned), "archived_routines": len(daily),
            "migrated_supervised": len(supervised), "migrated_subordinates": len(reports),
            "migrated_approvals": len(approvals)}
