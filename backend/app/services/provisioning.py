from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Iterable

EPSILON = 1e-9

PROVISION_RULE: dict[str, Any] = {
    "version": "mgr-2026-12-11",
    "threshold_listing_days": 60,
    "pre_warning_window": [31, 60],
    "tiers": [
        {"label": "单销<0.3", "retain_days": 90},
        {"label": "0.3≤单销≤1", "retain_days": 150},
        {"label": "单销>1", "retain_days": 300},
    ],
    "targets": {
        "prov_to_revenue_max_pct": 2.0,
        "prov_to_stock_max_pct": 15.0,
        "watch_ratio": 0.8,
    },
    "revenue_window_days": 30,
}

HEALTH_BUCKET_ORDER: tuple[str, ...] = ("healthy", "new_le60", "slow_warning", "provision")

HEALTH_BUCKET_META: dict[str, dict[str, str]] = {
    "healthy": {"label": "优质健康盘", "tone": "green"},
    "new_le60": {"label": "≤60天新品盘", "tone": "blue"},
    "slow_warning": {"label": "慢动销预警盘", "tone": "amber"},
    "provision": {"label": "计提清仓盘", "tone": "red"},
}

_OVERSEAS_WAREHOUSE = "海外仓"
_TARGET_REV_MAX_PCT: float = float(PROVISION_RULE["targets"]["prov_to_revenue_max_pct"])
_TARGET_STOCK_MAX_PCT: float = float(PROVISION_RULE["targets"]["prov_to_stock_max_pct"])
_WATCH_RATIO: float = float(PROVISION_RULE["targets"]["watch_ratio"])


@dataclass(frozen=True)
class SkuProvisionResult:
    """单 SKU 月度死库计提计算结果（含聚合用的高精度原始浮点与对外展示字段）。"""

    overseas_onhand_qty: int
    overseas_in_transit_qty: int
    unit_cost_raw: float
    unit_cost_cny: float
    prov_eligible: bool
    prov_retain_days: int
    prov_retain_qty_raw: float
    prov_retain_qty: float
    prov_excess_qty_raw: float
    prov_excess_qty: float
    prov_amount_raw: float
    prov_amount_cny: float
    prov_pre_warning: bool
    prov_pre_amount_raw: float
    prov_pre_amount_cny: float
    days_to_threshold: int | None
    health_bucket: str
    overseas_onhand_value_raw: float

    @property
    def eligible(self) -> bool:
        return self.prov_eligible

    @property
    def retain_days(self) -> int:
        return self.prov_retain_days

    @property
    def retain_qty(self) -> float:
        return self.prov_retain_qty

    @property
    def excess_qty(self) -> float:
        return self.prov_excess_qty

    @property
    def pre_warning(self) -> bool:
        return self.prov_pre_warning

    @property
    def pre_amount_cny(self) -> float:
        return self.prov_pre_amount_cny

    def to_api_fields(self) -> dict[str, Any]:
        """输出 §5.4 契约要求的 11 个 SKU 货盘扩展字段。"""
        return {
            "overseas_onhand_qty": self.overseas_onhand_qty,
            "unit_cost_cny": self.unit_cost_cny,
            "prov_eligible": self.prov_eligible,
            "prov_retain_days": self.prov_retain_days,
            "prov_retain_qty": self.prov_retain_qty,
            "prov_excess_qty": self.prov_excess_qty,
            "prov_amount_cny": self.prov_amount_cny,
            "prov_pre_warning": self.prov_pre_warning,
            "prov_pre_amount_cny": self.prov_pre_amount_cny,
            "days_to_threshold": self.days_to_threshold,
            "health_bucket": self.health_bucket,
        }


def compute_sku_provision_tuple(
    warehouse_type: str,
    listing_days: int,
    daily_sales: float,
    overseas_available_qty: int,
    public_pool_qty: int,
    local_overseas_qty: int,
    overseas_in_transit_qty: int,
    stock_value_cny: float,
    unit_cost_cny: float | None = None,
) -> tuple[int, int, float, bool, int, float, float, float, float, bool, float, float, int | None, str, float]:
    """高性能内部元组计算内核（与 compute_sku_provision 同源同公式，避免大样本循环中重复实例化 dataclass）。"""
    oa = int(overseas_available_qty) if overseas_available_qty and overseas_available_qty > 0 else 0
    pp = int(public_pool_qty) if public_pool_qty and public_pool_qty > 0 else 0
    lo = int(local_overseas_qty) if local_overseas_qty and local_overseas_qty > 0 else 0
    transit = int(overseas_in_transit_qty) if overseas_in_transit_qty and overseas_in_transit_qty > 0 else 0
    ldays = int(listing_days) if listing_days else 0
    ds = float(daily_sales) if daily_sales and daily_sales > 0.0 else 0.0
    sval = float(stock_value_cny) if stock_value_cny and stock_value_cny > 0.0 else 0.0

    overseas_onhand_qty = oa + pp + lo
    total_qty = overseas_onhand_qty + transit
    uc_override = (
        float(unit_cost_cny)
        if (unit_cost_cny is not None and not isinstance(unit_cost_cny, bool))
        else 0.0
    )
    if uc_override > 0.0:
        unit_cost_raw = uc_override
    else:
        unit_cost_raw = sval / (total_qty if total_qty > 1 else 1)

    # 分档前先 round(daily_sales, 4) 消除浮点噪声
    d_tier = round(ds, 4)
    if d_tier < 0.3:
        retain_days = 90
    elif d_tier <= 1.0:
        retain_days = 150
    else:
        retain_days = 300

    retain_qty_raw = ds * retain_days
    diff_raw = overseas_onhand_qty - retain_qty_raw
    excess_qty_raw = diff_raw if diff_raw > EPSILON else 0.0

    is_overseas = warehouse_type == _OVERSEAS_WAREHOUSE
    eligible = is_overseas and (ldays > 60)

    prov_amount_raw = (excess_qty_raw * unit_cost_raw) if eligible else 0.0
    prov_amount_cny = round(prov_amount_raw, 2)

    pre_warning = is_overseas and (31 <= ldays <= 60) and (excess_qty_raw > 0.0)
    pre_amount_raw = (excess_qty_raw * unit_cost_raw) if pre_warning else 0.0
    pre_amount_cny = round(pre_amount_raw, 2)
    days_to_threshold = (61 - ldays) if pre_warning else None

    # 四色健康分类：严格互斥优先级 ① provision ② slow_warning ③ new_le60 ④ healthy
    if prov_amount_cny > 0.0:
        health_bucket = "provision"
    elif pre_warning:
        health_bucket = "slow_warning"
    elif ldays <= 60:
        health_bucket = "new_le60"
    else:
        health_bucket = "healthy"

    overseas_onhand_value_raw = (overseas_onhand_qty * unit_cost_raw) if is_overseas else 0.0
    return (
        overseas_onhand_qty,
        transit,
        unit_cost_raw,
        eligible,
        retain_days,
        retain_qty_raw,
        excess_qty_raw,
        prov_amount_raw,
        prov_amount_cny,
        pre_warning,
        pre_amount_raw,
        pre_amount_cny,
        days_to_threshold,
        health_bucket,
        overseas_onhand_value_raw,
    )


def compute_sku_provision(
    warehouse_type: str,
    listing_days: int,
    daily_sales: float,
    overseas_available_qty: int,
    public_pool_qty: int,
    local_overseas_qty: int,
    overseas_in_transit_qty: int,
    stock_value_cny: float,
    unit_cost_cny: float | None = None,
) -> SkuProvisionResult:
    """全栈唯一的单 SKU 月度死库计提纯函数（严格对齐 §3.1 经理 2026-12-11 口径；M5 优先取真实 unit_cost_cny）。"""
    (
        overseas_onhand_qty,
        transit,
        unit_cost_raw,
        eligible,
        retain_days,
        retain_qty_raw,
        excess_qty_raw,
        prov_amount_raw,
        prov_amount_cny,
        pre_warning,
        pre_amount_raw,
        pre_amount_cny,
        days_to_threshold,
        health_bucket,
        overseas_onhand_value_raw,
    ) = compute_sku_provision_tuple(
        warehouse_type,
        listing_days,
        daily_sales,
        overseas_available_qty,
        public_pool_qty,
        local_overseas_qty,
        overseas_in_transit_qty,
        stock_value_cny,
        unit_cost_cny,
    )
    return SkuProvisionResult(
        overseas_onhand_qty=overseas_onhand_qty,
        overseas_in_transit_qty=transit,
        unit_cost_raw=unit_cost_raw,
        unit_cost_cny=round(unit_cost_raw, 2),
        prov_eligible=eligible,
        prov_retain_days=retain_days,
        prov_retain_qty_raw=retain_qty_raw,
        prov_retain_qty=round(retain_qty_raw, 1),
        prov_excess_qty_raw=excess_qty_raw,
        prov_excess_qty=round(excess_qty_raw, 1),
        prov_amount_raw=prov_amount_raw,
        prov_amount_cny=prov_amount_cny,
        prov_pre_warning=pre_warning,
        prov_pre_amount_raw=pre_amount_raw,
        prov_pre_amount_cny=pre_amount_cny,
        days_to_threshold=days_to_threshold,
        health_bucket=health_bucket,
        overseas_onhand_value_raw=overseas_onhand_value_raw,
    )


def compute_sku_provision_for_record(record: Any) -> SkuProvisionResult:
    """对 SkuPalletRecord 或同结构对象执行单 SKU 计提计算。"""
    return compute_sku_provision(
        warehouse_type=getattr(record, "warehouse_type", ""),
        listing_days=getattr(record, "listing_days", 0),
        daily_sales=getattr(record, "daily_sales", 0.0),
        overseas_available_qty=getattr(record, "overseas_available_qty", 0),
        public_pool_qty=getattr(record, "public_pool_qty", 0),
        local_overseas_qty=getattr(record, "local_overseas_qty", 0),
        overseas_in_transit_qty=getattr(record, "overseas_in_transit_qty", 0),
        stock_value_cny=getattr(record, "stock_value_cny", 0.0),
        unit_cost_cny=getattr(record, "unit_cost_cny", None),
    )


def evaluate_target_status(
    value_pct: float | None,
    limit_pct: float,
    watch_ratio: float = _WATCH_RATIO,
) -> str:
    """按 §3.1 判定单目标达标状态：pass / watch / breach / na。"""
    if value_pct is None:
        return "na"
    if value_pct > limit_pct:
        return "breach"
    if value_pct > round(limit_pct * watch_ratio, 6):
        return "watch"
    return "pass"


def combine_traffic_light(rev_status: str, stock_status: str) -> str:
    """按 §3.1 取两个目标中较差者为红绿灯：red > amber > green > gray。"""
    statuses = {rev_status, stock_status}
    if "breach" in statuses:
        return "red"
    if "watch" in statuses:
        return "amber"
    if "pass" in statuses:
        return "green"
    return "gray"


def _safe_ratio_pct(num: float, den: float) -> float | None:
    if den <= EPSILON:
        return None
    return round(num / den * 100.0, 2)


def _safe_turnover_days(qty: float, daily_sales_sum: float) -> float | None:
    if daily_sales_sum <= EPSILON:
        return None
    return round(qty / daily_sales_sum, 1)


def _weighted_turnover_days(
    cost_val: float,
    daily_cost_sales: float,
    qty: float,
    daily_sales_sum: float,
) -> float | None:
    """金额加权周转（§3.1 M7 口径）；有效成本日销为 0 时安全回退件数比。"""
    if daily_cost_sales > EPSILON:
        return round(cost_val / daily_cost_sales, 1)
    return _safe_turnover_days(qty, daily_sales_sum)


def _reconcile_rounded(raw_values: list[float], target_total_cny: float) -> list[float]:
    """最大余数法（分位对齐）：在不改变 0 项的前提下，保证各分项四舍五入之和与总计误差为 0。"""
    rounded = [round(v, 2) for v in raw_values]
    if not raw_values:
        return rounded
    target_cents = int(round(target_total_cny * 100))
    cur_cents = sum(int(round(v * 100)) for v in rounded)
    diff_cents = target_cents - cur_cents
    if diff_cents == 0:
        return rounded

    step = 1 if diff_cents > 0 else -1
    candidates = [
        (i, (raw_values[i] - rounded[i]) * step)
        for i in range(len(raw_values))
        if raw_values[i] > EPSILON or (step < 0 and rounded[i] > 0.0)
    ]
    if not candidates:
        return rounded
    candidates.sort(key=lambda pair: (-pair[1], pair[0]))

    adjusted_cents = [int(round(v * 100)) for v in rounded]
    remaining = abs(diff_cents)
    idx_pos = 0
    while remaining > 0 and candidates:
        target_i = candidates[idx_pos % len(candidates)][0]
        if step < 0 and adjusted_cents[target_i] <= 0:
            idx_pos += 1
            if idx_pos >= len(candidates) * 2:
                break
            continue
        adjusted_cents[target_i] += step
        remaining -= 1
        idx_pos += 1

    return [round(c / 100.0, 2) for c in adjusted_cents]


def aggregate_provision(
    sku_rows: Iterable[Any],
    revenue_30d_cny: float,
    revenue_by_supervisor: dict[str, float],
    include_teams: bool = True,
    pre_top: int = 20,
    revenue_by_operator: dict[str, float] | None = None,
    open_task_by_ref: dict[str, int] | None = None,
    open_task_by_sku_country: dict[tuple[str, str], int] | None = None,
) -> dict[str, Any]:
    """按 §3.1 与 §5.3 聚合全盘计提指标、四色资产结构、团队红绿灯排行及 30 天准计提 Top N。"""
    rows = list(sku_rows)
    rev_by_sup_clean: dict[str, float] = {}
    for sup_k, rev_v in (revenue_by_supervisor or {}).items():
        name = (sup_k or "").strip() or "未归属主管"
        rev_by_sup_clean[name] = rev_by_sup_clean.get(name, 0.0) + max(0.0, float(rev_v or 0.0))

    rev_by_op_clean: dict[str, float] | None = None
    if revenue_by_operator is not None:
        rev_by_op_clean = {}
        for op_k, rev_v in revenue_by_operator.items():
            name = (op_k or "").strip() or "未归属运营"
            rev_by_op_clean[name] = rev_by_op_clean.get(name, 0.0) + max(0.0, float(rev_v or 0.0))

    total_stock_raw = 0.0
    total_os_onhand_val_raw = 0.0
    total_os_onhand_qty = 0.0
    total_os_total_qty = 0.0
    total_os_daily_sales = 0.0
    total_os_onhand_cost_val = 0.0
    total_os_total_cost_val = 0.0
    total_os_daily_cost_sales = 0.0
    total_prov_raw = 0.0
    total_prov_sku_count = 0
    total_pre_raw = 0.0
    total_pre_sku_count = 0

    buckets: dict[str, dict[str, Any]] = {
        k: {"stock_raw": 0.0, "sku_count": 0} for k in HEALTH_BUCKET_ORDER
    }
    team_acc: dict[str, dict[str, Any]] = {}
    pre_candidates: list[dict[str, Any]] = []

    def _get_team(sup_name: str) -> dict[str, Any]:
        return team_acc.setdefault(
            sup_name,
            {
                "supervisor_name": sup_name,
                "stock_raw": 0.0,
                "os_onhand_val_raw": 0.0,
                "os_onhand_qty": 0.0,
                "os_total_qty": 0.0,
                "os_daily_sales": 0.0,
                "os_onhand_cost_val": 0.0,
                "os_total_cost_val": 0.0,
                "os_daily_cost_sales": 0.0,
                "prov_raw": 0.0,
                "prov_sku_count": 0,
                "pre_raw": 0.0,
                "operators": {},
            },
        )

    for r in rows:
        wh = getattr(r, "warehouse_type", "")
        ldays_r = getattr(r, "listing_days", 0)
        ds_r = getattr(r, "daily_sales", 0.0)
        sval_r = getattr(r, "stock_value_cny", 0.0)
        (
            os_onhand_qty,
            transit_qty,
            unit_cost_raw,
            _eligible,
            retain_days,
            retain_qty_raw,
            _excess_qty_raw,
            prov_amount_raw,
            prov_amount_cny,
            pre_warning,
            pre_amount_raw,
            pre_amount_cny,
            days_to_threshold,
            health_bucket,
            os_onhand_val_raw,
        ) = compute_sku_provision_tuple(
            wh,
            ldays_r,
            ds_r,
            getattr(r, "overseas_available_qty", 0),
            getattr(r, "public_pool_qty", 0),
            getattr(r, "local_overseas_qty", 0),
            getattr(r, "overseas_in_transit_qty", 0),
            sval_r,
            getattr(r, "unit_cost_cny", None),
        )
        sval = float(sval_r) if sval_r and sval_r > 0.0 else 0.0
        is_overseas = wh == _OVERSEAS_WAREHOUSE
        ds = float(ds_r) if ds_r and ds_r > 0.0 else 0.0
        plm_pos = str(getattr(r, "plm_position", "") or "").strip()
        is_virtual = (plm_pos == "标识符") or (0.0 < unit_cost_raw < 0.01)

        total_stock_raw += sval
        total_os_onhand_val_raw += os_onhand_val_raw
        if is_overseas and not is_virtual:
            total_os_onhand_qty += os_onhand_qty
            total_os_total_qty += os_onhand_qty + transit_qty
            total_os_daily_sales += ds
            total_os_onhand_cost_val += os_onhand_qty * unit_cost_raw
            total_os_total_cost_val += (os_onhand_qty + transit_qty) * unit_cost_raw
            total_os_daily_cost_sales += ds * unit_cost_raw

        total_prov_raw += prov_amount_raw
        if prov_amount_cny > 0.0:
            total_prov_sku_count += 1
        total_pre_raw += pre_amount_raw
        if pre_warning:
            total_pre_sku_count += 1

        b = buckets[health_bucket]
        b["stock_raw"] += sval
        b["sku_count"] += 1

        if include_teams or (pre_warning and pre_top > 0):
            sup_name = (getattr(r, "supervisor_name", "") or "").strip() or "未归属主管"
            op_name = (getattr(r, "operator_name", "") or "").strip() or "未归属运营"
        else:
            sup_name = ""
            op_name = ""

        if include_teams:
            t = _get_team(sup_name)
            t["stock_raw"] += sval
            t["os_onhand_val_raw"] += os_onhand_val_raw
            if is_overseas and not is_virtual:
                t["os_onhand_qty"] += os_onhand_qty
                t["os_total_qty"] += os_onhand_qty + transit_qty
                t["os_daily_sales"] += ds
                t["os_onhand_cost_val"] += os_onhand_qty * unit_cost_raw
                t["os_total_cost_val"] += (os_onhand_qty + transit_qty) * unit_cost_raw
                t["os_daily_cost_sales"] += ds * unit_cost_raw
            t["prov_raw"] += prov_amount_raw
            if prov_amount_cny > 0.0:
                t["prov_sku_count"] += 1
            t["pre_raw"] += pre_amount_raw

            op_entry = t["operators"].setdefault(
                op_name,
                {
                    "operator_name": op_name,
                    "prov_raw": 0.0,
                    "prov_sku_count": 0,
                    "pre_raw": 0.0,
                    "os_onhand_val_raw": 0.0,
                },
            )
            op_entry["prov_raw"] += prov_amount_raw
            if prov_amount_cny > 0.0:
                op_entry["prov_sku_count"] += 1
            op_entry["pre_raw"] += pre_amount_raw
            op_entry["os_onhand_val_raw"] += os_onhand_val_raw

        if pre_warning and pre_top > 0:
            sku_code = str(getattr(r, "sku", "") or "")
            country_code = str(getattr(r, "country", "") or "")
            dispatched_id = getattr(r, "dispatched_item_id", None)
            if dispatched_id is None and open_task_by_ref:
                sku_rec_id = getattr(r, "id", None)
                dispatched_id = (
                    open_task_by_ref.get(f"pallet_prov:{sku_code}:{country_code}")
                    or open_task_by_ref.get(f"pallet_pre:{sku_code}:{country_code}")
                    or open_task_by_ref.get(f"prov:{sku_code}:{country_code}")
                    or (open_task_by_ref.get(f"prov:sku:{sku_rec_id}") if sku_rec_id is not None else None)
                )
            if dispatched_id is None and open_task_by_sku_country:
                dispatched_id = open_task_by_sku_country.get((sku_code, country_code))

            pre_candidates.append(
                {
                    "sku_record_id": getattr(r, "id", None),
                    "sku": sku_code,
                    "country": country_code,
                    "shop_name": str(getattr(r, "shop_name", "") or ""),
                    "supervisor_name": sup_name,
                    "operator_name": op_name,
                    "listing_days": int(ldays_r or 0),
                    "days_to_threshold": days_to_threshold,
                    "daily_sales": round(ds, 4),
                    "overseas_onhand_qty": os_onhand_qty,
                    "retain_days": retain_days,
                    "retain_qty": round(retain_qty_raw, 1),
                    "projected_prov_amount_cny": pre_amount_cny,
                    "dispatched_item_id": dispatched_id,
                }
            )

    # 若某些主管在近 30 天有发货收入但当前切片无在库 SKU，仍并入 teams 以保证团队收入合计 == summary
    if include_teams:
        for sup_name, sup_rev in rev_by_sup_clean.items():
            if sup_rev > EPSILON and sup_name not in team_acc:
                _get_team(sup_name)

    total_stock_cny = round(total_stock_raw, 2)
    total_os_onhand_val_cny = round(total_os_onhand_val_raw, 2)
    total_prov_cny = round(total_prov_raw, 2)
    total_pre_cny = round(total_pre_raw, 2)
    rev_30d_raw = max(0.0, float(revenue_30d_cny or 0.0))
    rev_30d_cny = round(rev_30d_raw, 2)

    prov_to_rev_raw = (total_prov_raw / rev_30d_raw * 100.0) if rev_30d_raw > EPSILON else None
    prov_to_stock_raw = (total_prov_raw / total_os_onhand_val_raw * 100.0) if total_os_onhand_val_raw > EPSILON else None
    prov_to_rev_pct = round(prov_to_rev_raw, 2) if prov_to_rev_raw is not None else None
    prov_to_stock_pct = round(prov_to_stock_raw, 2) if prov_to_stock_raw is not None else None
    rev_status = evaluate_target_status(prov_to_rev_raw, _TARGET_REV_MAX_PCT, _WATCH_RATIO)
    stock_status = evaluate_target_status(prov_to_stock_raw, _TARGET_STOCK_MAX_PCT, _WATCH_RATIO)
    overall_status = combine_traffic_light(rev_status, stock_status)

    summary = {
        "sku_count": len(rows),
        "total_stock_value_cny": total_stock_cny,
        "overseas_onhand_value_cny": total_os_onhand_val_cny,
        "onhand_turnover_days": _weighted_turnover_days(
            total_os_onhand_cost_val,
            total_os_daily_cost_sales,
            total_os_onhand_qty,
            total_os_daily_sales,
        ),
        "total_turnover_days": _weighted_turnover_days(
            total_os_total_cost_val,
            total_os_daily_cost_sales,
            total_os_total_qty,
            total_os_daily_sales,
        ),
        "prov_amount_cny": total_prov_cny,
        "prov_sku_count": total_prov_sku_count,
        "revenue_30d_cny": rev_30d_cny,
        "prov_to_revenue_pct": prov_to_rev_pct,
        "prov_to_stock_pct": prov_to_stock_pct,
        "revenue_target_status": rev_status,
        "stock_target_status": stock_status,
        "overall_status": overall_status,
        "pre_warning_sku_count": total_pre_sku_count,
        "pre_warning_amount_cny": total_pre_cny,
    }

    # 四色健康结构：最大余数法保证四色之和精确等于 total_stock_value_cny
    bucket_raws = [buckets[k]["stock_raw"] for k in HEALTH_BUCKET_ORDER]
    bucket_vals = _reconcile_rounded(bucket_raws, total_stock_cny)
    health_structure = []
    for idx, key in enumerate(HEALTH_BUCKET_ORDER):
        meta = HEALTH_BUCKET_META[key]
        share = round(bucket_raws[idx] / total_stock_raw * 100.0, 2) if total_stock_raw > EPSILON else 0.0
        health_structure.append(
            {
                "key": key,
                "label": meta["label"],
                "tone": meta["tone"],
                "stock_value_cny": bucket_vals[idx],
                "sku_count": buckets[key]["sku_count"],
                "share_pct": share,
            }
        )

    teams: list[dict[str, Any]] = []
    if include_teams and team_acc:
        team_list = list(team_acc.values())
        reconciled_stock = _reconcile_rounded([t["stock_raw"] for t in team_list], total_stock_cny)
        reconciled_os_val = _reconcile_rounded([t["os_onhand_val_raw"] for t in team_list], total_os_onhand_val_cny)
        reconciled_prov = _reconcile_rounded([t["prov_raw"] for t in team_list], total_prov_cny)
        reconciled_pre = _reconcile_rounded([t["pre_raw"] for t in team_list], total_pre_cny)
        team_rev_raws = [rev_by_sup_clean.get(t["supervisor_name"], 0.0) for t in team_list]
        sum_team_rev_raw = sum(team_rev_raws)
        reconciled_rev = (
            _reconcile_rounded(team_rev_raws, rev_30d_cny)
            if abs(sum_team_rev_raw - rev_30d_raw) <= 0.01
            else [round(v, 2) for v in team_rev_raws]
        )

        for idx, t in enumerate(team_list):
            t_rev_raw = team_rev_raws[idx]
            t_prov_to_rev_raw = (t["prov_raw"] / t_rev_raw * 100.0) if t_rev_raw > EPSILON else None
            t_prov_to_stock_raw = (
                (t["prov_raw"] / t["os_onhand_val_raw"] * 100.0) if t["os_onhand_val_raw"] > EPSILON else None
            )
            t_prov_to_rev = round(t_prov_to_rev_raw, 2) if t_prov_to_rev_raw is not None else None
            t_prov_to_stock = round(t_prov_to_stock_raw, 2) if t_prov_to_stock_raw is not None else None
            t_rev_st = evaluate_target_status(t_prov_to_rev_raw, _TARGET_REV_MAX_PCT, _WATCH_RATIO)
            t_stock_st = evaluate_target_status(t_prov_to_stock_raw, _TARGET_STOCK_MAX_PCT, _WATCH_RATIO)
            t_light = combine_traffic_light(t_rev_st, t_stock_st)

            ops_list = list(t["operators"].values())
            op_prov_vals = _reconcile_rounded([o["prov_raw"] for o in ops_list], reconciled_prov[idx]) if ops_list else []
            op_pre_vals = _reconcile_rounded([o["pre_raw"] for o in ops_list], reconciled_pre[idx]) if ops_list else []

            serialized_ops = []
            for o_idx, o in enumerate(ops_list):
                o_rev_raw = rev_by_op_clean.get(o["operator_name"], 0.0) if rev_by_op_clean is not None else 0.0
                o_rev_pct_raw = (
                    (o["prov_raw"] / o_rev_raw * 100.0)
                    if (rev_by_op_clean is not None and o_rev_raw > EPSILON)
                    else None
                )
                o_stock_pct_raw = (
                    (o["prov_raw"] / o["os_onhand_val_raw"] * 100.0) if o["os_onhand_val_raw"] > EPSILON else None
                )
                o_light = combine_traffic_light(
                    evaluate_target_status(o_rev_pct_raw, _TARGET_REV_MAX_PCT, _WATCH_RATIO),
                    evaluate_target_status(o_stock_pct_raw, _TARGET_STOCK_MAX_PCT, _WATCH_RATIO),
                )
                serialized_ops.append(
                    {
                        "operator_name": o["operator_name"],
                        "prov_amount_cny": op_prov_vals[o_idx],
                        "prov_sku_count": o["prov_sku_count"],
                        "pre_warning_amount_cny": op_pre_vals[o_idx],
                        "status": o_light,
                    }
                )
            serialized_ops.sort(key=lambda x: (-x["prov_amount_cny"], -x["pre_warning_amount_cny"], x["operator_name"]))

            teams.append(
                {
                    "supervisor_name": t["supervisor_name"],
                    "total_stock_value_cny": reconciled_stock[idx],
                    "overseas_onhand_value_cny": reconciled_os_val[idx],
                    "onhand_turnover_days": _weighted_turnover_days(
                        t["os_onhand_cost_val"],
                        t["os_daily_cost_sales"],
                        t["os_onhand_qty"],
                        t["os_daily_sales"],
                    ),
                    "total_turnover_days": _weighted_turnover_days(
                        t["os_total_cost_val"],
                        t["os_daily_cost_sales"],
                        t["os_total_qty"],
                        t["os_daily_sales"],
                    ),
                    "prov_amount_cny": reconciled_prov[idx],
                    "prov_sku_count": t["prov_sku_count"],
                    "revenue_30d_cny": reconciled_rev[idx],
                    "prov_to_revenue_pct": t_prov_to_rev,
                    "prov_to_stock_pct": t_prov_to_stock,
                    "pre_warning_amount_cny": reconciled_pre[idx],
                    "status": t_light,
                    "operators": serialized_ops,
                }
            )

        teams.sort(
            key=lambda x: (
                -x["prov_amount_cny"],
                -x["pre_warning_amount_cny"],
                -x["total_stock_value_cny"],
                x["supervisor_name"],
            )
        )

    pre_candidates.sort(
        key=lambda x: (
            -x["projected_prov_amount_cny"],
            x["days_to_threshold"] if x["days_to_threshold"] is not None else 9999,
            x["sku"],
        )
    )

    return {
        "rule": deepcopy(PROVISION_RULE),
        "summary": summary,
        "health_structure": health_structure,
        "teams": teams,
        "pre_warning_top": pre_candidates[: max(0, int(pre_top))],
    }
