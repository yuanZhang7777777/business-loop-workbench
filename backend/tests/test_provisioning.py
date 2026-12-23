from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services.provisioning import (
    PROVISION_RULE,
    aggregate_provision,
    combine_traffic_light,
    compute_sku_provision,
    evaluate_target_status,
)


def test_provision_rule_constants():
    assert PROVISION_RULE["version"] == "mgr-2026-12-11"
    assert PROVISION_RULE["threshold_listing_days"] == 60
    assert PROVISION_RULE["pre_warning_window"] == [31, 60]
    assert [t["retain_days"] for t in PROVISION_RULE["tiers"]] == [90, 150, 300]
    assert PROVISION_RULE["targets"]["prov_to_revenue_max_pct"] == 2.0
    assert PROVISION_RULE["targets"]["prov_to_stock_max_pct"] == 15.0
    assert PROVISION_RULE["targets"]["watch_ratio"] == 0.8
    assert PROVISION_RULE["revenue_window_days"] == 30


@pytest.mark.parametrize(
    (
        "case_id",
        "wh",
        "listing_days",
        "daily_sales",
        "onhand",
        "in_transit",
        "stock_value",
        "exp_unit_cost",
        "exp_retain_days",
        "exp_retain_qty",
        "exp_excess_qty",
        "exp_eligible",
        "exp_prov_amt",
        "exp_pre_warn",
        "exp_pre_amt",
        "exp_days_left",
        "exp_bucket",
    ),
    [
        # 用例 1：经理原例（海外仓, 61天, 单销0.1, 在库15, 在途0, 货值150）
        (1, "海外仓", 61, 0.1, 15, 0, 150.0, 10.0, 90, 9.0, 6.0, True, 60.0, False, 0.0, None, "provision"),
        # 用例 2：第 60 天准计提（距门槛 1 天）
        (2, "海外仓", 60, 0.1, 15, 0, 150.0, 10.0, 90, 9.0, 6.0, False, 0.0, True, 60.0, 1, "slow_warning"),
        # 用例 3：国内仓不计提、不准计提
        (3, "国内仓", 200, 0.0, 50, 0, 500.0, 10.0, 90, 0.0, 50.0, False, 0.0, False, 0.0, None, "healthy"),
        # 用例 4：单销 0.3 下边界 -> 150 天档
        (4, "海外仓", 90, 0.3, 100, 0, 1000.0, 10.0, 150, 45.0, 55.0, True, 550.0, False, 0.0, None, "provision"),
        # 用例 5：单销 1.0 上边界 -> 150 天档
        (5, "海外仓", 90, 1.0, 200, 0, 2000.0, 10.0, 150, 150.0, 50.0, True, 500.0, False, 0.0, None, "provision"),
        # 用例 6：单销 1.01 -> 300 天档，未超储
        (6, "海外仓", 90, 1.01, 200, 0, 2000.0, 10.0, 300, 303.0, 0.0, True, 0.0, False, 0.0, None, "healthy"),
        # 用例 7：在途参与单价分摊，但不参与超储计提
        (7, "海外仓", 120, 0.0, 20, 10, 300.0, 10.0, 90, 0.0, 20.0, True, 200.0, False, 0.0, None, "provision"),
        # 用例 8：45 天准计提（保留 18，预估 120，距门槛 16 天）
        (8, "海外仓", 45, 0.2, 30, 0, 300.0, 10.0, 90, 18.0, 12.0, False, 0.0, True, 120.0, 16, "slow_warning"),
        # 用例 9：30 天未进入 31-60 准计提窗口
        (9, "海外仓", 30, 0.0, 30, 0, 300.0, 10.0, 90, 0.0, 30.0, False, 0.0, False, 0.0, None, "new_le60"),
    ],
)
def test_nine_golden_cases(
    case_id,
    wh,
    listing_days,
    daily_sales,
    onhand,
    in_transit,
    stock_value,
    exp_unit_cost,
    exp_retain_days,
    exp_retain_qty,
    exp_excess_qty,
    exp_eligible,
    exp_prov_amt,
    exp_pre_warn,
    exp_pre_amt,
    exp_days_left,
    exp_bucket,
):
    res = compute_sku_provision(
        warehouse_type=wh,
        listing_days=listing_days,
        daily_sales=daily_sales,
        overseas_available_qty=onhand,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=in_transit,
        stock_value_cny=stock_value,
    )
    assert res.overseas_onhand_qty == onhand, f"case #{case_id}"
    assert res.unit_cost_cny == exp_unit_cost, f"case #{case_id}"
    assert res.prov_retain_days == exp_retain_days, f"case #{case_id}"
    assert res.prov_retain_qty == exp_retain_qty, f"case #{case_id}"
    assert res.prov_excess_qty == exp_excess_qty, f"case #{case_id}"
    assert res.prov_eligible is exp_eligible, f"case #{case_id}"
    assert res.prov_amount_cny == exp_prov_amt, f"case #{case_id}"
    assert res.prov_pre_warning is exp_pre_warn, f"case #{case_id}"
    assert res.prov_pre_amount_cny == exp_pre_amt, f"case #{case_id}"
    assert res.days_to_threshold == exp_days_left, f"case #{case_id}"
    assert res.health_bucket == exp_bucket, f"case #{case_id}"


def test_overseas_onhand_composition_and_float_precision_edge_cases():
    # 海外在库 = 可发 + 公共池 + 本地海外仓，不含在途
    res = compute_sku_provision(
        warehouse_type="海外仓",
        listing_days=75,
        daily_sales=0.1,
        overseas_available_qty=8,
        public_pool_qty=5,
        local_overseas_qty=2,
        overseas_in_transit_qty=5,
        stock_value_cny=200.0,
    )
    assert res.overseas_onhand_qty == 15
    assert res.unit_cost_cny == 10.0
    assert res.prov_excess_qty == 6.0
    assert res.prov_amount_cny == 60.0

    # round(daily_sales, 4) 消噪：0.29999 -> 0.3000 -> 150 天档
    r_tier = compute_sku_provision("海外仓", 70, 0.29999, 50, 0, 0, 0, 500.0)
    assert r_tier.prov_retain_days == 150

    # IEEE 754 0.58 * 150 = 86.99999999999999，不应因 1e-14 浮点误差误判为超储或准计提
    r_ieee = compute_sku_provision("海外仓", 45, 0.58, 87, 0, 0, 0, 870.0)
    assert r_ieee.prov_excess_qty == 0.0
    assert r_ieee.prov_pre_warning is False
    assert r_ieee.health_bucket == "new_le60"

    # 全 0 库存不除零
    r_zero = compute_sku_provision("海外仓", 100, 0.0, 0, 0, 0, 0, 0.0)
    assert r_zero.unit_cost_cny == 0.0
    assert r_zero.prov_amount_cny == 0.0
    assert r_zero.health_bucket == "healthy"


def test_target_status_and_traffic_light_boundaries():
    # 目标 1：计提 / 收入 <= 2.0%，临界 1.6%
    assert evaluate_target_status(None, 2.0) == "na"
    assert evaluate_target_status(0.0, 2.0) == "pass"
    assert evaluate_target_status(1.60, 2.0) == "pass"
    assert evaluate_target_status(1.61, 2.0) == "watch"
    assert evaluate_target_status(2.00, 2.0) == "watch"
    assert evaluate_target_status(2.01, 2.0) == "breach"

    # 目标 2：计提 / 在库 <= 15.0%，临界 12.0%
    assert evaluate_target_status(12.00, 15.0) == "pass"
    assert evaluate_target_status(12.01, 15.0) == "watch"
    assert evaluate_target_status(15.00, 15.0) == "watch"
    assert evaluate_target_status(15.01, 15.0) == "breach"

    # 红绿灯取较差者
    assert combine_traffic_light("pass", "pass") == "green"
    assert combine_traffic_light("pass", "watch") == "amber"
    assert combine_traffic_light("watch", "breach") == "red"
    assert combine_traffic_light("breach", "na") == "red"
    assert combine_traffic_light("watch", "na") == "amber"
    assert combine_traffic_light("pass", "na") == "green"
    assert combine_traffic_light("na", "na") == "gray"


def _make_sku(
    idx: int,
    sup: str,
    op: str,
    wh: str,
    listing_days: int,
    daily_sales: float,
    oa: int,
    transit: int,
    stock_val: float,
    country: str = "TH",
):
    return SimpleNamespace(
        id=idx,
        sku=f"SYN-SKU-{idx:03d}",
        country=country,
        shop_name=f"SH-{country}-{op}",
        supervisor_name=sup,
        operator_name=op,
        warehouse_type=wh,
        listing_days=listing_days,
        daily_sales=daily_sales,
        overseas_available_qty=oa,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=transit,
        stock_value_cny=stock_val,
        dispatched_item_id=None,
    )


def test_aggregate_provision_conservation_and_ranking():
    # 7 个带循环小数单价（100/3）的团队 + 4 类健康分桶，校验四色守恒与团队合计守恒
    rows = [
        _make_sku(1, "主管甲", "运营甲", "海外仓", 120, 0.0, 2, 1, 100.0, "TH"),  # provision: 2/3*100 = 66.6667
        _make_sku(2, "主管甲", "运营乙", "海外仓", 55, 0.1, 20, 0, 200.0, "PH"),  # slow_warning: excess=11, pre=110
        _make_sku(3, "主管乙", "运营丙", "海外仓", 100, 0.0, 2, 1, 100.0, "MY"),  # provision: 66.6667
        _make_sku(4, "主管乙", "运营丙", "海外仓", 25, 0.0, 15, 0, 150.0, "VN"),  # new_le60
        _make_sku(5, "主管丙", "运营丁", "海外仓", 100, 0.0, 2, 1, 100.0, "TH"),  # provision: 66.6667
        _make_sku(6, "主管丙", "运营丁", "国内仓", 180, 0.0, 40, 0, 400.0, "TH"),  # healthy (国内仓)
        _make_sku(7, "主管丁", "运营戊", "海外仓", 90, 2.0, 100, 20, 1200.0, "PH"),  # healthy (单销>1, 保留600>100)
        _make_sku(8, "主管丁", "运营戊", "海外仓", 40, 0.0, 30, 0, 300.0, "PH"),  # slow_warning: pre=300, 距门槛21天
    ]
    rev_by_sup = {"主管甲": 5000.0, "主管乙": 1000.0, "主管丙": 2000.0, "主管丁": 50000.0}
    total_rev = sum(rev_by_sup.values())

    agg = aggregate_provision(
        sku_rows=rows,
        revenue_30d_cny=total_rev,
        revenue_by_supervisor=rev_by_sup,
        include_teams=True,
        pre_top=1,
    )
    summary = agg["summary"]
    hs = agg["health_structure"]
    teams = agg["teams"]

    # 四色健康结构货值之和 == total_stock_value_cny（误差 <= 0.01），SKU 数之和 == sku_count
    assert [seg["key"] for seg in hs] == ["healthy", "new_le60", "slow_warning", "provision"]
    assert abs(sum(seg["stock_value_cny"] for seg in hs) - summary["total_stock_value_cny"]) <= 0.01
    assert sum(seg["sku_count"] for seg in hs) == summary["sku_count"] == len(rows)

    # 团队合计 == summary（各项误差 <= 0.01）
    assert len(teams) == 4
    assert abs(sum(t["total_stock_value_cny"] for t in teams) - summary["total_stock_value_cny"]) <= 0.01
    assert abs(sum(t["overseas_onhand_value_cny"] for t in teams) - summary["overseas_onhand_value_cny"]) <= 0.01
    assert abs(sum(t["prov_amount_cny"] for t in teams) - summary["prov_amount_cny"]) <= 0.01
    assert sum(t["prov_sku_count"] for t in teams) == summary["prov_sku_count"]
    assert abs(sum(t["revenue_30d_cny"] for t in teams) - summary["revenue_30d_cny"]) <= 0.01
    assert abs(sum(t["pre_warning_amount_cny"] for t in teams) - summary["pre_warning_amount_cny"]) <= 0.01

    # 三个 66.6667 合计应为 200.00（防单 SKU 舍入偏差）
    assert summary["prov_amount_cny"] == 200.0
    assert summary["prov_sku_count"] == 3
    assert summary["pre_warning_sku_count"] == 2
    assert summary["pre_warning_amount_cny"] == 410.0

    # teams 按 prov_amount_cny 降序；主管丁（0 计提、50000 收入、1200+300 海外在库）为 green
    prov_vals = [t["prov_amount_cny"] for t in teams]
    assert prov_vals == sorted(prov_vals, reverse=True)
    team_ding = next(t for t in teams if t["supervisor_name"] == "主管丁")
    assert team_ding["status"] == "green"
    # 主管乙（66.67 / 1000 = 6.67% > 2%）为 red
    team_yi = next(t for t in teams if t["supervisor_name"] == "主管乙")
    assert team_yi["status"] == "red"

    # pre_top=1 仅保留预估金额最高的准计提 SKU（#8 预估 300 > #2 预估 110）
    assert len(agg["pre_warning_top"]) == 1
    assert agg["pre_warning_top"][0]["sku"] == "SYN-SKU-008"
    assert agg["pre_warning_top"][0]["projected_prov_amount_cny"] == 300.0
    assert agg["pre_warning_top"][0]["days_to_threshold"] == 21

    # include_teams=False（一线运营裁剪）返回空数组
    agg_op = aggregate_provision(rows, total_rev, rev_by_sup, include_teams=False, pre_top=20)
    assert agg_op["teams"] == []
    assert len(agg_op["pre_warning_top"]) == 2


def test_unrounded_ratio_strict_redline_breach():
    """2.004%（四舍五入后展示 2.00%）按原始比率判定必须严格为 breach，不得误判为 watch。"""
    # 20.04 / 1000 = 2.004% > 2.0%
    rows = [_make_sku(1, "主管边界", "运营边界", "海外仓", 120, 0.0, 10, 0, 20.04, "TH")]
    agg = aggregate_provision(
        sku_rows=rows,
        revenue_30d_cny=1000.0,
        revenue_by_supervisor={"主管边界": 1000.0},
        include_teams=True,
    )
    assert agg["summary"]["revenue_target_status"] == "breach"
    assert agg["summary"]["overall_status"] == "red"
    assert agg["teams"][0]["status"] == "red"


def test_aggregate_provision_zero_sales_and_zero_denominators():
    rows = [
        _make_sku(10, "主管甲", "运营甲", "国内仓", 120, 0.0, 10, 0, 100.0),
    ]
    agg = aggregate_provision(rows, revenue_30d_cny=0.0, revenue_by_supervisor={}, include_teams=True)
    summary = agg["summary"]
    assert summary["onhand_turnover_days"] is None
    assert summary["total_turnover_days"] is None
    assert summary["prov_to_revenue_pct"] is None
    assert summary["prov_to_stock_pct"] is None
    assert summary["revenue_target_status"] == "na"
    assert summary["stock_target_status"] == "na"
    assert summary["overall_status"] == "gray"


def test_golden_case_10_real_unit_cost_priority():
    """黄金用例 10（★M5 P2-01）：传入真实 unit_cost_cny > 0 时优先使用真实单价，不再反推 stock_value/total_qty。"""
    from app.services.provisioning import compute_sku_provision_for_record

    # §3.1 用例 10：unit_cost_cny=12.0 -> 保留 9，超储 6，计提 ¥72.0
    res_12 = compute_sku_provision(
        warehouse_type="海外仓",
        listing_days=61,
        daily_sales=0.1,
        overseas_available_qty=15,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=0,
        stock_value_cny=150.0,
        unit_cost_cny=12.0,
    )
    assert res_12.unit_cost_cny == 12.0
    assert res_12.prov_retain_qty == 9.0
    assert res_12.prov_excess_qty == 6.0
    assert res_12.prov_amount_cny == 72.0
    assert res_12.overseas_onhand_value_raw == pytest.approx(180.0)
    assert res_12.health_bucket == "provision"

    # 传 unit_cost_cny=12.5（小数单价）-> 保留 9，超储 6，计提 ¥75.0
    res_125 = compute_sku_provision(
        warehouse_type="海外仓",
        listing_days=61,
        daily_sales=0.1,
        overseas_available_qty=15,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=0,
        stock_value_cny=150.0,
        unit_cost_cny=12.5,
    )
    assert res_125.unit_cost_cny == 12.5
    assert res_125.prov_retain_qty == 9.0
    assert res_125.prov_excess_qty == 6.0
    assert res_125.prov_amount_cny == 75.0

    # compute_sku_provision_for_record 自动读取 record.unit_cost_cny
    rec = SimpleNamespace(
        warehouse_type="海外仓",
        listing_days=61,
        daily_sales=0.1,
        overseas_available_qty=15,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=0,
        stock_value_cny=150.0,
        unit_cost_cny=12.5,
    )
    rec_res = compute_sku_provision_for_record(rec)
    assert rec_res.unit_cost_cny == 12.5
    assert rec_res.prov_amount_cny == 75.0


def test_golden_case_11_unit_cost_fallback():
    """黄金用例 11（★M5 P2-01）：unit_cost_cny 为 None 或 <= 0 时回退 stock_value_cny / max(1, total_qty)，与用例 1 一致。"""
    from app.services.provisioning import compute_sku_provision_for_record

    for uc in (None, 0.0, -3.5):
        res = compute_sku_provision(
            warehouse_type="海外仓",
            listing_days=61,
            daily_sales=0.1,
            overseas_available_qty=15,
            public_pool_qty=0,
            local_overseas_qty=0,
            overseas_in_transit_qty=0,
            stock_value_cny=150.0,
            unit_cost_cny=uc,
        )
        assert res.unit_cost_cny == 10.0
        assert res.prov_retain_qty == 9.0
        assert res.prov_excess_qty == 6.0
        assert res.prov_amount_cny == 60.0
        assert res.health_bucket == "provision"

    rec_none = SimpleNamespace(
        warehouse_type="海外仓",
        listing_days=61,
        daily_sales=0.1,
        overseas_available_qty=15,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=0,
        stock_value_cny=150.0,
        unit_cost_cny=None,
    )
    assert compute_sku_provision_for_record(rec_none).prov_amount_cny == 60.0

    rec_zero = SimpleNamespace(
        warehouse_type="海外仓",
        listing_days=61,
        daily_sales=0.1,
        overseas_available_qty=15,
        public_pool_qty=0,
        local_overseas_qty=0,
        overseas_in_transit_qty=0,
        stock_value_cny=150.0,
        unit_cost_cny=0.0,
    )
    assert compute_sku_provision_for_record(rec_zero).prov_amount_cny == 60.0


def test_golden_case_12_virtual_placeholder_excluded_from_turnover():
    """黄金用例 12（★M7）：金额加权周转并排除「标识符」及单价 < ¥0.01 占位码，不被 20 万件虚拟标签拉爆。"""
    rows = [
        SimpleNamespace(
            id=1201, sku="SYN-TAG-001", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="标识符", listing_days=120, daily_sales=0.0,
            overseas_available_qty=200000, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=0, stock_value_cny=40.0, unit_cost_cny=0.0002,
            dispatched_item_id=None,
        ),
        # 另一条非「标识符」但单价 < 0.01 的低价虚拟占位码，也必须被排除
        SimpleNamespace(
            id=1202, sku="SYN-TINY-002", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="平销款", listing_days=120, daily_sales=0.0,
            overseas_available_qty=50000, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=0, stock_value_cny=250.0, unit_cost_cny=0.005,
            dispatched_item_id=None,
        ),
        SimpleNamespace(
            id=1203, sku="SYN-REAL-003", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="平销款", listing_days=120, daily_sales=2.0,
            overseas_available_qty=100, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=0, stock_value_cny=2000.0, unit_cost_cny=20.0,
            dispatched_item_id=None,
        ),
    ]
    agg = aggregate_provision(
        sku_rows=rows,
        revenue_30d_cny=50000.0,
        revenue_by_supervisor={"主管甲": 50000.0},
        include_teams=True,
    )
    assert agg["summary"]["onhand_turnover_days"] == 50.0
    assert agg["summary"]["total_turnover_days"] == 50.0
    assert agg["teams"][0]["onhand_turnover_days"] == 50.0
    assert agg["teams"][0]["total_turnover_days"] == 50.0


def test_golden_case_13_value_weighted_turnover_and_zero_cost_fallback():
    """黄金用例 13（★M7）：金额加权周转精确验证 + 单价全 0 时安全回退件数比（仍排除标识符）。"""
    rows_priced = [
        SimpleNamespace(
            id=1301, sku="SYN-W-001", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="利润款", listing_days=90, daily_sales=1.0,
            overseas_available_qty=100, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=0, stock_value_cny=10000.0, unit_cost_cny=100.0,
            dispatched_item_id=None,
        ),
        SimpleNamespace(
            id=1302, sku="SYN-W-002", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="平销款", listing_days=90, daily_sales=0.5,
            overseas_available_qty=100, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=50, stock_value_cny=1500.0, unit_cost_cny=10.0,
            dispatched_item_id=None,
        ),
    ]
    agg_p = aggregate_provision(
        sku_rows=rows_priced,
        revenue_30d_cny=100000.0,
        revenue_by_supervisor={"主管甲": 100000.0},
        include_teams=True,
    )
    # 在库周转 = (100*100 + 100*10) / (1.0*100 + 0.5*10) = 11000 / 105 = 104.8 天
    assert agg_p["summary"]["onhand_turnover_days"] == 104.8
    assert agg_p["teams"][0]["onhand_turnover_days"] == 104.8
    # 总周转 = (100*100 + 150*10) / 105 = 11500 / 105 = 109.5 天
    assert agg_p["summary"]["total_turnover_days"] == 109.5
    assert agg_p["teams"][0]["total_turnover_days"] == 109.5

    # 单价全 0 时回退件数比（200 / 1.5 = 133.3 天，总 250 / 1.5 = 166.7 天），且仍排除标识符
    rows_zero_cost = [
        SimpleNamespace(
            id=1303, sku="SYN-ZC-001", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="平销款", listing_days=90, daily_sales=1.0,
            overseas_available_qty=100, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=0, stock_value_cny=0.0, unit_cost_cny=None,
            dispatched_item_id=None,
        ),
        SimpleNamespace(
            id=1304, sku="SYN-ZC-002", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="平销款", listing_days=90, daily_sales=0.5,
            overseas_available_qty=100, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=50, stock_value_cny=0.0, unit_cost_cny=0.0,
            dispatched_item_id=None,
        ),
        SimpleNamespace(
            id=1305, sku="SYN-ZC-TAG", country="TH", shop_name="SH-TH-S1",
            supervisor_name="主管甲", operator_name="运营甲", warehouse_type="海外仓",
            plm_position="标识符", listing_days=90, daily_sales=0.0,
            overseas_available_qty=99999, public_pool_qty=0, local_overseas_qty=0,
            overseas_in_transit_qty=0, stock_value_cny=0.0, unit_cost_cny=0.0,
            dispatched_item_id=None,
        ),
    ]
    agg_z = aggregate_provision(
        sku_rows=rows_zero_cost,
        revenue_30d_cny=0.0,
        revenue_by_supervisor={},
        include_teams=True,
    )
    assert agg_z["summary"]["onhand_turnover_days"] == 133.3
    assert agg_z["summary"]["total_turnover_days"] == 166.7
    assert agg_z["teams"][0]["onhand_turnover_days"] == 133.3
    assert agg_z["teams"][0]["total_turnover_days"] == 166.7
