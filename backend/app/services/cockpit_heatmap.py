from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import OrderDailyMetric, ShipmentDailyMetric, SkuDailySaleMetric, User
from ..scope import DataScope
from .cockpit_common import (
    CockpitFilters,
    apply_cockpit_filters,
    build_period,
    get_latest_biz_date,
    lookup_dispatched_items,
    make_cockpit_ref_key,
)
from .cockpit_metrics import assign_heat_levels, safe_pct

# ============================================================================
# 端点 4：/api/dashboard/cockpit/heatmap（板块 5）
# ============================================================================

def _build_heat_cells(
    dates_desc: list[str],
    day_values: dict[str, float | int],
    *,
    is_int: bool = False,
) -> list[dict[str, Any]]:
    cells: list[dict[str, Any]] = []
    for d_str in dates_desc:
        cur_val = day_values.get(d_str)
        prev_d = (date.fromisoformat(d_str) - timedelta(days=1)).isoformat()
        prev_val = day_values.get(prev_d)

        if cur_val is None:
            cells.append(
                {
                    "date": d_str,
                    "value": None,
                    "dod_delta": None,
                    "dod_pct": None,
                    "level": None,
                    "polarity": None,
                }
            )
            continue

        val_out: float | int = int(cur_val) if is_int else round(float(cur_val), 2)
        if prev_val is None:
            dod_delta: float | int | None = None
            dod_pct: float | None = None
        else:
            diff = float(cur_val) - float(prev_val)
            dod_delta = int(round(diff)) if is_int else round(diff, 2)
            dod_pct = safe_pct(diff, abs(float(prev_val)))

        cells.append(
            {
                "date": d_str,
                "value": val_out,
                "dod_delta": dod_delta,
                "dod_pct": dod_pct,
                "level": 0,
                "polarity": "zero",
            }
        )
    return cells


def get_cockpit_heatmap(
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
    anchor_dt = date.fromisoformat(anchor_date)

    # 7 日倒序；查询 8 天用于计算最早一列的日环比（anchor-6 对比 anchor-7）
    dates_desc = [(anchor_dt - timedelta(days=i)).isoformat() for i in range(0, 7)]
    dates_7d_set = set(dates_desc)
    query_start_8d = (anchor_dt - timedelta(days=7)).isoformat()
    query_start_7d = dates_desc[-1]

    # 1. 店铺 8 日聚合（撑起 GMV / LOSS / ORDER 三组）
    shop_q = (
        select(
            ShipmentDailyMetric.shop_name,
            ShipmentDailyMetric.biz_date,
            func.max(ShipmentDailyMetric.operator_name).label("owner_name"),
            func.max(ShipmentDailyMetric.supervisor_name).label("supervisor_name"),
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("rev"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("real_p"),
            func.coalesce(func.sum(ShipmentDailyMetric.order_cnt), 0).label("orders"),
        )
        .where(
            ShipmentDailyMetric.biz_date >= query_start_8d,
            ShipmentDailyMetric.biz_date <= anchor_date,
        )
    )
    shop_q = apply_cockpit_filters(shop_q, ShipmentDailyMetric, scope, f).group_by(
        ShipmentDailyMetric.shop_name,
        ShipmentDailyMetric.biz_date,
    )

    shop_meta: dict[str, tuple[str, str]] = {}
    shop_rev_map: dict[str, dict[str, float]] = defaultdict(dict)
    shop_profit_map: dict[str, dict[str, float]] = defaultdict(dict)
    shop_order_map: dict[str, dict[str, int]] = defaultdict(dict)
    active_7d_shops: set[str] = set()

    for row in db.execute(shop_q).all():
        sname = str(row.shop_name)
        bdate = str(row.biz_date)
        shop_meta[sname] = (str(row.owner_name or ""), str(row.supervisor_name or ""))
        shop_rev_map[sname][bdate] = round(float(row.rev or 0.0), 2)
        shop_profit_map[sname][bdate] = round(float(row.real_p or 0.0), 2)
        shop_order_map[sname][bdate] = int(row.orders or 0)
        if bdate in dates_7d_set:
            active_7d_shops.add(sname)

    # GMV 组
    gmv_scored = [
        (round(sum(v for d, v in shop_rev_map[s].items() if d in dates_7d_set), 2), s)
        for s in active_7d_shops
    ]
    gmv_scored.sort(key=lambda x: (-x[0], x[1]))
    gmv_rows = [
        {
            "key": f"shop:{s}",
            "name": s,
            "sub_label": shop_meta[s][0],
            "owner_name": shop_meta[s][0],
            "supervisor_name": shop_meta[s][1],
            "sum_7d": tot,
            "cells": _build_heat_cells(dates_desc, shop_rev_map[s], is_int=False),
        }
        for tot, s in gmv_scored[:limit]
    ]
    gmv_rows = assign_heat_levels("gmv", gmv_rows)

    # LOSS 组：只收 7 日内至少 1 天 real_profit < 0 的店铺；sum_7d = 仅负值天之和，升序
    loss_scored: list[tuple[float, str]] = []
    for s in active_7d_shops:
        neg_vals = [v for d, v in shop_profit_map[s].items() if d in dates_7d_set and v < 0.0]
        if neg_vals:
            loss_scored.append((round(sum(neg_vals), 2), s))
    loss_scored.sort(key=lambda x: (x[0], x[1]))
    loss_rows = [
        {
            "key": f"shop:{s}",
            "name": s,
            "sub_label": shop_meta[s][0],
            "owner_name": shop_meta[s][0],
            "supervisor_name": shop_meta[s][1],
            "sum_7d": tot,
            "cells": _build_heat_cells(dates_desc, shop_profit_map[s], is_int=False),
        }
        for tot, s in loss_scored[:limit]
    ]
    loss_rows = assign_heat_levels("loss", loss_rows)

    # ORDER 组
    order_scored = [
        (int(sum(v for d, v in shop_order_map[s].items() if d in dates_7d_set)), s)
        for s in active_7d_shops
    ]
    order_scored.sort(key=lambda x: (-x[0], x[1]))
    order_rows = [
        {
            "key": f"shop:{s}",
            "name": s,
            "sub_label": shop_meta[s][0],
            "owner_name": shop_meta[s][0],
            "supervisor_name": shop_meta[s][1],
            "sum_7d": tot,
            "cells": _build_heat_cells(dates_desc, shop_order_map[s], is_int=True),
        }
        for tot, s in order_scored[:limit]
    ]
    order_rows = assign_heat_levels("order", order_rows)

    # 2. PROD 组（SQL GROUP BY sku 找总行数与 Top limit，再取 8 日明细）
    sku_total_q = (
        select(func.count(func.distinct(SkuDailySaleMetric.sku)))
        .where(
            SkuDailySaleMetric.biz_date >= query_start_7d,
            SkuDailySaleMetric.biz_date <= anchor_date,
        )
    )
    sku_total_q = apply_cockpit_filters(sku_total_q, SkuDailySaleMetric, scope, f)
    prod_total_rows = int(db.scalar(sku_total_q) or 0)

    sku_top_q = (
        select(
            SkuDailySaleMetric.sku,
            func.max(SkuDailySaleMetric.product_name).label("product_name"),
            func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("sum_7d"),
        )
        .where(
            SkuDailySaleMetric.biz_date >= query_start_7d,
            SkuDailySaleMetric.biz_date <= anchor_date,
        )
    )
    sku_top_q = (
        apply_cockpit_filters(sku_top_q, SkuDailySaleMetric, scope, f)
        .group_by(SkuDailySaleMetric.sku)
        .order_by(func.sum(SkuDailySaleMetric.revenue_cny).desc(), SkuDailySaleMetric.sku.asc())
        .limit(limit)
    )
    top_sku_entries = [
        (str(r.sku), str(r.product_name or ""), round(float(r.sum_7d or 0.0), 2))
        for r in db.execute(sku_top_q).all()
    ]
    top_sku_codes = [x[0] for x in top_sku_entries]

    sku_rev_map: dict[str, dict[str, float]] = defaultdict(dict)
    sku_owner_map: dict[str, tuple[str, str]] = {}
    if top_sku_codes:
        sku_day_q = (
            select(
                SkuDailySaleMetric.sku,
                SkuDailySaleMetric.biz_date,
                func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("rev"),
            )
            .where(
                SkuDailySaleMetric.biz_date >= query_start_8d,
                SkuDailySaleMetric.biz_date <= anchor_date,
                SkuDailySaleMetric.sku.in_(top_sku_codes),
            )
        )
        sku_day_q = apply_cockpit_filters(sku_day_q, SkuDailySaleMetric, scope, f).group_by(
            SkuDailySaleMetric.sku,
            SkuDailySaleMetric.biz_date,
        )
        for row in db.execute(sku_day_q).all():
            sku_rev_map[str(row.sku)][str(row.biz_date)] = round(float(row.rev or 0.0), 2)

        sku_own_q = (
            select(
                SkuDailySaleMetric.sku,
                SkuDailySaleMetric.operator_name,
                func.max(SkuDailySaleMetric.supervisor_name).label("supervisor_name"),
                func.coalesce(func.sum(SkuDailySaleMetric.revenue_cny), 0.0).label("rev"),
            )
            .where(
                SkuDailySaleMetric.biz_date >= query_start_7d,
                SkuDailySaleMetric.biz_date <= anchor_date,
                SkuDailySaleMetric.sku.in_(top_sku_codes),
            )
        )
        sku_own_q = apply_cockpit_filters(sku_own_q, SkuDailySaleMetric, scope, f).group_by(
            SkuDailySaleMetric.sku,
            SkuDailySaleMetric.operator_name,
        )
        best_owner: dict[str, tuple[float, str, str]] = {}
        for row in db.execute(sku_own_q).all():
            sk = str(row.sku)
            rv = float(row.rev or 0.0)
            op_n = str(row.operator_name or "")
            sup_n = str(row.supervisor_name or "")
            prev = best_owner.get(sk)
            if prev is None or rv > prev[0] or (rv == prev[0] and op_n < prev[1]):
                best_owner[sk] = (rv, op_n, sup_n)
        for sk, (_, op_n, sup_n) in best_owner.items():
            sku_owner_map[sk] = (op_n, sup_n)

    prod_rows = [
        {
            "key": f"sku:{sku}",
            "name": sku,
            "sub_label": pname,
            "owner_name": sku_owner_map.get(sku, ("", ""))[0],
            "supervisor_name": sku_owner_map.get(sku, ("", ""))[1],
            "sum_7d": tot,
            "cells": _build_heat_cells(dates_desc, sku_rev_map[sku], is_int=False),
        }
        for sku, pname, tot in top_sku_entries
    ]
    prod_rows = assign_heat_levels("prod", prod_rows)

    groups = [
        {
            "key": "gmv",
            "label": "GMV 店铺收入",
            "tone": "green",
            "unit": "cny",
            "total_rows": len(gmv_scored),
            "rows": gmv_rows,
        },
        {
            "key": "loss",
            "label": "LOSS 店铺亏损",
            "tone": "red",
            "unit": "cny",
            "total_rows": len(loss_scored),
            "rows": loss_rows,
        },
        {
            "key": "order",
            "label": "ORDER 店铺订单",
            "tone": "blue",
            "unit": "count",
            "total_rows": len(order_scored),
            "rows": order_rows,
        },
        {
            "key": "prod",
            "label": "PROD 产品收入",
            "tone": "amber",
            "unit": "cny",
            "total_rows": prod_total_rows,
            "rows": prod_rows,
        },
    ]

    # 3. 订单异动 TOP5（下单日口径 O01，噪点门槛 max(current, baseline) >= 5）
    min_orders = 5
    if granularity == "day":
        baseline_label = "前 7 日日均"
        swing_start = (anchor_dt - timedelta(days=7)).isoformat()
    else:
        swing_start = (anchor_dt - timedelta(days=34)).isoformat()
        baseline_label = "前 4 周均值"

    ord_q = (
        select(
            OrderDailyMetric.shop_name,
            OrderDailyMetric.biz_date,
            func.max(OrderDailyMetric.operator_name).label("owner_name"),
            func.max(OrderDailyMetric.supervisor_name).label("supervisor_name"),
            func.max(OrderDailyMetric.platform).label("platform"),
            func.max(OrderDailyMetric.country).label("country"),
            func.coalesce(func.sum(OrderDailyMetric.order_cnt), 0).label("order_cnt"),
        )
        .where(
            OrderDailyMetric.biz_date >= swing_start,
            OrderDailyMetric.biz_date <= anchor_date,
        )
    )
    ord_q = apply_cockpit_filters(ord_q, OrderDailyMetric, scope, f).group_by(
        OrderDailyMetric.shop_name,
        OrderDailyMetric.biz_date,
    )

    ord_meta: dict[str, tuple[str, str, str, str]] = {}
    ord_by_shop_day: dict[str, dict[str, int]] = defaultdict(dict)
    all_ord_dates: set[str] = set()
    for row in db.execute(ord_q).all():
        sname = str(row.shop_name)
        bdate = str(row.biz_date)
        ord_meta[sname] = (
            str(row.owner_name or ""),
            str(row.supervisor_name or ""),
            str(row.platform or ""),
            str(row.country or ""),
        )
        ord_by_shop_day[sname][bdate] = int(row.order_cnt or 0)
        all_ord_dates.add(bdate)

    swing_candidates: list[dict[str, Any]] = []
    if granularity == "day":
        prev_7d_set = {(anchor_dt - timedelta(days=i)).isoformat() for i in range(1, 8)}
        for sname, day_map in ord_by_shop_day.items():
            cur_ord = int(day_map.get(anchor_date, 0))
            base_sum = sum(day_map.get(d, 0) for d in prev_7d_set)
            base_ord = round(base_sum / 7.0, 1)
            if max(cur_ord, base_ord) < min_orders:
                continue
            delta = round(cur_ord - base_ord, 1)
            if delta == 0.0:
                continue
            delta_pct = safe_pct(delta, base_ord) if base_ord > 0.0 else None
            oname, sup_n, plat, ctry = ord_meta[sname]
            swing_candidates.append(
                {
                    "shop_name": sname,
                    "owner_name": oname,
                    "supervisor_name": sup_n,
                    "platform": plat,
                    "country": ctry,
                    "current_orders": cur_ord,
                    "baseline_orders": base_ord,
                    "delta": delta,
                    "delta_pct": delta_pct,
                }
            )
    else:
        cur_7d_set = {(anchor_dt - timedelta(days=i)).isoformat() for i in range(0, 7)}
        prior_windows = [
            {(anchor_dt - timedelta(days=i)).isoformat() for i in range(7 * w, 7 * (w + 1))}
            for w in range(1, 5)
        ]
        avail_windows = [w for w in prior_windows if w & all_ord_dates]
        n_weeks = len(avail_windows)
        baseline_label = f"前 {n_weeks} 周均值"
        avail_dates_union = set().union(*avail_windows) if avail_windows else set()

        for sname, day_map in ord_by_shop_day.items():
            cur_ord = int(sum(day_map.get(d, 0) for d in cur_7d_set))
            base_ord = (
                round(sum(day_map.get(d, 0) for d in avail_dates_union) / float(n_weeks), 1)
                if n_weeks > 0
                else 0.0
            )
            if max(cur_ord, base_ord) < min_orders:
                continue
            delta = round(cur_ord - base_ord, 1)
            if delta == 0.0:
                continue
            delta_pct = safe_pct(delta, base_ord) if base_ord > 0.0 else None
            oname, sup_n, plat, ctry = ord_meta[sname]
            swing_candidates.append(
                {
                    "shop_name": sname,
                    "owner_name": oname,
                    "supervisor_name": sup_n,
                    "platform": plat,
                    "country": ctry,
                    "current_orders": cur_ord,
                    "baseline_orders": base_ord,
                    "delta": delta,
                    "delta_pct": delta_pct,
                }
            )

    surge_raw = [r for r in swing_candidates if r["delta"] > 0.0]
    surge_raw.sort(
        key=lambda r: (
            0 if r["delta_pct"] is not None else 1,
            -(r["delta_pct"] or 0.0),
            -r["delta"],
            r["shop_name"],
        )
    )
    surge_top = surge_raw[:5]

    drop_raw = [r for r in swing_candidates if r["delta"] < 0.0]
    drop_raw.sort(
        key=lambda r: (
            r["delta_pct"] if r["delta_pct"] is not None else 0.0,
            r["delta"],
            r["shop_name"],
        )
    )
    drop_top = drop_raw[:5]

    surge_keys = [f"cockpit:order_surge:{anchor_date}:{r['shop_name']}" for r in surge_top]
    drop_keys = [f"cockpit:order_drop:{anchor_date}:{r['shop_name']}" for r in drop_top]
    swing_dispatch_map = lookup_dispatched_items(db, surge_keys + drop_keys)

    surge_out = []
    for r, rk in zip(surge_top, surge_keys):
        obj = dict(r)
        obj["row_key"] = rk
        obj["dispatched_item_id"] = swing_dispatch_map.get(rk)
        surge_out.append(obj)

    drop_out = []
    for r, rk in zip(drop_top, drop_keys):
        obj = dict(r)
        obj["row_key"] = rk
        obj["dispatched_item_id"] = swing_dispatch_map.get(rk)
        drop_out.append(obj)

    return {
        "period": period,
        "basis_label": "发货日口径 · F01 · 近 7 天",
        "dates": dates_desc,
        "groups": groups,
        "order_swings": {
            "basis_label": "下单日口径 · O01",
            "baseline_label": baseline_label,
            "min_orders": min_orders,
            "surge": surge_out,
            "drop": drop_out,
        },
    }
