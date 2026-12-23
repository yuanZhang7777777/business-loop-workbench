"""推广统计以北京时间分窗，任务按建单时间选定同一批样本。"""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import ShipmentDailyMetric, User, WorkItem
from ..scope import resolve_data_scope
from ..time_utils import BJ_TZ
from .effect_evidence import has_verified_effect


def unassigned_shipment_hints(db: Session, users: list[User]) -> dict:
    names = [u.display_name for u in users if u.role == "operator"
             and u.employment_status == "active" and u.supervisor_id is None]
    if not names:
        return {}
    s = ShipmentDailyMetric
    rows = db.execute(
        select(s.operator_name, func.count(func.distinct(s.shop_name)), func.max(s.biz_date))
        .where(s.scope_profile == "F01", s.operator_name.in_(names))
        .group_by(s.operator_name)
    )
    return {name: {"shop_count": count, "last_date": last_date} for name, count, last_date in rows}


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator * 100 / denominator, 1) if denominator else None


def rollout_metrics(db: Session, now: datetime, period: str, supervisor_id: int | None) -> dict:
    people = select(User).where(User.employment_status == "active")
    tasks = select(WorkItem).where(WorkItem.item_type != "daily_routine")
    if supervisor_id is not None:
        supervisor = db.get(User, supervisor_id)
        if not supervisor or supervisor.role != "supervisor" or supervisor.employment_status != "active":
            raise HTTPException(status_code=422, detail="请选择在职主管")
        team = resolve_data_scope(db, supervisor).user_ids
        if team is None:
            raise HTTPException(status_code=422, detail="该账号没有独立主管范围")
        people = people.where(User.id.in_(team))
        tasks = tasks.where(WorkItem.assignee_id.in_(team))

    start = None
    if period == "7d":
        today = now.replace(tzinfo=timezone.utc).astimezone(BJ_TZ)
        first = today.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=6)
        start = first.astimezone(timezone.utc).replace(tzinfo=None)
        tasks = tasks.where(WorkItem.created_at.between(start, now))

    active = list(db.scalars(people))
    logged = sum(u.last_login_at is not None and (start is None or start <= u.last_login_at <= now)
                 for u in active)
    rows = list(db.scalars(tasks))
    verified = sum(w.status == "verified" for w in rows)
    pending = [w for w in rows if w.status not in {"verified", "failed_archived"}]
    overdue = sum(w.deadline_at is not None and w.deadline_at < now for w in pending)
    checked = [w for w in rows if has_verified_effect(w)]
    improved = sum(w.effect_status == "improved" for w in checked)
    return {
        "period": period, "supervisor_id": supervisor_id,
        "active_user_count": len(active), "logged_in_count": logged,
        "login_rate_pct": _rate(logged, len(active)),
        "unassigned_operator_count": sum(u.role == "operator" and u.supervisor_id is None for u in active),
        "total_task_count": len(rows), "open_task_count": len(pending),
        "verified_task_count": verified, "closure_rate_pct": _rate(verified, len(rows)),
        "overdue_count": overdue, "overdue_rate_pct": _rate(overdue, len(pending)),
        "effect_checked_count": len(checked), "effect_improved_count": improved,
        "effect_improved_rate_pct": _rate(improved, len(checked)),
    }
