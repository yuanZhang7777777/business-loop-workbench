from __future__ import annotations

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

def _aggregate_periods(db: Session, scope: DataScope, f: CockpitFilters, period, model, measures):
    """按互斥的对比期和仓型一次分组，先按仓舍入，再合计。日粒度只查三个日期。"""
    day = model.biz_date
    if period["last_week"]:
        dates = [period["end_date"], period["prev"]["end_date"], period["last_week"]["end_date"]]
        window = day.in_(dates)
        bucket = day
    else:
        dates = ["current", "previous"]
        window = day.between(period["prev"]["start_date"], period["end_date"])
        bucket = case((day >= period["start_date"], "current"), else_="previous")
    warehouse = _warehouse_case(model)
    query = select(bucket, warehouse, func.count(), *(func.sum(c) for c in measures.values())).where(window)
    query = apply_cockpit_filters(query, model, scope, f).group_by(bucket, warehouse)
    empty = {"row_cnt": 0, **{key: 0 if key.endswith("_cnt") else 0.0 for key in measures}}
    groups = {d: {"overseas": empty, "direct": empty} for d in dates}
    for d, wh, count, *values in db.execute(query):
        groups[d][wh] = {"row_cnt": count, **{
            key: round(value, 2) for key, value in zip(measures, values)
        }}
    for group in groups.values():
        group["all"] = {key: round(group["overseas"][key] + group["direct"][key], 2) for key in empty}
    return groups[dates[0]], groups[dates[1]], groups[dates[2]] if period["last_week"] else None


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


def _filter_options(db: Session, user: User, scope: DataScope, f: CockpitFilters):
    # 平台取整个权限范围，主管与部门仅限制运营选项。保留跨平台最大的主管名。
    ship = ShipmentDailyMetric
    supervisor = ship.supervisor_name
    if f.supervisor and f.supervisor != "all":
        supervisor = case((ship.supervisor_name == f.supervisor, supervisor))
    if f.department and f.department != "all":
        supervisor = case((ship.unit_name == f.department, supervisor))
    q = select(ship.operator_name, ship.platform, func.max(supervisor)).where(ship.scope_profile == "F01")
    if scope.display_names is not None:
        q = q.where(ship.operator_name.in_(scope.display_names))
    found, operators = set(), {}
    for op, platform, sup in db.execute(q.group_by(ship.operator_name, ship.platform)):
        if platform:
            found.add(platform)
        if op and sup is not None:
            operators[op] = max(operators.get(op, ""), sup)
    if scope.level == "self":
        manager = db.get(User, user.supervisor_id) if user.supervisor_id else None
        sup_name = manager.display_name if manager else ""
        if not sup_name:
            sup_name = db.scalar(select(ship.supervisor_name).where(
                ship.scope_profile == "F01", ship.operator_name == user.display_name
            ).order_by(ship.supervisor_name, ship.id).limit(1))
        operators = {user.display_name: sup_name or ""}
    rows = [{"name": op, "supervisor_name": sup} for op, sup in operators.items()]
    rows.sort(key=lambda x: (x["supervisor_name"], x["name"]))
    ordered = [p for p in PLATFORM_PRIORITY if p in found]
    ordered.extend(sorted(found - set(PLATFORM_PRIORITY)))
    return rows, ordered or list(PLATFORM_PRIORITY)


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
    order = OrderDailyMetric
    ord_cur, ord_prev, ord_lw = _aggregate_periods(db, scope, f, period, order, {
        "order_cnt": order.order_cnt, "order_amount_cny": order.order_amount_cny,
        "revised_profit_cny": order.revised_profit_cny, "loss_order_cnt": order.loss_order_cnt,
        "loss_amount_cny": order.loss_amount_cny,
    })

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
    ship = ShipmentDailyMetric
    shp_cur, shp_prev, shp_lw = _aggregate_periods(db, scope, f, period, ship, {
        "revenue_cny": ship.revenue_cny, "order_cnt": ship.order_cnt,
        "gross_profit_cny": ship.gross_profit_cny, "ad_spend_cny": ship.ad_fee_cny,
        "real_profit_cny": ship.deadstock_profit_cny,
    })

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

    operators, platforms = _filter_options(db, user, scope, f)
    return {
        "meta": {
            "biz_date_latest": latest_date,
            "date_options": date_options,
            "operator_options": operators,
            "platform_options": platforms,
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
