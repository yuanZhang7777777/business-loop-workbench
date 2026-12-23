from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import ShipmentDailyMetric, SkuDailySaleMetric, User
from ..scope import DataScope
from .cockpit_common import (
    CockpitFilters,
    apply_cockpit_filters,
    build_layout,
    build_period,
    get_latest_biz_date,
    lookup_dispatched_items,
    make_cockpit_ref_key,
)
from .cockpit_metrics import (
    COCKPIT_RULES,
    align_dual_axes,
    country_label,
    nice_axis,
    safe_pct,
)

# ============================================================================
# 端点 2：/api/dashboard/cockpit/insights（板块 3）
# ============================================================================

def get_cockpit_insights(
    db: Session,
    user: User,
    scope: DataScope,
    f: CockpitFilters,
    date_str: str | None,
    granularity: str,
) -> dict[str, Any]:
    latest_date = get_latest_biz_date(db)
    anchor_date = date_str or latest_date
    period = build_period(anchor_date, granularity)
    layout = build_layout(scope, user, f.operator)
    min_rev = COCKPIT_RULES["noise_min_revenue_cny"]

    # 1. 近 7 天双轴趋势（固定 [anchor-6, anchor] 升序，按 店铺×日 拆分正负真实一毛）
    anchor_dt = date.fromisoformat(anchor_date)
    trend_dates = [(anchor_dt - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    trend_start = trend_dates[0]

    trend_q = (
        select(
            ShipmentDailyMetric.biz_date,
            ShipmentDailyMetric.shop_name,
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("rev"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("real_p"),
            func.coalesce(func.sum(ShipmentDailyMetric.order_cnt), 0).label("orders"),
        )
        .where(
            ShipmentDailyMetric.biz_date >= trend_start,
            ShipmentDailyMetric.biz_date <= anchor_date,
        )
    )
    trend_q = apply_cockpit_filters(trend_q, ShipmentDailyMetric, scope, f).group_by(
        ShipmentDailyMetric.biz_date,
        ShipmentDailyMetric.shop_name,
    )

    by_day_shops: dict[str, list[tuple[float, float, int]]] = defaultdict(list)
    for row in db.execute(trend_q).all():
        by_day_shops[str(row.biz_date)].append(
            (
                round(float(row.rev or 0.0), 2),
                round(float(row.real_p or 0.0), 2),
                int(row.orders or 0),
            )
        )

    trend_days: list[dict[str, Any]] = []
    left_vals: list[float] = [0.0]
    right_vals: list[float] = []
    for d in trend_dates:
        srows = by_day_shops.get(d)
        if not srows:
            trend_days.append(
                {
                    "date": d,
                    "revenue_cny": None,
                    "real_profit_cny": None,
                    "real_profit_pos_cny": None,
                    "real_profit_neg_cny": None,
                    "real_margin_pct": None,
                    "order_cnt": None,
                }
            )
            continue
        day_rev = round(sum(x[0] for x in srows), 2)
        day_pos = round(sum(x[1] for x in srows if x[1] > 0.0), 2)
        day_neg = round(sum(x[1] for x in srows if x[1] < 0.0), 2)
        day_real = round(day_pos + day_neg, 2)
        day_orders = int(sum(x[2] for x in srows))
        day_margin = safe_pct(day_real, day_rev)

        trend_days.append(
            {
                "date": d,
                "revenue_cny": day_rev,
                "real_profit_cny": day_real,
                "real_profit_pos_cny": day_pos,
                "real_profit_neg_cny": day_neg,
                "real_margin_pct": day_margin,
                "order_cnt": day_orders,
            }
        )
        left_vals.extend([day_rev, day_pos, day_neg])
        if day_margin is not None:
            right_vals.append(day_margin)

    left_ax = nice_axis(min(left_vals), max(left_vals), target_ticks=5, unit="cny")
    right_ax = nice_axis(
        min(right_vals, default=0.0),
        max(right_vals, default=0.0),
        target_ticks=5,
        unit="pct",
    )
    left_aligned, right_aligned = align_dual_axes(left_ax, right_ax)

    # 2. 店铺排行 + 亏损 TOP5（周期内 SQL GROUP BY shop_name）
    shop_q = (
        select(
            ShipmentDailyMetric.shop_name,
            func.max(ShipmentDailyMetric.operator_name).label("owner_name"),
            func.min(ShipmentDailyMetric.operator_name).label("first_owner"),
            func.max(ShipmentDailyMetric.supervisor_name).label("supervisor_name"),
            func.max(ShipmentDailyMetric.platform).label("platform"),
            func.max(ShipmentDailyMetric.country).label("country"),
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.order_cnt), 0).label("order_cnt"),
        )
        .where(
            ShipmentDailyMetric.biz_date >= period["start_date"],
            ShipmentDailyMetric.biz_date <= period["end_date"],
        )
    )
    shop_q = apply_cockpit_filters(shop_q, ShipmentDailyMetric, scope, f).group_by(
        ShipmentDailyMetric.shop_name
    )

    shop_rows: list[dict[str, Any]] = []
    for row in db.execute(shop_q).all():
        rev = round(float(row.revenue_cny or 0.0), 2)
        rp = round(float(row.real_profit_cny or 0.0), 2)
        shop_rows.append(
            {
                "shop_name": str(row.shop_name),
                "owner_name": "多人" if row.first_owner != row.owner_name else str(row.owner_name or ""),
                "multiple_operators": row.first_owner != row.owner_name,
                "supervisor_name": str(row.supervisor_name or ""),
                "platform": str(row.platform or ""),
                "country": str(row.country or ""),
                "revenue_cny": rev,
                "real_profit_cny": rp,
                "real_margin_pct": safe_pct(rp, rev),
                "order_cnt": int(row.order_cnt or 0),
            }
        )

    shops_by_rev = sorted(shop_rows, key=lambda r: (-r["revenue_cny"], r["shop_name"]))[:20]
    shops_by_profit = sorted(shop_rows, key=lambda r: (-r["real_profit_cny"], r["shop_name"]))[:20]
    eligible_margin_shops = [
        r for r in shop_rows if r["revenue_cny"] > min_rev and r["real_margin_pct"] is not None
    ]
    shops_by_margin = sorted(
        eligible_margin_shops,
        key=lambda r: (-(r["real_margin_pct"] or 0.0), -r["revenue_cny"], r["shop_name"]),
    )[:20]

    loss_candidates = sorted(
        [r for r in shop_rows if r["real_profit_cny"] < 0.0],
        key=lambda r: (r["real_profit_cny"], r["shop_name"]),
    )[:5]
    loss_ref_keys = [f"cockpit:shop_loss:{anchor_date}:{r['shop_name']}" for r in loss_candidates]
    dispatched_map = lookup_dispatched_items(db, loss_ref_keys)
    loss_top: list[dict[str, Any]] = []
    for r, rk in zip(loss_candidates, loss_ref_keys):
        item = dict(r)
        item["row_key"] = rk
        item["dispatched_item_id"] = dispatched_map.get(rk)
        loss_top.append(item)

    # 3. 国家占比 + 一毛率极值（严格 revenue > 100）
    ctry_q = (
        select(
            ShipmentDailyMetric.country,
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
        )
        .where(
            ShipmentDailyMetric.biz_date >= period["start_date"],
            ShipmentDailyMetric.biz_date <= period["end_date"],
        )
    )
    ctry_q = apply_cockpit_filters(ctry_q, ShipmentDailyMetric, scope, f).group_by(
        ShipmentDailyMetric.country
    )
    ctry_raw = [
        (str(r.country), round(float(r.revenue_cny or 0.0), 2), round(float(r.real_profit_cny or 0.0), 2))
        for r in db.execute(ctry_q).all()
        if r.country
    ]
    ctry_raw.sort(key=lambda x: (-x[1], x[0]))
    total_ctry_rev = round(sum(x[1] for x in ctry_raw), 2)
    country_items = [
        {
            "country": code,
            "label": country_label(code),
            "revenue_cny": rev,
            "share_pct": safe_pct(rev, total_ctry_rev),
            "real_margin_pct": safe_pct(rp, rev),
        }
        for code, rev, rp in ctry_raw
    ]

    extremes_top = sorted(
        eligible_margin_shops,
        key=lambda r: (-(r["real_margin_pct"] or 0.0), -r["revenue_cny"], r["shop_name"]),
    )[:3]
    top_names = {r["shop_name"] for r in extremes_top}
    extremes_bottom = sorted(
        [r for r in eligible_margin_shops if r["shop_name"] not in top_names],
        key=lambda r: (r["real_margin_pct"] or 0.0, r["revenue_cny"], r["shop_name"]),
    )[:3]

    # 4. 产品排行（SKU 跨店合并）+ 一级类目 TOP5
    sku_q = (
        select(
            SkuDailySaleMetric.sku,
            func.max(SkuDailySaleMetric.product_name).label("product_name"),
            func.max(SkuDailySaleMetric.category_l1).label("category_l1"),
            func.coalesce(func.sum(SkuDailySaleMetric.shipped_qty), 0).label("shipped_qty"),
            func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(SkuDailySaleMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
        )
        .where(
            SkuDailySaleMetric.biz_date >= period["start_date"],
            SkuDailySaleMetric.biz_date <= period["end_date"],
        )
    )
    sku_q = apply_cockpit_filters(sku_q, SkuDailySaleMetric, scope, f).group_by(SkuDailySaleMetric.sku)

    sku_rows: list[dict[str, Any]] = []
    for row in db.execute(sku_q).all():
        rev = round(float(row.revenue_cny or 0.0), 2)
        rp = round(float(row.real_profit_cny or 0.0), 2)
        sku_rows.append(
            {
                "sku": str(row.sku),
                "product_name": str(row.product_name or ""),
                "category_l1": str(row.category_l1 or ""),
                "shipped_qty": int(row.shipped_qty or 0),
                "revenue_cny": rev,
                "real_profit_cny": rp,
                "real_margin_pct": safe_pct(rp, rev),
            }
        )

    skus_by_rev = sorted(sku_rows, key=lambda r: (-r["revenue_cny"], r["sku"]))[:20]
    skus_by_profit = sorted(sku_rows, key=lambda r: (-r["real_profit_cny"], r["sku"]))[:20]
    skus_by_margin = sorted(
        [r for r in sku_rows if r["revenue_cny"] > min_rev and r["real_margin_pct"] is not None],
        key=lambda r: (-(r["real_margin_pct"] or 0.0), -r["revenue_cny"], r["sku"]),
    )[:20]

    needed_skus = sorted({r["sku"] for r in (skus_by_rev + skus_by_profit + skus_by_margin)})
    main_shop_by_sku: dict[str, tuple[str, str]] = {}
    if needed_skus:
        ms_q = (
            select(
                SkuDailySaleMetric.sku,
                SkuDailySaleMetric.shop_name,
                func.max(SkuDailySaleMetric.operator_name).label("owner_name"),
                func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("rev"),
            )
            .where(
                SkuDailySaleMetric.biz_date >= period["start_date"],
                SkuDailySaleMetric.biz_date <= period["end_date"],
                SkuDailySaleMetric.sku.in_(needed_skus),
            )
        )
        ms_q = apply_cockpit_filters(ms_q, SkuDailySaleMetric, scope, f).group_by(
            SkuDailySaleMetric.sku,
            SkuDailySaleMetric.shop_name,
        )
        best_rev: dict[str, tuple[float, str, str]] = {}
        for row in db.execute(ms_q).all():
            sku_k = str(row.sku)
            rev_v = float(row.rev or 0.0)
            sname = str(row.shop_name or "")
            oname = str(row.owner_name or "")
            prev_best = best_rev.get(sku_k)
            if prev_best is None or rev_v > prev_best[0] or (
                rev_v == prev_best[0] and sname < prev_best[1]
            ):
                best_rev[sku_k] = (rev_v, sname, oname)
        for sku_k, (_, sname, oname) in best_rev.items():
            main_shop_by_sku[sku_k] = (sname, oname)

    def _enrich_sku_list(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        enriched: list[dict[str, Any]] = []
        for r in items:
            sname, oname = main_shop_by_sku.get(r["sku"], ("", ""))
            obj = dict(r)
            obj["main_shop_name"] = sname
            obj["owner_name"] = oname
            enriched.append(obj)
        return enriched

    cat_q = (
        select(
            SkuDailySaleMetric.category_l1,
            func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(SkuDailySaleMetric.shipped_qty), 0).label("shipped_qty"),
            func.coalesce(func.sum(SkuDailySaleMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
        )
        .where(
            SkuDailySaleMetric.biz_date >= period["start_date"],
            SkuDailySaleMetric.biz_date <= period["end_date"],
        )
    )
    cat_q = apply_cockpit_filters(cat_q, SkuDailySaleMetric, scope, f).group_by(
        SkuDailySaleMetric.category_l1
    )
    cat_raw = [
        (
            str(r.category_l1 or "未分类"),
            round(float(r.revenue_cny or 0.0), 2),
            int(r.shipped_qty or 0),
            round(float(r.real_profit_cny or 0.0), 2),
        )
        for r in db.execute(cat_q).all()
    ]
    cat_raw.sort(key=lambda x: (-x[1], x[0]))
    total_sku_rev = round(sum(x[1] for x in cat_raw), 2)
    category_top = [
        {
            "category_l1": cat,
            "revenue_cny": rev,
            "shipped_qty": qty,
            "share_pct": safe_pct(rev, total_sku_rev),
            "real_margin_pct": safe_pct(rp, rev),
        }
        for cat, rev, qty, rp in cat_raw[:5]
    ]

    # 5. Col 4 组织维度（仅 org_column_visible=True 时查询与下发，否则严格 None）
    org_block: dict[str, Any] | None = None
    if layout["org_column_visible"]:
        def _query_org(group_col, *, include_sup: bool = False, top_limit: int | None = None) -> list[dict[str, Any]]:
            cols = [
                group_col.label("name"),
                func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("revenue_cny"),
                func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
                func.coalesce(func.sum(ShipmentDailyMetric.order_cnt), 0).label("order_cnt"),
            ]
            if include_sup:
                cols.append(func.max(ShipmentDailyMetric.supervisor_name).label("supervisor_name"))
            oq = select(*cols).where(
                ShipmentDailyMetric.biz_date >= period["start_date"],
                ShipmentDailyMetric.biz_date <= period["end_date"],
            )
            oq = apply_cockpit_filters(oq, ShipmentDailyMetric, scope, f).group_by(group_col)
            oq = oq.order_by(func.sum(ShipmentDailyMetric.revenue_cny).desc(), group_col.asc())
            if top_limit is not None:
                oq = oq.limit(top_limit)

            out: list[dict[str, Any]] = []
            for row in db.execute(oq).all():
                if not row.name:
                    continue
                rev = round(float(row.revenue_cny or 0.0), 2)
                rp = round(float(row.real_profit_cny or 0.0), 2)
                item: dict[str, Any] = {
                    "name": str(row.name),
                    "revenue_cny": rev,
                    "real_profit_cny": rp,
                    "real_margin_pct": safe_pct(rp, rev),
                    "order_cnt": int(row.order_cnt or 0),
                }
                if include_sup:
                    item["supervisor_name"] = str(row.supervisor_name or "")
                out.append(item)
            return out

        org_block = {
            "departments": _query_org(ShipmentDailyMetric.unit_name),
            "groups": _query_org(ShipmentDailyMetric.supervisor_name),
            "salespeople": _query_org(ShipmentDailyMetric.operator_name, include_sup=True, top_limit=20),
        }

    return {
        "period": period,
        "trend": {
            "basis_label": "发货日口径 · F01 · 近 7 天",
            "days": trend_days,
            "axis": {"left": left_aligned, "right": right_aligned},
        },
        "shops": {
            "ranking": {
                "revenue": shops_by_rev,
                "real_profit": shops_by_profit,
                "real_margin": shops_by_margin,
            },
            "loss_top": loss_top,
        },
        "products": {
            "ranking": {
                "revenue": _enrich_sku_list(skus_by_rev),
                "real_profit": _enrich_sku_list(skus_by_profit),
                "real_margin": _enrich_sku_list(skus_by_margin),
            },
            "category_top": category_top,
        },
        "countries": {
            "items": country_items,
            "margin_extremes": {
                "min_revenue_cny": min_rev,
                "top": extremes_top,
                "bottom": extremes_bottom,
            },
        },
        "org": org_block,
    }
