from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import AliasChoices, BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..database import get_db
from ..erp_matcher import resolve_erp_owner
from ..models import (
    ClearanceTargetProgress,
    JitiDailyTrend,
    LossOrderDetail,
    ShipmentDailyMetric,
    ShopListingMetric,
    SkuPalletRecord,
    UpstreamHealth,
    User,
    WorkBatch,
    WorkItem,
    WorkItemEvent,
    iso_utc,
    utcnow,
)
from ..notifications import queue_notification
from ..query_filters import (
    DashboardFilters,
    apply_ship_filters as _apply_ship_filters,
    apply_shop_listing_filters as _apply_shop_listing_filters,
    apply_sku_filters as _apply_sku_filters,
    build_data_freshness as _build_data_freshness,
    pct as _pct,
    query_revenue_30d as _query_revenue_30d,
)
from ..scope import DataScope, resolve_data_scope
from ..security import get_current_user, is_supervisor_plus, require_supervisor_plus
from ..services.dashboard_sku_sort import sku_order, sort_skus
from ..services.dispatch_guard import dispatch_record, is_panel_source, link_dispatch_record, panel_owner
from ..services.risk_metrics import RADAR_METRICS, freeze_risk, shop_margin
from ..services.clearance_ledger import LEDGER_FIELDS, ledger_page as page_ledger, ledger_source
from ..services.cockpit_common import parse_iso_date_or_422
from ..services.dashboard_losses import (
    EXEMPT_NORMAL_LOSS, get_dashboard_losses, grouped_order_losses, latest_f01_date,
    overview_order_losses, visible_loss_lines,
)
from ..services.provisioning import (
    HEALTH_BUCKET_META,
    SkuProvisionResult,
    combine_traffic_light,
    compute_sku_provision_for_record,
    compute_sku_provision_tuple,
    evaluate_target_status,
)
from ..services.task_closure import record_identity, refresh_dispatch_links
from ..services.user_offboarding import lock_organization
from ..services.response_cache import (
    invalidate_tasks,
    filters_signature,
    get_data_version,
    response_cache,
    scope_signature,
)
from ..time_utils import bj_deadline_end_of_day, bj_today, month_time_progress_pct

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

_SHIP_LIGHT_COLS = (
    ShipmentDailyMetric.biz_date,
    ShipmentDailyMetric.country,
    ShipmentDailyMetric.platform,
    ShipmentDailyMetric.goods_tier,
    ShipmentDailyMetric.warehouse_type,
    ShipmentDailyMetric.inventory_bucket,
    ShipmentDailyMetric.unit_name,
    ShipmentDailyMetric.supervisor_name,
    ShipmentDailyMetric.operator_name,
    ShipmentDailyMetric.shop_name,
    ShipmentDailyMetric.order_cnt,
    ShipmentDailyMetric.shipped_qty,
    ShipmentDailyMetric.revenue_cny,
    ShipmentDailyMetric.cost_cny,
    ShipmentDailyMetric.platform_fee_cny,
    ShipmentDailyMetric.first_leg_fee_cny,
    ShipmentDailyMetric.marketing_fee_cny,
    ShipmentDailyMetric.refund_cny,
    ShipmentDailyMetric.shipping_fee_cny,
    ShipmentDailyMetric.deadstock_profit_cny,
    ShipmentDailyMetric.online_profit_cny,
)

_SKU_LIGHT_COLS = (
    SkuPalletRecord.id,
    SkuPalletRecord.country,
    SkuPalletRecord.platform,
    SkuPalletRecord.shop_name,
    SkuPalletRecord.sku,
    SkuPalletRecord.goods_tier,
    SkuPalletRecord.warehouse_type,
    SkuPalletRecord.inventory_bucket,
    SkuPalletRecord.plm_position,
    SkuPalletRecord.unit_name,
    SkuPalletRecord.supervisor_name,
    SkuPalletRecord.operator_name,
    SkuPalletRecord.listing_days,
    SkuPalletRecord.stock_age_days,
    SkuPalletRecord.is_broken_zero,
    SkuPalletRecord.daily_sales,
    SkuPalletRecord.sales_30d_qty,
    SkuPalletRecord.overseas_available_qty,
    SkuPalletRecord.public_pool_qty,
    SkuPalletRecord.overseas_in_transit_qty,
    SkuPalletRecord.local_overseas_qty,
    SkuPalletRecord.unit_cost_cny,
    SkuPalletRecord.stock_value_cny,
    SkuPalletRecord.turnover_days,
    SkuPalletRecord.margin_rate,
    SkuPalletRecord.is_accrual,
    SkuPalletRecord.stock_alert,
    SkuPalletRecord.special_tag,
)

_OVERVIEW_SKU_COLS = (
    SkuPalletRecord.goods_tier,
    SkuPalletRecord.warehouse_type,
    SkuPalletRecord.listing_days,
    SkuPalletRecord.daily_sales,
    SkuPalletRecord.overseas_available_qty,
    SkuPalletRecord.public_pool_qty,
    SkuPalletRecord.overseas_in_transit_qty,
    SkuPalletRecord.local_overseas_qty,
    SkuPalletRecord.unit_cost_cny,
    SkuPalletRecord.stock_value_cny,
    SkuPalletRecord.is_accrual,
)

COUNTRY_ZH = {"TH": "泰国", "PH": "菲律宾", "MY": "马来西亚", "VN": "越南", "BR": "巴西", "ID": "印尼"}
COUNTRY_ZH_TO_CODE = {v: k for k, v in COUNTRY_ZH.items()}


def _build_filters(
    days: int = Query(7, ge=1, le=35),
    supervisor: str = Query("all"),
    department: str = Query("all"),
    pallet: str = Query("all"),
    goods_tier: str = Query("all"),
    warehouse_type: str = Query("all"),
    platform: str = Query("all"),
    country: str = Query("all"),
    age_bucket: str = Query("all"),
    accrual_only: bool = Query(False),
) -> DashboardFilters:
    pl = pallet if pallet in {"all", "normal", "clearance"} else "all"
    ab = age_bucket if age_bucket in {"all", "new_60", "old_60"} else "all"
    return DashboardFilters(
        days=days,
        scope_profile="F01",
        supervisor=supervisor or "all",
        department=department or "all",
        pallet=pl,
        goods_tier=goods_tier or "all",
        warehouse_type=warehouse_type or "all",
        platform=platform or "all",
        country=country or "all",
        age_bucket=ab,
        accrual_only=accrual_only,
    )


def _filter_options(db: Session, scope: DataScope, profile: str, radar_min_date: str):
    # 筛选栏可选项（仅基于用户权限，不受当前已选筛选收窄影响）
    opt_ship_q = select(
        ShipmentDailyMetric.supervisor_name,
        ShipmentDailyMetric.unit_name,
        ShipmentDailyMetric.platform,
        ShipmentDailyMetric.country,
    ).where(ShipmentDailyMetric.scope_profile == profile, ShipmentDailyMetric.biz_date >= radar_min_date)
    if scope.display_names is not None:
        opt_ship_q = opt_ship_q.where(ShipmentDailyMetric.operator_name.in_(scope.display_names))
    opt_rows = list(db.execute(opt_ship_q.distinct()).all())
    return _options_from_rows(opt_rows)


def _options_from_rows(opt_rows):
    return {
        "supervisors": sorted({r[0] for r in opt_rows if r[0]}),
        "departments": sorted({r[1] for r in opt_rows if r[1]}),
        "platforms": sorted({r[2] for r in opt_rows if r[2]}),
        "countries": sorted({r[3] for r in opt_rows if r[3]}),
    }

@router.get("/meta")
def dashboard_meta(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """非总览页只读筛选项与新鲜度，不触发总览财务、风险与榜单计算。"""
    scope = resolve_data_scope(db, user)
    latest = latest_f01_date(db, "F01") or (bj_today() - timedelta(days=1)).isoformat()
    start = (date.fromisoformat(latest) - timedelta(days=6)).isoformat()
    return {
        "biz_date": latest,
        "filter_options": _filter_options(db, scope, "F01", start),
        "data_freshness": _build_data_freshness(db, latest),
    }


@router.get("/overview")
def dashboard_overview(
    f: DashboardFilters = Depends(_build_filters),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scope = resolve_data_scope(db, user)
    today_bj = bj_today()
    cache_key = (
        "dashboard.overview", get_data_version(db), today_bj.isoformat(),
        scope_signature(scope), filters_signature(f, include_days=True),
    )
    return response_cache.get_or_compute(cache_key, lambda: _build_overview(db, scope, f, today_bj))


def _build_overview(db: Session, scope: DataScope, f: DashboardFilters, today_bj: date):
    latest_date = latest_f01_date(db, f.scope_profile) or (today_bj - timedelta(days=1)).isoformat()
    anchor_date = date.fromisoformat(latest_date)
    # 亏损占营收比分子、分母与 F01 下钻共用同一有效发货窗口。
    min_date = (anchor_date - timedelta(days=max(0, f.days - 1))).isoformat()
    radar_min_date = (anchor_date - timedelta(days=max(6, f.days - 1))).isoformat()

    conn = db.connection()
    # 固定累加顺序，避免执行计划变化造成半分边界舍入漂移。
    ship = ShipmentDailyMetric
    recent = _apply_ship_filters(select(*_SHIP_LIGHT_COLS), scope, f, radar_min_date)
    recent_tuples = conn.execute(recent.order_by(ship.biz_date, ship.operator_name, ship.id)).all()
    filter_options = (_filter_options(db, scope, f.scope_profile, radar_min_date) if f.is_filtered()
                      else _options_from_rows({(t[7], t[6], t[2], t[1]) for t in recent_tuples}))
    listing = ShopListingMetric
    listing_rows = conn.execute(_apply_shop_listing_filters(select(
        listing.operator_name, listing.supervisor_name, listing.weekly_listing_actual,
        listing.weekly_listing_target, listing.utilization_7d_pct, listing.is_zero_order_7d,
    ), scope, f)).all()

    ct_q = select(ClearanceTargetProgress)
    if scope.display_names is not None:
        ct_q = ct_q.where(ClearanceTargetProgress.operator_name.in_(scope.display_names))
    if f.supervisor != "all":
        ct_q = ct_q.where(ClearanceTargetProgress.supervisor_name == f.supervisor)
    if f.department != "all":
        ct_q = ct_q.where(ClearanceTargetProgress.unit_name == f.department)
    if f.goods_tier != "all":
        ct_q = ct_q.where(ClearanceTargetProgress.goods_tier == f.goods_tier)
    ct_rows = list(db.scalars(ct_q))

    # 1. 核心经营体征 KPI（单遍元组聚合，避免在 4.6 万+行上重复 20 遍属性访问）
    all_dates = sorted({t[0] for t in recent_tuples})
    cur_date = all_dates[-1] if all_dates else latest_date
    prev3_set = set(all_dates[-4:-1]) if len(all_dates) >= 2 else set()

    def _new_rate_acc() -> list[float]:
        return [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    def _acc_to_rates(a: list[float]) -> dict[str, float]:
        rv = a[0]
        return {
            "rev": rv,
            "deadstock_margin": _pct(a[1], rv),
            "online_margin": _pct(a[2], rv),
            "cost_rate": _pct(a[3], rv),
            "platform_fee_rate": _pct(a[4], rv),
            "first_leg_rate": _pct(a[5], rv),
            "ad_rate": _pct(a[6], rv),
            "refund_rate": _pct(a[7], rv),
            "shipping_rate": _pct(a[8], rv),
        }

    period_acc = _new_rate_acc()
    cur_acc = _new_rate_acc()
    prev3_acc = _new_rate_acc()
    has_prev3 = False

    total_orders = 0
    total_qty = 0
    norm_rev = 0.0
    norm_dead_gp = 0.0
    clr_rev = 0.0
    clr_dead_gp = 0.0
    plat_rev: dict[str, float] = {}
    tier_rev_gp: dict[str, list[float]] = {}
    active_shops: set[str] = set()
    day_acc: dict[str, list[float]] = {}
    op_ship: dict[str, dict] = {}
    sup_ship: dict[str, dict] = {}
    radar_buckets: dict[tuple[str, str, str], dict[str, Any]] = {}

    for (
        bdate, ctry, plat, gtier, _wh, inv_b, unit_n, sup_n, op_n, shop_n,
        ocnt, sqty, rev_v, cost_v, pfee_v, fleg_v, mkt_v, ref_v, sfee_v, dgp_v, ogp_v,
    ) in recent_tuples:
        if bdate == cur_date:
            cur_acc[0] += rev_v; cur_acc[1] += dgp_v; cur_acc[2] += ogp_v; cur_acc[3] += cost_v
            cur_acc[4] += pfee_v; cur_acc[5] += fleg_v; cur_acc[6] += mkt_v; cur_acc[7] += ref_v; cur_acc[8] += sfee_v
            rk = (sup_n, plat, ctry)
            rb = radar_buckets.get(rk)
            if rb is None:
                rb = {"cur": _new_rate_acc(), "prev": _new_rate_acc(), "has_cur": False, "has_prev": False, "shops": {}}
                radar_buckets[rk] = rb
            rb["has_cur"] = True
            ca = rb["cur"]
            ca[0] += rev_v; ca[1] += dgp_v; ca[2] += ogp_v; ca[3] += cost_v
            ca[4] += pfee_v; ca[5] += fleg_v; ca[6] += mkt_v; ca[7] += ref_v; ca[8] += sfee_v
            sk2 = (shop_n, op_n)
            rb["shops"][sk2] = rb["shops"].get(sk2, 0.0) + rev_v
        elif bdate in prev3_set:
            has_prev3 = True
            prev3_acc[0] += rev_v; prev3_acc[1] += dgp_v; prev3_acc[2] += ogp_v; prev3_acc[3] += cost_v
            prev3_acc[4] += pfee_v; prev3_acc[5] += fleg_v; prev3_acc[6] += mkt_v; prev3_acc[7] += ref_v; prev3_acc[8] += sfee_v
            rk = (sup_n, plat, ctry)
            rb = radar_buckets.get(rk)
            if rb is None:
                rb = {"cur": _new_rate_acc(), "prev": _new_rate_acc(), "has_cur": False, "has_prev": False, "shops": {}}
                radar_buckets[rk] = rb
            rb["has_prev"] = True
            pa = rb["prev"]
            pa[0] += rev_v; pa[1] += dgp_v; pa[2] += ogp_v; pa[3] += cost_v
            pa[4] += pfee_v; pa[5] += fleg_v; pa[6] += mkt_v; pa[7] += ref_v; pa[8] += sfee_v

        if bdate < min_date:
            continue

        total_orders += ocnt
        total_qty += sqty
        period_acc[0] += rev_v; period_acc[1] += dgp_v; period_acc[2] += ogp_v; period_acc[3] += cost_v
        period_acc[4] += pfee_v; period_acc[5] += fleg_v; period_acc[6] += mkt_v; period_acc[7] += ref_v; period_acc[8] += sfee_v
        if shop_n:
            active_shops.add(shop_n)
        plat_rev[plat] = plat_rev.get(plat, 0.0) + rev_v

        tg = tier_rev_gp.get(gtier)
        if tg is None:
            tier_rev_gp[gtier] = [rev_v, dgp_v]
        else:
            tg[0] += rev_v; tg[1] += dgp_v

        da = day_acc.get(bdate)
        if da is None:
            da = [0.0] * 10
            day_acc[bdate] = da
        da[0] += rev_v; da[1] += dgp_v; da[2] += ogp_v; da[3] += cost_v; da[4] += mkt_v; da[5] += ref_v
        if inv_b == "正常货盘":
            norm_rev += rev_v; norm_dead_gp += dgp_v
            da[6] += rev_v; da[7] += dgp_v
        elif inv_b == "清仓淘汰盘":
            clr_rev += rev_v; clr_dead_gp += dgp_v
            da[8] += rev_v; da[9] += dgp_v

        o = op_ship.get(op_n)
        if o is None:
            o = {
                "operator_name": op_n, "supervisor_name": sup_n, "unit_name": unit_n, "goods_tier": gtier,
                "orders": 0, "rev": 0.0, "dead_gp": 0.0, "online_gp": 0.0,
                "norm_rev": 0.0, "norm_gp": 0.0, "ad": 0.0, "refund": 0.0,
            }
            op_ship[op_n] = o
        o["orders"] += ocnt; o["rev"] += rev_v; o["dead_gp"] += dgp_v; o["online_gp"] += ogp_v
        o["ad"] += mkt_v; o["refund"] += ref_v
        if inv_b == "正常货盘":
            o["norm_rev"] += rev_v; o["norm_gp"] += dgp_v

        sp = sup_ship.get(sup_n)
        if sp is None:
            sp = {"supervisor_name": sup_n, "orders": 0, "rev": 0.0, "dead_gp": 0.0, "online_gp": 0.0, "ad": 0.0, "refund": 0.0, "ops": set()}
            sup_ship[sup_n] = sp
        sp["orders"] += ocnt; sp["rev"] += rev_v; sp["dead_gp"] += dgp_v; sp["online_gp"] += ogp_v
        sp["ad"] += mkt_v; sp["refund"] += ref_v; sp["ops"].add(op_n)

    total_rev, total_dead_gp, total_online_gp = period_acc[0], period_acc[1], period_acc[2]
    total_ad, total_refund = period_acc[6], period_acc[7]
    cur_rates = _acc_to_rates(cur_acc)
    prev_rates = _acc_to_rates(prev3_acc)
    period_rates = _acc_to_rates(period_acc)

    deadstock_delta_3d = round(cur_rates["deadstock_margin"] - prev_rates["deadstock_margin"], 2) if has_prev3 else 0.0
    online_delta_3d = round(cur_rates["online_margin"] - prev_rates["online_margin"], 2) if has_prev3 else 0.0

    rate_health = [
        {
            "label": label, "key": key, "value_pct": period_rates[key], "latest_pct": cur_rates[key],
            "delta_3d_pp": round(cur_rates[key] - prev_rates[key], 2) if has_prev3 else 0.0,
            "is_risk": has_prev3 and round(cur_rates[key] - prev_rates[key], 2) > 2.0,
        }
        for label, key in [
            ("商品成本率", "cost_rate"), ("营销费率", "ad_rate"), ("平台费率", "platform_fee_rate"),
            ("头程费率", "first_leg_rate"), ("退款率", "refund_rate"),
        ]
    ]

    plat_colors = {"Shopee": "#ee4d2d", "TikTok": "#0f172a", "Lazada": "#1d4ed8", "Temu": "#f97316"}
    platform_mix = [
        {"platform": p, "revenue_cny": round(v, 2), "pct": _pct(v, total_rev), "color": plat_colors.get(p, "#64748b")}
        for p, v in sorted(plat_rev.items(), key=lambda kv: -kv[1])
    ]

    # 跨分桶、跨主管的订单分别在各自可见范围内合并盈亏。
    losses = visible_loss_lines(scope, f, min_date, latest_date)
    total_loss_cny, normal_loss_cnt, normal_loss_total, sup_loss, op_loss = overview_order_losses(db, losses)

    # 全量在库货盘 + 月度计提 + 周期/大小货结构（单遍纯元组计算）
    stock_val_raw = 0.0
    overseas_avail = 0
    public_pool = 0
    aging_180_raw = 0.0
    accrual_raw = 0.0
    total_os_onhand_val_raw = 0.0
    total_prov_raw = 0.0
    total_pre_raw = 0.0
    age_stats = [[0, 0, 0.0], [0, 0, 0.0], [0, 0, 0.0], [0, 0, 0.0]]
    tier_sku_stats: dict[str, list[Any]] = {}

    sku_tuples = conn.execute(_apply_sku_filters(select(*_OVERVIEW_SKU_COLS), scope, f))
    for gtier, wh_t, ldays, ds, oa, pp, oit, lo, ucost, sval, is_acc in sku_tuples:
        sv = float(sval) if sval and sval > 0.0 else 0.0
        stock_val_raw += sv
        overseas_avail += oa
        public_pool += pp
        if ldays >= 180:
            aging_180_raw += sv
            ai = 3
        elif ldays > 120:
            ai = 2
        elif ldays > 60:
            ai = 1
        else:
            ai = 0
        age_stats[ai][0] += 1; age_stats[ai][1] += oa; age_stats[ai][2] += sv
        if is_acc:
            accrual_raw += sv
        ts = tier_sku_stats.get(gtier)
        if ts is None:
            tier_sku_stats[gtier] = [1, sv]
        else:
            ts[0] += 1; ts[1] += sv

        (
            _oh, _tr, _ucr, _el, _rd, _rq, _eq,
            prov_raw, _prov_cny, _pre_w, pre_raw, _pre_cny, _dth, _hb, os_val_raw,
        ) = compute_sku_provision_tuple(wh_t, ldays, ds, oa, pp, lo, oit, sv, ucost)
        total_os_onhand_val_raw += os_val_raw
        total_prov_raw += prov_raw
        total_pre_raw += pre_raw

    stock_val = round(stock_val_raw, 2)
    aging_180_val = round(aging_180_raw, 2)
    accrual_val = round(accrual_raw, 2)
    sku_count_total = sum(a[0] for a in age_stats)

    # 清仓进度 & 刊登活跃度
    ct_target = round(sum(c.target_value_cny for c in ct_rows), 2)
    ct_consumed = round(sum(c.consumed_value_cny for c in ct_rows), 2)
    time_progress_pct = month_time_progress_pct()
    target_pace = max(time_progress_pct, 5.0)
    ct_lag = sum(1 for c in ct_rows if c.target_value_cny > 0 and _pct(c.consumed_value_cny, c.target_value_cny) < target_pace * 0.75)

    wk_target_sum = sum(l.weekly_listing_target for l in listing_rows)
    wk_actual_sum = sum(l.weekly_listing_actual for l in listing_rows)
    weekly_listing_rate = _pct(wk_actual_sum, wk_target_sum)
    avg_util_7d = round(sum(l.utilization_7d_pct for l in listing_rows) / len(listing_rows), 1) if listing_rows else 0.0
    zero_order_7d_cnt = sum(1 for l in listing_rows if l.is_zero_order_7d)
    active_shop_count = len(active_shops)
    total_shop_count = max(len(listing_rows), active_shop_count)

    # 2. >2pp 风险/改善雷达 & 上线毛利绝对 ¥ 拖累排行
    prev_days_cnt = max(1, len(prev3_set))
    r_risks: list[dict] = []
    if len(all_dates) < 2:
        risk_radar = {"risks": [], "improvements": [], "rule_note": "至少需要连续 2 天数据计算异动"}
        margin_drag_ranking = {"basis": "online_profit", "compare": "latest_vs_prev3_avg", "total_drag_cny": 0.0, "items": []}
    else:
        expense_specs = [
            ("营销费率", "ad_rate"), ("商品成本率", "cost_rate"), ("退款率", "refund_rate"),
            ("平台费率", "platform_fee_rate"), ("头程费率", "first_leg_rate"), ("尾程运费率", "shipping_rate"),
        ]
        r_imps: list[dict] = []
        drag_items: list[dict] = []
        total_drag_raw = 0.0
        for (sup, plat, ctry), rb in radar_buckets.items():
            if not rb["has_cur"] or not rb["has_prev"]:
                continue
            cm = _acc_to_rates(rb["cur"])
            pm = _acc_to_rates(rb["prev"])
            top_shop, top_op = max(rb["shops"].items(), key=lambda kv: kv[1])[0]
            if cm["rev"] >= 500:
                for mlabel, mkey, direction in RADAR_METRICS:
                    cur_val = cm[mkey]
                    prev_val = pm[mkey]
                    delta_pp = round(cur_val - prev_val, 2)
                    if abs(delta_pp) <= 2.0:
                        continue
                    is_risk = (delta_pp < -2.0) if direction == "higher_better" else (delta_pp > 2.0)
                    impact = round(abs(delta_pp) * (cm["rev"] ** 0.35), 2)
                    item = {
                        "key": f"{sup}:{plat}:{ctry}:{mkey}",
                        "supervisor_name": sup,
                        "platform": plat,
                        "country": ctry,
                        "country_zh": COUNTRY_ZH.get(ctry, ctry),
                        "metric_label": mlabel, "metric_key": mkey,
                        "current_pct": cur_val,
                        "prev3_pct": prev_val,
                        "delta_pp": delta_pp,
                        "revenue_cny": round(cm["rev"], 2),
                        "top_shop": top_shop,
                        "top_operator": top_op,
                        "impact_score": impact,
                    }
                    (r_risks if is_risk else r_imps).append(item)

            rev_latest = rb["cur"][0]
            profit_latest = rb["cur"][2]
            rev_base_avg = rb["prev"][0] / prev_days_cnt
            profit_base_avg = rb["prev"][2] / prev_days_cnt
            delta_profit = profit_latest - profit_base_avg
            if round(delta_profit, 2) < 0.0:
                total_drag_raw += delta_profit
                rate_deltas = [(lbl, round(cm[fld] - pm[fld], 1)) for lbl, fld in expense_specs]
                pos_deltas = [d for d in rate_deltas if d[1] > 0.0]
                if pos_deltas:
                    top_l, top_d = max(pos_deltas, key=lambda x: x[1])
                    main_driver = f"{top_l} +{top_d:.1f}pp"
                elif rev_latest < rev_base_avg:
                    main_driver = "营收规模下滑"
                else:
                    top_l, top_d = max(rate_deltas, key=lambda x: abs(x[1]))
                    main_driver = f"{top_l} {top_d:+.1f}pp"
                drag_items.append({
                    "supervisor_name": sup, "platform": plat, "country": ctry,
                    "country_zh": COUNTRY_ZH.get(ctry, ctry),
                    "revenue_latest_cny": round(rev_latest, 2),
                    "profit_latest_cny": round(profit_latest, 2),
                    "profit_base_avg_cny": round(profit_base_avg, 2),
                    "delta_profit_cny": round(delta_profit, 2),
                    "margin_latest_pct": cm["online_margin"],
                    "delta_margin_pp": round(cm["online_margin"] - pm["online_margin"], 2),
                    "main_driver": main_driver, "top_shop": top_shop, "top_operator": top_op,
                })
        r_risks.sort(key=lambda x: (-x["impact_score"], -abs(x["delta_pp"])))
        r_imps.sort(key=lambda x: (-x["impact_score"], -abs(x["delta_pp"])))
        drag_items.sort(key=lambda x: (x["delta_profit_cny"], x["delta_margin_pp"], x["supervisor_name"]))
        risk_radar = {
            "biz_date": cur_date,
            "risks": r_risks[:6],
            "improvements": r_imps[:6],
            "total_risk_count": len(r_risks),
            "total_improvement_count": len(r_imps),
            "rule_note": "对比昨日与前 3 日均值，变动超 2pp 自动预警（费率上涨为风险、死库前毛利率下滑为风险；按营收权重×幅度排序）",
        }
        margin_drag_ranking = {
            "basis": "online_profit", "compare": "latest_vs_prev3_avg",
            "total_drag_cny": round(total_drag_raw, 2), "items": drag_items[:10],
        }

    # 2.5 全量货盘月度计提 KPI（同筛选范围、收入窗口固定近 30 天）
    rev_30d_cny, _, _ = _query_revenue_30d(db, scope, f, latest_date)
    rev_30d_raw = max(0.0, float(rev_30d_cny or 0.0))
    prov_to_rev_raw = (total_prov_raw / rev_30d_raw * 100.0) if rev_30d_raw > 1e-9 else None
    prov_to_stock_raw = (total_prov_raw / total_os_onhand_val_raw * 100.0) if total_os_onhand_val_raw > 1e-9 else None
    pallet_provision_kpi = {
        "prov_amount_cny": round(total_prov_raw, 2),
        "prov_to_revenue_pct": round(prov_to_rev_raw, 2) if prov_to_rev_raw is not None else None,
        "prov_to_stock_pct": round(prov_to_stock_raw, 2) if prov_to_stock_raw is not None else None,
        "overall_status": combine_traffic_light(
            evaluate_target_status(prov_to_rev_raw, 2.0),
            evaluate_target_status(prov_to_stock_raw, 15.0),
        ),
        "pre_warning_amount_cny": round(total_pre_raw, 2),
    }

    # 3. 7/N 日双毛利 & 关键费率走势
    daily_trend = [
        {
            "biz_date": dt, "total_rev": round(da[0], 2),
            "deadstock_margin": _pct(da[1], da[0]), "online_margin": _pct(da[2], da[0]),
            "normal_margin": _pct(da[7], da[6]), "clearance_margin": _pct(da[9], da[8]),
            "ad_rate": _pct(da[4], da[0]), "refund_rate": _pct(da[5], da[0]), "cost_rate": _pct(da[3], da[0]),
        }
        for dt, da in sorted(day_acc.items())
    ]

    # 4. 上架周期货值分布 & 大小货结构
    age_meta = [
        ("0-60天(新品期)", "#10b981"), ("61-120天(成长期)", "#3b82f6"),
        ("121-180天(长周期预警)", "#f59e0b"), ("180天+(超长周期清理)", "#ef4444"),
    ]
    stock_age_buckets = []
    for idx_a, (label, color) in enumerate(age_meta):
        cnt_a, av_a, val_a = age_stats[idx_a]
        val_r = round(val_a, 2)
        stock_age_buckets.append({
            "label": label, "color": color, "sku_count": cnt_a,
            "available_qty": av_a, "stock_value_cny": val_r, "pct": _pct(val_r, stock_val),
        })

    tier_defs = [("纯小货", "#2563eb"), ("深圳小货(17部)", "#7c3aed"), ("大货(15+16部)", "#0f766e")]
    goods_tier_buckets = []
    for tname, color in tier_defs:
        trev_raw, tgp_raw = tier_rev_gp.get(tname, [0.0, 0.0])
        tcnt, tval_raw = tier_sku_stats.get(tname, [0, 0.0])
        trev = round(trev_raw, 2)
        tval = round(tval_raw, 2)
        goods_tier_buckets.append({
            "tier": tname, "color": color, "revenue_cny": trev,
            "margin_pct": _pct(tgp_raw, trev), "sku_count": tcnt,
            "stock_value_cny": tval, "stock_pct": _pct(tval, stock_val),
        })

    # 5. 数据更新状态（仅温和呈现，不暴露底层表名）
    data_freshness = _build_data_freshness(db, latest_date)

    # 6. 主管维 & 运营维经营龙虎榜（op_ship / sup_ship / op_loss / sup_loss 均已单遍算完）
    op_list_map: dict[str, tuple[int, int]] = {}
    sup_list_map: dict[str, tuple[int, int]] = {}
    for l in listing_rows:
        a, t = op_list_map.get(l.operator_name, (0, 0))
        op_list_map[l.operator_name] = (a + l.weekly_listing_actual, t + l.weekly_listing_target)
        sa, st = sup_list_map.get(l.supervisor_name, (0, 0))
        sup_list_map[l.supervisor_name] = (sa + l.weekly_listing_actual, st + l.weekly_listing_target)

    ct_by_op = {c.operator_name: c for c in ct_rows}
    ct_by_sup: dict[str, tuple[float, float]] = {}
    for c in ct_rows:
        cc, ct = ct_by_sup.get(c.supervisor_name, (0.0, 0.0))
        ct_by_sup[c.supervisor_name] = (cc + c.consumed_value_cny, ct + c.target_value_cny)

    risk_cnt_by_sup: dict[str, int] = {}
    for rk in r_risks:
        risk_cnt_by_sup[rk["supervisor_name"]] = risk_cnt_by_sup.get(rk["supervisor_name"], 0) + 1

    supervisor_summary = []
    for sname, sp in sup_ship.items():
        cc, ct = ct_by_sup.get(sname, (0.0, 0.0))
        la, lt = sup_list_map.get(sname, (0, 0))
        supervisor_summary.append(
            {
                "supervisor_name": sname,
                "member_count": len(sp["ops"]),
                "order_cnt": sp["orders"],
                "revenue_cny": round(sp["rev"], 2),
                "deadstock_margin_pct": _pct(sp["dead_gp"], sp["rev"]),
                "online_margin_pct": _pct(sp["online_gp"], sp["rev"]),
                "ad_rate_pct": _pct(sp["ad"], sp["rev"]),
                "refund_rate_pct": _pct(sp["refund"], sp["rev"]),
                "normal_loss_cny": sup_loss.get(sname, 0.0),
                "clearance_rate_pct": _pct(cc, ct),
                "weekly_listing_rate_pct": _pct(la, lt),
                "risk_count": risk_cnt_by_sup.get(sname, 0),
            }
        )
    supervisor_summary.sort(key=lambda x: (-x["risk_count"], -x["normal_loss_cny"], -x["revenue_cny"]))

    all_op_names = sorted(set(op_ship.keys()) | set(ct_by_op.keys()))
    leaderboard = []
    for name in all_op_names:
        s = op_ship.get(name, {})
        c = ct_by_op.get(name)
        target = c.target_value_cny if c else 0.0
        consumed = c.consumed_value_cny if c else 0.0
        c_rate = _pct(consumed, target)
        if target > 0 and c_rate >= target_pace:
            band = "进度达标"
        elif target > 0 and c_rate < target_pace * 0.75:
            band = "进度滞后"
        else:
            band = "推进中"
        la, lt = op_list_map.get(name, (0, 0))
        rev = round(s.get("rev", 0.0), 2)
        leaderboard.append(
            {
                "operator_name": name,
                "supervisor_name": s.get("supervisor_name") or (c.supervisor_name if c else ""),
                "unit_name": s.get("unit_name") or (c.unit_name if c else ""),
                "goods_tier": s.get("goods_tier") or (c.goods_tier if c else "纯小货"),
                "order_cnt": s.get("orders", 0),
                "revenue_cny": rev,
                "deadstock_margin_pct": _pct(s.get("dead_gp", 0.0), rev),
                "online_margin_pct": _pct(s.get("online_gp", 0.0), rev),
                "normal_margin_pct": _pct(s.get("norm_gp", 0.0), s.get("norm_rev", 0.0)),
                "ad_rate_pct": _pct(s.get("ad", 0.0), rev),
                "refund_rate_pct": _pct(s.get("refund", 0.0), rev),
                "loss_cny": op_loss.get(name, 0.0),
                "clearance_target_cny": round(target, 2),
                "clearance_consumed_cny": round(consumed, 2),
                "clearance_rate_pct": c_rate,
                "weekly_listing_rate_pct": _pct(la, lt),
                "band": band,
            }
        )
    leaderboard.sort(key=lambda x: (0 if x["band"] == "进度滞后" else 1, x["deadstock_margin_pct"], -x["loss_cny"]))

    payload = {
        "data_scope": scope.to_dict(),
        "biz_date": latest_date,
        "slice_label": f.summary_label(),
        "data_freshness": data_freshness,
        "filter_options": filter_options,
        "kpis": {
            "revenue_cny": round(total_rev, 2),
            "order_cnt": total_orders,
            "shipped_qty": total_qty,
            "aov_cny": round(total_rev / total_orders, 2) if total_orders else 0.0,
            "active_shop_count": active_shop_count,
            "total_shop_count": total_shop_count,
            "platform_mix": platform_mix,
            "deadstock_margin_pct": _pct(total_dead_gp, total_rev),
            "online_margin_pct": _pct(total_online_gp, total_rev),
            "deadstock_delta_3d_pp": deadstock_delta_3d,
            "online_delta_3d_pp": online_delta_3d,
            "normal_margin_pct": _pct(norm_dead_gp, norm_rev),
            "clearance_margin_pct": _pct(clr_dead_gp, clr_rev),
            "ad_rate_pct": _pct(total_ad, total_rev),
            "refund_rate_pct": _pct(total_refund, total_rev),
            "rate_health": rate_health,
            "normal_loss_count": normal_loss_cnt,
            "normal_loss_cny": normal_loss_total,
            "normal_loss_share_pct": _pct(normal_loss_total, norm_rev),
            "total_loss_cny": total_loss_cny,
            "stock_value_cny": stock_val,
            "sku_count": sku_count_total,
            "overseas_available_total": overseas_avail,
            "public_pool_total": public_pool,
            "aging_180_value_cny": aging_180_val,
            "aging_180_pct": _pct(aging_180_val, stock_val),
            "accrual_value_cny": accrual_val,
            "clearance_target_cny": ct_target,
            "clearance_consumed_cny": ct_consumed,
            "clearance_rate_pct": _pct(ct_consumed, ct_target),
            "clearance_time_progress_pct": time_progress_pct,
            "clearance_lag_count": ct_lag,
            "weekly_listing_rate_pct": weekly_listing_rate,
            "avg_utilization_7d_pct": avg_util_7d,
            "zero_order_7d_shop_count": zero_order_7d_cnt,
            "pallet_provision": pallet_provision_kpi,
        },
        "risk_radar": risk_radar,
        "margin_drag_ranking": margin_drag_ranking,
        "daily_trend": daily_trend,
        "stock_age_buckets": stock_age_buckets,
        "goods_tier_buckets": goods_tier_buckets,
        "supervisor_summary": supervisor_summary,
        "team_leaderboard": leaderboard,
    }
    return payload


def _match_shop_scene(item: dict, scene: str) -> bool:
    if scene == "loss_shop":
        return item["normal_loss_cny"] > 0 or item["deadstock_margin_pct"] < 0
    if scene == "margin_drop":
        return item["margin_delta_3d_pp"] <= -2.0
    if scene == "cost_spike":
        return item["ad_rate_pct"] >= 14.0 or item["refund_rate_pct"] >= 6.0
    if scene == "listing_lag":
        return item["weekly_listing_rate_pct"] < 80.0
    if scene == "zero_order_7d":
        return bool(item["is_zero_order_7d"])
    if scene == "vn3pf":
        return bool(item["is_vn3pf"])
    return True


@router.get("/shops")
def dashboard_shops(
    f: DashboardFilters = Depends(_build_filters),
    scene: str = Query("all"),
    search: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    anchor_date: str | None = None,
    operator: str | None = None,
    exact_shop: str | None = None,
    request: Request = None,
):
    """店铺经营与刊登动销宽表：合并 70 列核心财务 + Listing 四维统计 + 周刊登率 + 7 天利用率 + VN3pf"""
    scope = resolve_data_scope(db, user)
    today_bj = bj_today()
    anchor = parse_iso_date_or_422(anchor_date)
    # 场景和模糊搜索只作用于权限内汇总，切换它们不应重复读取发货、主档和亏损明细。
    cache_key = (
        "dashboard.shops", anchor, operator, exact_shop,
        get_data_version(db), today_bj.isoformat(), scope_signature(scope),
        filters_signature(f, include_days=True),
    )
    cached = response_cache.get_or_compute(
        cache_key, lambda: _build_shop_summary(db, scope, f, today_bj, anchor, operator, exact_shop)
    )
    all_items, scene_counts, ship_owners, min_date, end_date = cached
    kw = search.strip().lower()
    filtered = [
        x
        for x in all_items
        if _match_shop_scene(x, scene)
        and (not kw or kw in x["shop_name"].lower() or kw in x["operator_name"].lower()
             or kw in x["supervisor_name"].lower()
             or any(kw in name.lower() for name in ship_owners.get(x["shop_name"], ())))
    ]
    if scene == "all":
        filtered.sort(
            key=lambda x: (
                0 if (x["revenue_cny"] > 0 or x["normal_loss_cny"] > 0) else 1,
                0 if (x["normal_loss_cny"] > 0 or x["deadstock_margin_pct"] < 0 or x["margin_delta_3d_pp"] <= -2.0) else 1,
                -x["normal_loss_cny"],
                min(0.0, x["margin_delta_3d_pp"]),
                -x["revenue_cny"],
                x["shop_name"],
            )
        )
    else:
        filtered.sort(key=lambda x: (x["margin_delta_3d_pp"], -x["normal_loss_cny"], x["deadstock_margin_pct"], -x["revenue_cny"]))
    # 任务按用户 ID 实时回填，不进入经营汇总缓存。
    open_shop_task = {}
    if filtered:
        tasks = select(WorkItem.shop_name, WorkItem.id, WorkItem.status).where(
            WorkItem.status.notin_(["verified", "failed_archived"]), WorkItem.shop_name != ""
        )
        if scope.user_ids is not None:
            tasks = tasks.where(WorkItem.assignee_id.in_(scope.user_ids) | WorkItem.supervisor_id.in_(scope.user_ids))
        if exact_shop:
            tasks = tasks.where(WorkItem.shop_name == exact_shop)
        for name, task_id, status in db.execute(tasks.order_by(WorkItem.id.desc())):
            open_shop_task.setdefault(name, (task_id, status))
    for row in filtered:
        row["active_task_id"], row["active_task_status"] = open_shop_task.get(row["shop_name"], (None, None))
    payload = {
        "items": filtered, "total": len(filtered), "scene": scene, "scene_counts": scene_counts,
        "data_scope": scope.to_dict(), "start_date": min_date, "end_date": end_date,
    }
    # 宽表只含 JSON 标量，HTTP 直接编码，避免框架逐字段再转换一次。
    return JSONResponse(payload) if request is not None else payload


def _build_shop_summary(
    db: Session, scope: DataScope, f: DashboardFilters, today_bj: date,
    anchor: str | None, operator: str | None, exact_shop: str | None,
):
    end_date = anchor or latest_f01_date(db, f.scope_profile) or today_bj.isoformat()
    end = date.fromisoformat(end_date)
    if end.toordinal() <= max(6, f.days - 1):
        raise HTTPException(status_code=422, detail="日期超出可查询范围")
    min_date = (end - timedelta(days=f.days - 1)).isoformat()
    radar_min = (end - timedelta(days=max(6, f.days - 1))).isoformat()

    def drill(stmt, model):
        if exact_shop:
            stmt = stmt.where(model.shop_name == exact_shop)
        if operator:
            stmt = stmt.where(model.operator_name == operator)
        return stmt

    # 只取实际使用的列，按列元组展开，避免逐笔 ORM 字段查找和重复构造店铺字典。
    ship = ShipmentDailyMetric
    ships = _apply_ship_filters(select(
        ship.biz_date, ship.shop_name, ship.operator_name, ship.order_cnt, ship.shipped_qty,
        ship.revenue_cny, ship.deadstock_profit_cny, ship.online_profit_cny,
        ship.marketing_fee_cny, ship.refund_cny,
        ship.country, ship.platform, ship.goods_tier, ship.warehouse_type, ship.unit_name, ship.supervisor_name,
    ), scope, f, radar_min)
    recent_ship = db.connection().execute(drill(ships, ship).where(ship.biz_date <= end_date)).all()
    listing = ShopListingMetric
    listings = _apply_shop_listing_filters(select(
        listing.shop_name, listing.country, listing.platform, listing.goods_tier, listing.warehouse_type,
        listing.unit_name, listing.supervisor_name, listing.operator_name, listing.is_3pf, listing.is_vn3pf,
        listing.open_days, listing.total_listings, listing.effective_listings, listing.hot_listings,
        listing.new_listings_90d, listing.weekly_listing_target, listing.weekly_listing_actual,
        listing.utilization_7d_pct, listing.is_zero_order_7d,
    ), scope, f)
    listing_rows = db.connection().execute(drill(listings, listing))
    normal = drill(visible_loss_lines(scope, f, min_date, end_date), LossOrderDetail).where(
        LossOrderDetail.exempt_label == EXEMPT_NORMAL_LOSS
    )
    loss_by_shop = grouped_order_losses(db, normal, LossOrderDetail.shop_name)

    # 原口径按可见业务日对比，计算毛利差只需真实一毛和收入。短周期也保留雷达窗口。
    dates = sorted({row[0] for row in recent_ship})
    cur_date = anchor or (dates[-1] if dates else "")
    prev3_set = set([day for day in dates if day < cur_date][-3:])
    shop_cur, shop_prev = {}, {}
    listing_by_shop = {l.shop_name: l for l in listing_rows}
    # 普通查询保留主档零单店，总览下钻只显示所选期间确有发货记录的店铺。
    metadata = {} if exact_shop else listing_by_shop.copy()
    zero = dict(order_cnt=0, shipped_qty=0, rev=0.0, dead_gp=0.0, online_gp=0.0, ad=0.0, refund=0.0)
    zero.update(margin_profit=Decimal(0), margin_revenue=Decimal(0))
    totals = {}
    ship_owners: dict[str, set[str]] = {}
    for row in recent_ship:
        day, name, owner, orders, qty, rev, profit, online, ad, refund = row[:10]
        if day == cur_date:
            shop_cur.setdefault(name, []).append((profit, rev))
        elif day in prev3_set:
            shop_prev.setdefault(name, []).append((profit, rev))
        if day < min_date:
            continue
        if name not in totals:
            metadata.setdefault(name, row)
            totals[name] = zero.copy()
            ship_owners[name] = set()
        ship_owners[name].add(owner)
        s = totals[name]
        s["order_cnt"] += orders
        s["shipped_qty"] += qty
        s["rev"] += rev
        s["dead_gp"] += profit
        s["margin_profit"] += Decimal(str(profit))
        s["margin_revenue"] += Decimal(str(rev))
        s["online_gp"] += online
        s["ad"] += ad
        s["refund"] += refund

    def margin(rows):
        return _pct(sum(gp for gp, _ in rows), sum(amount for _, amount in rows))

    all_items = []
    for name, meta in metadata.items():
        s = totals.get(name, zero)
        owners = ship_owners.get(name, set())
        multiple = len(owners) > 1
        operator_name = "多人" if multiple else next(iter(owners), meta.operator_name)
        linfo = listing_by_shop.get(name)
        l_cnt, l_amt = loss_by_shop.get(name, (0, 0.0))
        c_rows, p_rows = shop_cur.get(name), shop_prev.get(name)
        m_delta = round(margin(c_rows) - margin(p_rows), 2) if c_rows and p_rows else 0.0
        wk_t = linfo.weekly_listing_target if linfo else 0
        wk_a = linfo.weekly_listing_actual if linfo else 0
        all_items.append(
            {
                "shop_name": meta.shop_name,
                "country": meta.country,
                "platform": meta.platform,
                "goods_tier": meta.goods_tier,
                "warehouse_type": meta.warehouse_type,
                "unit_name": meta.unit_name,
                "supervisor_name": meta.supervisor_name,
                "operator_name": operator_name,
                "multiple_operators": multiple,
                "order_cnt": s["order_cnt"],
                "shipped_qty": s["shipped_qty"],
                "revenue_cny": round(s["rev"], 2),
                "aov_cny": round(s["rev"] / s["order_cnt"], 2) if s["order_cnt"] else 0.0,
                "real_profit_cny": round(s["dead_gp"], 2),
                "deadstock_margin_pct": float(shop_margin(s["margin_profit"], s["margin_revenue"])),
                "online_margin_pct": _pct(s["online_gp"], s["rev"]),
                "margin_delta_3d_pp": m_delta,
                "ad_rate_pct": _pct(s["ad"], s["rev"]),
                "refund_rate_pct": _pct(s["refund"], s["rev"]),
                "loss_count": l_cnt,
                "normal_loss_cny": round(l_amt, 2),
                "is_3pf": linfo.is_3pf if linfo else False,
                "is_vn3pf": linfo.is_vn3pf if linfo else False,
                "open_days": linfo.open_days if linfo else 180,
                "has_listing_snapshot": linfo is not None,
                "total_listings": linfo.total_listings if linfo else 0,
                "effective_listings": linfo.effective_listings if linfo else 0,
                "hot_listings": linfo.hot_listings if linfo else 0,
                "new_listings_90d": linfo.new_listings_90d if linfo else 0,
                "weekly_listing_target": wk_t,
                "weekly_listing_actual": wk_a,
                "weekly_listing_rate_pct": _pct(wk_a, wk_t) if wk_t else 100.0,
                "utilization_7d_pct": linfo.utilization_7d_pct if linfo else 0.0,
                "is_zero_order_7d": bool(linfo and linfo.is_zero_order_7d),
            }
        )

    scenes = ["all", "loss_shop", "margin_drop", "cost_spike", "listing_lag", "zero_order_7d", "vn3pf"]
    scene_counts = {sc: sum(1 for x in all_items if _match_shop_scene(x, sc)) for sc in scenes}
    return all_items, scene_counts, ship_owners, min_date, end_date


def _match_sku_scene(s: SkuPalletRecord, scene: str, prov: SkuProvisionResult | None = None) -> bool:
    if scene == "profit_low_margin":
        return s.plm_position == "利润款" and s.margin_rate < 8.0
    if scene == "aging_120":
        return s.stock_age_days >= 120 or s.listing_days >= 180
    if scene == "stockout_soon":
        return s.stock_alert == "即将断货" or (s.daily_sales >= 2.0 and s.turnover_days <= 15.0)
    if scene == "zero_sales_stock":
        return s.daily_sales <= 0.1 and (s.overseas_available_qty + s.public_pool_qty) > 0
    if scene == "new_60":
        return s.listing_days <= 60
    if scene == "accrual":
        return bool(s.is_accrual)
    if scene == "prov_accrued":
        p = prov or compute_sku_provision_for_record(s)
        return p.prov_amount_cny > 0.0
    if scene == "prov_pre_warning":
        p = prov or compute_sku_provision_for_record(s)
        return p.prov_pre_warning
    if scene == "health_new_le60":
        p = prov or compute_sku_provision_for_record(s)
        return p.health_bucket == "new_le60"
    if scene == "health_healthy":
        p = prov or compute_sku_provision_for_record(s)
        return p.health_bucket == "healthy"
    return True


def _serialize_sku(s: SkuPalletRecord, prov: SkuProvisionResult | None = None) -> dict:
    p = prov or compute_sku_provision_for_record(s)
    return {
        "id": s.id,
        "country": s.country,
        "platform": s.platform,
        "shop_name": s.shop_name,
        "sku": s.sku,
        "goods_tier": s.goods_tier,
        "warehouse_type": s.warehouse_type,
        "inventory_bucket": s.inventory_bucket,
        "plm_position": s.plm_position,
        "unit_name": s.unit_name,
        "supervisor_name": s.supervisor_name,
        "operator_name": s.operator_name,
        "listing_days": s.listing_days,
        "stock_age_days": s.stock_age_days,
        "is_broken_zero": s.is_broken_zero,
        "daily_sales": s.daily_sales,
        "sales_30d_qty": s.sales_30d_qty,
        "overseas_available_qty": s.overseas_available_qty,
        "public_pool_qty": s.public_pool_qty,
        "overseas_in_transit_qty": s.overseas_in_transit_qty,
        "local_overseas_qty": s.local_overseas_qty,
        "spot_total_qty": max(s.overseas_available_qty, 0) + max(s.public_pool_qty, 0),
        "stock_value_cny": round(s.stock_value_cny, 2),
        "turnover_days": s.turnover_days,
        "margin_rate": s.margin_rate,
        "is_accrual": s.is_accrual,
        "stock_alert": s.stock_alert,
        "special_tag": s.special_tag,
        **p.to_api_fields(),
    }


@router.get("/skus")
def dashboard_skus(
    f: DashboardFilters = Depends(_build_filters),
    scene: str = Query("all"),
    search: str = Query(""),
    sort: str = Query("stock_value"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=5, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    sort_dir: str = "desc",
):
    scope = resolve_data_scope(db, user)
    kw = search.strip().lower()
    sort_key, sort_dir = sku_order(sort, sort_dir)
    data_version = get_data_version(db)
    cache_key = (
        "dashboard.skus",
        data_version,
        scope_signature(scope),
        filters_signature(f, include_days=False),
        scene,
        kw,
        sort_key, sort_dir,
        page,
        page_size,
    )
    payload = response_cache.get_or_compute(
        cache_key, lambda: _build_sku_page(db, scope, f, scene, kw, sort_key, sort_dir, page, page_size)
    )
    refresh_dispatch_links(db, SkuPalletRecord, scope, payload["items"], data_version)
    return payload


def _build_sku_page(db, scope, f, scene, kw, sort_key, sort_dir, page, page_size):
    base_rows = db.execute(_apply_sku_filters(select(*_SKU_LIGHT_COLS), scope, f)).tuples().all()

    # 单遍纯元组扫描计算 9 个场景计数并同步筛选（避免 SQLAlchemy Row 属性开销）
    scene_counts = {
        "all": len(base_rows),
        "profit_low_margin": 0,
        "aging_120": 0,
        "stockout_soon": 0,
        "zero_sales_stock": 0,
        "new_60": 0,
        "accrual": 0,
        "prov_accrued": 0,
        "prov_pre_warning": 0,
    }
    matched_rows = []
    for row in base_rows:
        wh_t = row[6]
        plm_p = row[8]
        ldays = row[12]
        sage = row[13]
        ds = row[15]
        oa = row[17]
        pp = row[18]
        oit = row[19]
        lo = row[20]
        ucost = row[21]
        sval = row[22]
        tdays = row[23]
        mrate = row[24]
        is_acc = row[25]
        salert = row[26]
        (
            _oh, _tr, _ucr, _el, _rd, _rq, _eq,
            _prov_raw, prov_cny, pre_warn, _pre_raw, pre_cny, days_to_th, h_bucket, _os_val,
        ) = compute_sku_provision_tuple(wh_t, ldays, ds, oa, pp, lo, oit, sval, ucost)

        m_plm = plm_p == "利润款" and mrate < 8.0
        m_age = sage >= 120 or ldays >= 180
        m_so = salert == "即将断货" or (ds >= 2.0 and tdays <= 15.0)
        m_zs = ds <= 0.1 and (oa + pp) > 0
        m_n60 = ldays <= 60
        m_acc = bool(is_acc)
        m_pa = prov_cny > 0.0
        if m_plm:
            scene_counts["profit_low_margin"] += 1
        if m_age:
            scene_counts["aging_120"] += 1
        if m_so:
            scene_counts["stockout_soon"] += 1
        if m_zs:
            scene_counts["zero_sales_stock"] += 1
        if m_n60:
            scene_counts["new_60"] += 1
        if m_acc:
            scene_counts["accrual"] += 1
        if m_pa:
            scene_counts["prov_accrued"] += 1
        if pre_warn:
            scene_counts["prov_pre_warning"] += 1

        if scene == "all":
            ok = True
        elif scene == "profit_low_margin":
            ok = m_plm
        elif scene == "aging_120":
            ok = m_age
        elif scene == "stockout_soon":
            ok = m_so
        elif scene == "zero_sales_stock":
            ok = m_zs
        elif scene == "new_60":
            ok = m_n60
        elif scene == "accrual":
            ok = m_acc
        elif scene == "prov_accrued":
            ok = m_pa
        elif scene == "prov_pre_warning":
            ok = pre_warn
        elif scene == "health_new_le60":
            ok = h_bucket == "new_le60"
        elif scene == "health_healthy":
            ok = h_bucket == "healthy"
        else:
            ok = True

        if not ok:
            continue
        if kw and not (
            kw in row[4].lower()
            or kw in row[3].lower()
            or kw in row[11].lower()
            or kw in plm_p.lower()
        ):
            continue
        matched_rows.append((row, prov_cny, pre_cny, days_to_th, _oh, _eq, _rd, _ucr))

    sort_skus(matched_rows, sort_key, sort_dir)

    total = len(matched_rows)
    start = (page - 1) * page_size
    page_rows = matched_rows[start : start + page_size]

    _sku_col_names = tuple(c.key for c in _SKU_LIGHT_COLS)
    payload = {
        "items": [_serialize_sku(SimpleNamespace(**dict(zip(_sku_col_names, row)))) for row, *_ in page_rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "scene": scene,
        "sort": sort_key,
        "scene_counts": scene_counts,
        "data_scope": scope.to_dict(),
    }
    return payload


@router.get("/skus/export")
def export_dashboard_skus(
    f: DashboardFilters = Depends(_build_filters),
    scene: str = Query("all"),
    search: str = Query(""),
    sort: str = Query("stock_value"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    sort_dir: str = "desc",
):
    scope = resolve_data_scope(db, user)
    base_rows = list(db.execute(_apply_sku_filters(select(*_SKU_LIGHT_COLS), scope, f)).all())
    enriched = [(r, compute_sku_provision_for_record(r)) for r in base_rows]
    kw = search.strip().lower()
    filtered = [
        (r, p.prov_amount_cny, p.prov_pre_amount_cny, p.days_to_threshold, p.overseas_onhand_qty,
         p.prov_excess_qty_raw, p.prov_retain_days, p.unit_cost_raw, p)
        for r, p in enriched
        if _match_sku_scene(r, scene, p)
        and (
            not kw
            or kw in r.sku.lower()
            or kw in r.shop_name.lower()
            or kw in r.operator_name.lower()
            or kw in r.plm_position.lower()
        )
    ]
    sort_key, sort_dir = sku_order(sort, sort_dir)
    sort_skus(filtered, sort_key, sort_dir)

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "国家", "平台", "店铺", "子SKU", "大小货(开发部口径)", "仓库类型", "货盘分类",
            "PLM定位", "主管", "运营", "上架天数", "真实库龄(天)", "日均单销", "30天单销",
            "海外仓可发", "公共池库存", "海外仓在途", "本地海外仓库存", "在库货值(CNY)",
            "周转天数", "毛利率(%)", "是否计提", "库存预警",
            "海外在库", "单位成本", "保留天数", "保留件数", "超储件数",
            "月度计提金额", "准计提预估", "距门槛天数", "健康分类",
        ]
    )
    for r, *_, p in filtered:
        writer.writerow(
            [
                r.country, r.platform, r.shop_name, r.sku, r.goods_tier, r.warehouse_type, r.inventory_bucket,
                r.plm_position, r.supervisor_name, r.operator_name, r.listing_days, r.stock_age_days,
                r.daily_sales, r.sales_30d_qty, r.overseas_available_qty, r.public_pool_qty,
                r.overseas_in_transit_qty, r.local_overseas_qty, round(r.stock_value_cny, 2),
                r.turnover_days, r.margin_rate, "是" if r.is_accrual else "否", r.stock_alert,
                p.overseas_onhand_qty, p.unit_cost_cny, p.prov_retain_days, p.prov_retain_qty, p.prov_excess_qty,
                p.prov_amount_cny, p.prov_pre_amount_cny,
                "" if p.days_to_threshold is None else p.days_to_threshold,
                HEALTH_BUCKET_META[p.health_bucket]["label"],
            ]
        )
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="sku_pallet_{scene}.csv"'},
    )


@router.get("/clearance")
def dashboard_clearance(
    f: DashboardFilters = Depends(_build_filters),
    ledger_status: str = Query("all"),
    ledger_search: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    ledger_page: int = 1,
    ledger_sort_by: str = "entry_date",
    ledger_sort_dir: str = "desc",
):
    """Tab ④ 清仓与淘汰专项：大货/深圳/纯小货淘汰盘对比 + 4,229 计提 15 日去化 + 44 人月度清仓目标 + 只读台账镜像"""
    scope = resolve_data_scope(db, user)
    if ledger_sort_by not in LEDGER_FIELDS or ledger_sort_dir not in ("asc", "desc"):
        ledger_sort_by, ledger_sort_dir = "entry_date", "desc"
    state, stamp, rows, revision = ledger_source()
    key = ("dashboard.clearance", get_data_version(db), bj_today().isoformat(), user.id,
           scope_signature(scope), filters_signature(f, include_days=False), revision, ledger_sort_by, ledger_sort_dir)

    def build():
        summary = _clearance_summary(db, scope, f)
        visible_ids = []
        if rows:
            sku_q = _apply_sku_filters(select(SkuPalletRecord.sku, SkuPalletRecord.country), scope, f)
            visible = {(sku.upper(), country) for sku, country in db.execute(sku_q)}
            visible_ids = [r["id"] for r in rows
                           if (r["sku"].upper(), COUNTRY_ZH_TO_CODE.get(r["country"], r["country"])) in visible]
        return summary, visible_ids

    summary, visible_ids = response_cache.get_or_compute(key, build)
    ids = set(visible_ids)
    scoped = [dict(r, country_code=COUNTRY_ZH_TO_CODE.get(r["country"], r["country"]))
              for r in rows if r["id"] in ids]
    return {**summary, "ledger": page_ledger(scoped, state, stamp, ledger_status, ledger_search, ledger_page,
                                            ledger_sort_by, ledger_sort_dir)}


def _clearance_summary(db: Session, scope: DataScope, f: DashboardFilters):
    time_progress_pct = month_time_progress_pct()
    target_pace = max(time_progress_pct, 5.0)

    ct_q = select(ClearanceTargetProgress)
    if scope.display_names is not None:
        ct_q = ct_q.where(ClearanceTargetProgress.operator_name.in_(scope.display_names))
    if f.supervisor != "all":
        ct_q = ct_q.where(ClearanceTargetProgress.supervisor_name == f.supervisor)
    if f.department != "all":
        ct_q = ct_q.where(ClearanceTargetProgress.unit_name == f.department)
    if f.goods_tier != "all":
        ct_q = ct_q.where(ClearanceTargetProgress.goods_tier == f.goods_tier)
    ct_rows = list(db.scalars(ct_q))

    sku_q = _apply_sku_filters(select(
        SkuPalletRecord.goods_tier, func.count(SkuPalletRecord.id),
        func.sum(SkuPalletRecord.overseas_available_qty + SkuPalletRecord.public_pool_qty),
        func.sum(SkuPalletRecord.stock_value_cny),
    ), scope, f).where(SkuPalletRecord.inventory_bucket == "清仓淘汰盘").group_by(SkuPalletRecord.goods_tier)
    stock = {tier: (n, qty, value) for tier, n, qty, value in db.execute(sku_q)}

    tier_comparison = []
    for tname, label, color in [
        ("大货(15+16部)", "大货淘汰清仓盘（15/16部）", "#0f766e"),
        ("深圳小货(17部)", "深圳海外仓小货淘汰盘（17部）", "#7c3aed"),
        ("纯小货", "纯小货清仓盘", "#2563eb"),
    ]:
        n_skus, qty, value = stock.get(tname, (0, 0, 0.0))
        t_cts = [c for c in ct_rows if c.goods_tier == tname]
        t_target = sum(c.target_value_cny for c in t_cts)
        t_cons = sum(c.consumed_value_cny for c in t_cts)
        tier_comparison.append(
            {
                "goods_tier": tname,
                "label": label,
                "color": color,
                "sku_count": n_skus,
                "spot_qty": qty,
                "stock_value_cny": round(value, 2),
                "target_value_cny": round(t_target, 2),
                "consumed_value_cny": round(t_cons, 2),
                "rate_pct": _pct(t_cons, t_target),
            }
        )

    progress_items = []
    for c in ct_rows:
        rate = _pct(c.consumed_value_cny, c.target_value_cny)
        if c.target_value_cny > 0 and rate >= target_pace:
            band = "进度达标"
        elif c.target_value_cny > 0 and rate < target_pace * 0.75:
            band = "进度滞后"
        else:
            band = "推进中"
        progress_items.append(
            {
                "id": c.id,
                "operator_name": c.operator_name,
                "supervisor_name": c.supervisor_name,
                "unit_name": c.unit_name,
                "goods_tier": c.goods_tier,
                "target_value_cny": round(c.target_value_cny, 2),
                "consumed_value_cny": round(c.consumed_value_cny, 2),
                "clearance_sales_cny": round(c.clearance_sales_cny, 2),
                "rate_pct": rate,
                "gap_to_pace_pp": round(rate - time_progress_pct, 1),
                "accrual_sku_count": c.accrual_sku_count,
                "accrual_stock_value_cny": round(c.accrual_stock_value_cny, 2),
                "zero_sales_accrual_count": c.zero_sales_accrual_count,
                "band": band,
            }
        )
    progress_items.sort(key=lambda x: (0 if x["band"] == "进度滞后" else 1, x["rate_pct"]))

    jiti_rows = list(db.scalars(select(JitiDailyTrend).order_by(JitiDailyTrend.biz_date.asc())))
    jiti_trend = [
        {
            "biz_date": j.biz_date,
            "sku_count": j.sku_count,
            "overseas_avail_qty": j.overseas_avail_qty,
            "public_pool_qty": j.public_pool_qty,
            "stock_value_cny": round(j.stock_value_cny, 2),
            "daily_consumed_cny": round(j.daily_consumed_cny, 2),
            "zero_sales_count": j.zero_sales_count,
        }
        for j in jiti_rows
    ]

    return {
        "time_progress_pct": time_progress_pct,
        "tier_comparison": tier_comparison,
        "jiti_trend": jiti_trend,
        "progress_items": progress_items,
        "data_scope": scope.to_dict(),
    }


@router.get("/losses")
def dashboard_losses(
    f: DashboardFilters = Depends(_build_filters),
    bucket_filter: str = Query("normal_loss"),  # normal_loss | clearance_loss | exempt_new | all
    search: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(15, ge=5, le=100),
    sort_by: str = Query("gross_profit_cny"),
    sort_dir: str = Query("asc"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Tab ⑤ 亏损订单归因：自动隔离「正常品真亏损（须整改）」vs「清仓淘汰放血」vs「60 天免涨」（服务端分页 + 缓存）"""
    scope = resolve_data_scope(db, user)
    return get_dashboard_losses(
        db,
        scope,
        f,
        bucket_filter=bucket_filter,
        search=search,
        page=page,
        page_size=page_size,
        sort_by=sort_by, sort_dir=sort_dir,
    )


DISPATCH_SOURCE_CATEGORY_PATTERN = (
    "^(risk_alert|loss_order|shop_listing|clearance_lag|inventory_alert"
    "|reprice_failed|unshipped_loss|pallet_accrual|manual)$"
)
MAX_EXTRA_BYTES = 4096


class DispatchTarget(BaseModel):
    assignee_name: str = Field(..., min_length=1)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=240)]
    source_category: str = Field("manual", pattern=DISPATCH_SOURCE_CATEGORY_PATTERN)
    shop_name: str = ""
    sku: str = ""
    country: str = ""
    platform: str = ""
    note: str = ""
    baseline_metric_label: str = ""
    baseline_metric_value: str = ""
    sku_record_id: int | None = Field(None, validation_alias=AliasChoices("sku_record_id", "pallet_record_id"))
    loss_order_id: int | None = None
    ref_key: str = Field("", max_length=120)
    data_page: str = Field("", max_length=40)
    highlight_key: str = Field("", max_length=160)
    extra: dict | None = None


class BatchDispatchRequest(BaseModel):
    source_tab: str = "dashboard"
    deadline_days: int = Field(1, ge=1, le=14)
    targets: list[DispatchTarget] = Field(..., min_length=1, max_length=50)


@router.post("/dispatch")
def dispatch_from_dashboard(
    payload: BatchDispatchRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """看板一键发起整改流转（主管/经理可向团队派单；一线运营可将本人名下异常加入我的待办）。"""
    payload.source_tab = (payload.source_tab or "").strip()
    for t in payload.targets:
        t.data_page = (t.data_page or "").strip()
        if t.extra is not None:
            extra_bytes = len(json.dumps(t.extra, ensure_ascii=False).encode("utf-8"))
            if extra_bytes > MAX_EXTRA_BYTES:
                raise HTTPException(
                    status_code=400,
                    detail=f"扩展信息 extra 序列化后超过 {MAX_EXTRA_BYTES} 字节上限，请精简后再派发",
                )

    user = lock_organization(db, user)
    scope = resolve_data_scope(db, user)
    now = utcnow()
    deadline_utc = bj_deadline_end_of_day(payload.deadline_days, base_utc=now)
    batch = WorkBatch(
        module_type="dashboard_dispatch",
        title=f"{bj_today().strftime('%Y-%m-%d')} 全量看板流转派单（{len(payload.targets)}件）",
        batch_date=bj_today().strftime("%Y-%m-%d"),
        status="executing",
        created_by=user.id,
    )
    db.add(batch)
    db.flush()

    existing_open = list(
        db.scalars(select(WorkItem).where(WorkItem.status.notin_(["verified", "failed_archived"])))
    )
    open_business_keys = {w.business_key for w in existing_open if w.business_key}
    open_keys = {(w.shop_name, w.sku, w.assignee_id, w.source_category) for w in existing_open if (w.shop_name or w.sku)}

    created_ids: list[int] = []
    skipped_duplicates: list[str] = []
    risk_date = latest_f01_date(db) if any(t.source_category == "risk_alert" for t in payload.targets) else ""
    for t in payload.targets:
        match = resolve_erp_owner(db, t.assignee_name)
        assignee = match.user
        if not assignee:
            raise HTTPException(
                status_code=400,
                detail=f"未匹配到在职责任人「{t.assignee_name}」（可能已离职或姓名有误），请核对后再派发",
            )
        ref_key = (t.ref_key or "").strip()
        if (
            t.source_category == "unshipped_loss"
            and ref_key.startswith("unshipped:void:")
            and not is_supervisor_plus(user)
        ):
            raise HTTPException(status_code=403, detail="重亏待确认作废派送仅主管及以上角色可发起")
        if not is_supervisor_plus(user) and assignee.id != user.id:
            raise HTTPException(status_code=403, detail="一线运营只能将本人名下异常加入个人待办，不能给他人派单")
        if scope.user_ids is not None and assignee.id not in scope.user_ids:
            raise HTTPException(status_code=403, detail=f"无权向本团队外成员「{assignee.display_name}」派单")

        is_panel = is_panel_source(ref_key, t.data_page, payload.source_tab)
        if is_panel:
            t.source_category = "inventory_alert"
            seller = panel_owner(db, scope, t)
        record = dispatch_record(db, scope, t, assignee)
        if ref_key:
            biz_key = f"snap:{ref_key}"
            if biz_key in open_business_keys:
                skipped_duplicates.append(ref_key)
                continue
        else:
            biz_key = f"dash:{payload.source_tab}:{t.source_category}:{t.shop_name}:{t.sku}:{assignee.id}"
            dedup_key = (t.shop_name, t.sku, assignee.id, t.source_category)
            if (t.shop_name or t.sku) and dedup_key in open_keys:
                skipped_duplicates.append(t.sku or t.shop_name)
                continue

        metrics_payload: dict = {
            "source_tab": payload.source_tab,
            "dispatched_by": user.display_name,
        }
        if record is not None:
            metrics_payload["_record_identity"] = record_identity(record)
        if is_panel and seller is not None:
            metrics_payload["_panel_owner"] = seller
        if ref_key:
            metrics_payload["ref_key"] = ref_key
        if t.data_page:
            metrics_payload["data_page"] = t.data_page
        clean_highlight = (t.highlight_key or "").strip()
        if clean_highlight:
            metrics_payload["highlight_key"] = clean_highlight
        if t.extra is not None:
            metrics_payload["extra"] = t.extra
        if t.source_category == "risk_alert":
            metrics_payload.update(freeze_risk(t, scope, risk_date))

        is_self_personal = (not is_supervisor_plus(user)) and assignee.id == user.id
        wi = WorkItem(
            batch_id=batch.id,
            item_type="adhoc_task" if is_self_personal else "report_followup",
            source_category=t.source_category,
            business_key=biz_key,
            country=t.country,
            platform=t.platform,
            shop_name=t.shop_name,
            sku=t.sku,
            title=t.title,
            assignee_id=assignee.id,
            original_assignee_name=assignee.display_name,
            supervisor_id=user.id if is_self_personal else (assignee.supervisor_id or user.id),
            status="pending",
            deadline_at=deadline_utc,
            note=t.note,
            baseline_metric_label=t.baseline_metric_label.strip(),
            baseline_metric_value=t.baseline_metric_value.strip(),
            current_metric_value="待次日回流" if t.baseline_metric_value.strip() else "",
            effect_status="pending_check",
            effect_summary="整改后次日 Hermes 数据回流自动对比效果" if t.baseline_metric_value.strip() else "",
            metrics_json=json.dumps(metrics_payload, ensure_ascii=False),
        )
        db.add(wi)
        db.flush()
        base_txt = f"（建单基线：{wi.baseline_metric_label} {wi.baseline_metric_value}）" if wi.baseline_metric_value else ""
        db.add(
            WorkItemEvent(
                work_item_id=wi.id,
                actor_id=user.id,
                actor_name=user.display_name,
                action="created",
                note=(t.note or f"由 {user.display_name} 从全量经营看板发起流转") + base_txt,
            )
        )
        created_ids.append(wi.id)
        open_business_keys.add(biz_key)
        if not ref_key and (t.shop_name or t.sku):
            open_keys.add((t.shop_name, t.sku, assignee.id, t.source_category))

        link_dispatch_record(db, record, wi.id)

        if assignee.id != user.id:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=assignee.display_name,
                recipient_user=assignee,
                title=f"新整改待办：{t.title[:48]}",
                content=f"派单人：{user.display_name}\n基线：{wi.baseline_metric_label} {wi.baseline_metric_value}\n说明：{t.note or '请核查并在待办浮窗回填处理动作'}",
                deep_link=f"#/tasks/{wi.id}",
            )

    write_audit(db, user, "dashboard_batch_dispatch", "work_batch", batch.id, {"count": len(created_ids), "skipped_duplicates": len(skipped_duplicates), "source_tab": payload.source_tab})
    db.commit()
    invalidate_tasks()
    return {
        "ok": True,
        "batch_id": batch.id,
        "created_count": len(created_ids),
        "skipped_duplicates": skipped_duplicates,
        "item_ids": created_ids,
    }
