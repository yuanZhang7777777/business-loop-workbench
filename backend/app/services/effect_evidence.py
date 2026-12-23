"""区分建单后的过程观察与验收后有业务日期证据的回验。"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import WorkItem, WorkItemEvent
from ..time_utils import BJ_TZ

_DAY_KEY = "verified_effect_day"


def bj_date(dt: datetime | None) -> str:
    if dt is None:
        return ""
    aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return aware.astimezone(BJ_TZ).date().isoformat()


def valid_day(value: str) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        return False


def task_metrics(wi: WorkItem) -> dict:
    try:
        metrics = json.loads(wi.metrics_json or "{}")
    except (TypeError, ValueError):
        return {}
    return metrics if isinstance(metrics, dict) else {}


def has_verified_effect(wi: WorkItem) -> bool:
    """旧单只有结果、没有快照业务日时，不推断此次结果发生在验收后。"""
    if wi.status != "verified" or not wi.resolved_at or wi.effect_status not in {"improved", "unchanged", "worsened"}:
        return False
    day = task_metrics(wi).get(_DAY_KEY)
    return valid_day(day) and day > bj_date(wi.resolved_at)


def reset_verified_effect(wi: WorkItem) -> None:
    wi.effect_status = "pending_check"
    wi.current_metric_value = "待验收后回流" if wi.baseline_metric_value else ""
    wi.effect_summary = "等待验收日之后的业务数据" if wi.baseline_metric_value else ""
    metrics = task_metrics(wi)
    if _DAY_KEY in metrics:
        del metrics[_DAY_KEY]
        wi.metrics_json = json.dumps(metrics, ensure_ascii=False)


def pending_effect_items(db: Session, force: bool) -> list[WorkItem]:
    statuses = ("pending_check", "unchanged", "worsened") if force else ("pending_check",)
    # 旧版已验收单可能只留下验收前结果，即使已标为改善，也要允许补采一次。
    historical = (WorkItem.status == "verified") & WorkItem.resolved_at.is_not(None)
    rows = db.scalars(select(WorkItem).where(WorkItem.item_type != "daily_routine", WorkItem.effect_status.in_(statuses) | historical).order_by(WorkItem.id))
    return [wi for wi in rows if wi.effect_status in statuses or not has_verified_effect(wi)]


def record_effect(db: Session, wi: WorkItem, actor: str, day: str, status: str, current: str, summary: str) -> bool:
    verified = wi.status == "verified" and wi.resolved_at is not None
    first = not has_verified_effect(wi) if verified else wi.effect_status == "pending_check"
    current, summary = current[:64], summary[:160]
    metrics = task_metrics(wi)
    if not first and (status, current) == (wi.effect_status, wi.current_metric_value):
        return False
    if verified:
        metrics[_DAY_KEY] = day
        wi.metrics_json = json.dumps(metrics, ensure_ascii=False)
    wi.effect_status, wi.current_metric_value, wi.effect_summary = status, current, summary
    if first:
        phase = "验收后回验" if verified else "建单后观察"
        db.add(WorkItemEvent(work_item_id=wi.id, actor_id=None, actor_name=actor, action="effect_rechecked",
                             note=f"{phase}（{day}）{summary}"))
    return True
