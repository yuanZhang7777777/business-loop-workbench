from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ShipmentDailyMetric, SkuPalletRecord, User, WorkItem
from ..query_filters import (
    DashboardFilters,
    apply_sku_filters,
    build_data_freshness,
    query_revenue_30d,
)
from ..scope import DataScope, resolve_data_scope
from ..security import get_current_user, is_supervisor_plus
from ..services.provisioning import aggregate_provision
from ..services.task_closure import active_dispatch_id
from ..services.response_cache import (
    filters_signature,
    get_data_version,
    response_cache,
    scope_signature,
)
from ..time_utils import bj_today
from .dashboard import _build_filters

router = APIRouter(prefix="/api/pallet", tags=["pallet"])

_PALLET_HEALTH_COLS = (
    SkuPalletRecord.id,
    SkuPalletRecord.sku,
    SkuPalletRecord.country,
    SkuPalletRecord.shop_name,
    SkuPalletRecord.supervisor_name,
    SkuPalletRecord.operator_name,
    SkuPalletRecord.warehouse_type,
    SkuPalletRecord.plm_position,
    SkuPalletRecord.listing_days,
    SkuPalletRecord.daily_sales,
    SkuPalletRecord.overseas_available_qty,
    SkuPalletRecord.public_pool_qty,
    SkuPalletRecord.local_overseas_qty,
    SkuPalletRecord.overseas_in_transit_qty,
    SkuPalletRecord.stock_value_cny,
    SkuPalletRecord.unit_cost_cny,
    active_dispatch_id(SkuPalletRecord.dispatched_item_id),
)


def _load_open_pallet_tasks(
    db: Session,
    scope: DataScope,
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    open_by_ref: dict[str, int] = {}
    open_by_sku_country: dict[tuple[str, str], int] = {}
    rows = db.execute(
        select(
            WorkItem.id,
            WorkItem.business_key,
            WorkItem.sku,
            WorkItem.country,
            WorkItem.assignee_id,
            WorkItem.supervisor_id,
        )
        .where(
            WorkItem.status.notin_(["verified", "failed_archived"]),
            WorkItem.source_category == "pallet_accrual",
        )
        .order_by(WorkItem.id.desc())
    ).all()
    for wid, bkey, sku, ctry, assignee_id, supervisor_id in rows:
        if (
            scope.user_ids is not None
            and assignee_id not in scope.user_ids
            and supervisor_id not in scope.user_ids
        ):
            continue
        if bkey and str(bkey).startswith("snap:"):
            open_by_ref.setdefault(str(bkey)[5:], int(wid))
        if sku:
            open_by_sku_country.setdefault((str(sku), str(ctry or "")), int(wid))
    return open_by_ref, open_by_sku_country


def _refresh_pre_warning_dispatched(
    db: Session,
    scope: DataScope,
    pre_warning_top: list[dict],
) -> None:
    """缓存命中后实时回查 pre_warning_top 的 dispatched_item_id（§4.5.12）。"""
    if not pre_warning_top:
        return
    open_by_ref, open_by_sku_country = _load_open_pallet_tasks(db, scope)
    rec_ids = [int(item["sku_record_id"]) for item in pre_warning_top if item.get("sku_record_id") is not None]
    rec_dispatched: dict[int, int | None] = {}
    if rec_ids:
        for rid, did in db.execute(
            select(SkuPalletRecord.id, active_dispatch_id(SkuPalletRecord.dispatched_item_id)).where(SkuPalletRecord.id.in_(rec_ids))
        ).all():
            rec_dispatched[int(rid)] = int(did) if did is not None else None

    for item in pre_warning_top:
        sku_rec_id = item.get("sku_record_id")
        sku_code = str(item.get("sku") or "")
        country_code = str(item.get("country") or "")
        dispatched_id = rec_dispatched.get(int(sku_rec_id)) if sku_rec_id is not None else None
        if dispatched_id is None and open_by_ref:
            dispatched_id = (
                open_by_ref.get(f"pallet_prov:{sku_code}:{country_code}")
                or open_by_ref.get(f"pallet_pre:{sku_code}:{country_code}")
                or open_by_ref.get(f"prov:{sku_code}:{country_code}")
                or (open_by_ref.get(f"prov:sku:{sku_rec_id}") if sku_rec_id is not None else None)
            )
        if dispatched_id is None and open_by_sku_country:
            dispatched_id = open_by_sku_country.get((sku_code, country_code))
        item["dispatched_item_id"] = dispatched_id


@router.get("/health")
def get_pallet_health(
    f: DashboardFilters = Depends(_build_filters),
    pre_top: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """货盘健康度总览与经理 12/11 月度死库计提双红线看板（收入窗口固定近 30 天，不受 days 影响）。"""
    scope = resolve_data_scope(db, user)
    include_teams = is_supervisor_plus(user)
    cache_key = (
        "pallet.health",
        get_data_version(db),
        scope_signature(scope),
        include_teams,
        filters_signature(f, include_days=False),
        pre_top,
    )
    cached = response_cache.get(cache_key)
    if cached is not None:
        _refresh_pre_warning_dispatched(db, scope, cached.get("pre_warning_top", []))
        return cached

    latest_date = (
        db.scalar(
            select(func.max(ShipmentDailyMetric.biz_date)).where(
                ShipmentDailyMetric.scope_profile == f.scope_profile
            )
        )
        or (bj_today() - timedelta(days=1)).strftime("%Y-%m-%d")
    )

    # 筛选栏可选项（仅基于用户权限，不受当前已选筛选收窄影响）
    opt_q = select(
        SkuPalletRecord.supervisor_name,
        SkuPalletRecord.unit_name,
        SkuPalletRecord.platform,
        SkuPalletRecord.country,
        SkuPalletRecord.goods_tier,
        SkuPalletRecord.warehouse_type,
    )
    if scope.display_names is not None:
        opt_q = opt_q.where(SkuPalletRecord.operator_name.in_(scope.display_names))
    opt_rows = list(db.execute(opt_q.distinct()).all())
    filter_options = {
        "supervisors": sorted({r[0] for r in opt_rows if r[0]}),
        "departments": sorted({r[1] for r in opt_rows if r[1]}),
        "platforms": sorted({r[2] for r in opt_rows if r[2]}),
        "countries": sorted({r[3] for r in opt_rows if r[3]}),
        "goods_tiers": sorted({r[4] for r in opt_rows if r[4]}),
        "warehouse_types": sorted({r[5] for r in opt_rows if r[5]}),
    }

    # 列元组轻量查询（不实例化 ORM 实体，大样本 4-5 万行低内存高吞吐）
    sku_rows = list(db.execute(apply_sku_filters(select(*_PALLET_HEALTH_COLS), scope, f)).all())
    revenue_30d_cny, revenue_by_supervisor, revenue_by_operator = query_revenue_30d(
        db, scope, f, latest_date
    )

    # 回查权限范围内进行中的月度计提待办，支持通过 ref_key 或 (sku, country) 回填 dispatched_item_id
    open_by_ref, open_by_sku_country = _load_open_pallet_tasks(db, scope)

    agg = aggregate_provision(
        sku_rows=sku_rows,
        revenue_30d_cny=revenue_30d_cny,
        revenue_by_supervisor=revenue_by_supervisor,
        include_teams=include_teams,
        pre_top=pre_top,
        revenue_by_operator=revenue_by_operator,
        open_task_by_ref=open_by_ref,
        open_task_by_sku_country=open_by_sku_country,
    )

    payload = {
        "biz_date": latest_date,
        "rule": agg["rule"],
        "summary": agg["summary"],
        "health_structure": agg["health_structure"],
        "teams": agg["teams"],
        "pre_warning_top": agg["pre_warning_top"],
        "filter_options": filter_options,
        "data_freshness": build_data_freshness(db, latest_date),
        "data_scope": scope.to_dict(),
    }
    response_cache.set(cache_key, payload)
    return payload
