"""P2-03 新来源待办次日自动回验引擎与管理端接口全合成单测（零真实 PII）。"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(scope="module", autouse=True)
def _guard_env(tmp_path_factory):
    guard_dir = tmp_path_factory.mktemp("wb_m9_recheck_guard")
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(guard_dir / 'guard.db').as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def _make_db(db_path: Path):
    from app.database import build_engine, init_db
    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


def _seed_ctx(db):
    from app.models import Department, User, WorkBatch
    from app.security import hash_password

    pwd = hash_password("SynthPass123")
    dept = Department(dingtalk_dept_id=9100, name="合成一部", depth=0, dept_path="合成一部")
    db.add(dept)
    db.flush()
    mgr = User(login_name="经理甲", display_name="经理甲", role="manager", department_id=dept.id, password_hash=pwd)
    sup = User(login_name="主管甲", display_name="主管甲", role="supervisor", department_id=dept.id, password_hash=pwd)
    db.add_all([mgr, sup])
    db.flush()
    op = User(login_name="运营甲", display_name="运营甲", role="operator", department_id=dept.id, supervisor_id=sup.id, password_hash=pwd)
    db.add(op)
    db.flush()
    batch = WorkBatch(module_type="dashboard_dispatch", title="合成回验批次", batch_date="2026-12-10", status="executing", created_by=mgr.id)
    db.add(batch)
    db.flush()
    return {"mgr": mgr, "sup": sup, "op": op, "batch": batch}


def _add_pallet(db, sku: str, **kw):
    from app.models import SkuPalletRecord
    rec = SkuPalletRecord(**{
        "country": "TH", "platform": "Shopee", "shop_name": "SYN-SHOP-01", "sku": sku,
        "goods_tier": "纯小货", "warehouse_type": "海外仓", "inventory_bucket": "正常货盘",
        "plm_position": "平销款", "supervisor_name": "主管甲", "operator_name": "运营甲",
        "listing_days": 80, "stock_age_days": 70, "daily_sales": 0.1,
        "overseas_available_qty": 15, "unit_cost_cny": 10.0, "stock_value_cny": 150.0,
        "turnover_days": 150.0, "updated_at": datetime(2026, 12, 11, 0, 0, 0),
        **kw,
    })
    db.add(rec)
    return rec


def _add_item(db, ctx: dict[str, Any], **kw):
    from app.models import WorkItem
    # 默认建单时间：北京时间 2026-12-10 10:00（UTC 2026-12-10 02:00）
    wi = WorkItem(**{
        "batch_id": ctx["batch"].id, "item_type": "report_followup", "source_category": "pallet_accrual",
        "business_key": f"snap:test:{kw.get('sku', 'X')}:{kw.get('shop_name', 'S')}",
        "country": "TH", "platform": "Shopee", "shop_name": "SYN-SHOP-01", "sku": "",
        "title": "合成测试待办", "assignee_id": ctx["op"].id, "original_assignee_name": ctx["op"].display_name,
        "supervisor_id": ctx["sup"].id, "status": "pending",
        "baseline_metric_label": "月度计提金额", "baseline_metric_value": "¥100",
        "current_metric_value": "待次日回流", "effect_status": "pending_check",
        "effect_summary": "", "metrics_json": "{}", "created_at": datetime(2026, 12, 10, 2, 0, 0),
        **kw,
    })
    db.add(wi)
    db.flush()
    return wi


def test_pallet_accrual_outcomes_and_same_day_guard(tmp_path: Path):
    """验证 pallet_accrual：清零/退出 improved、升高 worsened、持平 unchanged、同日护栏、单次事件且不改 status。"""
    from app.models import WorkItemEvent
    from app.services.effect_recheck import recheck_pending_work_items

    eng, Sess = _make_db(tmp_path / "pallet.db")
    with Sess() as db:
        ctx = _seed_ctx(db)
        _add_pallet(db, "SYN-SKU-ZERO", daily_sales=1.0, overseas_available_qty=15, turnover_days=15.0)
        _add_pallet(db, "SYN-SKU-WORSE", daily_sales=0.1, overseas_available_qty=30, stock_value_cny=300.0, turnover_days=300.0)
        _add_pallet(db, "SYN-SKU-FLAT", daily_sales=0.1, overseas_available_qty=19, stock_value_cny=190.0, turnover_days=190.0)

        wi_zero = _add_item(db, ctx, sku="SYN-SKU-ZERO", status="in_progress", baseline_metric_value="¥120")
        wi_gone = _add_item(db, ctx, sku="SYN-SKU-GONE", status="verified", baseline_metric_value="¥200")
        wi_worse = _add_item(db, ctx, sku="SYN-SKU-WORSE", status="pending", baseline_metric_value="¥100")
        wi_flat = _add_item(db, ctx, sku="SYN-SKU-FLAT", status="submitted", baseline_metric_value="¥100.5")
        wi_same = _add_item(db, ctx, sku="SYN-SKU-TODAY", baseline_metric_value="¥300", created_at=datetime(2026, 12, 11, 1, 0, 0))
        db.commit()

        res = recheck_pending_work_items(db)
        db.commit()
        assert res == {"checked": 5, "updated": 4, "improved": 2, "unchanged": 1, "worsened": 1, "skipped_same_day": 1, "skipped_no_data": 0}
        assert wi_zero.effect_status == "improved" and "¥0" in wi_zero.current_metric_value
        assert wi_gone.effect_status == "improved" and "¥0" in wi_gone.current_metric_value
        assert wi_worse.effect_status == "worsened" and "¥210" in wi_worse.current_metric_value
        assert wi_flat.effect_status == "unchanged" and "¥100" in wi_flat.current_metric_value
        assert wi_same.effect_status == "pending_check"
        assert (wi_zero.status, wi_gone.status, wi_worse.status, wi_flat.status) == ("in_progress", "verified", "pending", "submitted")
        assert wi_zero.assignee_id == ctx["op"].id

        evts = list(db.scalars(select(WorkItemEvent).where(WorkItemEvent.action == "effect_rechecked")))
        assert {e.work_item_id for e in evts} == {wi_zero.id, wi_gone.id, wi_worse.id, wi_flat.id}

        # 再次 force=True：仅 wi_same 变更，已评估项不重复写事件也不误算 updated
        res2 = recheck_pending_work_items(db, force=True, actor_name="经理甲")
        db.commit()
        assert res2["checked"] == 3 and res2["updated"] == 1 and wi_same.effect_status == "improved"
        evts2 = list(db.scalars(select(WorkItemEvent).where(WorkItemEvent.action == "effect_rechecked")))
        assert len(evts2) == 5 and sum(1 for e in evts2 if e.work_item_id == wi_worse.id) == 1
    eng.dispose()


def test_reprice_failed_a6_and_s2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """验证 reprice_failed：A6 shipped_reprice 清零 vs 仍亏损；S2 bg 清零 vs 仍失败。"""
    from app.services import effect_recheck as er_mod

    monkeypatch.setattr(er_mod, "get_shipped_loss_snapshot", lambda: {
        "source_meta": {"key": "shipped_loss_daily", "status": "fresh", "data_as_of": "2026-12-11"},
        "payload": {"latest_date": "2026-12-11", "by_date": {"2026-12-11": {
            "items": {"failed": [{"shop_name": "SYN-SHOP-A6", "sku": "SYN-SKU-STILL", "order_cnt": 4, "recalc_profit_cny": -180.0}]}
        }}},
    })
    monkeypatch.setattr(er_mod, "get_big_goods_exec_snapshot", lambda: {
        "source_meta": {"key": "big_goods_exec", "status": "fresh", "data_as_of": "2026-12-11"},
        "payload": {"batch_date": "20261211", "data_as_of": "2026-12-11", "sku_summary": {}, "exception_rows": [
            {"sku": "SYN-BG-STILL", "site": "PH", "country": "菲律宾", "status": "failed"},
            {"sku": "SYN-BG-STILL", "site": "PH", "country": "菲律宾", "status": "not_entered"},
        ]},
    })

    eng, Sess = _make_db(tmp_path / "reprice.db")
    with Sess() as db:
        ctx = _seed_ctx(db)
        wi_a6_ok = _add_item(
            db, ctx, source_category="reprice_failed", shop_name="SYN-SHOP-A6", sku="SYN-SKU-FIXED",
            business_key="snap:shipped_reprice:2026-12-10:SYN-SHOP-A6:SYN-SKU-FIXED",
            baseline_metric_value="-¥95.00 / 2 单",
            metrics_json=json.dumps({"ref_key": "shipped_reprice:2026-12-10:SYN-SHOP-A6:SYN-SKU-FIXED", "extra": {"recalc_profit_cny": -95.0}}),
        )
        wi_a6_bad = _add_item(
            db, ctx, source_category="reprice_failed", shop_name="SYN-SHOP-A6", sku="SYN-SKU-STILL",
            business_key="snap:shipped_reprice:2026-12-10:SYN-SHOP-A6:SYN-SKU-STILL",
            baseline_metric_value="-¥100.00 / 2 单",
            metrics_json=json.dumps({"ref_key": "shipped_reprice:2026-12-10:SYN-SHOP-A6:SYN-SKU-STILL", "extra": {"recalc_profit_cny": -100.0}}),
        )
        wi_s2_ok = _add_item(
            db, ctx, source_category="reprice_failed", country="PH", sku="SYN-BG-FIXED",
            business_key="snap:bg:20261210:SYN-BG-FIXED:PH", baseline_metric_value="5 条（失败 3 / 未入库 2）",
            metrics_json=json.dumps({"ref_key": "bg:20261210:SYN-BG-FIXED:PH", "extra": {"failed_links": 3, "not_entered_links": 2}}),
        )
        wi_s2_less = _add_item(
            db, ctx, source_category="reprice_failed", country="PH", sku="SYN-BG-STILL",
            business_key="snap:bg:20261210:SYN-BG-STILL:PH", baseline_metric_value="5 条（失败 4 / 未入库 1）",
            metrics_json=json.dumps({"ref_key": "bg:20261210:SYN-BG-STILL:PH", "extra": {"failed_links": 4, "not_entered_links": 1}}),
        )
        db.commit()

        res = er_mod.recheck_pending_work_items(db)
        db.commit()
        assert res["checked"] == 4 and res["updated"] == 4
        assert wi_a6_ok.effect_status == "improved" and "已无锁价失败" in wi_a6_ok.effect_summary
        assert wi_a6_bad.effect_status == "worsened" and "180" in wi_a6_bad.current_metric_value
        assert wi_s2_ok.effect_status == "improved" and "清零" in wi_s2_ok.effect_summary
        assert wi_s2_less.effect_status == "improved" and "2 条" in wi_s2_less.current_metric_value
    eng.dispose()


def test_unshipped_loss_inventory_alert_and_legacy_sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """验证 unshipped_loss（次日清零/同日晚班积压增加/同班护栏）、inventory_alert(sku_panel) 与 loss_order。"""
    from app.models import LossOrderDetail, ShipmentDailyMetric
    from app.services import effect_recheck as er_mod

    monkeypatch.setattr(er_mod, "get_unshipped_snapshot", lambda: {
        "source_meta": {"key": "unshipped_automation", "status": "fresh", "data_as_of": "2026-12-11"},
        "payload": {"shifts": [{
            "run_day": "2026-12-11", "shift_key": "evening", "shift_label": "晚班17点", "total_orders": 50,
            "void_shops": [{"shop_name": "SYN-VOID-WORSE", "pending_orders": 18, "est_loss_cny": -600.0}],
            "exception_owners": [{"owner_name": "运营甲", "problem_type": "缺货待调拨", "pending_orders": 3}],
        }]},
    })

    eng, Sess = _make_db(tmp_path / "unshipped_inv.db")
    with Sess() as db:
        ctx = _seed_ctx(db)
        _add_pallet(db, "SYN-PANEL-01", daily_sales=2.0, overseas_available_qty=130, stock_value_cny=1300.0, turnover_days=65.0)
        db.add(ShipmentDailyMetric(
            scope_profile="F01", biz_date="2026-12-11", week_label="2026-W50", country="TH", platform="Shopee",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", unit_name="合成一部",
            supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SHOP-LOSS",
            order_cnt=5, shipped_qty=5, revenue_cny=500.0, gross_profit_cny=80.0,
        ))
        db.add(LossOrderDetail(
            scope_profile="F01", biz_date="2026-12-11", order_id="SYN-ORD-OTHER", country="TH", platform="Shopee",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘", shop_name="SYN-SHOP-OTHER",
            supervisor_name="主管甲", operator_name="运营甲", sku="SYN-SKU-OTHER", gross_profit_cny=-15.0,
        ))

        wi_void_ok = _add_item(
            db, ctx, source_category="unshipped_loss", shop_name="SYN-VOID-CLEARED",
            business_key="snap:unshipped:void:2026-12-10:SYN-VOID-CLEARED", baseline_metric_value="10 单 / -¥400",
            metrics_json=json.dumps({"ref_key": "unshipped:void:2026-12-10:SYN-VOID-CLEARED", "extra": {"pending_orders": 10}}),
        )
        wi_void_worse = _add_item(
            db, ctx, source_category="unshipped_loss", shop_name="SYN-VOID-WORSE",
            business_key="snap:unshipped:void:2026-12-11:SYN-VOID-WORSE", baseline_metric_value="10 单 / -¥350",
            metrics_json=json.dumps({"ref_key": "unshipped:void:2026-12-11:SYN-VOID-WORSE", "extra": {"pending_orders": 10, "shift_key": "morning"}}),
            created_at=datetime(2026, 12, 11, 6, 0, 0),
        )
        wi_void_same = _add_item(
            db, ctx, source_category="unshipped_loss", shop_name="SYN-VOID-SAME",
            business_key="snap:unshipped:void:2026-12-11:SYN-VOID-SAME", baseline_metric_value="5 单",
            metrics_json=json.dumps({"ref_key": "unshipped:void:2026-12-11:SYN-VOID-SAME", "extra": {"pending_orders": 5, "shift_key": "evening"}}),
            created_at=datetime(2026, 12, 11, 9, 0, 0),
        )
        wi_exc = _add_item(
            db, ctx, source_category="unshipped_loss", shop_name="",
            business_key="snap:unshipped:exc:2026-12-10:运营甲:缺货待调拨", baseline_metric_value="8 单",
            metrics_json=json.dumps({"ref_key": "unshipped:exc:2026-12-10:运营甲:缺货待调拨", "extra": {"kind": "exception", "owner_name": "运营甲", "problem_type": "缺货待调拨", "pending_orders": 8}}),
        )
        wi_panel = _add_item(
            db, ctx, source_category="inventory_alert", sku="SYN-PANEL-01",
            business_key="snap:sku_panel:2026-12-10:G1:SYN-PANEL-01:TH",
            baseline_metric_label="30日死库前利润率 / 在库周转 / 货值", baseline_metric_value="2.5% / 120天 / ¥2,600",
            metrics_json=json.dumps({"ref_key": "sku_panel:2026-12-10:G1:SYN-PANEL-01:TH", "extra": {"latestTurnover": 120.0, "latestVal": 2600.0}}),
        )
        wi_loss = _add_item(
            db, ctx, source_category="loss_order", shop_name="SYN-SHOP-LOSS", sku="SYN-SKU-L0",
            business_key="dash:loss:SYN-SHOP-LOSS:SYN-SKU-L0", baseline_metric_label="单笔毛利", baseline_metric_value="¥-42.5",
        )
        db.commit()

        res = er_mod.recheck_pending_work_items(db)
        db.commit()
        assert res == {"checked": 6, "updated": 5, "improved": 4, "unchanged": 0, "worsened": 1, "skipped_same_day": 1, "skipped_no_data": 0}
        assert wi_void_ok.effect_status == "improved" and "已清零" in wi_void_ok.effect_summary
        assert wi_void_worse.effect_status == "worsened" and "18 单" in wi_void_worse.current_metric_value
        assert wi_void_same.effect_status == "pending_check"
        assert wi_exc.effect_status == "improved" and "3 单" in wi_exc.current_metric_value
        assert wi_panel.effect_status == "improved" and "65天" in wi_panel.current_metric_value
        assert wi_loss.effect_status == "improved" and "无新增亏损单" in wi_loss.current_metric_value
    eng.dispose()


def test_admin_endpoint_rbac_audit_hermes_hook_and_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """验证管理端接口权限/审计、空表防误判、hermes_sync 非致命挂钩与文件行数护栏。"""
    from app.database import get_db
    from app.models import AuditEvent
    from app.routers import admin, auth
    from app.services import effect_recheck as er_mod, hermes_sync as hs_mod
    from hermes_sync_fixtures import build_synthetic_bundle, seed_protected_org_and_workflow

    # 1) 空表不误判 improved -> skipped_no_data
    eng0, Sess0 = _make_db(tmp_path / "empty_nodata.db")
    with Sess0() as db:
        ctx0 = _seed_ctx(db)
        wi0 = _add_item(db, ctx0, sku="SYN-EMPTY-SKU", baseline_metric_value="¥100")
        db.commit()
        r0 = er_mod.recheck_pending_work_items(db)
        assert r0["skipped_no_data"] == 1 and r0["updated"] == 0 and wi0.effect_status == "pending_check"
    eng0.dispose()

    # 2) POST /api/admin/tasks/recheck-effects：运营/主管 403，经理 200 + 写审计
    eng, Sess = _make_db(tmp_path / "admin_api.db")
    with Sess() as db:
        ctx = _seed_ctx(db)
        _add_pallet(db, "SYN-API-SKU", daily_sales=2.0, overseas_available_qty=10, stock_value_cny=100.0, turnover_days=5.0)
        _add_item(db, ctx, sku="SYN-API-SKU", baseline_metric_value="¥150")
        db.commit()

    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(admin.router)

    def _override():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as client:
        assert client.post("/api/auth/login", json={"login_name": "运营甲", "password": "SynthPass123"}).status_code == 200
        assert client.post("/api/admin/tasks/recheck-effects", json={"force": False}).status_code == 403
        assert client.post("/api/auth/login", json={"login_name": "主管甲", "password": "SynthPass123"}).status_code == 200
        assert client.post("/api/admin/tasks/recheck-effects", json={"force": False}).status_code == 403
        assert client.post("/api/auth/login", json={"login_name": "经理甲", "password": "SynthPass123"}).status_code == 200
        resp = client.post("/api/admin/tasks/recheck-effects", json={"force": False})
        assert resp.status_code == 200 and resp.json()["ok"] is True and resp.json()["improved"] == 1

    with Sess() as db:
        ev = db.scalar(select(AuditEvent).where(AuditEvent.action == "tasks_effect_recheck").order_by(AuditEvent.id.desc()))
        assert ev is not None and ev.actor_name == "经理甲" and json.loads(ev.detail_json)["improved"] == 1
    eng.dispose()

    # 3) hermes_sync 成功后返回 effect_recheck，且回验异常时非致命不影响导入成功
    eng_s, Sess_s = _make_db(tmp_path / "sync_hook.db")
    bundle_p, benchmarks = build_synthetic_bundle(tmp_path / "hook_bundle.jsonl.gz")
    bench_p = tmp_path / "hook_bench.json"
    bench_p.write_text(json.dumps({"days": benchmarks}), encoding="utf-8")
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(tmp_path / "backups"))
    with Sess_s() as db:
        seed_protected_org_and_workflow(db)
        res_ok = hs_mod.import_bundle(db, bundle_p, benchmark_path=bench_p)
        assert res_ok["ok"] is True and "effect_recheck" in res_ok and res_ok["effect_recheck"]["updated"] == 0
        monkeypatch.setattr(hs_mod, "recheck_pending_work_items", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
        res_nonfatal = hs_mod.import_bundle(db, bundle_p, benchmark_path=bench_p)
        assert res_nonfatal["ok"] is True and res_nonfatal["effect_recheck"] == {}
    eng_s.dispose()

    # 4) 行数护栏断言
    root = Path(__file__).resolve().parents[1]
    assert len((root / "app" / "routers" / "admin.py").read_text(encoding="utf-8").splitlines()) < 800
    assert len((root / "app" / "services" / "effect_recheck.py").read_text(encoding="utf-8").splitlines()) < 450
    assert len((root / "tests" / "test_effect_recheck.py").read_text(encoding="utf-8").splitlines()) < 400
