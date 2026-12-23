from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import func, select

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from cockpit_test_helpers import (
    _assert_no_forbidden_keys,
    _guard_test_env,
    _login_as,
    cockpit_env,
)

def test_refund_skus_noise_exclusion_and_zero_revenue(cockpit_env):
    client, meta, _ = cockpit_env
    anchor = meta["anchor"]
    _login_as(client, "经理甲")

    r = client.get(f"/api/dashboard/cockpit/refund-skus?date={anchor}&granularity=day&limit=50")
    assert r.status_code == 200
    body = r.json()
    _assert_no_forbidden_keys(body)

    assert body["sites"][0]["key"] == "ALL"
    all_items = body["items_by_site"]["ALL"]
    skus = [x["sku"] for x in all_items]

    # 0 < revenue < 100 的噪点 SKU 必须被排除
    assert "SYN-REF-NOISE-50" not in skus
    # revenue >= 100 且退款率 50% 的排在榜首
    assert all_items[0]["sku"] == "SYN-REF-HIGH-50PCT"
    assert all_items[0]["refund_rate_pct"] == 50.0
    # revenue = 0 的保留且 refund_rate_pct is None，排在末尾
    assert "SYN-REF-ZERO-REV" in skus
    zero_row = next(x for x in all_items if x["sku"] == "SYN-REF-ZERO-REV")
    assert zero_row["refund_rate_pct"] is None
    assert all_items[-1]["sku"] == "SYN-REF-ZERO-REV"

    # 按国家筛选：sites 只剩 ALL + TH，layout.label 为站点视图
    r_th = client.get(f"/api/dashboard/cockpit/refund-skus?date={anchor}&country=TH").json()
    assert [s["key"] for s in r_th["sites"]] == ["ALL", "TH"]
    assert r_th["layout"]["label"] == "站点视图：TH"

    # 运营视角
    _login_as(client, "运营甲")
    r_op = client.get(f"/api/dashboard/cockpit/refund-skus?date={anchor}").json()
    assert r_op["layout"]["is_personal"] is True
    assert r_op["layout"]["label"] == "个人视图：运营甲"


def test_heatmap_loss_positive_cells_and_order_swings(cockpit_env):
    client, meta, _ = cockpit_env
    anchor = meta["anchor"]
    _login_as(client, "经理甲")

    r_day = client.get(f"/api/dashboard/cockpit/heatmap?date={anchor}&granularity=day")
    assert r_day.status_code == 200
    body = r_day.json()
    _assert_no_forbidden_keys(body)

    # 7 日倒序
    assert len(body["dates"]) == 7
    assert body["dates"][0] == anchor
    assert body["dates"] == sorted(body["dates"], reverse=True)

    groups_by_k = {g["key"]: g for g in body["groups"]}
    assert list(groups_by_k.keys()) == ["gmv", "loss", "order", "prod"]

    # LOSS 组：校验 SYN-TT-PH-03 的亏损天为 1..4 级，正盈利天与 0 毛利天必须 level=0
    loss_rows = groups_by_k["loss"]["rows"]
    target_loss = next(r for r in loss_rows if r["name"] == "SYN-TT-PH-03")
    # 7 日内只有 anchor(-320) 和 anchor-3(-180) 两日亏损，sum_7d = 仅负值天之和 = -500.0
    assert target_loss["sum_7d"] == -500.0
    cells_by_d = {c["date"]: c for c in target_loss["cells"]}
    assert cells_by_d["2026-12-13"]["value"] == -320.0
    assert cells_by_d["2026-12-13"]["polarity"] == "neg"
    assert cells_by_d["2026-12-13"]["level"] in (1, 2, 3, 4)

    assert cells_by_d["2026-12-12"]["value"] == 260.0
    assert cells_by_d["2026-12-12"]["level"] == 0
    assert cells_by_d["2026-12-12"]["polarity"] == "pos"

    assert cells_by_d["2026-12-11"]["value"] == 0.0
    assert cells_by_d["2026-12-11"]["level"] == 0
    assert cells_by_d["2026-12-11"]["polarity"] == "zero"

    # 全 LOSS 组防御断言：任何 value >= 0 的单元格 level 必为 0
    for row in loss_rows:
        for cell in row["cells"]:
            if cell["value"] is not None and cell["value"] >= 0:
                assert cell["level"] == 0
                assert cell["polarity"] in ("pos", "zero")

    # 订单异动：激增 TOP5 含 SYN-SWING-SURGE-BASE（排在基期 0 之前）与 SYN-SWING-SURGE-NEW（delta_pct=None）
    swings = body["order_swings"]
    assert swings["baseline_label"] == "前 7 日日均"
    surge_names = [x["shop_name"] for x in swings["surge"]]
    drop_names = [x["shop_name"] for x in swings["drop"]]
    assert "SYN-SWING-SURGE-BASE" in surge_names
    assert "SYN-SWING-DROP-BASE" in drop_names
    if "SYN-SWING-SURGE-NEW" in surge_names:
        new_row = next(x for x in swings["surge"] if x["shop_name"] == "SYN-SWING-SURGE-NEW")
        assert new_row["delta_pct"] is None
        assert surge_names.index("SYN-SWING-SURGE-BASE") < surge_names.index("SYN-SWING-SURGE-NEW")

    # 周粒度订单异动
    r_wk = client.get(f"/api/dashboard/cockpit/heatmap?date={anchor}&granularity=week")
    assert r_wk.status_code == 200
    wk_swings = r_wk.json()["order_swings"]
    assert "周均值" in wk_swings["baseline_label"]


def test_finance_monthly_tree_dimensions_and_mtd_alignment(cockpit_env):
    from app.models import FinanceMonthlyMetric, ShipmentDailyMetric
    from app.services.cockpit_metrics import validate_finance_tree_conservation

    client, meta, TestSession = cockpit_env
    anchor = meta["anchor"]
    mtd_month = anchor[:7]
    _login_as(client, "经理甲")

    # 默认取最近一个完整自然月（is_partial=False）
    r_def = client.get("/api/dashboard/cockpit/finance-monthly")
    assert r_def.status_code == 200
    b_def = r_def.json()
    _assert_no_forbidden_keys(b_def)

    assert len(b_def["month_options"]) >= 4
    complete_opts = [m for m in b_def["month_options"] if not m["is_partial"]]
    assert len(complete_opts) >= 3
    assert b_def["month"] == complete_opts[0]["month"]
    assert validate_finance_tree_conservation(b_def["roots"], tol=0.01)

    # 部门维度树同样守恒
    r_dept = client.get(f"/api/dashboard/cockpit/finance-monthly?month={b_def['month']}&dimension=department")
    assert r_dept.status_code == 200
    b_dept = r_dept.json()
    _assert_no_forbidden_keys(b_dept)
    assert b_dept["roots"][0]["label"] == "汇总（全部部门）"
    assert validate_finance_tree_conservation(b_dept["roots"], tol=0.01)

    # 当月 MTD 汇总与 shipment_daily_metrics 逐分一致
    r_mtd = client.get(f"/api/dashboard/cockpit/finance-monthly?month={mtd_month}&dimension=platform")
    assert r_mtd.status_code == 200
    mtd_root = r_mtd.json()["roots"][0]
    from app.models import ShipmentDailyMetric

    with TestSession() as db:
        ship_mtd = db.execute(
            select(
                func.sum(ShipmentDailyMetric.revenue_cny),
                func.sum(ShipmentDailyMetric.refund_cny),
                func.sum(ShipmentDailyMetric.ad_fee_cny),
                func.sum(ShipmentDailyMetric.gross_profit_cny),
                func.sum(ShipmentDailyMetric.deadstock_profit_cny),
            ).where(
                ShipmentDailyMetric.scope_profile == "F01",
                ShipmentDailyMetric.biz_date.like(f"{mtd_month}-%"),
            )
        ).one()

    assert abs(mtd_root["cells"]["revenue_cny"]["amount"] - float(ship_mtd[0])) <= 0.01
    assert abs(mtd_root["cells"]["refund_cny"]["amount"] - float(ship_mtd[1])) <= 0.01
    assert abs(mtd_root["cells"]["product_ad_fee_cny"]["amount"] - float(ship_mtd[2])) <= 0.01
    assert abs(mtd_root["cells"]["gross_profit_cny"]["amount"] - float(ship_mtd[3])) <= 0.01
    assert abs(mtd_root["cells"]["real_profit_cny"]["amount"] - float(ship_mtd[4])) <= 0.01

    # 非法月份格式返回 422
    assert client.get("/api/dashboard/cockpit/finance-monthly?month=2026-13").status_code == 422


def test_four_cockpit_ref_keys_dispatch_dedup_and_data_link(cockpit_env):
    """4 类 ref_key 派单 -> 去重 -> dispatched_item_id 回填 -> data_link.page / highlight 精准校验。"""
    client, meta, _ = cockpit_env
    anchor = meta["anchor"]
    _login_as(client, "经理甲")

    ins = client.get(f"/api/dashboard/cockpit/insights?date={anchor}").json()
    ref_b = client.get(f"/api/dashboard/cockpit/refund-skus?date={anchor}&limit=50").json()
    hm = client.get(f"/api/dashboard/cockpit/heatmap?date={anchor}").json()

    loss_row = ins["shops"]["loss_top"][0]
    refund_row = ref_b["items_by_site"]["ALL"][0]
    drop_row = hm["order_swings"]["drop"][0]
    surge_row = hm["order_swings"]["surge"][0]

    assert loss_row["dispatched_item_id"] is None
    assert refund_row["dispatched_item_id"] is None
    assert drop_row["dispatched_item_id"] is None
    assert surge_row["dispatched_item_id"] is None

    targets = [
        {
            "assignee_name": loss_row["owner_name"],
            "title": f"驾驶舱店铺亏损整改：{loss_row['shop_name']}",
            "source_category": "risk_alert",
            "shop_name": loss_row["shop_name"],
            "country": loss_row["country"],
            "platform": loss_row["platform"],
            "baseline_metric_label": "真实一毛",
            "baseline_metric_value": f"¥{loss_row['real_profit_cny']}",
            "ref_key": loss_row["row_key"],
            "data_page": "perf.overview",
            "highlight_key": loss_row["row_key"],
            "extra": {"board": "shop_loss", "date": anchor, "granularity": "day"},
        },
        {
            "assignee_name": refund_row["main_shop"]["owner_name"],
            "title": f"驾驶舱高退款 SKU 整改：{refund_row['sku']}",
            "source_category": "risk_alert",
            "shop_name": refund_row["main_shop"]["shop_name"],
            "sku": refund_row["sku"],
            "country": refund_row["main_shop"]["country"],
            "platform": refund_row["main_shop"]["platform"],
            "baseline_metric_label": "退款率",
            "baseline_metric_value": f"{refund_row['refund_rate_pct']}%",
            "ref_key": refund_row["row_key"],
            "data_page": "perf.overview",
            "highlight_key": refund_row["row_key"],
            "extra": {"board": "sku_refund", "date": anchor, "site": "ALL"},
        },
        {
            "assignee_name": drop_row["owner_name"],
            "title": f"驾驶舱订单骤减核查：{drop_row['shop_name']}",
            "source_category": "risk_alert",
            "shop_name": drop_row["shop_name"],
            "country": drop_row["country"],
            "platform": drop_row["platform"],
            "baseline_metric_label": "订单数",
            "baseline_metric_value": f"{drop_row['current_orders']}（基准 {drop_row['baseline_orders']}）",
            "ref_key": drop_row["row_key"],
            "data_page": "perf.overview",
            "highlight_key": drop_row["row_key"],
            "extra": {"board": "order_drop", "date": anchor, "granularity": "day"},
        },
        {
            "assignee_name": surge_row["owner_name"],
            "title": f"驾驶舱订单激增复核：{surge_row['shop_name']}",
            "source_category": "risk_alert",
            "shop_name": surge_row["shop_name"],
            "country": surge_row["country"],
            "platform": surge_row["platform"],
            "baseline_metric_label": "订单数",
            "baseline_metric_value": f"{surge_row['current_orders']}（基准 {surge_row['baseline_orders']}）",
            "ref_key": surge_row["row_key"],
            "data_page": "perf.overview",
            "highlight_key": surge_row["row_key"],
            "extra": {"board": "order_surge", "date": anchor, "granularity": "day"},
        },
    ]

    # 首次派单：全部成功
    r1 = client.post(
        "/api/dashboard/dispatch",
        json={"source_tab": "perf.overview", "deadline_days": 2, "targets": targets},
    )
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["created_count"] == 4
    assert d1["skipped_duplicates"] == []
    id_by_ref = dict(zip([t["ref_key"] for t in targets], d1["item_ids"]))

    # 重复派单：4 条全部被跳过
    r2 = client.post(
        "/api/dashboard/dispatch",
        json={"source_tab": "perf.overview", "deadline_days": 2, "targets": targets},
    )
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["created_count"] == 0
    assert set(d2["skipped_duplicates"]) == set(id_by_ref.keys())

    # 回查各接口 dispatched_item_id 已精确回填
    ins2 = client.get(f"/api/dashboard/cockpit/insights?date={anchor}").json()
    ref2 = client.get(f"/api/dashboard/cockpit/refund-skus?date={anchor}&limit=50").json()
    hm2 = client.get(f"/api/dashboard/cockpit/heatmap?date={anchor}").json()

    assert ins2["shops"]["loss_top"][0]["dispatched_item_id"] == id_by_ref[loss_row["row_key"]]
    assert ref2["items_by_site"]["ALL"][0]["dispatched_item_id"] == id_by_ref[refund_row["row_key"]]
    assert hm2["order_swings"]["drop"][0]["dispatched_item_id"] == id_by_ref[drop_row["row_key"]]
    assert hm2["order_swings"]["surge"][0]["dispatched_item_id"] == id_by_ref[surge_row["row_key"]]

    # 校验待办 data_link.page == 'perf.overview' 且 highlight == ref_key
    tasks_r = client.get("/api/tasks/items")
    assert tasks_r.status_code == 200
    items_by_id = {w["id"]: w for w in tasks_r.json()["items"]}
    for rk, wid in id_by_ref.items():
        w = items_by_id[wid]
        assert w["data_link"]["page"] == "perf.overview"
        assert w["data_link"]["highlight"] == rk
