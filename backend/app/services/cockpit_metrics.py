from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

# ============================================================================
# 集中常量（§5.14 / §5.15 / §10.2 Q9 & Q12）
# ============================================================================

COCKPIT_RULES: dict[str, float] = {
    "loss_order_share_redline_pct": 8.0,
    "loss_amount_share_redline_pct": 0.8,
    "watch_ratio": 0.8,
    "noise_min_revenue_cny": 100.0,
}

COUNTRY_LABELS: dict[str, str] = {
    "TH": "泰国",
    "PH": "菲律宾",
    "MY": "马来西亚",
    "VN": "越南",
    "BR": "巴西",
    "ID": "印尼",
    "SG": "新加坡",
}

FINANCE_ADDITIVE_COLS: tuple[str, ...] = (
    "revenue_cny",
    "refund_cny",
    "platform_fee_cny",
    "marketing_fee_cny",
    "product_ad_fee_cny",
    "gross_profit_cny",
    "real_profit_cny",
)

FINANCE_COLUMNS_META: list[dict[str, Any]] = [
    {"key": "revenue_cny", "label": "总收入", "pct_basis": "root_revenue"},
    {"key": "refund_cny", "label": "退款", "pct_basis": "row_revenue"},
    {"key": "platform_fee_cny", "label": "平台费用", "pct_basis": "row_revenue"},
    {"key": "marketing_fee_cny", "label": "营销费用", "pct_basis": "row_revenue"},
    {"key": "product_ad_fee_cny", "label": "产品广告费", "pct_basis": "row_revenue"},
    {"key": "gross_profit_cny", "label": "一次毛利", "pct_basis": "row_revenue"},
    {"key": "real_profit_cny", "label": "真实一毛", "pct_basis": "row_revenue"},
    {"key": "real_margin_pct", "label": "真实一毛率", "pct_basis": None},
]


def country_label(code: str) -> str:
    return COUNTRY_LABELS.get(code, code)


def country_site_label(code: str) -> str:
    zh = COUNTRY_LABELS.get(code)
    return f"{zh} {code}" if zh else code


# ============================================================================
# 1. 安全除法、比率、环比与红线判定（零分母铁律）
# ============================================================================

def safe_div(
    num: float | int | None,
    den: float | int | None,
    ndigits: int = 2,
) -> float | None:
    if num is None or den is None:
        return None
    den_f = float(den)
    if den_f == 0.0 or not math.isfinite(den_f):
        return None
    num_f = float(num)
    if not math.isfinite(num_f):
        return None
    res = num_f / den_f
    if not math.isfinite(res):
        return None
    out = round(res, ndigits)
    return 0.0 if out == 0.0 else out


def safe_pct(
    num: float | int | None,
    den: float | int | None,
    ndigits: int = 2,
) -> float | None:
    if num is None or den is None:
        return None
    den_f = float(den)
    if den_f == 0.0 or not math.isfinite(den_f):
        return None
    num_f = float(num)
    if not math.isfinite(num_f):
        return None
    res = (num_f / den_f) * 100.0
    if not math.isfinite(res):
        return None
    out = round(res, ndigits)
    return 0.0 if out == 0.0 else out


def eval_redline_status(
    value_pct: float | None,
    redline_pct: float,
    watch_ratio: float | None = None,
) -> str:
    """判定红线状态：pass < redline*watch_ratio <= watch <= redline < breach；None -> na。"""
    if value_pct is None or not math.isfinite(float(value_pct)):
        return "na"
    ratio = COCKPIT_RULES["watch_ratio"] if watch_ratio is None else float(watch_ratio)
    val = float(value_pct)
    red = float(redline_pct)
    watch_threshold = round(red * ratio, 6)
    if val > red:
        return "breach"
    if val >= watch_threshold:
        return "watch"
    return "pass"


def build_compare(
    value: float | int | None,
    base: float | int | None,
    *,
    base_has_rows: bool = True,
    is_ratio: bool = False,
    compare_by_abs: bool = False,
    is_int: bool = False,
    ndigits: int = 2,
) -> dict[str, Any] | None:
    """构建 Compare 对象（§5.14 / §5.15）。

    - 对比期无任何数据行（base_has_rows=False）-> 返回 None；
    - 比率类（is_ratio=True）-> delta_pp = value - base，delta_pct = None；
    - 金额 / 计数 -> delta = value - base，delta_pct = delta / |base| * 100（base 为 0 或 None -> delta_pct = None）；
    - 亏损金额（compare_by_abs=True，value/base <= 0 且 direction='up_bad'）->
      delta = |value| - |base|，delta_pct = (|value| - |base|) / |base| * 100，
      使亏损从 -100 加深到 -200 时 delta=+100 / delta_pct=+100%（配合 direction='up_bad' 标红表示变坏）。
    """
    if not base_has_rows:
        return None

    if base is None:
        base_out: float | int | None = None
    elif is_int:
        base_out = int(base)
    else:
        b_round = round(float(base), ndigits)
        base_out = 0.0 if b_round == 0.0 else b_round

    if value is None or base is None:
        return {
            "base": base_out,
            "delta": None,
            "delta_pct": None,
            "delta_pp": None,
        }

    val_f = float(value)
    base_f = float(base)

    if is_ratio:
        diff = round(val_f - base_f, ndigits)
        if diff == 0.0:
            diff = 0.0
        return {
            "base": base_out,
            "delta": diff,
            "delta_pct": None,
            "delta_pp": diff,
        }

    if compare_by_abs:
        diff_raw = abs(val_f) - abs(base_f)
        delta_out: float | int = round(diff_raw, ndigits)
        if delta_out == 0.0:
            delta_out = 0.0
        delta_pct = safe_pct(diff_raw, abs(base_f), ndigits=2)
    else:
        diff_raw = val_f - base_f
        if is_int:
            delta_out = int(round(diff_raw))
        else:
            delta_out = round(diff_raw, ndigits)
            if delta_out == 0.0:
                delta_out = 0.0
        delta_pct = safe_pct(diff_raw, abs(base_f), ndigits=2)

    return {
        "base": base_out,
        "delta": delta_out,
        "delta_pct": delta_pct,
        "delta_pp": None,
    }


def build_metric(
    value: float | int | None,
    *,
    prev_value: float | int | None = None,
    prev_has_rows: bool = False,
    last_week_value: float | int | None = None,
    last_week_has_rows: bool = False,
    direction: str = "up_good",
    is_ratio: bool = False,
    compare_by_abs: bool = False,
    is_int: bool = False,
    ndigits: int = 2,
) -> dict[str, Any]:
    if value is None:
        val_out: float | int | None = None
    elif is_int:
        val_out = int(value)
    else:
        v_round = round(float(value), ndigits)
        val_out = 0.0 if v_round == 0.0 else v_round

    return {
        "value": val_out,
        "vs_prev": build_compare(
            value,
            prev_value,
            base_has_rows=prev_has_rows,
            is_ratio=is_ratio,
            compare_by_abs=compare_by_abs,
            is_int=is_int,
            ndigits=ndigits,
        ),
        "vs_last_week": build_compare(
            value,
            last_week_value,
            base_has_rows=last_week_has_rows,
            is_ratio=is_ratio,
            compare_by_abs=compare_by_abs,
            is_int=is_int,
            ndigits=ndigits,
        ),
        "direction": direction,
    }


# ============================================================================
# 2. 双轴刻度算法（nice_axis + align_dual_axes，§5.14）
# ============================================================================

def _step_decimals(scaled_step: float) -> int:
    if scaled_step <= 0:
        return 0
    for d in range(0, 7):
        scaled = scaled_step * (10 ** d)
        if abs(scaled - round(scaled)) < 1e-6:
            return d
    return 2


def _build_axis_dict(n_neg: int, n_pos: int, step: float, unit: str, divisor: int) -> dict[str, Any]:
    ticks: list[float] = []
    for i in range(-n_neg, n_pos + 1):
        t = round(i * step, 10)
        if abs(t) < 1e-12:
            t = 0.0
        ticks.append(t)

    decimals = _step_decimals(step / divisor)
    labels: list[str] = []
    for t in ticks:
        if abs(t) < 1e-12:
            if unit == "cny":
                labels.append("¥0")
            else:
                labels.append("0%" if decimals == 0 else f"{0.0:.{decimals}f}%")
        else:
            val = t / divisor
            if abs(val) < 1e-12:
                val = 0.0
            num_s = f"{val:.{decimals}f}"
            if unit == "cny":
                suffix = "万" if divisor == 10000 else ""
                labels.append(f"¥{num_s}{suffix}")
            else:
                labels.append(f"{num_s}%")

    return {
        "min": ticks[0],
        "max": ticks[-1],
        "step": round(step, 10),
        "ticks": ticks,
        "labels": labels,
        "unit": unit,
        "divisor": divisor,
    }


def nice_axis(
    min_v: float,
    max_v: float,
    target_ticks: int = 5,
    unit: str = "cny",
) -> dict[str, Any]:
    """计算等距、标签无重复、包含 0 线的坐标轴刻度规范（唯一实现）。"""
    if min_v > max_v:
        min_v, max_v = max_v, min_v
    lo = min(0.0, float(min_v))
    hi = max(0.0, float(max_v))
    if abs(hi - lo) < 1e-12:
        hi = lo + (1.0 if unit == "pct" else 100.0)

    divisor = 10000 if (unit == "cny" and max(abs(lo), abs(hi)) >= 10000.0) else 1
    intervals = max(1, int(target_ticks) - 1)
    raw_step = (hi - lo) / intervals

    mag = 10.0 ** math.floor(math.log10(raw_step))
    step = 10.0 * mag
    for m in (1.0, 2.0, 2.5, 5.0, 10.0):
        cand = m * mag
        if cand >= raw_step - 1e-12:
            step = cand
            break

    if unit == "pct" and step < 0.1:
        step = 0.1

    n_neg = int(math.ceil(-lo / step - 1e-12)) if lo < -1e-12 else 0
    n_pos = int(math.ceil(hi / step - 1e-12)) if hi > 1e-12 else 0
    if n_neg == 0 and n_pos == 0:
        n_pos = 1

    return _build_axis_dict(n_neg=n_neg, n_pos=n_pos, step=step, unit=unit, divisor=divisor)


def align_dual_axes(
    left: dict[str, Any],
    right: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """对齐左右双轴：刻度数量一致、0 线处于完全相同的索引。"""
    left_zero = left["ticks"].index(0.0)
    right_zero = right["ticks"].index(0.0)
    left_pos = len(left["ticks"]) - 1 - left_zero
    right_pos = len(right["ticks"]) - 1 - right_zero

    max_neg = max(left_zero, right_zero)
    max_pos = max(left_pos, right_pos)

    aligned_left = _build_axis_dict(
        n_neg=max_neg,
        n_pos=max_pos,
        step=float(left["step"]),
        unit=str(left["unit"]),
        divisor=int(left["divisor"]),
    )
    aligned_right = _build_axis_dict(
        n_neg=max_neg,
        n_pos=max_pos,
        step=float(right["step"]),
        unit=str(right["unit"]),
        divisor=int(right["divisor"]),
    )
    return aligned_left, aligned_right


# ============================================================================
# 3. 热力图等级分配（§5.18：LOSS 正盈利绝不标红）
# ============================================================================

def assign_heat_levels(group_key: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """计算热力单元格 level (0-4) 与 polarity ('pos'|'neg'|'zero'|None)。

    LOSS 组严格规则：仅 value < 0 按 |value| / max_loss_abs 给 1..4 级且 polarity='neg'；
    value >= 0 一律 level=0 且 polarity='pos'|'zero'（绝不按绝对值误标红）。
    """
    is_loss = group_key == "loss"
    if is_loss:
        max_ref = max(
            (abs(float(c["value"])) for r in rows for c in r.get("cells", []) if c.get("value") is not None and float(c["value"]) < 0.0),
            default=0.0,
        )
    else:
        max_ref = max(
            (float(c["value"]) for r in rows for c in r.get("cells", []) if c.get("value") is not None and float(c["value"]) > 0.0),
            default=0.0,
        )

    out_rows: list[dict[str, Any]] = []
    for r in rows:
        new_cells: list[dict[str, Any]] = []
        for c in r.get("cells", []):
            val = c.get("value")
            cell = dict(c)
            if val is None:
                cell["level"] = None
                cell["polarity"] = None
            else:
                v = float(val)
                if is_loss:
                    if v < 0.0:
                        cell["polarity"] = "neg"
                        if max_ref > 0.0:
                            cell["level"] = min(4, max(1, int(math.ceil(abs(v) / max_ref * 4.0))))
                        else:
                            cell["level"] = 0
                    elif v > 0.0:
                        cell["polarity"] = "pos"
                        cell["level"] = 0
                    else:
                        cell["polarity"] = "zero"
                        cell["level"] = 0
                else:
                    if v > 0.0:
                        cell["polarity"] = "pos"
                        if max_ref > 0.0:
                            cell["level"] = min(4, max(1, int(math.ceil(v / max_ref * 4.0))))
                        else:
                            cell["level"] = 0
                    elif v < 0.0:
                        cell["polarity"] = "neg"
                        cell["level"] = 0
                    else:
                        cell["polarity"] = "zero"
                        cell["level"] = 0
            new_cells.append(cell)
        new_row = dict(r)
        new_row["cells"] = new_cells
        out_rows.append(new_row)
    return out_rows


# ============================================================================
# 4. 月度财报三级树构建与守恒校验（§5.19）
# ============================================================================

def _zero_sums() -> dict[str, float]:
    return {col: 0.0 for col in FINANCE_ADDITIVE_COLS}


def _add_sums(target: dict[str, float], delta: dict[str, float]) -> None:
    for col in FINANCE_ADDITIVE_COLS:
        target[col] = round(target[col] + float(delta[col]), 2)


def _make_finance_node(
    key: str,
    label: str,
    level: int,
    sums: dict[str, float],
    root_revenue: float,
    children: list[dict[str, Any]],
) -> dict[str, Any]:
    row_rev = round(float(sums["revenue_cny"]), 2)
    cells: dict[str, dict[str, float | None]] = {}
    for col in FINANCE_ADDITIVE_COLS:
        amt = round(float(sums[col]), 2)
        if amt == 0.0:
            amt = 0.0
        if col == "revenue_cny":
            pct_val = safe_pct(amt, root_revenue)
        else:
            pct_val = safe_pct(amt, row_rev)
        cells[col] = {"amount": amt, "pct": pct_val}
    return {
        "key": key,
        "label": label,
        "level": level,
        "cells": cells,
        "real_margin_pct": safe_pct(sums["real_profit_cny"], row_rev),
        "children": children,
    }


def build_finance_tree(
    leaf_rows: list[dict[str, Any]],
    dimension: str = "platform",
) -> list[dict[str, Any]]:
    """将 SQL 聚合的 (dim_val, wh_bucket, country) 叶子构建为标准三级树，保证逐层守恒。"""
    if not leaf_rows:
        return []

    # 先按 (dim_val, wh_bucket, country) 归一化并四舍五入到分，自底向上求和杜绝尾差
    dim_tree: dict[str, dict[str, dict[str, dict[str, float]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(_zero_sums))
    )
    total_tree: dict[str, dict[str, dict[str, float]]] = defaultdict(lambda: defaultdict(_zero_sums))

    for row in leaf_rows:
        dim_val = str(row.get("dim_val") or "未归属").strip() or "未归属"
        wh_bucket = "overseas" if row.get("wh_bucket") == "overseas" else "direct"
        ctry = str(row.get("country") or "UNKNOWN").strip() or "UNKNOWN"
        rounded = {col: round(float(row.get(col) or 0.0), 2) for col in FINANCE_ADDITIVE_COLS}
        _add_sums(dim_tree[dim_val][wh_bucket][ctry], rounded)
        _add_sums(total_tree[wh_bucket][ctry], rounded)

    wh_specs = (("overseas", "海外仓小计"), ("direct", "直发仓小计"))

    # 先算出 total 根合计（供所有节点的 revenue_cny.pct 作分母）
    total_sums = _zero_sums()
    for wh_key, _ in wh_specs:
        for ctry_sums in total_tree.get(wh_key, {}).values():
            _add_sums(total_sums, ctry_sums)
    root_revenue = total_sums["revenue_cny"]

    def _build_subtree(
        root_key: str,
        root_label: str,
        wh_map: dict[str, dict[str, dict[str, float]]],
    ) -> tuple[dict[str, Any], float]:
        l0_sums = _zero_sums()
        l1_nodes: list[dict[str, Any]] = []
        for wh_key, wh_label in wh_specs:
            ctry_map = wh_map.get(wh_key)
            if not ctry_map:
                continue
            l1_sums = _zero_sums()
            l2_items: list[tuple[str, dict[str, float]]] = sorted(
                ctry_map.items(),
                key=lambda kv: (-kv[1]["revenue_cny"], kv[0]),
            )
            l2_nodes: list[dict[str, Any]] = []
            for ctry, c_sums in l2_items:
                _add_sums(l1_sums, c_sums)
                l2_nodes.append(
                    _make_finance_node(
                        key=f"{root_key}|wh:{wh_key}|site:{ctry}",
                        label=country_site_label(ctry),
                        level=2,
                        sums=c_sums,
                        root_revenue=root_revenue,
                        children=[],
                    )
                )
            _add_sums(l0_sums, l1_sums)
            l1_nodes.append(
                _make_finance_node(
                    key=f"{root_key}|wh:{wh_key}",
                    label=wh_label,
                    level=1,
                    sums=l1_sums,
                    root_revenue=root_revenue,
                    children=l2_nodes,
                )
            )
        node = _make_finance_node(
            key=root_key,
            label=root_label,
            level=0,
            sums=l0_sums,
            root_revenue=root_revenue,
            children=l1_nodes,
        )
        return node, l0_sums["revenue_cny"]

    total_label = "汇总（全部平台）" if dimension == "platform" else "汇总（全部部门）"
    total_node, _ = _build_subtree("total", total_label, total_tree)

    prefix = "platform" if dimension == "platform" else "department"
    dim_nodes_with_rev: list[tuple[float, str, dict[str, Any]]] = []
    for dim_val, wh_map in dim_tree.items():
        node, dim_rev = _build_subtree(f"{prefix}:{dim_val}", dim_val, wh_map)
        dim_nodes_with_rev.append((dim_rev, dim_val, node))

    dim_nodes_with_rev.sort(key=lambda x: (-x[0], x[1]))
    return [total_node] + [item[2] for item in dim_nodes_with_rev]


def validate_finance_tree_conservation(roots: list[dict[str, Any]], tol: float = 0.01) -> bool:
    """校验月度财报树：任一父节点等于子节点之和，且 total 等于各维度根之和。"""
    if not roots:
        return True

    def _check_node(node: dict[str, Any]) -> bool:
        children = node.get("children") or []
        if not children:
            return True
        for col in FINANCE_ADDITIVE_COLS:
            parent_amt = float(node["cells"][col]["amount"] or 0.0)
            child_sum = sum(float(ch["cells"][col]["amount"] or 0.0) for ch in children)
            if abs(parent_amt - child_sum) > tol:
                return False
        return all(_check_node(ch) for ch in children)

    for root in roots:
        if not _check_node(root):
            return False

    total_root = roots[0]
    dim_roots = roots[1:]
    if total_root.get("key") == "total" and dim_roots:
        for col in FINANCE_ADDITIVE_COLS:
            tot_amt = float(total_root["cells"][col]["amount"] or 0.0)
            dim_sum = sum(float(r["cells"][col]["amount"] or 0.0) for r in dim_roots)
            if abs(tot_amt - dim_sum) > tol:
                return False
    return True
