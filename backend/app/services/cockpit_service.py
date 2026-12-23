from __future__ import annotations

"""M4 经营驾驶舱服务门面：按端点拆分为独立模块（每文件 < 600 行），统一对外导出。"""

from .cockpit_common import (
    CockpitFilters,
    apply_cockpit_filters,
    build_layout,
    build_period,
    get_latest_biz_date,
    lookup_dispatched_items,
    make_cockpit_ref_key,
    parse_iso_date_or_422,
    parse_year_month_or_422,
)
from .cockpit_heatmap import get_cockpit_heatmap
from .cockpit_insights import get_cockpit_insights
from .cockpit_lower import get_cockpit_finance_monthly, get_cockpit_refund_skus
from .cockpit_summary import get_cockpit_summary

__all__ = [
    "CockpitFilters",
    "apply_cockpit_filters",
    "build_layout",
    "build_period",
    "get_cockpit_finance_monthly",
    "get_cockpit_heatmap",
    "get_cockpit_insights",
    "get_cockpit_refund_skus",
    "get_cockpit_summary",
    "get_latest_biz_date",
    "lookup_dispatched_items",
    "make_cockpit_ref_key",
    "parse_iso_date_or_422",
    "parse_year_month_or_422",
]
