from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.orm import Session

from ..models import (
    FinanceMonthlyMetric,
    OrderDailyMetric,
    ShipmentDailyMetric,
    SkuDailySaleMetric,
    User,
    WorkItem,
)
from ..query_filters import build_data_freshness
from ..scope import DataScope
from ..time_utils import bj_today
from .cockpit_metrics import (
    COCKPIT_RULES,
    FINANCE_COLUMNS_META,
    align_dual_axes,
    assign_heat_levels,
    build_finance_tree,
    build_metric,
    country_label,
    country_site_label,
    eval_redline_status,
    nice_axis,
    safe_div,
    safe_pct,
)

WEEKDAYS_ZH = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
PLATFORM_PRIORITY = ("TikTok", "Shopee", "Lazada", "Temu")
CLOSED_WORK_ITEM_STATUSES = ("verified", "failed_archived")

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


@dataclass(frozen=True)
class CockpitFilters:
    supervisor: str = "all"
    department: str = "all"
    platform: str = "all"
    country: str = "all"
    pallet: str = "all"  # all | normal | clearance
    goods_tier: str = "all"
    operator: str | None = None


def parse_iso_date_or_422(raw: str | None) -> str | None:
    if raw is None or raw.strip() == "":
        return None
    s = raw.strip()
    if not _ISO_DATE_RE.match(s):
        raise HTTPException(status_code=422, detail="date 参数格式必须为 YYYY-MM-DD")
    try:
        date.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="date 参数不是有效的日期") from exc
    return s


def parse_year_month_or_422(raw: str | None) -> str | None:
    if raw is None or raw.strip() == "":
        return None
    s = raw.strip()
    if not _YEAR_MONTH_RE.match(s):
        raise HTTPException(status_code=422, detail="month 参数格式必须为 YYYY-MM")
    return s


def get_latest_biz_date(db: Session) -> str:
    """全局最新业务日 = max(shipment_daily_metrics.biz_date)，不随权限变化。"""
    latest = db.scalar(
        select(func.max(ShipmentDailyMetric.biz_date)).where(
            ShipmentDailyMetric.scope_profile == "F01"
        )
    )
    if latest:
        return str(latest)
    return (bj_today() - timedelta(days=1)).strftime("%Y-%m-%d")


def build_period(anchor_str: str, granularity: str) -> dict[str, Any]:
    anchor = date.fromisoformat(anchor_str)
    if granularity == "week":
        start = anchor - timedelta(days=6)
        prev_start = anchor - timedelta(days=13)
        prev_end = anchor - timedelta(days=7)
        return {
            "granularity": "week",
            "anchor_date": anchor_str,
            "start_date": start.isoformat(),
            "end_date": anchor_str,
            "label": f"{start.month:02d}/{start.day:02d} ~ {anchor.month:02d}/{anchor.day:02d}（近7天）",
            "prev": {
                "start_date": prev_start.isoformat(),
                "end_date": prev_end.isoformat(),
                "label": "较上周",
            },
            "last_week": None,
        }

    prev_dt = anchor - timedelta(days=1)
    lw_dt = anchor - timedelta(days=7)
    wd = WEEKDAYS_ZH[anchor.weekday()]
    return {
        "granularity": "day",
        "anchor_date": anchor_str,
        "start_date": anchor_str,
        "end_date": anchor_str,
        "label": f"{anchor.month:02d}/{anchor.day:02d} {wd}",
        "prev": {
            "start_date": prev_dt.isoformat(),
            "end_date": prev_dt.isoformat(),
            "label": "较昨日",
        },
        "last_week": {
            "start_date": lw_dt.isoformat(),
            "end_date": lw_dt.isoformat(),
            "label": "较上周同日",
        },
    }


def apply_cockpit_filters(q, model, scope: DataScope, f: CockpitFilters):
    """统一维度筛选 + 权限裁剪，通用于 4 张表（严禁接收 days / warehouse_type / age_bucket / accrual_only）。"""
    if model is ShipmentDailyMetric:
        q = q.where(ShipmentDailyMetric.scope_profile == "F01")

    if scope.display_names is not None:
        if not scope.display_names:
            q = q.where(literal(False))
        else:
            q = q.where(model.operator_name.in_(scope.display_names))

    if f.operator:
        q = q.where(model.operator_name == f.operator)
    if f.supervisor and f.supervisor != "all":
        q = q.where(model.supervisor_name == f.supervisor)
    if f.department and f.department != "all":
        q = q.where(model.unit_name == f.department)
    if f.pallet == "normal":
        q = q.where(model.inventory_bucket == "正常货盘")
    elif f.pallet == "clearance":
        q = q.where(model.inventory_bucket == "清仓淘汰盘")
    if f.goods_tier and f.goods_tier != "all":
        q = q.where(model.goods_tier == f.goods_tier)
    if f.platform and f.platform != "all":
        q = q.where(model.platform == f.platform)
    if f.country and f.country != "all":
        q = q.where(model.country == f.country)
    return q


def build_layout(scope: DataScope, user: User, operator: str | None) -> dict[str, Any]:
    clean_op = (operator or "").strip() or None
    org_visible = (scope.level != "self") and (clean_op is None)
    is_personal = (scope.level == "self") or (clean_op is not None)
    if scope.level == "self":
        focus_op: str | None = user.display_name
        scope_label = f"个人视图：{user.display_name}"
    elif clean_op is not None:
        focus_op = clean_op
        scope_label = f"个人视图：{clean_op}"
    else:
        focus_op = None
        scope_label = scope.label
    return {
        "columns": 4 if org_visible else 3,
        "org_column_visible": org_visible,
        "is_personal": is_personal,
        "scope_label": scope_label,
        "focus_operator": focus_op,
    }


def lookup_dispatched_items(db: Session, ref_keys: list[str]) -> dict[str, int]:
    """按 business_key IN ('snap:' + ref_key, ...) 批量回查未关闭整改待办 ID。"""
    unique_keys = [rk for rk in dict.fromkeys(ref_keys) if rk]
    if not unique_keys:
        return {}
    biz_keys = [f"snap:{rk}" for rk in unique_keys]
    rows = db.execute(
        select(WorkItem.business_key, WorkItem.id)
        .where(
            WorkItem.status.notin_(CLOSED_WORK_ITEM_STATUSES),
            WorkItem.business_key.in_(biz_keys),
        )
        .order_by(WorkItem.id.desc())
    ).all()
    out: dict[str, int] = {}
    for bkey, wid in rows:
        if bkey and bkey.startswith("snap:"):
            out.setdefault(bkey[5:], int(wid))
    return out


def _resolve_data_mode(db: Session, model) -> str:
    # 非空列的两个索引端点相同，才可认定为单一来源。
    origins = set(db.execute(select(
        select(func.min(model.data_origin)).scalar_subquery(),
        select(func.max(model.data_origin)).scalar_subquery(),
    )).one())
    # 空表、混合来源和未识别值均不能证明是已同步的经营数据。
    if origins == {"warehouse"} or origins == {"synthetic"}:
        return next(iter(origins))
    return "unknown"


def _warehouse_case(model):
    return case((model.warehouse_type == "海外仓", "overseas"), else_="direct")




def make_cockpit_ref_key(kind: str, anchor_date: str, *parts: str) -> str:
    """构造 <=120 字符的确定性 cockpit ref_key；超长时保留前缀并附 CRC32 哈希防 422。"""
    raw = ":".join(["cockpit", kind, anchor_date, *parts])
    if len(raw) <= 120:
        return raw
    import zlib
    digest = f"{zlib.crc32(raw.encode('utf-8')) & 0xFFFFFFFF:08x}"
    return f"{raw[:111]}:{digest}"
