"""清仓原表、真数与演示隔离。只用合成记录。"""
from datetime import datetime, timezone, timedelta
import json

import pytest
from sqlalchemy import select

from test_effect_recheck import _make_db, _seed_ctx, _add_item, _add_pallet


@pytest.fixture()
def context(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'suite.db').as_posix()}")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    from app.config import settings
    monkeypatch.setattr("app.config.settings", __import__("dataclasses").replace(
        settings, clearance_ledger_path=tmp_path / "ledger.json"))
    engine, sessions = _make_db(tmp_path / "guard.db")
    with sessions() as db:
        ctx = _seed_ctx(db)
        yield db, ctx, tmp_path / "ledger.json"
    engine.dispose()


def test_snapshot_and_filters(context):
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_clearance
    from app.services.clearance_ledger import build_snapshot, COLUMNS
    from app.models import ClearanceLedgerEntry
    db, ctx, path = context
    _add_pallet(db, "SYN-VISIBLE", operator_name=ctx["op"].display_name)
    _add_pallet(db, "SYN-OTHER", operator_name="OTHER")
    db.add(ClearanceLedgerEntry(sku="DEMO", country="泰国", entry_date="2025-10-01"))
    db.commit()

    def query(role="op", page=1, term="", status="all"):
        return dashboard_clearance(DashboardFilters(), status, term, ctx[role], db, ledger_page=page)["ledger"]

    missing = query()
    assert missing["state"] == "missing" and not missing["items"]
    assert "SYN_CLEARANCE_NODE" in missing["dingtalk_sheet_url"]
    rows = [[""]*11, list(COLUMNS), [""]*11] + [
        ["2026/12/1", sku, country, "清仓款", "Shopee", status, "合成", "SYN", "", "", ""]
        for sku, country, status in [("SYN-VISIBLE", "泰国", "启用")]*9 + [
            ("SYN-OTHER", "泰国", "停用"), ("SYN-VISIBLE", "越南", "启用"), ("", "泰国", "启用")]]
    snap = build_snapshot(rows, datetime.now(timezone.utc))
    path.write_text(json.dumps(snap), encoding="utf8")
    page = query()
    assert page["state"] == "ready" and page["total"] == page["matched"] == 9
    assert len(page["items"]) == 8 and len(query(page=2)["items"]) == 1
    assert page["items"][0]["entry_date"] == "2026-12-01"
    assert query(status="停用")["matched"] == 0 and query(term="OTHER")["matched"] == 0
    assert query("mgr", status="停用")["matched"] == 1
    assert query("mgr")["total"] == 10
    assert query("mgr", term="OTHER")["items"][0]["sku"] == "SYN-OTHER"
    path.write_text(json.dumps(build_snapshot(rows, datetime.now(timezone.utc)-timedelta(days=3))), encoding="utf8")
    assert query()["state"] == "stale"
    path.write_text("{}", encoding="utf8")
    assert query()["state"] == "invalid" and not query()["items"]
    rows[1][2] = "未知"
    with pytest.raises(ValueError):
        build_snapshot(rows, datetime.now(timezone.utc))


def test_warehouse_excludes_demo_tasks_without_deleting(context):
    from app.models import WorkBatch, WorkItem, ExtensionRequest, SystemSetting, utcnow
    from app.routers.tasks import get_flow_review_stats, get_floating_todo_summary
    from app.services.task_closure import lock_work_item
    db, ctx, _ = context
    batch = WorkBatch(module_type="dashboard_dispatch", batch_date="2026-12-01",
                      title="2026-12-01 全量经营看板异常流转批次", created_by=ctx["mgr"].id)
    db.add(batch)
    db.flush()
    demo = _add_item(db, ctx, batch_id=batch.id, business_key="flow:loss_order:SYN:X:1")
    live = _add_item(db, ctx, business_key="flow:loss_order:SYN:Y:2")
    db.add(ExtensionRequest(work_item_id=demo.id, applicant_id=ctx["op"].id,
                            approver_id=ctx["sup"].id, new_deadline_at=utcnow(), reason="SYN", status="pending"))
    db.add(SystemSetting(key="warehouse_sync_status", value_json=json.dumps({"mode": "warehouse"})))
    db.commit()
    demo_id, live_id = demo.id, live.id
    db.expunge_all()
    from app.models import User
    manager = db.scalar(select(User).where(User.role == "manager"))
    review = get_flow_review_stats(manager, db)
    assert review["kpis"]["total"] == 1 and review["extensions"] == []
    assert [w["id"] for w in get_floating_todo_summary(manager, db)["open_tasks"]] == [live_id]
    assert lock_work_item(db, demo_id) is None and lock_work_item(db, live_id) is not None
    assert db.connection().exec_driver_sql("select count(*) from work_items").scalar() == 2


def test_meta_matches_dashboard(context):
    from app.query_filters import DashboardFilters
    from app.routers.dashboard import dashboard_meta, dashboard_overview
    db, ctx, _ = context
    for user in (ctx["mgr"], ctx["op"]):
        meta = dashboard_meta(user, db)
        overview = dashboard_overview(DashboardFilters(), user, db)
        assert meta == {k: overview[k] for k in ("biz_date", "filter_options", "data_freshness")}


def test_empty_production_never_creates_demo_accounts_or_ready_status(context, monkeypatch):
    from app import config, seed_loader
    from app.query_filters import build_data_freshness
    from app.models import User
    _, _, path = context
    monkeypatch.setenv("DEV_QUICK_LOGIN", "false")
    monkeypatch.delenv("INITIAL_SEED_PASSWORD", raising=False)
    monkeypatch.setattr(seed_loader, "SEED_REF_DIR", path.parent)
    engine, sessions = _make_db(path.parent / "uninitialized.db")
    with sessions() as db:
        assert not build_data_freshness(db, "")["ready"]
        for name in ("INITIAL_SEED_PASSWORD", "组织快照"):
            monkeypatch.setattr(seed_loader, "settings", config.load_settings())
            with pytest.raises(RuntimeError, match=name):
                seed_loader.seed_if_empty(db)
            assert db.scalar(select(User)) is None
            monkeypatch.setenv("INITIAL_SEED_PASSWORD", "SyntheticTestOnly123")
    engine.dispose()


def test_action_sheet_uses_verified_node_only_for_known_legacy_document(monkeypatch):
    from app.services import hermes_automation_hub as hub
    source = {"payload": {"workbook_url": ""}}
    monkeypatch.setattr(hub, "_load_source", lambda *a, **kw: source)
    url = "https://alidocs.dingtalk.com/spreadsheetv2/SYN_ACTION_ENTRY/edit?docKey=SYN_ACTION_DOC&dentryKey=SYN_ACTION_ENTRY"
    source["payload"]["workbook_url"] = url
    result = hub.get_big_goods_20d_snapshot()
    assert result["payload"]["workbook_url"].endswith("/i/nodes/SYN_ACTION_NODE")
    assert source["payload"]["workbook_url"] == url
    source["payload"]["workbook_url"] = url.replace("SYN_ACTION_DOC", "SYN")
    assert hub.get_big_goods_20d_snapshot() == source


def test_failed_refresh_preserves_previous_snapshot(tmp_path, monkeypatch):
    import csv
    import runpy
    from pathlib import Path
    from app.services.clearance_ledger import COLUMNS, SHEET_ID
    tool = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/tools/refresh_clearance_ledger.py"))
    target = tmp_path / "ledger.json"
    sizes = iter([4, 4, 4, 5])

    def sheet(directory, command, *args):
        if command == "info":
            end = next(sizes)
            return dict(success=True, id=SHEET_ID, name="淘汰清仓台账", visibility="visible",
                        nonEmptyRange=dict(lastRow=end, range=f"A1:K{end}"))
        with (directory / args[-1]).open("w", encoding="utf8", newline="") as f:
            csv.writer(f).writerows([[""]*11, list(COLUMNS), [""]*11,
                                     ["", "SYN", "泰国", "", "", "启用", "", "", "", "private", ""]])

    monkeypatch.setitem(tool["refresh"].__globals__, "_sheet", sheet)
    tool["refresh"](target)
    previous = target.read_bytes()
    assert b"SYN" in previous and b"private" not in previous
    with pytest.raises(ValueError, match="范围发生变化"):
        tool["refresh"](target)
    assert target.read_bytes() == previous
