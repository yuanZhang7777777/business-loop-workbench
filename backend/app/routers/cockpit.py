from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User
from ..scope import resolve_data_scope
from ..security import get_current_user
from ..services.cockpit_service import (
    CockpitFilters,
    get_cockpit_finance_monthly,
    get_cockpit_heatmap,
    get_cockpit_insights,
    get_cockpit_refund_skus,
    get_cockpit_summary,
    parse_iso_date_or_422,
    parse_year_month_or_422,
)

router = APIRouter(prefix="/api/dashboard/cockpit", tags=["cockpit"])


def _build_cockpit_filters(
    supervisor: str = Query("all"),
    department: str = Query("all"),
    platform: str = Query("all"),
    country: str = Query("all"),
    pallet: str = Query("all"),
    goods_tier: str = Query("all"),
    operator: str | None = Query(None),
) -> CockpitFilters:
    """解析驾驶舱支持的筛选维度（刻意忽略 days / warehouse_type / age_bucket / accrual_only）。"""
    pl = pallet if pallet in {"all", "normal", "clearance"} else "all"
    clean_op = (operator or "").strip() or None
    return CockpitFilters(
        supervisor=(supervisor or "").strip() or "all",
        department=(department or "").strip() or "all",
        platform=(platform or "").strip() or "all",
        country=(country or "").strip() or "all",
        pallet=pl,
        goods_tier=(goods_tier or "").strip() or "all",
        operator=clean_op,
    )


@router.get("/summary")
def cockpit_summary(
    date: str | None = Query(None),
    granularity: str = Query("day", pattern="^(day|week)$"),
    f: CockpitFilters = Depends(_build_cockpit_filters),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """M4 驾驶舱 meta + 板块 1 订单数据（O01）+ 板块 2 发货数据（F01）。"""
    anchor = parse_iso_date_or_422(date)
    scope = resolve_data_scope(db, user)
    return get_cockpit_summary(db, user, scope, f, anchor, granularity)


@router.get("/insights")
def cockpit_insights(
    date: str | None = Query(None),
    granularity: str = Query("day", pattern="^(day|week)$"),
    f: CockpitFilters = Depends(_build_cockpit_filters),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """M4 板块 3：近 7 天双轴趋势 + 店铺 / 产品 / 国家 / 组织四列矩阵 + 亏损 TOP5。"""
    anchor = parse_iso_date_or_422(date)
    scope = resolve_data_scope(db, user)
    return get_cockpit_insights(db, user, scope, f, anchor, granularity)


@router.get("/refund-skus")
def cockpit_refund_skus(
    date: str | None = Query(None),
    granularity: str = Query("day", pattern="^(day|week)$"),
    limit: int = Query(20, ge=1, le=50),
    f: CockpitFilters = Depends(_build_cockpit_filters),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """M4 板块 4：高退款子 SKU（按全平台 + 各活跃站点一次下发）。"""
    anchor = parse_iso_date_or_422(date)
    scope = resolve_data_scope(db, user)
    return get_cockpit_refund_skus(db, user, scope, f, anchor, granularity, limit=limit)


@router.get("/heatmap")
def cockpit_heatmap(
    date: str | None = Query(None),
    granularity: str = Query("day", pattern="^(day|week)$"),
    limit: int = Query(20, ge=1, le=20),
    f: CockpitFilters = Depends(_build_cockpit_filters),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """M4 板块 5：店铺 & 产品近 7 天热力排行（GMV / LOSS / ORDER / PROD）+ 订单异动 TOP5。"""
    anchor = parse_iso_date_or_422(date)
    scope = resolve_data_scope(db, user)
    return get_cockpit_heatmap(db, user, scope, f, anchor, granularity, limit=limit)


@router.get("/finance-monthly")
def cockpit_finance_monthly(
    month: str | None = Query(None),
    dimension: str = Query("platform", pattern="^(platform|department)$"),
    f: CockpitFilters = Depends(_build_cockpit_filters),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """M4 板块 6：月度财报树形表（平台维度 / 部门维度三级树）。"""
    target_month = parse_year_month_or_422(month)
    scope = resolve_data_scope(db, user)
    return get_cockpit_finance_monthly(db, user, scope, f, target_month, dimension=dimension)
