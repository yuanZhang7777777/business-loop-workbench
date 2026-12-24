"""看板风险建单与回验共用指标、方向和维度；重点店铺仅用于雷达下钻。"""
import re
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from ..models import ShipmentDailyMetric, SkuDailySaleMetric, SkuPalletRecord, User
from ..query_filters import DashboardFilters, apply_ship_filters
from ..scope import DataScope
from .cockpit_common import CockpitFilters, apply_cockpit_filters
from .effect_evidence import task_metrics, valid_day

RADAR_METRICS = (
    ("死库前毛利率", "deadstock_margin", "higher_better"), ("营销费率", "ad_rate", "lower_better"),
    ("退款率", "refund_rate", "lower_better"), ("商品成本率", "cost_rate", "lower_better"),
    ("平台费率", "platform_fee_rate", "lower_better"), ("头程费率", "first_leg_rate", "lower_better"),
)
_METRICS = {label: (key, direction) for label, key, direction in RADAR_METRICS}
_METRICS.update({
    "广告费率": ("ad_rate", "lower_better"), "退款金额": ("refund_cny", "lower_better"),
    "真实一毛": ("deadstock_profit_cny", "higher_better"), "订单数": ("order_cnt", "neutral"),
    "Δ上线毛利额": ("online_profit_delta", "higher_better"),
})
_COLUMNS = {
    "deadstock_margin": "deadstock_profit_cny", "ad_rate": "marketing_fee_cny",
    "refund_rate": "refund_cny", "cost_rate": "cost_cny", "platform_fee_rate": "platform_fee_cny",
    "first_leg_rate": "first_leg_fee_cny", "refund_cny": "refund_cny",
    "deadstock_profit_cny": "deadstock_profit_cny",
}


def freeze_risk(target, scope, day):
    extra = target.extra or {}
    key, direction = _METRICS.get(target.baseline_metric_label.strip(), ("", "neutral"))
    board = extra.get("board") or "shop"
    if board == "sku_refund" and "纯退款" in target.baseline_metric_value:
        key = "refund_cny"
    if board == "risk_radar" and extra.get("metric_key", key) != key:
        key = ""
    risk = {"metric_key": key, "direction": direction, "board": board,
            "biz_date": extra.get("date") or day, "supervisor": extra.get("supervisor"),
            "site": extra.get("site"), "filters": extra.get("filters", {}),
            "days": extra.get("days", 7 if extra.get("granularity") == "week" else 1)}
    return {"risk": risk, "_scope_names": sorted(scope.display_names) if scope.display_names is not None else None}


def shop_margin(profit: Decimal, revenue: Decimal) -> Decimal:
    return (profit * 100 / revenue).quantize(Decimal("0.01")) if revenue else Decimal(0)


def compare_metric(current: Decimal, base: Decimal, higher: bool):
    delta = (current - base) if higher else (base - current)
    if abs(delta) <= abs(base) * Decimal("0.01"):
        return "unchanged"
    return "improved" if delta > 0 else "worsened"


_COUNTRY_ALIASES = (
    {"ph", "菲律宾"}, {"th", "泰国"}, {"my", "马来西亚"},
    {"vn", "越南"}, {"br", "巴西"}, {"id", "印尼", "印度尼西亚"}, {"sg", "新加坡"},
)


def country_match(a: str, b: str) -> bool:
    la, lb = (a or "").strip().lower(), (b or "").strip().lower()
    return bool(la and lb and (la == lb or any(la in g and lb in g for g in _COUNTRY_ALIASES)))


def find_panel_record(db, wi, owner, *, legacy: bool):
    if not wi.country:
        return None
    query = select(SkuPalletRecord).where(SkuPalletRecord.sku == wi.sku)
    if wi.shop_name:
        query = query.where(SkuPalletRecord.shop_name == wi.shop_name)
    if legacy:
        # 旧卡必须仍由原责任人持有，且店铺、SKU、站点合计只有一条；仅核对键，不读取他人指标。
        if not wi.shop_name or not wi.assignee_id or owner not in (None, wi.original_assignee_name):
            return None
        user = db.get(User, wi.assignee_id)
        if not user or user.employment_status != "active" or user.display_name != wi.original_assignee_name:
            return None
        owner = user.display_name
        countries = db.scalars(query.with_only_columns(SkuPalletRecord.country))
        if sum(country_match(country, wi.country) for country in countries) != 1:
            return None
    if not isinstance(owner, str) or not owner.strip():
        return None
    query = query.where(SkuPalletRecord.operator_name == owner)
    matches = [r for r in db.scalars(query) if country_match(r.country, wi.country)]
    return matches[0] if len(matches) == 1 else None


def evaluate_panel_margin(rec, margin, day):
    if not rec.margin_rate and not rec.sales_30d_qty:
        return None
    current = Decimal(str(rec.margin_rate))
    return ("evaluated", day, compare_metric(current, Decimal(str(margin)), True),
            f"{current:.2f}%", f"30日死库前利润率由 {margin:.2f}% 变为 {current:.2f}%")


def evaluate_risk(db, wi, day):
    metrics = task_metrics(wi)
    risk = metrics.get("risk")
    if not isinstance(risk, dict):
        # 旧雷达和驾驶舱卡没有冻结原筛选与权限范围，不能用重点店铺推断整组效果。
        return None
    board, key = risk.get("board"), risk.get("metric_key")
    days, filters = risk.get("days"), risk.get("filters")
    if (board not in ("risk_radar", "shop", "sku_refund", "shop_loss") or key not in _COLUMNS
            or type(days) is not int or not 1 <= days <= 35 or not isinstance(filters, dict)
            or not valid_day(risk.get("biz_date")) or day <= risk["biz_date"]):
        return None
    is_sku = board == "sku_refund"
    if is_sku and (key not in ("refund_cny", "refund_rate") or not wi.sku or not isinstance(risk.get("site"), str)):
        return None
    model = SkuDailySaleMetric if is_sku else ShipmentDailyMetric
    start = (date.fromisoformat(day) - timedelta(days=days - 1)).isoformat()
    column = getattr(model, _COLUMNS[key])
    query = select(column, model.revenue_cny, model.biz_date).where(model.biz_date.between(start, day))
    names = metrics.get("_scope_names")
    scope = DataScope("frozen", "", "", None, set(names) if names is not None else None, 0, 0)
    if is_sku:
        f = CockpitFilters(**{k: v for k, v in filters.items()
                              if k in CockpitFilters.__dataclass_fields__ and isinstance(v, str)})
        query = apply_cockpit_filters(query, model, scope, f).where(model.sku == wi.sku)
        if risk["site"] != "ALL":
            query = query.where(model.country == risk["site"])
    else:
        f = DashboardFilters(**{k: v for k, v in filters.items() if k in DashboardFilters.__dataclass_fields__
                                and k not in ("days", "scope_profile", "accrual_only") and isinstance(v, str)},
                             accrual_only=filters.get("accrual_only") is True)
        query = apply_ship_filters(query, scope, f, start)
        if board == "risk_radar":
            if not isinstance(risk["supervisor"], str) or not wi.country or not wi.platform:
                return None
            query = query.where(model.supervisor_name == risk["supervisor"], model.platform == wi.platform,
                                model.country == wi.country)
        elif wi.shop_name:
            query = query.where(model.shop_name == wi.shop_name)
            if isinstance(filters.get("operator"), str) and filters["operator"]:
                query = query.where(model.operator_name == filters["operator"])
        else:
            return None
    rows = db.execute(query).all()
    if not any(row.biz_date == day for row in rows):
        return None
    amount = key in ("refund_cny", "deadstock_profit_cny")
    raw = wi.baseline_metric_value.replace(",", "").replace("纯退款", "").replace("¥", "").replace("￥", "").strip()
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?" + ("" if amount else "%"), raw):
        return None
    base = Decimal(raw.rstrip("%"))
    value = sum(Decimal(str(v)) for v, _, _ in rows)
    if not amount:
        revenue = sum(Decimal(str(r)) for _, r, _ in rows)
        if revenue <= 0:
            return None
        value = shop_margin(value, revenue) if key == "deadstock_margin" else value * 100 / revenue
    value = value.quantize(Decimal("0.01"))
    current = f"¥{value:,.2f}" if amount else f"{value:.2f}%"
    status = compare_metric(value, base, risk["direction"] == "higher_better")
    label = "退款金额" if key == "refund_cny" else wi.baseline_metric_label
    return ("evaluated", day, status, current, f"{day} {label} {current}（基线 {wi.baseline_metric_value}）")
