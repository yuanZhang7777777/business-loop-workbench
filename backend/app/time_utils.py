from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone

BJ_TZ = timezone(timedelta(hours=8))


def bj_now() -> datetime:
    """返回当前北京时间（带 Asia/Shanghai 偏移）。"""
    return datetime.now(BJ_TZ)


def bj_today() -> date:
    """返回当前北京自然日。"""
    return bj_now().date()


def bj_deadline_end_of_day(days_ahead: int = 2, base_utc: datetime | None = None) -> datetime:
    """计算北京时间目标日 23:59:00，并转为库内统一的 UTC naive datetime 存储。"""
    if base_utc is not None:
        base_bj = base_utc.replace(tzinfo=timezone.utc).astimezone(BJ_TZ)
    else:
        base_bj = bj_now()
    target_date = base_bj.date() + timedelta(days=max(0, int(days_ahead)))
    target_bj = datetime.combine(target_date, time(23, 59, 0), tzinfo=BJ_TZ)
    return target_bj.astimezone(timezone.utc).replace(tzinfo=None)


def month_time_progress_pct(ref_date: date | None = None) -> float:
    """计算当月已过时间进度百分比（北京时间自然日 / 当月总天数），用于清仓目标动态达标判定。"""
    d = ref_date or bj_today()
    days_in_month = calendar.monthrange(d.year, d.month)[1]
    return round(min(100.0, max(1.0, d.day / days_in_month * 100.0)), 1)
