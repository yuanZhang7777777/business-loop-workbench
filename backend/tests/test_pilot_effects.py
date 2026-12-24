"""风险按原指标、原统计维度回验，货盘趋势不走月度计提。"""
from datetime import datetime

import pytest

from test_effect_recheck import _add_item, _add_pallet, _make_db, _seed_ctx


@pytest.fixture
def ledger(tmp_path):
    engine, sessions = _make_db(tmp_path / "pilot.db")
    try:
        with sessions() as db:
            yield db, _seed_ctx(db)
    finally:
        engine.dispose()


def _ship(db, day, **kw):
    from app.models import ShipmentDailyMetric

    db.add(ShipmentDailyMetric(**{
        "shop_name": "SYN-SHOP-01", "operator_name": "运营甲", "supervisor_name": "主管甲",
        "country": "TH", "platform": "Shopee", "unit_name": "SYN", "warehouse_type": "海外仓",
        "goods_tier": "纯小货", "inventory_bucket": "正常货盘", "week_label": "W50",
        "biz_date": day, "revenue_cny": 1000, "gross_profit_cny": 900, **kw,
    }))


@pytest.mark.parametrize("delta,expected", [(20, 0), (-20, 0), (21, 8)])
def test_radar_strict_boundary_and_full_supervisor_count(ledger, delta, expected):
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_overview

    db, ctx = ledger
    for i in range(8):
        for day, fee in [(10, 100), (11, 100 + delta)]:
            _ship(db, f"2026-12-{day}", platform=f"SYN-{i}", platform_fee_cny=fee)
    db.commit()
    data = dashboard_overview(DashboardFilters(), ctx["mgr"], db)
    radar = data["risk_radar"]
    assert radar["total_risk_count"] == expected and radar["total_improvement_count"] == 0
    assert len(radar["risks"]) == min(6, expected)
    assert sum(s["risk_count"] for s in data["supervisor_summary"]) == expected
    assert next(x for x in data["kpis"]["rate_health"] if x["key"] == "platform_fee_rate")["is_risk"] == bool(expected)


def _dispatch(db, ctx, **kw):
    from app.models import WorkItem
    from app.routers.dashboard import BatchDispatchRequest, dispatch_from_dashboard

    target = {"title": "合成风险项目", "assignee_name": "运营甲", "source_category": "risk_alert",
              "country": "TH", "platform": "Shopee", "shop_name": "SYN-SHOP-01", **kw}
    res = dispatch_from_dashboard(BatchDispatchRequest(targets=[target]), ctx["mgr"], db)
    item = db.get(WorkItem, res["item_ids"][0])
    item.created_at = datetime(2026, 12, 10)
    db.commit()
    return item


@pytest.mark.parametrize("label,key,column", [
    ("平台费率", "platform_fee_rate", "platform_fee_cny"),
    ("商品成本率", "cost_rate", "cost_cny"),
    ("头程费率", "first_leg_rate", "first_leg_fee_cny"),
])
def test_radar_comparison_is_group_not_highlighted_shop(ledger, label, key, column):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    item = _dispatch(db, ctx, baseline_metric_label=label, baseline_metric_value="10%",
                     extra={"board": "risk_radar", "supervisor": "主管甲", "date": "2026-12-11",
                            "metric_key": key, "filters": {"department": "SYN"}})
    _ship(db, "2026-12-11", **{column: 90})
    db.commit()
    assert recheck_pending_work_items(db, force=True)["updated"] == 0
    _ship(db, "2026-12-12", **{column: 50})
    _ship(db, "2026-12-12", shop_name="SYN-OTHER", **{column: 250})
    _ship(db, "2026-12-12", unit_name="OTHER", **{column: 0})
    _ship(db, "2026-12-12", supervisor_name="OTHER", **{column: 0})
    _ship(db, "2026-12-12", scope_profile="OTHER", **{column: 0})
    db.commit()
    recheck_pending_work_items(db)
    assert item.effect_status == "worsened" and item.current_metric_value == "15.00%"
    assert label in item.effect_summary


def test_refund_amount_and_unsupported_signals_never_fall_through_to_profit(ledger):
    from app.models import SkuDailySaleMetric
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    item = _dispatch(db, ctx, sku="SYN-K", baseline_metric_label="退款金额", baseline_metric_value="¥10",
                     extra={"board": "sku_refund", "date": "2026-12-10", "site": "TH", "granularity": "day"})
    for country, amt in (("TH", 25), ("PH", 200)):
        db.add(SkuDailySaleMetric(biz_date="2026-12-11", country=country, platform="Shopee",
                                  shop_name="SYN-" + country, sku="SYN-K", refund_cny=amt))
    _ship(db, "2026-12-11")
    others = [_add_item(db, ctx, source_category="risk_alert", baseline_metric_label=label,
                        baseline_metric_value="¥10 / 10%", shop_name=shop)
              for label, shop in [("订单数", "SYN-SHOP-01"), ("Δ上线毛利额", ""), ("未知", "SYN-SHOP-01")]]
    db.commit()
    recheck_pending_work_items(db)
    assert all(w.effect_status == "pending_check" for w in others)
    assert item.effect_status == "worsened" and "25" in item.current_metric_value
    assert "退款" in item.effect_summary and "毛利" not in item.effect_summary


def test_no_fresh_shop_data_keeps_period_pending(ledger):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    item = _dispatch(db, ctx, baseline_metric_label="死库前毛利率", baseline_metric_value="10%",
                     extra={"board": "shop", "date": "2026-12-10", "days": 7})
    _ship(db, "2026-12-10", deadstock_profit_cny=50)
    _ship(db, "2026-12-11", shop_name="SYN-OTHER", deadstock_profit_cny=200)
    db.commit()
    recheck_pending_work_items(db)
    assert item.effect_status == "pending_check"


@pytest.mark.parametrize("margin,turnover,verdict,unit", [
    (-10, 110, "worsened", "%"), (2, 110, "improved", "天"),
])
def test_sku_panel_rechecks_original_anomaly_even_on_old_payload(ledger, margin, turnover, verdict, unit):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    _add_pallet(db, "SYN-K", margin_rate=-20, turnover_days=60)
    item = _dispatch(db, ctx, sku="SYN-K", source_category="pallet_accrual", ref_key="sku_panel:2026-12-10:G:SYN-K:TH",
                     data_page="pallet.panel_trend", baseline_metric_label="30日死库前利润率 / 在库周转 / 货值",
                     baseline_metric_value=f"{margin}% / {turnover}天 / ¥200",
                     extra={"fin30dPreDeadMargin": margin, "latestTurnover": turnover, "latestDay": "2026-12-10"})
    assert item.source_category == "inventory_alert"
    recheck_pending_work_items(db)
    assert item.effect_status == verdict and unit in item.current_metric_value
    assert "计提" not in item.effect_summary
    item.source_category, item.effect_status = "pallet_accrual", "pending_check"
    db.commit()
    recheck_pending_work_items(db)
    assert item.effect_status == verdict and "计提" not in item.effect_summary
