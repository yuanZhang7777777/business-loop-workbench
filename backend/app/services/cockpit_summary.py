from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import OrderDailyMetric, ShipmentDailyMetric, User
from ..query_filters import build_data_freshness
from ..scope import DataScope
from .cockpit_common import (
    PLATFORM_PRIORITY,
    CockpitFilters,
    _resolve_data_mode,
    _warehouse_case,
    apply_cockpit_filters,
    build_layout,
    build_period,
    get_latest_biz_date,
)
from .cockpit_metrics import (
    COCKPIT_RULES,
    build_metric,
    eval_redline_status,
    safe_div,
    safe_pct,
)

# ============================================================================
# 端点 1：/api/dashboard/cockpit/summary（meta + 板块 1 + 板块 2）
# ============================================================================

def _aggregate_orders_period(
    db: Session,
    scope: DataScope,
    f: CockpitFilters,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, Any]]:
    wh_expr = _warehouse_case(OrderDailyMetric).label("wh_key")
    q = (
        select(
            wh_expr,
            func.count(OrderDailyMetric.id).label("row_cnt"),
            func.coalesce(func.sum(OrderDailyMetric.order_cnt), 0).label("order_cnt"),
            func.coalesce(func.sum(OrderDailyMetric.order_amount_cny), 0.0).label("order_amount_cny"),
            func.coalesce(func.sum(OrderDailyMetric.revised_profit_cny), 0.0).label("revised_profit_cny"),
            func.coalesce(func.sum(OrderDailyMetric.loss_order_cnt), 0).label("loss_order_cnt"),
            func.coalesce(func.sum(OrderDailyMetric.loss_amount_cny), 0.0).label("loss_amount_cny"),
        )
        .where(OrderDailyMetric.biz_date >= start_date, OrderDailyMetric.biz_date <= end_date)
    )
    q = apply_cockpit_filters(q, OrderDailyMetric, scope, f).group_by(wh_expr)

    buckets: dict[str, dict[str, Any]] = {}
    for row in db.execute(q).all():
        buckets[row.wh_key] = {
            "row_cnt": int(row.row_cnt or 0),
            "order_cnt": int(row.order_cnt or 0),
            "order_amount_cny": round(float(row.order_amount_cny or 0.0), 2),
            "revised_profit_cny": round(float(row.revised_profit_cny or 0.0), 2),
            "loss_order_cnt": int(row.loss_order_cnt or 0),
            "loss_amount_cny": round(float(row.loss_amount_cny or 0.0), 2),
        }

    empty_bucket = {
        "row_cnt": 0,
        "order_cnt": 0,
        "order_amount_cny": 0.0,
        "revised_profit_cny": 0.0,
        "loss_order_cnt": 0,
        "loss_amount_cny": 0.0,
    }
    ov = buckets.get("overseas", empty_bucket)
    di = buckets.get("direct", empty_bucket)
    al = {
        "row_cnt": ov["row_cnt"] + di["row_cnt"],
        "order_cnt": ov["order_cnt"] + di["order_cnt"],
        "order_amount_cny": round(ov["order_amount_cny"] + di["order_amount_cny"], 2),
        "revised_profit_cny": round(ov["revised_profit_cny"] + di["revised_profit_cny"], 2),
        "loss_order_cnt": ov["loss_order_cnt"] + di["loss_order_cnt"],
        "loss_amount_cny": round(ov["loss_amount_cny"] + di["loss_amount_cny"], 2),
    }
    return {"all": al, "overseas": ov, "direct": di}


def _order_bucket_derived(b: dict[str, Any]) -> dict[str, Any]:
    if b["row_cnt"] == 0:
        return {
            "has_rows": False,
            "order_cnt": None,
            "order_amount_cny": None,
            "revised_profit_cny": None,
            "revised_margin_pct": None,
            "avg_order_value_cny": None,
            "loss_order_cnt": None,
            "loss_order_share_pct": None,
            "loss_amount_cny": None,
            "loss_amount_share_pct": None,
        }
    return {
        "has_rows": True,
        "order_cnt": b["order_cnt"],
        "order_amount_cny": b["order_amount_cny"],
        "revised_profit_cny": b["revised_profit_cny"],
        "revised_margin_pct": safe_pct(b["revised_profit_cny"], b["order_amount_cny"]),
        "avg_order_value_cny": safe_div(b["order_amount_cny"], b["order_cnt"]),
        "loss_order_cnt": b["loss_order_cnt"],
        "loss_order_share_pct": safe_pct(b["loss_order_cnt"], b["order_cnt"]),
        "loss_amount_cny": b["loss_amount_cny"],
        "loss_amount_share_pct": safe_pct(abs(b["loss_amount_cny"]), b["order_amount_cny"]),
    }


def _aggregate_shipments_period(
    db: Session,
    scope: DataScope,
    f: CockpitFilters,
    start_date: str,
    end_date: str,
) -> dict[str, dict[str, Any]]:
    wh_expr = _warehouse_case(ShipmentDailyMetric).label("wh_key")
    q = (
        select(
            wh_expr,
            func.count(ShipmentDailyMetric.id).label("row_cnt"),
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.order_cnt), 0).label("order_cnt"),
            func.coalesce(func.sum(ShipmentDailyMetric.gross_profit_cny), 0.0).label("gross_profit_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.ad_fee_cny), 0.0).label("ad_spend_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("real_profit_cny"),
        )
        .where(ShipmentDailyMetric.biz_date >= start_date, ShipmentDailyMetric.biz_date <= end_date)
    )
    q = apply_cockpit_filters(q, ShipmentDailyMetric, scope, f).group_by(wh_expr)

    buckets: dict[str, dict[str, Any]] = {}
    for row in db.execute(q).all():
        buckets[row.wh_key] = {
            "row_cnt": int(row.row_cnt or 0),
            "revenue_cny": round(float(row.revenue_cny or 0.0), 2),
            "order_cnt": int(row.order_cnt or 0),
            "gross_profit_cny": round(float(row.gross_profit_cny or 0.0), 2),
            "ad_spend_cny": round(float(row.ad_spend_cny or 0.0), 2),
            "real_profit_cny": round(float(row.real_profit_cny or 0.0), 2),
        }

    empty_bucket = {
        "row_cnt": 0,
        "revenue_cny": 0.0,
        "order_cnt": 0,
        "gross_profit_cny": 0.0,
        "ad_spend_cny": 0.0,
        "real_profit_cny": 0.0,
    }
    ov = buckets.get("overseas", empty_bucket)
    di = buckets.get("direct", empty_bucket)
    al = {
        "row_cnt": ov["row_cnt"] + di["row_cnt"],
        "revenue_cny": round(ov["revenue_cny"] + di["revenue_cny"], 2),
        "order_cnt": ov["order_cnt"] + di["order_cnt"],
        "gross_profit_cny": round(ov["gross_profit_cny"] + di["gross_profit_cny"], 2),
        "ad_spend_cny": round(ov["ad_spend_cny"] + di["ad_spend_cny"], 2),
        "real_profit_cny": round(ov["real_profit_cny"] + di["real_profit_cny"], 2),
    }
    return {"all": al, "overseas": ov, "direct": di}


def _shipment_bucket_derived(b: dict[str, Any]) -> dict[str, Any]:
    if b["row_cnt"] == 0:
        return {
            "has_rows": False,
            "revenue_cny": None,
            "order_cnt": None,
            "gross_profit_cny": None,
            "gross_margin_pct": None,
            "ad_spend_cny": None,
            "real_profit_cny": None,
            "real_margin_pct": None,
        }
    return {
        "has_rows": True,
        "revenue_cny": b["revenue_cny"],
        "order_cnt": b["order_cnt"],
        "gross_profit_cny": b["gross_profit_cny"],
        "gross_margin_pct": safe_pct(b["gross_profit_cny"], b["revenue_cny"]),
        "ad_spend_cny": b["ad_spend_cny"],
        "real_profit_cny": b["real_profit_cny"],
        "real_margin_pct": safe_pct(b["real_profit_cny"], b["revenue_cny"]),
    }


def _build_operator_options(
    db: Session,
    user: User,
    scope: DataScope,
    f: CockpitFilters,
) -> list[dict[str, str]]:
    if scope.level == "self":
        sup_name = ""
        if user.supervisor_id:
            sup_user = db.get(User, user.supervisor_id)
            if sup_user:
                sup_name = sup_user.display_name
        if not sup_name:
            sup_found = db.scalar(
                select(ShipmentDailyMetric.supervisor_name)
                .where(
                    ShipmentDailyMetric.scope_profile == "F01",
                    ShipmentDailyMetric.operator_name == user.display_name,
                )
                .limit(1)
            )
            sup_name = str(sup_found or "")
        return [{"name": user.display_name, "supervisor_name": sup_name}]

    q = (
        select(
            ShipmentDailyMetric.operator_name,
            func.max(ShipmentDailyMetric.supervisor_name).label("supervisor_name"),
        )
        .where(ShipmentDailyMetric.scope_profile == "F01")
    )
    if scope.display_names is not None:
        if not scope.display_names:
            return []
        q = q.where(ShipmentDailyMetric.operator_name.in_(scope.display_names))
    if f.supervisor and f.supervisor != "all":
        q = q.where(ShipmentDailyMetric.supervisor_name == f.supervisor)
    if f.department and f.department != "all":
        q = q.where(ShipmentDailyMetric.unit_name == f.department)
    q = q.group_by(ShipmentDailyMetric.operator_name)

    rows = [
        {"name": str(op), "supervisor_name": str(sup or "")}
        for op, sup in db.execute(q).all()
        if op
    ]
    rows.sort(key=lambda x: (x["supervisor_name"], x["name"]))
    return rows


def _build_platform_options(db: Session, scope: DataScope) -> list[str]:
    q = select(ShipmentDailyMetric.platform).where(ShipmentDailyMetric.scope_profile == "F01").distinct()
    if scope.display_names is not None:
        if not scope.display_names:
            return list(PLATFORM_PRIORITY)
        q = q.where(ShipmentDailyMetric.platform.is_not(None), ShipmentDailyMetric.operator_name.in_(scope.display_names))
    found = {str(p) for p in db.scalars(q).all() if p}
    if not found:
        return list(PLATFORM_PRIORITY)
    ordered = [p for p in PLATFORM_PRIORITY if p in found]
    ordered.extend(sorted(found - set(PLATFORM_PRIORITY)))
    return ordered


def get_cockpit_summary(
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

    date_options = [
        str(d)
        for d in db.scalars(
            select(ShipmentDailyMetric.biz_date)
            .where(
                ShipmentDailyMetric.scope_profile == "F01",
                ShipmentDailyMetric.biz_date <= latest_date,
            )
            .distinct()
            .order_by(ShipmentDailyMetric.biz_date.desc())
            .limit(30)
        ).all()
        if d
    ]

    # 板块 1：订单 O01（当期 / 环比 / 上周同日）
    ord_cur = _aggregate_orders_period(db, scope, f, period["start_date"], period["end_date"])
    ord_prev = _aggregate_orders_period(
        db, scope, f, period["prev"]["start_date"], period["prev"]["end_date"]
    )
    ord_lw = (
        _aggregate_orders_period(
            db, scope, f, period["last_week"]["start_date"], period["last_week"]["end_date"]
        )
        if period["last_week"]
        else None
    )

    order_rows: list[dict[str, Any]] = []
    for key, label in (("all", "全量"), ("overseas", "海外仓"), ("direct", "直发仓")):
        c = _order_bucket_derived(ord_cur[key])
        p = _order_bucket_derived(ord_prev[key])
        lw = _order_bucket_derived(ord_lw[key]) if ord_lw is not None else None
        lw_has = bool(lw and lw["has_rows"])

        order_rows.append(
            {
                "key": key,
                "label": label,
                "order_cnt": build_metric(
                    c["order_cnt"],
                    prev_value=p["order_cnt"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["order_cnt"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                    is_int=True,
                ),
                "order_amount_cny": build_metric(
                    c["order_amount_cny"],
                    prev_value=p["order_amount_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["order_amount_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                ),
                "revised_profit_cny": build_metric(
                    c["revised_profit_cny"],
                    prev_value=p["revised_profit_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["revised_profit_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                ),
                "revised_margin_pct": build_metric(
                    c["revised_margin_pct"],
                    prev_value=p["revised_margin_pct"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["revised_margin_pct"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                    is_ratio=True,
                ),
                "avg_order_value_cny": build_metric(
                    c["avg_order_value_cny"],
                    prev_value=p["avg_order_value_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["avg_order_value_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                ),
                "loss_order_cnt": build_metric(
                    c["loss_order_cnt"],
                    prev_value=p["loss_order_cnt"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["loss_order_cnt"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_bad",
                    is_int=True,
                ),
                "loss_order_share_pct": build_metric(
                    c["loss_order_share_pct"],
                    prev_value=p["loss_order_share_pct"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["loss_order_share_pct"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_bad",
                    is_ratio=True,
                ),
                "loss_order_status": eval_redline_status(
                    c["loss_order_share_pct"],
                    COCKPIT_RULES["loss_order_share_redline_pct"],
                    COCKPIT_RULES["watch_ratio"],
                ),
                "loss_amount_cny": build_metric(
                    c["loss_amount_cny"],
                    prev_value=p["loss_amount_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["loss_amount_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_bad",
                    compare_by_abs=True,
                ),
                "loss_amount_share_pct": build_metric(
                    c["loss_amount_share_pct"],
                    prev_value=p["loss_amount_share_pct"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["loss_amount_share_pct"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_bad",
                    is_ratio=True,
                ),
                "loss_amount_status": eval_redline_status(
                    c["loss_amount_share_pct"],
                    COCKPIT_RULES["loss_amount_share_redline_pct"],
                    COCKPIT_RULES["watch_ratio"],
                ),
            }
        )

    # 板块 2：发货 F01（当期 / 环比 / 上周同日，无广告余额、统一人民币 ¥）
    shp_cur = _aggregate_shipments_period(db, scope, f, period["start_date"], period["end_date"])
    shp_prev = _aggregate_shipments_period(
        db, scope, f, period["prev"]["start_date"], period["prev"]["end_date"]
    )
    shp_lw = (
        _aggregate_shipments_period(
            db, scope, f, period["last_week"]["start_date"], period["last_week"]["end_date"]
        )
        if period["last_week"]
        else None
    )

    shipment_rows: list[dict[str, Any]] = []
    for key, label in (("all", "全量"), ("overseas", "海外仓"), ("direct", "直发仓")):
        c = _shipment_bucket_derived(shp_cur[key])
        p = _shipment_bucket_derived(shp_prev[key])
        lw = _shipment_bucket_derived(shp_lw[key]) if shp_lw is not None else None
        lw_has = bool(lw and lw["has_rows"])

        shipment_rows.append(
            {
                "key": key,
                "label": label,
                "revenue_cny": build_metric(
                    c["revenue_cny"],
                    prev_value=p["revenue_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["revenue_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                ),
                "order_cnt": build_metric(
                    c["order_cnt"],
                    prev_value=p["order_cnt"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["order_cnt"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                    is_int=True,
                ),
                "gross_profit_cny": build_metric(
                    c["gross_profit_cny"],
                    prev_value=p["gross_profit_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["gross_profit_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                ),
                "gross_margin_pct": build_metric(
                    c["gross_margin_pct"],
                    prev_value=p["gross_margin_pct"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["gross_margin_pct"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                    is_ratio=True,
                ),
                "ad_spend_cny": build_metric(
                    c["ad_spend_cny"],
                    prev_value=p["ad_spend_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["ad_spend_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="neutral",
                ),
                "real_profit_cny": build_metric(
                    c["real_profit_cny"],
                    prev_value=p["real_profit_cny"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["real_profit_cny"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                ),
                "real_margin_pct": build_metric(
                    c["real_margin_pct"],
                    prev_value=p["real_margin_pct"],
                    prev_has_rows=p["has_rows"],
                    last_week_value=lw["real_margin_pct"] if lw else None,
                    last_week_has_rows=lw_has,
                    direction="up_good",
                    is_ratio=True,
                ),
            }
        )

    return {
        "meta": {
            "biz_date_latest": latest_date,
            "date_options": date_options,
            "operator_options": _build_operator_options(db, user, scope, f),
            "platform_options": _build_platform_options(db, scope),
            "layout": layout,
            "data_mode": _resolve_data_mode(db, OrderDailyMetric),
            "data_freshness": build_data_freshness(db, latest_date),
            "data_scope": scope.to_dict(),
            "rules": dict(COCKPIT_RULES),
        },
        "period": period,
        "orders": {
            "basis_label": "下单日口径 · O01 + 发货亏损率",
            "rows": order_rows,
        },
        "shipments": {
            "basis_label": "发货日口径 · F01 · 人民币 ¥",
            "rows": shipment_rows,
        },
    }
