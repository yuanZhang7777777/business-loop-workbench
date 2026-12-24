"""派单、换批、撤销和插件回验的跨入口回归，全合成数据。"""
import json
import multiprocessing
from datetime import datetime

import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from test_admin_ops import _auth_headers
from test_effect_recheck import _add_item, _add_pallet
from test_pilot_effects import ledger
from test_pilot_hardening import pilot
from test_todo_upgrades import env


def _loss(db, **changes):
    from app.models import LossOrderDetail

    row = LossOrderDetail(**{
        "biz_date": "2026-12-10", "order_id": "SYN-A", "country": "TH", "platform": "Shopee",
        "shop_name": "SYN-SHOP", "sku": "SYN-SKU", "operator_name": "运营甲", "supervisor_name": "主管甲",
        "goods_tier": "纯小货", "inventory_bucket": "正常货盘", **changes,
    })
    db.add(row)
    db.commit()
    return row


def _personal_loss(db, ctx, row, *, legacy=False):
    from app.models import WorkItem
    from app.routers.dashboard import BatchDispatchRequest, dispatch_from_dashboard

    target = dict(assignee_name=row.operator_name, title="合成订单复核", source_category="loss_order",
                  shop_name=row.shop_name, sku=row.sku, country=row.country, platform=row.platform,
                  loss_order_id=row.id, data_page="loss.shipped", highlight_key=row.order_id)
    result = dispatch_from_dashboard(BatchDispatchRequest(targets=[target]), ctx["op"], db)
    item = db.get(WorkItem, result["item_ids"][0])
    if legacy:
        metrics = json.loads(item.metrics_json)
        metrics.pop("_record_identity")
        item.metrics_json = json.dumps(metrics)
        db.commit()
    return item


@pytest.mark.parametrize("change", [
    {"operator_name": "运营乙", "order_id": "SYN-B"}, {"operator_name": "运营乙"},
    {"order_id": "SYN-B"}, {"scope_profile": "OTHER"}, {"country": "PH"}, {"platform": "Other"},
    {"shop_name": "SYN-OTHER"}, {"sku": "SYN-OTHER"}, {},
])
def test_c03_legacy_undo_validates_link_already_reused_before_close(ledger, change):
    from app.services.task_actions import single_action

    db, ctx = ledger
    row = _loss(db)
    item = _personal_loss(db, ctx, row, legacy=True)
    for field, value in change.items():
        setattr(row, field, value)
    db.commit()
    assert row.dispatched_item_id == item.id
    single_action(db, ctx["op"], item.id, "quick_done")
    db.refresh(row)
    assert row.dispatched_item_id is None
    single_action(db, ctx["op"], item.id, "undo")
    db.refresh(row)
    assert row.dispatched_item_id == (None if change else item.id)


@pytest.mark.parametrize("legacy", [True, False])
def test_c03_sync_rebinds_only_one_original_order_and_owner(ledger, legacy):
    from app.services.hermes_sync_mappers import backfill_dispatched_item_ids
    from app.services.task_actions import single_action

    db, ctx = ledger
    row = _loss(db)
    item = _personal_loss(db, ctx, row, legacy=legacy)
    row.dispatched_item_id = None
    row.order_id, row.operator_name = "SYN-B", "运营乙"
    same_owner = _loss(db, order_id="SYN-B")
    same_order = _loss(db, operator_name="运营乙")
    original = _loss(db)
    backfill_dispatched_item_ids(db)
    db.expire_all()
    assert [r.dispatched_item_id for r in (row, same_owner, same_order, original)] == [None, None, None, item.id]
    single_action(db, ctx["op"], item.id, "quick_done")
    single_action(db, ctx["op"], item.id, "undo")
    db.expire_all()
    assert [r.dispatched_item_id for r in (row, same_owner, same_order, original)] == [None, None, None, item.id]


@pytest.mark.parametrize("missing_order", [True, False])
def test_c03_uncertain_order_never_backfilled_or_restored(ledger, missing_order):
    from app.services.hermes_sync_mappers import backfill_dispatched_item_ids
    from app.services.task_actions import single_action

    db, ctx = ledger
    row = _loss(db)
    item = _personal_loss(db, ctx, row, legacy=True)
    if missing_order:
        item.metrics_json = "{}"
        db.commit()
    else:
        _loss(db)
    single_action(db, ctx["op"], item.id, "quick_done")
    single_action(db, ctx["op"], item.id, "undo")
    db.refresh(row)
    restored = row.dispatched_item_id
    backfill_dispatched_item_ids(db)
    db.refresh(row)
    assert (restored, row.dispatched_item_id) == (None, None)


def test_c03_pallet_backfill_respects_owner_shop_and_uniqueness(ledger):
    from app.services.hermes_sync_mappers import backfill_dispatched_item_ids

    db, ctx = ledger
    item = _add_item(db, ctx, sku="SYN-SKU")
    original = _add_pallet(db, item.sku)
    other = _add_pallet(db, item.sku, operator_name="运营乙")
    shop = _add_pallet(db, item.sku, shop_name="SYN-OTHER")
    db.commit()
    snapshot = original.updated_at
    backfill_dispatched_item_ids(db)
    db.expire_all()
    assert [r.dispatched_item_id for r in (original, other, shop)] == [item.id, None, None]
    assert original.updated_at == snapshot
    original.dispatched_item_id = None
    duplicate = _add_pallet(db, item.sku)
    db.commit()
    backfill_dispatched_item_ids(db)
    db.expire_all()
    assert original.dispatched_item_id is duplicate.dispatched_item_id is None


@pytest.mark.parametrize("attempt", ["missing", "rejected", "dry_run", "committed"])
def test_n02_only_committed_replacement_blocks_undo(ledger, tmp_path, monkeypatch, attempt):
    from app.models import LossOrderDetail, SystemSetting
    from app.services import hermes_sync as sync
    from app.services.task_actions import single_action
    from hermes_sync_fixtures import build_synthetic_bundle

    db, ctx = ledger
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(tmp_path / "backup"))
    monkeypatch.setenv("HERMES_RECONCILE_BENCHMARK_PATH", str(tmp_path / "unused.json"))
    fixed_time = sync.bj_now()
    monkeypatch.setattr(sync, "bj_now", lambda: fixed_time)
    bundle, _ = build_synthetic_bundle(tmp_path / "ok.jsonl.gz")
    sync.import_bundle(db, bundle)
    initial = json.loads(db.get(SystemSetting, "warehouse_sync_status").value_json)
    row = db.scalar(select(LossOrderDetail))
    item = _personal_loss(db, ctx, row)
    single_action(db, ctx["op"], item.id, "quick_done")
    if attempt == "missing":
        with pytest.raises(sync.BundleNotFoundError):
            sync.import_bundle(db, tmp_path / "missing.jsonl.gz")
    elif attempt == "rejected":
        bad, _ = build_synthetic_bundle(tmp_path / "bad.jsonl.gz", tamper_snapshot_delta=5)
        with pytest.raises(sync.ReconciliationFailedError):
            sync.import_bundle(db, bad)
    else:
        sync.import_bundle(db, bundle, dry_run=attempt == "dry_run")
    status = json.loads(db.get(SystemSetting, "warehouse_sync_status").value_json)
    assert bool(status["last_error"]) == (attempt in ("missing", "rejected"))
    assert status["synced_at"] == initial["synced_at"] and status["bundle_sha256"] == initial["bundle_sha256"]
    assert (status["import_id"] != initial["import_id"]) == (attempt == "committed")
    single_action(db, ctx["op"], item.id, "undo")
    db.expire_all()
    current = db.scalar(select(LossOrderDetail))
    assert current.order_id == "SYN-ORD-0001"
    assert current.dispatched_item_id == (None if attempt == "committed" else item.id)


@pytest.mark.parametrize("has_legacy_batch", [False, True])
def test_n02_rejection_keeps_pre_upgrade_batch(ledger, tmp_path, has_legacy_batch):
    from app.models import SystemSetting
    from app.services.hermes_sync import BundleNotFoundError, import_bundle
    from app.services.task_actions import single_action

    db, ctx = ledger
    if has_legacy_batch:
        status = {"mode": "warehouse", "synced_at": "2026-12-10T10:00:00+08:00", "bundle_sha256": "SYN"}
        db.add(SystemSetting(key="warehouse_sync_status", value_json=json.dumps(status)))
    row = _loss(db)
    item = _personal_loss(db, ctx, row, legacy=True)
    single_action(db, ctx["op"], item.id, "quick_done")
    with pytest.raises(BundleNotFoundError):
        import_bundle(db, tmp_path / "missing.jsonl.gz")
    single_action(db, ctx["op"], item.id, "undo")
    db.refresh(row)
    assert row.dispatched_item_id == item.id


def _reject_missing_bundle(url, path, old_id, explicit_read, writing):
    from app.database import build_engine
    from app.models import SystemSetting
    from app.services import hermes_sync as sync

    engine = build_engine(url)

    @event.listens_for(engine, "before_cursor_execute")
    def signal_write(conn, cursor, statement, params, context, many):
        if statement.startswith(("BEGIN IMMEDIATE", "UPDATE ", "INSERT ")):
            writing.set()

    with Session(engine, autoflush=False) as db:
        assert db.connection().exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        if explicit_read:
            db.connection().exec_driver_sql("BEGIN DEFERRED")
        cached = db.get(SystemSetting, sync.WAREHOUSE_SYNC_SETTING_KEY)
        assert json.loads(cached.value_json)["import_id"] == old_id
        with pytest.raises(sync.BundleNotFoundError):
            sync.import_bundle(db, path)
    engine.dispose()


@pytest.mark.parametrize("explicit_read", [False, True])
def test_n02_concurrent_rejection_never_rewinds_successful_import(ledger, tmp_path, monkeypatch, explicit_read):
    from app.models import AuditEvent, LossOrderDetail, SystemSetting
    from app.services import hermes_sync as sync
    from app.services.task_actions import single_action
    from hermes_sync_fixtures import build_synthetic_bundle

    db, ctx = ledger
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(tmp_path / "backup"))
    monkeypatch.setenv("HERMES_RECONCILE_BENCHMARK_PATH", str(tmp_path / "unused.json"))
    fixed_time = sync.bj_now()
    monkeypatch.setattr(sync, "bj_now", lambda: fixed_time)
    bundle, _ = build_synthetic_bundle(tmp_path / "ok.jsonl.gz")
    sync.import_bundle(db, bundle)
    key = sync.WAREHOUSE_SYNC_SETTING_KEY
    old_id = json.loads(db.get(SystemSetting, key).value_json)["import_id"]
    item = _personal_loss(db, ctx, db.scalar(select(LossOrderDetail)))
    single_action(db, ctx["op"], item.id, "quick_done")

    spawn = multiprocessing.get_context("spawn")
    writing = spawn.Event()
    worker = spawn.Process(target=_reject_missing_bundle, args=(
        str(db.get_bind().url), tmp_path / "missing.jsonl.gz", old_id, explicit_read, writing))
    new_id = None

    @event.listens_for(db, "before_commit", once=True)
    def overlap(session):
        nonlocal new_id
        new_id = json.loads(session.get(SystemSetting, key).value_json)["import_id"]
        # 成功重导持有写锁，等独立进程尝试写入才提交，确定性覆盖拒收读到旧快照的窗口。
        worker.start()
        assert writing.wait(20)

    try:
        sync.import_bundle(db, bundle)
        worker.join(20)
        assert worker.exitcode == 0
    finally:
        if worker.is_alive():
            worker.terminate()
            worker.join()
    db.expire_all()
    status = json.loads(db.get(SystemSetting, key).value_json)
    single_action(db, ctx["op"], item.id, "undo")
    assert new_id and new_id != old_id
    assert (status["import_id"], db.scalar(select(LossOrderDetail.dispatched_item_id))) == (new_id, None)
    assert "missing.jsonl.gz" in status["last_error"]
    assert db.scalar(select(AuditEvent.id).where(AuditEvent.action == "warehouse_bundle_import_rejected"))


def _panel(seller):
    return dict(title="合成周转", assignee_name="合成运营甲", source_category="inventory_alert",
                data_page="pallet.panel_trend", sku="SYN-ALIAS", country="TH",
                baseline_metric_label="在库周转", baseline_metric_value="110天",
                extra={"seller": seller, "latestTurnover": 110})


@pytest.mark.parametrize("source", ["page", "spaced_page", "tab", "ref"])
def test_n01_operator_panel_scope_checked_before_dispatch(pilot, source):
    from app.models import WorkItem

    sessions, client, _, _ = pilot
    _auth_headers(client, "syn_op1")
    target = _panel("合成运营乙")
    if source != "page":
        target["data_page"] = " pallet.panel_trend　" if source == "spaced_page" else ""
    if source == "ref":
        target["ref_key"] = " sku_panel:SYN "
    tab = " pallet.panel_trend " if source == "tab" else "dashboard"
    result = client.post("/api/dashboard/dispatch", json={"source_tab": tab, "targets": [target]})
    assert result.status_code == 403
    with sessions() as db:
        assert db.scalar(select(WorkItem.id).where(WorkItem.sku == "SYN-ALIAS")) is None


@pytest.mark.parametrize("frozen", [False, True])
def test_n01_untrusted_seller_never_selects_another_operators_metrics(ledger, frozen):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    _add_pallet(db, "SYN-ALIAS", turnover_days=60)
    _add_pallet(db, "SYN-ALIAS", turnover_days=180, operator_name="运营乙")
    metrics = {"data_page": "pallet.panel_trend", "extra": {"seller": "运营乙", "latestTurnover": 110}}
    if frozen:
        metrics["_panel_owner"] = "运营甲"
    item = _add_item(db, ctx, sku="SYN-ALIAS", source_category="inventory_alert", metrics_json=json.dumps(metrics))
    db.commit()
    recheck_pending_work_items(db)
    assert (item.effect_status, item.current_metric_value) == (
        ("improved", "周转 60天") if frozen else ("pending_check", "待次日回流"))


def test_n01_handed_over_legacy_panel_cannot_use_former_assignee(ledger):
    from app.services.effect_recheck import recheck_pending_work_items

    db, ctx = ledger
    _add_pallet(db, "SYN-ALIAS", turnover_days=60)
    item = _add_item(db, ctx, sku="SYN-ALIAS", source_category="inventory_alert", assignee_id=ctx["sup"].id,
                     metrics_json=json.dumps({"data_page": "pallet.panel_trend", "extra": {"latestTurnover": 110}}))
    db.commit()
    recheck_pending_work_items(db)
    assert item.effect_status == "pending_check"


def test_c07_n01_exact_alias_wins_and_client_cannot_override_freeze(pilot):
    from app.models import UserAlias, WorkItem
    from app.services.effect_recheck import recheck_pending_work_items

    sessions, client, ids, _ = pilot
    alias = "合成运营甲(TH)"
    with sessions() as db:
        db.add(UserAlias(alias=alias, user_id=ids["op2"]))
        _add_pallet(db, "SYN-ALIAS", operator_name="合成运营甲", turnover_days=60)
        _add_pallet(db, "SYN-ALIAS", operator_name="合成运营乙", turnover_days=180)
        db.commit()
    target = _panel(alias)
    target["assignee_name"] = alias
    forged = {"_panel_owner": "合成运营甲"}
    target.update(metrics=forged, **forged)
    target["extra"].update(forged)
    _auth_headers(client, "syn_mgr")
    result = client.post("/api/dashboard/dispatch", json={"targets": [target], "metrics": forged})
    assert result.status_code == 200
    with sessions() as db:
        item = db.get(WorkItem, result.json()["item_ids"][0])
        assert item.assignee_id == ids["op2"]
        assert json.loads(item.metrics_json)["_panel_owner"] == "合成运营乙"
        item.created_at = datetime(2026, 12, 10)
        db.commit()
        recheck_pending_work_items(db)
        assert (item.effect_status, item.current_metric_value) == ("worsened", "周转 180天")
