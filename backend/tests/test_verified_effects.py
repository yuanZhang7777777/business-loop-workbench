"""验收前观察、验收后回验与复盘分母。仅使用临时库及合成快照。"""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from sqlalchemy import select

from test_effect_recheck import _add_item, _make_db, _seed_ctx


@pytest.fixture()
def flow(tmp_path, monkeypatch):
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'guard.db').as_posix()}")
    engine, sessions = _make_db(tmp_path / "flow.db")
    with sessions() as db:
        ctx = _seed_ctx(db)
        db.commit()
        yield db, ctx
    engine.dispose()


def test_observation_then_verified_effect(flow, monkeypatch):
    from app.models import WorkItemEvent
    from app.routers import tasks
    from app.services import effect_recheck as er

    db, ctx = flow
    day = "2026-12-11"
    monkeypatch.setattr(er, "get_shipped_loss_snapshot", lambda: {
        "source_meta": {"status": "fresh"},
        "payload": {"latest_date": day, "by_date": {day: {"items": {"failed": []}}}},
    })
    wi = _add_item(db, ctx, source_category="reprice_failed", sku="SYN-ONE",
                   metrics_json=json.dumps({"ref_key": "shipped_reprice:syn", "extra": {"order_cnt": 4}}))

    def review():
        return tasks.get_flow_review_stats(ctx["sup"], db)

    def transition(status, actor):
        tasks.update_task_status(wi.id, tasks.UpdateTaskStatusRequest(status=status, note="合成流转"), ctx[actor], db)

    def history():
        return list(db.scalars(select(WorkItemEvent).where(
            WorkItemEvent.work_item_id == wi.id, WorkItemEvent.action == "effect_rechecked"
        ).order_by(WorkItemEvent.id)))

    assert er.recheck_pending_work_items(db)["improved"] == 1
    assert wi.status == "pending" and len(history()) == 1
    stats = review()
    assert stats["kpis"]["on_time_rate_pct"] is None
    assert stats["kpis"]["effect_improved_rate_pct"] is None
    assert stats["kpis"]["effect_checked_count"] == stats["by_category"][0]["improved"] == 0
    assert tasks.list_task_items("all", "all", False, "", ctx["sup"], db)["summary"]["improved"] == 0

    transition("submitted", "op")
    # UTC 16:05 已是北京次日，验收日为 12 日。
    monkeypatch.setattr("app.services.task_actions.utcnow", lambda: datetime(2026, 12, 11, 16, 5))
    transition("verified", "sup")
    assert wi.effect_status == "pending_check" and "已无锁价失败" not in wi.current_metric_value
    assert "已无锁价失败" in history()[0].note
    day = "2026-12-12"
    for force in (False, True):
        assert er.recheck_pending_work_items(db, force=force)["skipped_same_day"] == 1
    assert review()["kpis"]["effect_checked_count"] == 0
    day = "2026-12-13"
    assert er.recheck_pending_work_items(db)["improved"] == 1
    assert er.has_verified_effect(wi) and wi.status == "verified"
    assert json.loads(wi.metrics_json)["extra"] == {"order_cnt": 4}
    assert er.recheck_pending_work_items(db)["checked"] == 0
    assert len(history()) == 2 and "验收后" in history()[1].note
    assert review()["kpis"]["effect_improved_rate_pct"] == 100
    assert review()["by_category"][0]["improved"] == 1


def test_old_verified_rows_need_evidence_and_valid_later_day(flow, monkeypatch):
    from app.routers import tasks
    from app.services import effect_recheck as er

    db, ctx = flow
    stamp = datetime(2026, 12, 11, 16, 30)
    wi = _add_item(db, ctx, source_category="unshipped_loss", status="verified", resolved_at=stamp,
                   effect_status="improved", baseline_metric_value="7 单",
                   metrics_json=json.dumps({"extra": {"shift_key": "morning"}}))
    _add_item(db, ctx, status="verified", resolved_at=None, effect_status="improved", sku="SYN-LEGACY")
    shift = {"run_day": "2026-12-12", "shift_key": "evening", "shift_label": "晚班",
             "void_shops": [{"shop_name": wi.shop_name, "pending_orders": 7}]}
    monkeypatch.setattr(er, "get_unshipped_snapshot", lambda: {"source_meta": {"status": "fresh"}})
    monkeypatch.setattr(er, "select_unshipped_shift", lambda _: shift)
    assert tasks.get_flow_review_stats(ctx["mgr"], db)["kpis"]["effect_checked_count"] == 0
    assert er.recheck_pending_work_items(db, force=True)["updated"] == 0
    shift["run_day"] = "2026-12-32"
    assert er.recheck_pending_work_items(db)["updated"] == 0
    shift["run_day"] = "2026-12-13"
    assert er.recheck_pending_work_items(db)["unchanged"] == 1
    stats = tasks.get_flow_review_stats(ctx["mgr"], db)["kpis"]
    assert stats["verified_count"] == 2 and stats["effect_checked_count"] == 1
    assert stats["effect_improved_rate_pct"] == 0
    assert er.recheck_pending_work_items(db)["checked"] == 0


def test_missing_a6_detail_is_not_evidence_of_clearance(flow, monkeypatch):
    from app.services import effect_recheck as er

    db, ctx = flow
    wi = _add_item(db, ctx, source_category="reprice_failed", sku="SYN-UNAVAILABLE",
                   status="verified", resolved_at=datetime(2026, 12, 11),
                   metrics_json=json.dumps({"ref_key": "shipped_reprice:syn"}))
    day = "2026-12-12"
    # Excel 未到时，解析器仍可读取 manifest，但失败明细是空列表。
    summary = {"workbook_summary": {"failed_manual_count": 3}, "items": {"failed": []}}
    monkeypatch.setattr(er, "get_shipped_loss_snapshot", lambda: {
        "source_meta": {"status": "fresh"},
        "payload": {"latest_date": day, "by_date": {day: summary}},
    })
    assert er.recheck_pending_work_items(db)["skipped_no_data"] == 1
    assert wi.effect_status == "pending_check" and not er.has_verified_effect(wi)


@pytest.mark.parametrize("shipment_day", [None, "2026-12-11", "2026-12-12"])
def test_loss_effect_uses_f01_shipping_day_and_net_negative_orders(flow, shipment_day):
    from app.models import LossOrderDetail, ShipmentDailyMetric
    from app.services.effect_recheck import has_verified_effect, recheck_pending_work_items

    db, ctx = flow
    wi = _add_item(db, ctx, source_category="loss_order", sku="SYN-SKU", status="verified",
                   resolved_at=datetime(2026, 12, 10, 2), baseline_metric_value="-¥20")
    shared = dict(country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
                  inventory_bucket="正常货盘", supervisor_name="SYN-SUP", operator_name="SYN-OP")

    def add(order, amount, *, shop=wi.shop_name, sku=wi.sku, profile="F01", day="2026-12-11"):
        db.add(LossOrderDetail(**shared, scope_profile=profile, shop_name=shop, sku=sku,
                               order_id=order, gross_profit_cny=amount, biz_date=day))

    add("SYN-A", 5)
    add("SYN-A", -18)
    add("SYN-B", 17)
    add("SYN-B", -5)
    add("SYN-C", -40, shop="SYN-OTHER")
    add("SYN-D", -40, sku="SYN-OTHER")
    add("SYN-E", -40, profile="O01")
    if shipment_day:
        db.add(ShipmentDailyMetric(**shared, scope_profile="F01", biz_date=shipment_day, week_label="W50",
                                   unit_name="SYN", shop_name=wi.shop_name))
        add("SYN-FUTURE", -50, day="2026-12-13")
    db.commit()
    recheck_pending_work_items(db)
    assert wi.effect_status == "improved" and has_verified_effect(wi)
    if shipment_day == "2026-12-12":
        assert wi.current_metric_value == "2026-12-12 无新增亏损单"
    else:
        assert wi.current_metric_value == "-¥13（1单）"
        assert json.loads(wi.metrics_json)["verified_effect_day"] == "2026-12-11"
