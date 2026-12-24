"""待办浮窗仅为将要展示的卡片读取完整记录和时间线。"""
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from ..models import ExtensionRequest, User, WorkItem, WorkItemEvent
from ..scope import DataScope
from ..security import is_manager_or_admin, is_supervisor_plus
from .response_cache import CLOSED_WORK_ITEM_STATUSES
from .task_actions import can_verify


def can_decide(ex: ExtensionRequest, user: User, wi: WorkItem) -> bool:
    return (ex.status == "pending" and is_supervisor_plus(user) and user.id not in (ex.applicant_id, wi.assignee_id)
            and (is_manager_or_admin(user) or ex.approver_id == user.id))


def floating_items(db: Session, user: User, scope: DataScope, now, cap: int):
    wi = WorkItem
    mine = (wi.assignee_id == user.id) & wi.status.in_(("pending", "in_progress", "returned"))
    overdue = case((wi.deadline_at < now, 1), else_=0)
    priority = case({"returned": 0, "pending": 1, "in_progress": 2, "submitted": 3},
                    value=wi.status, else_=9)
    # 与时间线首个 created 事件一致。正式整改单始终通过 can_verify 校验，禁止自验。
    creator = select(WorkItemEvent.actor_id).where(
        WorkItemEvent.work_item_id == wi.id, WorkItemEvent.action == "created",
    ).order_by(WorkItemEvent.created_at, WorkItemEvent.id).limit(1).scalar_subquery()
    personal = (wi.status == "submitted") & (wi.assignee_id == user.id) & (wi.item_type == "adhoc_task")
    visible = [wi.status.not_in(CLOSED_WORK_ITEM_STATUSES)]
    if scope.user_ids is not None:
        # 原责任人只用于无账号的历史单。交接后以现责任人权限为准，按卡片主键回查。
        unassigned_name = case((wi.assignee_id.is_(None), wi.original_assignee_name))
        visible.append(or_(wi.assignee_id.in_(scope.user_ids), wi.supervisor_id.in_(scope.user_ids),
                           unassigned_name.in_(scope.display_names or ())))
    query = select(
        wi.id, wi.status, wi.assignee_id, wi.supervisor_id, wi.item_type,
        case((personal, creator)).label("creator"), mine.label("mine"),
        func.count().over().label("total"), func.sum(overdue).over().label("overdue"),
        func.sum(case((mine, 1), else_=0)).over().label("todo"),
    ).where(*visible)
    ids = []
    total = late = todo = verify = mine_shown = 0
    for row in db.execute(query.order_by(overdue.desc(), priority, wi.id.desc())):
        item_id, status, _, _, _, actor, is_mine, total, late, todo = row
        review = status == "submitted" and can_verify(row, user, actor)
        if len(ids) < cap or (is_mine and mine_shown < cap) or (review and verify < cap):
            ids.append(item_id)
        mine_shown += bool(is_mine)
        verify += review
    items = {w.id: w for w in db.scalars(select(wi).where(wi.id.in_(ids), *visible))} if ids else {}
    return [items[i] for i in ids if i in items], total, late, todo, verify


def floating_extensions(db: Session, user: User, items: list[WorkItem]):
    # 卡片上的延期标记和独立的审批权限不同。审批人可能看不到申请人的其他待办。
    ex = ExtensionRequest
    pending = select(ex.work_item_id).where(ex.status == "pending", ex.work_item_id.in_([w.id for w in items]))
    pending_ids = set(db.scalars(pending)) if items else set()
    if not is_supervisor_plus(user):
        return pending_ids, [], {}, 0
    query = select(ex, WorkItem, func.count().over()).join(WorkItem, WorkItem.id == ex.work_item_id).where(
        ex.status == "pending", ex.applicant_id != user.id, WorkItem.status.not_in(CLOSED_WORK_ITEM_STATUSES),
        or_(WorkItem.assignee_id.is_(None), WorkItem.assignee_id != user.id),
    )
    if not is_manager_or_admin(user):
        query = query.where(ex.approver_id == user.id)
    rows = db.execute(query.order_by(ex.id.desc()).limit(20)).all()
    return pending_ids, [r[0] for r in rows], {r[1].id: r[1] for r in rows}, rows[0][2] if rows else 0
