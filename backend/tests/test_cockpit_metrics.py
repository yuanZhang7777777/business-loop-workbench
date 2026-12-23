from __future__ import annotations

import math

import pytest

from app.services.cockpit_metrics import (
    COCKPIT_RULES,
    FINANCE_ADDITIVE_COLS,
    align_dual_axes,
    assign_heat_levels,
    build_compare,
    build_finance_tree,
    build_metric,
    eval_redline_status,
    nice_axis,
    safe_div,
    safe_pct,
    validate_finance_tree_conservation,
)


def _assert_axis_invariants(left: dict, right: dict, left_range: tuple[float, float], right_range: tuple[float, float]):
    for ax, (lo, hi) in ((left, left_range), (right, right_range)):
        ticks = ax["ticks"]
        labels = ax["labels"]
        step = ax["step"]
        assert len(ticks) >= 2
        assert len(ticks) == len(labels)
        # 标签去重无重复（修复原看板右轴取整重复 Bug）
        assert len(set(labels)) == len(labels), f"duplicate labels: {labels}"
        # 相邻刻度差恒等于 step
        for a, b in zip(ticks, ticks[1:]):
            assert abs((b - a) - step) < 1e-6, f"non-uniform step: {ticks}, step={step}"
        # 必须包含 0 且覆盖数据范围
        assert 0.0 in ticks
        assert ax["min"] <= min(0.0, lo) + 1e-9
        assert ax["max"] >= max(0.0, hi) - 1e-9
        assert ax["divisor"] in (1, 10000)

    # 左右轴刻度数相同且 0 线处于同一索引
    assert len(left["ticks"]) == len(right["ticks"])
    assert left["ticks"].index(0.0) == right["ticks"].index(0.0)


@pytest.mark.parametrize(
    "case_name,left_range,right_range",
    [
        ("small_0_to_1_pct", (0.0, 8200.0), (0.0, 1.0)),
        ("mixed_neg32_to_79_pct", (-28000.0, 185000.0), (-3.2, 7.9)),
        ("million_scale_1e6", (-120000.0, 1_550_000.0), (-4.5, 12.8)),
        ("all_negative", (-52000.0, -8500.0), (-8.5, -1.2)),
        ("all_negative_pct_pos_cny", (0.0, 420000.0), (-9.4, -0.8)),
        ("tiny_pct_clamped_step", (0.0, 500.0), (0.0, 0.05)),
        ("flat_zero", (0.0, 0.0), (0.0, 0.0)),
    ],
)
def test_nice_axis_and_align_dual_axes_invariants(case_name, left_range, right_range):
    left_raw = nice_axis(left_range[0], left_range[1], target_ticks=5, unit="cny")
    right_raw = nice_axis(right_range[0], right_range[1], target_ticks=5, unit="pct")
    assert right_raw["step"] >= 0.1
    if max(abs(left_range[0]), abs(left_range[1])) >= 10000.0:
        assert left_raw["divisor"] == 10000
    else:
        assert left_raw["divisor"] == 1

    left, right = align_dual_axes(left_raw, right_raw)
    _assert_axis_invariants(left, right, left_range, right_range)

    # 不允许出现 "-0%" 或 "¥-0"
    for lbl in left["labels"] + right["labels"]:
        assert "-0%" not in lbl
        assert "¥-0" not in lbl


def test_safe_div_and_safe_pct_zero_denominator_returns_none():
    assert safe_div(100, 0) is None
    assert safe_div(100, 0.0) is None
    assert safe_div(None, 10) is None
    assert safe_div(10, None) is None
    assert safe_div(math.nan, 10) is None
    assert safe_div(10, math.inf) is None
    assert safe_div(100, 4) == 25.0

    assert safe_pct(15, 0) is None
    assert safe_pct(0, 0) is None
    assert safe_pct(None, 100) is None
    assert safe_pct(15, 200) == 7.5
    assert safe_pct(-10, 200) == -5.0


def test_eval_redline_status_boundaries():
    # 8% 红线：pass < 6.4 <= watch <= 8.0 < breach
    red_ord = COCKPIT_RULES["loss_order_share_redline_pct"]
    assert eval_redline_status(None, red_ord) == "na"
    assert eval_redline_status(0.0, red_ord) == "pass"
    assert eval_redline_status(6.39, red_ord) == "pass"
    assert eval_redline_status(6.4, red_ord) == "watch"
    assert eval_redline_status(8.0, red_ord) == "watch"
    assert eval_redline_status(8.01, red_ord) == "breach"

    # 0.8% 红线：pass < 0.64 <= watch <= 0.8 < breach（验证 0.8*0.8 浮点精度不出错）
    red_amt = COCKPIT_RULES["loss_amount_share_redline_pct"]
    assert eval_redline_status(None, red_amt) == "na"
    assert eval_redline_status(0.63, red_amt) == "pass"
    assert eval_redline_status(0.64, red_amt) == "watch"
    assert eval_redline_status(0.8, red_amt) == "watch"
    assert eval_redline_status(0.81, red_amt) == "breach"


def test_compare_and_metric_semantics_including_loss_amount():
    # 对比期无数据行 -> Compare 整体 None
    assert build_compare(100.0, 0.0, base_has_rows=False) is None

    # 基期为 0 -> delta_pct 为 None（严禁除零或返回 0）
    cmp_zero = build_compare(50.0, 0.0, base_has_rows=True)
    assert cmp_zero == {"base": 0.0, "delta": 50.0, "delta_pct": None, "delta_pp": None}

    # 比率类 -> delta_pp = value - base，delta_pct 为 None
    cmp_ratio = build_compare(7.5, 6.0, base_has_rows=True, is_ratio=True)
    assert cmp_ratio == {"base": 6.0, "delta": 1.5, "delta_pct": None, "delta_pp": 1.5}

    # loss_amount_cny（<=0, direction="up_bad", compare_by_abs=True）：
    # 亏损从 -100 加深到 -200 -> 原样返回负数 -200，delta=+100 / delta_pct=+100%，配 up_bad 标红（变坏）
    m_worse = build_metric(
        -200.0,
        prev_value=-100.0,
        prev_has_rows=True,
        last_week_value=-250.0,
        last_week_has_rows=True,
        direction="up_bad",
        compare_by_abs=True,
    )
    assert m_worse["value"] == -200.0
    assert m_worse["direction"] == "up_bad"
    assert m_worse["vs_prev"]["base"] == -100.0
    assert m_worse["vs_prev"]["delta"] == 100.0
    assert m_worse["vs_prev"]["delta_pct"] == 100.0
    assert m_worse["vs_prev"]["delta_pp"] is None

    # 亏损从 -250 收窄到 -200 -> delta=-50 / delta_pct=-20%，配 up_bad 标绿（改善）
    assert m_worse["vs_last_week"]["base"] == -250.0
    assert m_worse["vs_last_week"]["delta"] == -50.0
    assert m_worse["vs_last_week"]["delta_pct"] == -20.0

    # 亏损从 0 变成 -100 -> delta=+100，基期 0 故 delta_pct=None
    m_from_zero = build_metric(
        -100.0,
        prev_value=0.0,
        prev_has_rows=True,
        direction="up_bad",
        compare_by_abs=True,
    )
    assert m_from_zero["vs_prev"]["delta"] == 100.0
    assert m_from_zero["vs_prev"]["delta_pct"] is None


def test_assign_heat_levels_loss_positive_never_red():
    loss_rows = [
        {
            "key": "shop:SYN-S1",
            "name": "SYN-S1",
            "cells": [
                {"date": "2026-12-13", "value": -400.0},
                {"date": "2026-12-12", "value": -100.0},
                {"date": "2026-12-11", "value": 800.0},   # 正盈利！严禁标红
                {"date": "2026-12-10", "value": 0.0},     # 0！严禁标红
                {"date": "2026-12-09", "value": None},    # 无数据
            ],
        }
    ]
    out = assign_heat_levels("loss", loss_rows)
    cells = out[0]["cells"]
    assert cells[0]["level"] == 4 and cells[0]["polarity"] == "neg"
    assert cells[1]["level"] == 1 and cells[1]["polarity"] == "neg"
    assert cells[2]["level"] == 0 and cells[2]["polarity"] == "pos"
    assert cells[3]["level"] == 0 and cells[3]["polarity"] == "zero"
    assert cells[4]["level"] is None and cells[4]["polarity"] is None

    # GMV 组正向分级
    gmv_rows = [
        {
            "key": "shop:SYN-S2",
            "name": "SYN-S2",
            "cells": [
                {"date": "2026-12-13", "value": 1000.0},
                {"date": "2026-12-12", "value": 250.0},
                {"date": "2026-12-11", "value": 0.0},
                {"date": "2026-12-10", "value": None},
            ],
        }
    ]
    gmv_out = assign_heat_levels("gmv", gmv_rows)[0]["cells"]
    assert gmv_out[0]["level"] == 4 and gmv_out[0]["polarity"] == "pos"
    assert gmv_out[1]["level"] == 1 and gmv_out[1]["polarity"] == "pos"
    assert gmv_out[2]["level"] == 0 and gmv_out[2]["polarity"] == "zero"
    assert gmv_out[3]["level"] is None and gmv_out[3]["polarity"] is None


def test_build_finance_tree_conservation_and_zero_revenue_leaf():
    leaves = [
        {
            "dim_val": "Shopee",
            "wh_bucket": "overseas",
            "country": "TH",
            "revenue_cny": 1000.11,
            "refund_cny": 30.05,
            "platform_fee_cny": 90.0,
            "marketing_fee_cny": 30.0,
            "product_ad_fee_cny": 80.0,
            "gross_profit_cny": 150.25,
            "real_profit_cny": 120.15,
        },
        {
            "dim_val": "Shopee",
            "wh_bucket": "direct",
            "country": "PH",
            "revenue_cny": 400.22,
            "refund_cny": 12.10,
            "platform_fee_cny": 36.0,
            "marketing_fee_cny": 12.0,
            "product_ad_fee_cny": 20.0,
            "gross_profit_cny": 60.0,
            "real_profit_cny": 48.0,
        },
        {
            "dim_val": "TikTok",
            "wh_bucket": "overseas",
            "country": "TH",
            "revenue_cny": 600.0,
            "refund_cny": 25.0,
            "platform_fee_cny": 54.0,
            "marketing_fee_cny": 18.0,
            "product_ad_fee_cny": 65.0,
            "gross_profit_cny": -10.0,
            "real_profit_cny": -25.0,
        },
        # 零收入叶子：行内比率必须为 None
        {
            "dim_val": "Lazada",
            "wh_bucket": "direct",
            "country": "MY",
            "revenue_cny": 0.0,
            "refund_cny": 15.0,
            "platform_fee_cny": 0.0,
            "marketing_fee_cny": 0.0,
            "product_ad_fee_cny": 0.0,
            "gross_profit_cny": -15.0,
            "real_profit_cny": -15.0,
        },
    ]

    roots = build_finance_tree(leaves, dimension="platform")
    assert len(roots) == 4  # total + Shopee + TikTok + Lazada
    assert roots[0]["key"] == "total"
    assert roots[0]["label"] == "汇总（全部平台）"
    # 按收入降序排列
    assert [r["key"] for r in roots[1:]] == ["platform:Shopee", "platform:TikTok", "platform:Lazada"]
    assert validate_finance_tree_conservation(roots, tol=0.01)

    # 校验 key 全树唯一
    keys: list[str] = []

    def _collect(node: dict):
        keys.append(node["key"])
        for ch in node["children"]:
            _collect(ch)

    for r in roots:
        _collect(r)
    assert len(keys) == len(set(keys))

    # 校验总收入占比与零收入叶子比率为 None
    assert roots[0]["cells"]["revenue_cny"]["pct"] == 100.0
    lazada = roots[3]
    assert lazada["cells"]["revenue_cny"]["amount"] == 0.0
    assert lazada["cells"]["refund_cny"]["pct"] is None
    assert lazada["real_margin_pct"] is None

    # 校验 overseas 永远排在 direct 之前，且空仓别省略
    shopee_wh = [c["key"] for c in roots[1]["children"]]
    assert shopee_wh == ["platform:Shopee|wh:overseas", "platform:Shopee|wh:direct"]
    tiktok_wh = [c["key"] for c in roots[2]["children"]]
    assert tiktok_wh == ["platform:TikTok|wh:overseas"]
    for col in FINANCE_ADDITIVE_COLS:
        tot_amt = roots[0]["cells"][col]["amount"]
        dim_sum = round(sum(r["cells"][col]["amount"] for r in roots[1:]), 2)
        assert abs(tot_amt - dim_sum) <= 0.01
