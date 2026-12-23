from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from ..models import FinanceMonthlyMetric, ShipmentDailyMetric, SkuDailySaleMetric, User
from ..scope import DataScope
from .cockpit_common import (
    CockpitFilters,
    _resolve_data_mode,
    _warehouse_case,
    apply_cockpit_filters,
    build_layout,
    build_period,
    get_latest_biz_date,
    lookup_dispatched_items,
    make_cockpit_ref_key,
)
from .cockpit_metrics import (
    COCKPIT_RULES,
    FINANCE_COLUMNS_META,
    build_finance_tree,
    country_site_label,
    safe_pct,
)

# ============================================================================
# 端点 3：/api/dashboard/cockpit/refund-skus（板块 4）
# ============================================================================

def get_cockpit_refund_skus(
    db: Session,
    user: User,
    scope: DataScope,
    f: CockpitFilters,
    date_str: str | None,
    granularity: str,
    limit: int = 20,
) -> dict[str, Any]:
    latest_date = get_latest_biz_date(db)
    anchor_date = date_str or latest_date
    period = build_period(anchor_date, granularity)
    min_rev = COCKPIT_RULES["noise_min_revenue_cny"]

    # 活跃站点（按周期内发货收入降序）
    site_q = (
        select(
            SkuDailySaleMetric.country,
            func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("rev"),
        )
        .where(
            SkuDailySaleMetric.biz_date >= period["start_date"],
            SkuDailySaleMetric.biz_date <= period["end_date"],
        )
    )
    site_q = apply_cockpit_filters(site_q, SkuDailySaleMetric, scope, f).group_by(
        SkuDailySaleMetric.country
    ).order_by(func.sum(SkuDailySaleMetric.revenue_cny).desc(), SkuDailySaleMetric.country.asc())

    active_countries = [str(r.country) for r in db.execute(site_q).all() if r.country]

    sum_ref_expr = func.coalesce(func.sum(SkuDailySaleMetric.refund_cny), 0.0)
    sum_rev_expr = func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0)
    having_cond = (
        sum_ref_expr > 0.0,
        or_(sum_rev_expr <= 1e-6, sum_rev_expr >= min_rev - 1e-6),
    )

    # ALL：跨站点按 sku 合并
    all_q = (
        select(
            SkuDailySaleMetric.sku,
            func.max(SkuDailySaleMetric.product_name).label("product_name"),
            func.max(SkuDailySaleMetric.category_l1).label("category_l1"),
            sum_ref_expr.label("refund_cny"),
            sum_rev_expr.label("revenue_cny"),
            func.coalesce(func.sum(SkuDailySaleMetric.shipped_qty), 0).label("shipped_qty"),
            func.count(func.distinct(SkuDailySaleMetric.shop_name)).label("shop_count"),
        )
        .where(
            SkuDailySaleMetric.biz_date >= period["start_date"],
            SkuDailySaleMetric.biz_date <= period["end_date"],
        )
    )
    all_q = (
        apply_cockpit_filters(all_q, SkuDailySaleMetric, scope, f)
        .group_by(SkuDailySaleMetric.sku)
        .having(*having_cond)
    )

    def _row_to_cand(row, site_key: str) -> dict[str, Any] | None:
        ref_v = round(float(row.refund_cny or 0.0), 2)
        rev_v = round(float(row.revenue_cny or 0.0), 2)
        if ref_v <= 0.0:
            return None
        if 0.0 < rev_v < min_rev:
            return None
        rate = safe_pct(ref_v, rev_v) if rev_v > 0.0 else None
        sku_code = str(row.sku)
        return {
            "row_key": f"cockpit:sku_refund:{anchor_date}:{site_key}:{sku_code}",
            "sku": sku_code,
            "product_name": str(row.product_name or ""),
            "category_l1": str(row.category_l1 or ""),
            "refund_rate_pct": rate,
            "refund_cny": ref_v,
            "revenue_cny": rev_v,
            "shipped_qty": int(row.shipped_qty or 0),
            "shop_count": int(row.shop_count or 0),
        }

    def _sort_and_slice(cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cands.sort(
            key=lambda r: (
                0 if r["refund_rate_pct"] is not None else 1,
                -(r["refund_rate_pct"] or 0.0),
                -r["refund_cny"],
                r["sku"],
            )
        )
        return cands[:limit]

    all_cands = [c for r in db.execute(all_q).all() if (c := _row_to_cand(r, "ALL")) is not None]
    selected_by_site: dict[str, list[dict[str, Any]]] = {"ALL": _sort_and_slice(all_cands)}

    # 单站：按 (country, sku) 合并
    per_site_q = (
        select(
            SkuDailySaleMetric.country,
            SkuDailySaleMetric.sku,
            func.max(SkuDailySaleMetric.product_name).label("product_name"),
            func.max(SkuDailySaleMetric.category_l1).label("category_l1"),
            sum_ref_expr.label("refund_cny"),
            sum_rev_expr.label("revenue_cny"),
            func.coalesce(func.sum(SkuDailySaleMetric.shipped_qty), 0).label("shipped_qty"),
            func.count(func.distinct(SkuDailySaleMetric.shop_name)).label("shop_count"),
        )
        .where(
            SkuDailySaleMetric.biz_date >= period["start_date"],
            SkuDailySaleMetric.biz_date <= period["end_date"],
        )
    )
    per_site_q = (
        apply_cockpit_filters(per_site_q, SkuDailySaleMetric, scope, f)
        .group_by(SkuDailySaleMetric.country, SkuDailySaleMetric.sku)
        .having(*having_cond)
    )

    site_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in db.execute(per_site_q).all():
        ctry = str(r.country or "")
        if not ctry:
            continue
        c = _row_to_cand(r, ctry)
        if c is not None:
            site_buckets[ctry].append(c)

    for ctry in active_countries:
        selected_by_site[ctry] = _sort_and_slice(site_buckets.get(ctry, []))

    # 批量回查 main_shop（退款额最高店铺）和 dispatched_item_id
    needed_skus = sorted({item["sku"] for rows in selected_by_site.values() for item in rows})
    main_shop_all: dict[str, tuple[float, dict[str, str]]] = {}
    main_shop_site: dict[tuple[str, str], tuple[float, dict[str, str]]] = {}

    if needed_skus:
        ms_q = (
            select(
                SkuDailySaleMetric.sku,
                SkuDailySaleMetric.country,
                SkuDailySaleMetric.shop_name,
                func.max(SkuDailySaleMetric.operator_name).label("owner_name"),
                func.max(SkuDailySaleMetric.supervisor_name).label("supervisor_name"),
                func.max(SkuDailySaleMetric.platform).label("platform"),
                func.coalesce(func.sum(SkuDailySaleMetric.refund_cny), 0.0).label("refund_cny"),
            )
            .where(
                SkuDailySaleMetric.biz_date >= period["start_date"],
                SkuDailySaleMetric.biz_date <= period["end_date"],
                SkuDailySaleMetric.sku.in_(needed_skus),
            )
        )
        ms_q = apply_cockpit_filters(ms_q, SkuDailySaleMetric, scope, f).group_by(
            SkuDailySaleMetric.sku,
            SkuDailySaleMetric.country,
            SkuDailySaleMetric.shop_name,
        )
        for row in db.execute(ms_q).all():
            sku_k = str(row.sku)
            ctry_k = str(row.country or "")
            ref_v = float(row.refund_cny or 0.0)
            shop_info = {
                "shop_name": str(row.shop_name or ""),
                "owner_name": str(row.owner_name or ""),
                "supervisor_name": str(row.supervisor_name or ""),
                "platform": str(row.platform or ""),
                "country": ctry_k,
            }
            prev_all = main_shop_all.get(sku_k)
            if prev_all is None or ref_v > prev_all[0] or (
                ref_v == prev_all[0] and shop_info["shop_name"] < prev_all[1]["shop_name"]
            ):
                main_shop_all[sku_k] = (ref_v, shop_info)

            sk = (ctry_k, sku_k)
            prev_site = main_shop_site.get(sk)
            if prev_site is None or ref_v > prev_site[0] or (
                ref_v == prev_site[0] and shop_info["shop_name"] < prev_site[1]["shop_name"]
            ):
                main_shop_site[sk] = (ref_v, shop_info)

    all_row_keys = [item["row_key"] for rows in selected_by_site.values() for item in rows]
    dispatched_map = lookup_dispatched_items(db, all_row_keys)

    empty_shop = {
        "shop_name": "",
        "owner_name": "",
        "supervisor_name": "",
        "platform": "",
        "country": "",
    }
    items_by_site: dict[str, list[dict[str, Any]]] = {}
    for site_key, rows in selected_by_site.items():
        enriched: list[dict[str, Any]] = []
        for item in rows:
            if site_key == "ALL":
                mshop = main_shop_all.get(item["sku"], (0.0, empty_shop))[1]
            else:
                mshop = main_shop_site.get((site_key, item["sku"]), (0.0, empty_shop))[1]
            obj = dict(item)
            obj["main_shop"] = mshop
            obj["dispatched_item_id"] = dispatched_map.get(item["row_key"])
            enriched.append(obj)
        items_by_site[site_key] = enriched

    sites_list = [{"key": "ALL", "label": "全平台", "sku_count": len(items_by_site.get("ALL", []))}]
    for ctry in active_countries:
        sites_list.append(
            {
                "key": ctry,
                "label": country_site_label(ctry),
                "sku_count": len(items_by_site.get(ctry, [])),
            }
        )

    is_personal = (scope.level == "self") or bool(f.operator)
    if scope.level == "self":
        layout_label = f"个人视图：{user.display_name}"
    elif f.operator:
        layout_label = f"个人视图：{f.operator}"
    elif f.country and f.country != "all":
        layout_label = f"站点视图：{f.country}"
    else:
        layout_label = "全团队视图"

    return {
        "period": period,
        "basis_label": "发货日口径 · F01 子 SKU",
        "min_revenue_cny": min_rev,
        "sites": sites_list,
        "items_by_site": items_by_site,
        "layout": {"is_personal": is_personal, "label": layout_label},
    }



# ============================================================================
# 端点 5：/api/dashboard/cockpit/finance-monthly（板块 6）
# ============================================================================

def get_cockpit_finance_monthly(
    db: Session,
    user: User,
    scope: DataScope,
    f: CockpitFilters,
    month_str: str | None,
    dimension: str = "platform",
) -> dict[str, Any]:
    latest_date = get_latest_biz_date(db)

    # 查询可用月份列表（全局，降序）
    m_rows = db.execute(
        select(
            FinanceMonthlyMetric.month,
            func.max(case((FinanceMonthlyMetric.is_partial, 1), else_=0)).label("is_partial"),
        )
        .group_by(FinanceMonthlyMetric.month)
        .order_by(FinanceMonthlyMetric.month.desc())
    ).all()

    month_options: list[dict[str, Any]] = []
    for m_val, partial_flag in m_rows:
        m_code = str(m_val)
        is_part = bool(partial_flag)
        if is_part:
            if latest_date.startswith(m_code):
                cutoff = latest_date[5:]
                label = f"{m_code}（截至 {cutoff}）"
            else:
                m_max_date = db.scalar(
                    select(func.max(ShipmentDailyMetric.biz_date)).where(
                        ShipmentDailyMetric.scope_profile == "F01",
                        ShipmentDailyMetric.biz_date.like(f"{m_code}-%"),
                    )
                )
                label = f"{m_code}（截至 {str(m_max_date)[5:]}）" if m_max_date else f"{m_code}（进行中）"
        else:
            label = m_code
        month_options.append({"month": m_code, "label": label, "is_partial": is_part})

    if month_str:
        target_month = month_str
    else:
        complete_months = [mo["month"] for mo in month_options if not mo["is_partial"]]
        if complete_months:
            target_month = complete_months[0]
        elif month_options:
            target_month = month_options[0]["month"]
        else:
            target_month = latest_date[:7]

    dim_col = (
        FinanceMonthlyMetric.platform
        if dimension == "platform"
        else FinanceMonthlyMetric.unit_name
    )
    wh_expr = _warehouse_case(FinanceMonthlyMetric).label("wh_bucket")

    q = (
        select(
            dim_col.label("dim_val"),
            wh_expr,
            FinanceMonthlyMetric.country.label("country"),
            func.coalesce(func.sum(FinanceMonthlyMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(FinanceMonthlyMetric.refund_cny), 0.0).label("refund_cny"),
            func.coalesce(func.sum(FinanceMonthlyMetric.platform_fee_cny), 0.0).label("platform_fee_cny"),
            func.coalesce(func.sum(FinanceMonthlyMetric.marketing_fee_cny), 0.0).label("marketing_fee_cny"),
            func.coalesce(func.sum(FinanceMonthlyMetric.product_ad_fee_cny), 0.0).label("product_ad_fee_cny"),
            func.coalesce(func.sum(FinanceMonthlyMetric.gross_profit_cny), 0.0).label("gross_profit_cny"),
            func.coalesce(func.sum(FinanceMonthlyMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
        )
        .where(FinanceMonthlyMetric.month == target_month)
    )
    q = apply_cockpit_filters(q, FinanceMonthlyMetric, scope, f).group_by(
        dim_col,
        wh_expr,
        FinanceMonthlyMetric.country,
    )

    leaf_rows = [
        {
            "dim_val": str(r.dim_val or "未归属"),
            "wh_bucket": str(r.wh_bucket),
            "country": str(r.country or "UNKNOWN"),
            "revenue_cny": float(r.revenue_cny or 0.0),
            "refund_cny": float(r.refund_cny or 0.0),
            "platform_fee_cny": float(r.platform_fee_cny or 0.0),
            "marketing_fee_cny": float(r.marketing_fee_cny or 0.0),
            "product_ad_fee_cny": float(r.product_ad_fee_cny or 0.0),
            "gross_profit_cny": float(r.gross_profit_cny or 0.0),
            "real_profit_cny": float(r.real_profit_cny or 0.0),
        }
        for r in db.execute(q).all()
    ]

    roots = build_finance_tree(leaf_rows, dimension=dimension)
    columns_meta = [
        {**col, "label": "总营销费"} if col.get("key") == "marketing_fee_cny" else dict(col)
        for col in FINANCE_COLUMNS_META
    ]

    return {
        "month": target_month,
        "month_options": month_options,
        "dimension": dimension,
        "columns": columns_meta,
        "roots": roots,
        "data_mode": _resolve_data_mode(db, FinanceMonthlyMetric),
        "data_scope": scope.to_dict(),
    }
