"""M5 Stage 2 入库、旧库迁移、非破坏性、层 2 对账回滚、主管自锁与 Admin 安全门禁全量单测。"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import sessionmaker

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from hermes_sync_fixtures import (
    build_synthetic_bundle,
    seed_protected_org_and_workflow,
    snapshot_protected_tables,
)


@pytest.fixture(scope="module", autouse=True)
def _guard_sync_test_env(tmp_path_factory):
    """确保导入 app.* 之前先锁定隔离的临时数据库与测试开关，绝不触碰生产 workbench.db。"""
    guard_dir = tmp_path_factory.mktemp("wb_m5_sync_guard")
    default_db = guard_dir / "guard.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{default_db.as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def _make_session(db_path: Path):
    from app.database import build_engine, init_db

    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


def _login(client: TestClient, login_name: str) -> dict:
    r = client.post("/api/auth/login", json={"login_name": login_name, "password": "SynthPass123"})
    assert r.status_code == 200, r.text
    return r.json()["user"]


def test_public_freshness_separates_import_and_upstream(tmp_path):
    from app.models import OrderDailyMetric, SystemSetting, UpstreamHealth
    from app.query_filters import build_data_freshness
    from app.services.cockpit_common import _resolve_data_mode

    engine, sessions = _make_session(tmp_path / "freshness.db")
    with sessions() as db:
        assert _resolve_data_mode(db, OrderDailyMetric) == "unknown"
        for mode, expected in (("synthetic", "synthetic"), ("warehouse", "unknown")):
            db.add(OrderDailyMetric(biz_date="2026-12-15", platform="demo", country="TH",
                                    shop_name=f"SYN-{mode}", data_origin=mode))
            db.flush()
            assert _resolve_data_mode(db, OrderDailyMetric) == expected
        db.add(UpstreamHealth(source_key="optional", source_name="demo", status="degraded"))
        setting = SystemSetting(key="warehouse_sync_status", value_json='{"mode":"warehouse","synced_at":"invalid"}')
        db.add(setting)
        db.flush()
        info = build_data_freshness(db, "2026-12-15")
        assert info["warehouse_imported_at"] is None
        assert info["ready"] and info["noncritical_issue_count"] == 1
        setting.value_json = json.dumps({"mode": "warehouse", "synced_at": "2026-12-16T10:15:00+08:00",
                                         "bundle_file_name": "private-test.json"})
        info = build_data_freshness(db, "2026-12-15")
        assert info["warehouse_imported_at"] == "2026-12-16T10:15:00+08:00"
        assert "private-test" not in json.dumps(info)
    engine.dispose()


def test_legacy_m4_db_migration_and_warehouse_seed_guard(tmp_path: Path):
    """M4 形态旧库迁移：补 unit_cost_cny / marketing_fee_cny（一次性回填 = ad_fee_cny）、3 表 UQ v2 重建、warehouse 护栏。"""
    from app.database import build_engine, init_db
    from app.models import (
        FinanceMonthlyMetric,
        OrderDailyMetric,
        ShipmentDailyMetric,
        SkuDailySaleMetric,
        SystemSetting,
    )
    from app.services.cockpit_seed import ensure_cockpit_seed

    legacy_db = tmp_path / "legacy_m4.db"
    con = sqlite3.connect(str(legacy_db))
    con.executescript(
        """
        CREATE TABLE shipment_daily_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_profile VARCHAR(16) NOT NULL DEFAULT 'F01',
            biz_date VARCHAR(12) NOT NULL,
            week_label VARCHAR(16) NOT NULL,
            country VARCHAR(16) NOT NULL,
            platform VARCHAR(24) NOT NULL,
            goods_tier VARCHAR(32) NOT NULL,
            warehouse_type VARCHAR(24) NOT NULL,
            inventory_bucket VARCHAR(24) NOT NULL,
            age_bucket VARCHAR(16) NOT NULL DEFAULT 'old_60',
            is_accrual BOOLEAN NOT NULL DEFAULT 0,
            is_transition_dept BOOLEAN NOT NULL DEFAULT 0,
            unit_name VARCHAR(80) NOT NULL,
            supervisor_name VARCHAR(64) NOT NULL,
            operator_name VARCHAR(64) NOT NULL,
            shop_name VARCHAR(120) NOT NULL,
            order_cnt INTEGER NOT NULL DEFAULT 0,
            shipped_qty INTEGER NOT NULL DEFAULT 0,
            revenue_cny FLOAT NOT NULL DEFAULT 0.0,
            cost_cny FLOAT NOT NULL DEFAULT 0.0,
            platform_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            first_leg_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            ad_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            refund_cny FLOAT NOT NULL DEFAULT 0.0,
            shipping_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            gross_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            deadstock_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            online_profit_cny FLOAT NOT NULL DEFAULT 0.0
        );
        INSERT INTO shipment_daily_metrics (
            biz_date, week_label, country, platform, goods_tier, warehouse_type,
            inventory_bucket, unit_name, supervisor_name, operator_name, shop_name,
            order_cnt, shipped_qty, revenue_cny, ad_fee_cny, gross_profit_cny,
            deadstock_profit_cny, online_profit_cny
        ) VALUES (
            '2026-12-13', '2026-W50', 'TH', 'Shopee', '纯小货', '海外仓',
            '正常货盘', '合成一部', '主管甲', '运营甲', 'SYN-LEGACY-01',
            10, 12, 1000.0, 145.5, 180.0, 120.0, 190.0
        );

        CREATE TABLE sku_pallet_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            country VARCHAR(16) NOT NULL,
            platform VARCHAR(24) NOT NULL,
            shop_name VARCHAR(120) NOT NULL,
            sku VARCHAR(80) NOT NULL,
            goods_tier VARCHAR(32) NOT NULL,
            warehouse_type VARCHAR(24) NOT NULL DEFAULT '海外仓',
            inventory_bucket VARCHAR(24) NOT NULL,
            plm_position VARCHAR(32) NOT NULL,
            rule_code VARCHAR(48) NOT NULL DEFAULT '',
            unit_name VARCHAR(80) NOT NULL DEFAULT '',
            supervisor_name VARCHAR(64) NOT NULL,
            operator_name VARCHAR(64) NOT NULL,
            listing_days INTEGER NOT NULL DEFAULT 90,
            stock_age_days INTEGER NOT NULL DEFAULT 75,
            is_broken_zero BOOLEAN NOT NULL DEFAULT 1,
            daily_sales FLOAT NOT NULL DEFAULT 0.0,
            sales_30d_qty INTEGER NOT NULL DEFAULT 0,
            overseas_available_qty INTEGER NOT NULL DEFAULT 0,
            public_pool_qty INTEGER NOT NULL DEFAULT 0,
            overseas_in_transit_qty INTEGER NOT NULL DEFAULT 0,
            local_overseas_qty INTEGER NOT NULL DEFAULT 0,
            stock_value_cny FLOAT NOT NULL DEFAULT 0.0,
            turnover_days FLOAT NOT NULL DEFAULT 0.0,
            margin_rate FLOAT NOT NULL DEFAULT 0.0,
            is_accrual BOOLEAN NOT NULL DEFAULT 0,
            stock_alert VARCHAR(32) NOT NULL DEFAULT '正常',
            special_tag VARCHAR(48) NOT NULL DEFAULT '',
            dispatched_item_id INTEGER,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE order_daily_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            biz_date VARCHAR(12) NOT NULL,
            platform VARCHAR(24) NOT NULL,
            country VARCHAR(16) NOT NULL,
            warehouse_type VARCHAR(24) NOT NULL DEFAULT '海外仓',
            goods_tier VARCHAR(32) NOT NULL DEFAULT '纯小货',
            inventory_bucket VARCHAR(24) NOT NULL DEFAULT '正常货盘',
            unit_name VARCHAR(80) NOT NULL DEFAULT '',
            supervisor_name VARCHAR(64) NOT NULL DEFAULT '',
            operator_name VARCHAR(64) NOT NULL DEFAULT '',
            shop_name VARCHAR(120) NOT NULL,
            order_cnt INTEGER NOT NULL DEFAULT 0,
            order_amount_cny FLOAT NOT NULL DEFAULT 0.0,
            revised_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            loss_order_cnt INTEGER NOT NULL DEFAULT 0,
            loss_amount_cny FLOAT NOT NULL DEFAULT 0.0,
            data_origin VARCHAR(16) NOT NULL DEFAULT 'synthetic',
            CONSTRAINT uq_order_daily_date_shop_bucket UNIQUE (biz_date, shop_name, inventory_bucket)
        );
        CREATE TABLE sku_daily_sale_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            biz_date VARCHAR(12) NOT NULL,
            platform VARCHAR(24) NOT NULL,
            country VARCHAR(16) NOT NULL,
            warehouse_type VARCHAR(24) NOT NULL DEFAULT '海外仓',
            goods_tier VARCHAR(32) NOT NULL DEFAULT '纯小货',
            inventory_bucket VARCHAR(24) NOT NULL DEFAULT '正常货盘',
            unit_name VARCHAR(80) NOT NULL DEFAULT '',
            supervisor_name VARCHAR(64) NOT NULL DEFAULT '',
            operator_name VARCHAR(64) NOT NULL DEFAULT '',
            shop_name VARCHAR(120) NOT NULL,
            sku VARCHAR(80) NOT NULL,
            product_name VARCHAR(120) NOT NULL DEFAULT '',
            category_l1 VARCHAR(48) NOT NULL DEFAULT '',
            shipped_qty INTEGER NOT NULL DEFAULT 0,
            order_cnt INTEGER NOT NULL DEFAULT 0,
            revenue_cny FLOAT NOT NULL DEFAULT 0.0,
            refund_cny FLOAT NOT NULL DEFAULT 0.0,
            gross_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            deadstock_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            data_origin VARCHAR(16) NOT NULL DEFAULT 'synthetic',
            CONSTRAINT uq_sku_daily_date_shop_bucket_sku UNIQUE (biz_date, shop_name, inventory_bucket, sku)
        );
        CREATE TABLE finance_monthly_metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            month VARCHAR(7) NOT NULL,
            platform VARCHAR(24) NOT NULL,
            country VARCHAR(16) NOT NULL,
            warehouse_type VARCHAR(24) NOT NULL DEFAULT '海外仓',
            goods_tier VARCHAR(32) NOT NULL DEFAULT '纯小货',
            inventory_bucket VARCHAR(24) NOT NULL DEFAULT '正常货盘',
            unit_name VARCHAR(80) NOT NULL DEFAULT '',
            supervisor_name VARCHAR(64) NOT NULL DEFAULT '',
            operator_name VARCHAR(64) NOT NULL DEFAULT '',
            shop_name VARCHAR(120) NOT NULL,
            revenue_cny FLOAT NOT NULL DEFAULT 0.0,
            refund_cny FLOAT NOT NULL DEFAULT 0.0,
            platform_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            marketing_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            product_ad_fee_cny FLOAT NOT NULL DEFAULT 0.0,
            gross_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            deadstock_profit_cny FLOAT NOT NULL DEFAULT 0.0,
            order_cnt INTEGER NOT NULL DEFAULT 0,
            covered_days INTEGER NOT NULL DEFAULT 0,
            is_partial BOOLEAN NOT NULL DEFAULT 0,
            data_origin VARCHAR(16) NOT NULL DEFAULT 'synthetic',
            CONSTRAINT uq_finance_monthly_month_shop_bucket UNIQUE (month, shop_name, inventory_bucket)
        );
        """
    )
    con.commit()
    con.close()

    eng = build_engine(f"sqlite:///{legacy_db.as_posix()}")
    init_db(eng)

    insp = inspect(eng)
    ship_cols = {c["name"] for c in insp.get_columns("shipment_daily_metrics")}
    pallet_cols = {c["name"] for c in insp.get_columns("sku_pallet_records")}
    assert "marketing_fee_cny" in ship_cols
    assert "unit_cost_cny" in pallet_cols

    # 驾驶舱 3 张表唯一约束已升级为 v2
    assert any(u["name"] == "uq_order_daily_v2" for u in insp.get_unique_constraints("order_daily_metrics"))
    assert any(u["name"] == "uq_sku_daily_v2" for u in insp.get_unique_constraints("sku_daily_sale_metrics"))
    assert any(u["name"] == "uq_finance_monthly_v2" for u in insp.get_unique_constraints("finance_monthly_metrics"))

    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with Sess() as db:
        # 一次性回填：marketing_fee_cny == ad_fee_cny
        row = db.scalar(select(ShipmentDailyMetric))
        assert row is not None
        assert row.ad_fee_cny == 145.5
        assert row.marketing_fee_cny == 145.5

        # 高仿真模式自动重新补种
        res_syn = ensure_cockpit_seed(db, enabled=True)
        assert res_syn["order_daily"] > 0 and res_syn["sku_daily"] > 0 and res_syn["finance_monthly"] > 0

        # 验证 v2 UQ 支持同日同店双仓写入不撞键
        db.add(
            OrderDailyMetric(
                biz_date="2026-12-13", platform="Shopee", country="TH", warehouse_type="国内仓",
                goods_tier="纯小货", inventory_bucket="正常货盘", shop_name="SYN-LEGACY-01",
                order_cnt=2, order_amount_cny=200.0, data_origin="warehouse",
            )
        )
        db.commit()

        # warehouse 模式护栏：即使 enabled=True 也必须全部跳过且 skipped 含 warehouse_mode
        db.add(SystemSetting(key="warehouse_sync_status", value_json='{"mode":"warehouse"}', updated_by="test"))
        db.query(OrderDailyMetric).delete()
        db.query(SkuDailySaleMetric).delete()
        db.query(FinanceMonthlyMetric).delete()
        db.commit()

        res_wh = ensure_cockpit_seed(db, enabled=True)
        assert res_wh["order_daily"] == 0 and res_wh["sku_daily"] == 0 and res_wh["finance_monthly"] == 0
        assert "warehouse_mode" in res_wh["skipped"]

    eng.dispose()


def test_import_bundle_non_destructive_org_first_backfill_and_rollback(tmp_path: Path, monkeypatch):
    """验证原子入库、12 张受保护表哈希零变动、组织优先认人、异常刷新、待办回填、SQLite 备份、dry_run 及失败整单回滚。"""
    from app.models import (
        AuditEvent,
        ErpShopAnomaly,
        LossOrderDetail,
        OrderDailyMetric,
        ShipmentDailyMetric,
        SkuPalletRecord,
        SystemSetting,
    )
    from app.services.hermes_bundle_schema import BundleValidationError
    from app.services.hermes_sync import ReconciliationFailedError, import_bundle

    db_path = tmp_path / "sync_main.db"
    backup_dir = tmp_path / "backups"
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(backup_dir))
    monkeypatch.setenv("HERMES_SYNC_BACKUP_KEEP", "2")

    bundle_ok, benchmarks = build_synthetic_bundle(tmp_path / "ok_bundle.jsonl.gz")
    bench_file = tmp_path / "bench.json"
    bench_file.write_text(json.dumps({"days": benchmarks}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("HERMES_RECONCILE_BENCHMARK_PATH", str(bench_file))

    eng, Sess = _make_session(db_path)
    with Sess() as db:
        ids = seed_protected_org_and_workflow(db)
        before_snap = snapshot_protected_tables(db)
        audit_before = [(a.id, a.action, a.detail_json) for a in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]

        # 1) dry_run 试跑：走完校验与对账后整单回滚，旧分析表与受保护表原封不动
        dry_res = import_bundle(db, bundle_ok, dry_run=True, benchmark_path=bench_file)
        assert dry_res["ok"] is True
        assert dry_res["dry_run"] is True
        assert dry_res["reconciliation"]["status"] == "pass"
        assert db.scalar(select(ShipmentDailyMetric.shop_name)) == "SYN-OLD-SHOP"
        assert snapshot_protected_tables(db) == before_snap
        assert not backup_dir.exists()

        # 2) 正式导入（连续导入 3 次验证备份轮转只保留最新 2 份）
        for _ in range(3):
            res = import_bundle(
                db, bundle_ok, actor_name="管理员甲", actor_id=ids["admin_id"],
                dry_run=False, benchmark_path=bench_file,
            )
            assert res["ok"] is True
            assert res["mode"] == "warehouse"
            assert res["reconciliation"]["status"] == "pass"
            assert len(res["reconciliation"]["days"]) == 3
            assert all(d["max_abs_diff_cny"] == 0.0 and d["has_benchmark"] is True for d in res["reconciliation"]["days"])

        backups = list(backup_dir.glob("workbench-*.db"))
        assert len(backups) == 2

        # 12 张受保护表行数与逐行哈希 100% 不变
        assert snapshot_protected_tables(db) == before_snap

        # audit_events 只增不改，且不泄漏绝对路径
        audit_after = [(a.id, a.action, a.detail_json) for a in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]
        assert audit_after[: len(audit_before)] == audit_before
        assert audit_after[-1][1] == "warehouse_bundle_import"
        assert str(tmp_path) not in audit_after[-1][2]

        # 认人：组织口径优先、业务口径兜底
        sh_rows = list(db.scalars(select(ShipmentDailyMetric).where(ShipmentDailyMetric.biz_date == "2026-12-13")))
        assert len(sh_rows) == 5  # 含 Temu 与过渡部门，一行不丢
        by_shop_wh = {(r.shop_name, r.warehouse_type): r for r in sh_rows}
        assert by_shop_wh[("SYN-SH-01", "海外仓")].operator_name == "运营甲"
        assert by_shop_wh[("SYN-SH-01", "海外仓")].supervisor_name == "主管甲"  # 覆盖业务口径「业务负责人甲」
        assert by_shop_wh[("SYN-SH-01", "国内仓")].operator_name == "运营甲"   # 别名 YYJ-ALIAS 命中
        assert by_shop_wh[("SYN-SH-01", "国内仓")].supervisor_name == "主管甲"
        assert by_shop_wh[("SYN-TEMU-03", "海外仓")].supervisor_name == "主管甲"  # 主管本人 -> 取本人
        assert by_shop_wh[("SYN-UNMATCH-02", "海外仓")].operator_name == "未匹配运营丁"
        assert by_shop_wh[("SYN-UNMATCH-02", "海外仓")].supervisor_name == "外部主管戊"
        assert by_shop_wh[("SYN-TRANS-04", "海外仓")].supervisor_name == "过渡主管己"

        # 驾驶舱表 data_origin='warehouse'
        assert all(r.data_origin == "warehouse" for r in db.scalars(select(OrderDailyMetric)))

        # P2-01 unit_cost_cny 与 stock_value_cny 一致性
        p_os = db.scalar(select(SkuPalletRecord).where(SkuPalletRecord.sku == "SYN-SKU-001"))
        p_dom = db.scalar(select(SkuPalletRecord).where(SkuPalletRecord.sku == "SYN-SKU-DOM"))
        assert p_os is not None and p_os.unit_cost_cny == 12.5 and p_os.stock_value_cny == 250.0
        assert p_dom is not None and p_dom.unit_cost_cny == 10.0 and p_dom.stock_value_cny == 200.0

        # 待办回填 dispatched_item_id
        assert p_os.dispatched_item_id == ids["wi_sku_id"]
        loss_row = db.scalar(select(LossOrderDetail).where(LossOrderDetail.order_id == "SYN-ORD-0001"))
        assert loss_row is not None and loss_row.dispatched_item_id == ids["wi_loss_id"]

        # erp_shop_anomalies 增量刷新：resolved 与其他来源不动，过期 [hermes_sync] 删除，新异常入库
        anoms = {a.shop_name: a for a in db.scalars(select(ErpShopAnomaly))}
        assert "SYN-KEEP-RESOLVED" in anoms and anoms["SYN-KEEP-RESOLVED"].status == "resolved"
        assert "SYN-KEEP-OTHER" in anoms and anoms["SYN-KEEP-OTHER"].status == "open"
        assert "SYN-STALE-SYNC" not in anoms
        assert "SYN-UNMATCH-02" in anoms and anoms["SYN-UNMATCH-02"].anomaly_type == "unmatched"
        assert anoms["SYN-UNMATCH-02"].active_sku_count == 1
        assert "SYN-TRANS-04" in anoms and anoms["SYN-TRANS-04"].anomaly_type == "departed"

        # 3) 对账失败 -> 整单回滚 + 保留旧数据 + 写 rejected 审计 + 更新脱敏 last_error
        prev_ship_cnt = db.scalar(select(func.count(ShipmentDailyMetric.id)))
        prev_status = json.loads(db.get(SystemSetting, "warehouse_sync_status").value_json)
        bundle_bad_recon, _ = build_synthetic_bundle(tmp_path / "bad_recon.jsonl.gz", tamper_snapshot_delta=5.0)
        with pytest.raises(ReconciliationFailedError) as exc_info:
            import_bundle(db, bundle_bad_recon, actor_name="管理员甲", actor_id=ids["admin_id"], benchmark_path=bench_file)
        assert exc_info.value.reconciliation["status"] == "fail"
        assert db.scalar(select(func.count(ShipmentDailyMetric.id))) == prev_ship_cnt
        after_fail_status = json.loads(db.get(SystemSetting, "warehouse_sync_status").value_json)
        assert after_fail_status["mode"] == "warehouse"
        assert after_fail_status["synced_at"] == prev_status["synced_at"]
        assert "财务对账未通过" in after_fail_status["last_error"]
        assert str(tmp_path) not in after_fail_status["last_error"]
        last_ev = db.scalar(select(AuditEvent).order_by(AuditEvent.id.desc()))
        assert last_ev is not None and last_ev.action == "warehouse_bundle_import_rejected"

        # 4) 截断包（无 footer）-> 校验失败 + 整单回滚
        bundle_trunc, _ = build_synthetic_bundle(tmp_path / "trunc.jsonl.gz", truncated=True)
        with pytest.raises(BundleValidationError):
            import_bundle(db, bundle_trunc, actor_name="管理员甲", actor_id=ids["admin_id"], benchmark_path=bench_file)
        assert db.scalar(select(func.count(ShipmentDailyMetric.id))) == prev_ship_cnt
        assert snapshot_protected_tables(db) == before_snap

    eng.dispose()


def test_supervisor_lock_non_empty_view_b_marketing_rate_and_admin_gates(tmp_path: Path, monkeypatch):
    """验证主管自锁非空、视图 B 营销费率改读 marketing_fee_cny、财报列标签、sync-health 脱敏与 import-bundle 全门禁。"""
    from app.database import get_db
    from app.routers import admin, auth, cockpit, dashboard, pallet
    from app.services import hermes_sync as hs_mod
    from app.services.response_cache import bump_data_version

    db_path = tmp_path / "sync_api.db"
    bundle_path = tmp_path / "latest_bundle.jsonl.gz"
    bench_path = tmp_path / "reconcile_benchmarks.json"
    backup_dir = tmp_path / "backups"

    _, benchmarks = build_synthetic_bundle(bundle_path)
    bench_path.write_text(json.dumps({"days": benchmarks}, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(bundle_path))
    monkeypatch.setenv("HERMES_RECONCILE_BENCHMARK_PATH", str(bench_path))
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(backup_dir))

    eng, Sess = _make_session(db_path)
    with Sess() as db:
        seed_protected_org_and_workflow(db)

    app = FastAPI()
    for rtr in (auth.router, dashboard.router, cockpit.router, pallet.router, admin.router):
        app.include_router(rtr)

    def _override_db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    bump_data_version()

    with TestClient(app) as client:
        # 1) 同步前 sync-health 权限与脱敏校验
        _login(client, "经理乙")
        sh_mgr = client.get("/api/admin/sync-health")
        assert sh_mgr.status_code == 200
        body_mgr = sh_mgr.json()
        assert {"all_critical_ready", "warehouses", "pipelines", "automation_snapshots", "warehouse_sync"}.issubset(body_mgr)
        assert body_mgr["warehouse_sync"]["mode"] == "synthetic"
        assert body_mgr["warehouse_sync"]["status"] == "missing"
        assert body_mgr["warehouse_sync"]["bundle"]["file_path"] is None
        assert body_mgr["warehouse_sync"]["can_import"] is False
        # 经理调 import-bundle -> 403
        assert client.post("/api/admin/warehouse/import-bundle", json={"dry_run": False}).status_code == 403

        # HR 调 sync-health 与 import-bundle -> file_path=None / 403
        _login(client, "人事乙")
        sh_hr = client.get("/api/admin/sync-health").json()["warehouse_sync"]
        assert sh_hr["bundle"]["file_path"] is None
        assert sh_hr["can_import"] is False
        assert client.post("/api/admin/warehouse/import-bundle", json={}).status_code == 403

        # 主管调 import-bundle -> 403
        _login(client, "主管甲")
        assert client.post("/api/admin/warehouse/import-bundle", json={}).status_code == 403

        # 2) 系统管理员：安全门禁（422 多余字段 / 404 缺失 / 413 超限 / 409 并发 / 422 截断与对账失败 / 200 成功）
        _login(client, "管理员甲")
        sh_adm = client.get("/api/admin/sync-health").json()["warehouse_sync"]
        assert sh_adm["bundle"]["file_path"] == str(bundle_path)
        assert sh_adm["can_import"] is True

        # 禁止任意客户端路径或多余字段 -> 422
        assert client.post("/api/admin/warehouse/import-bundle", json={"path": "/etc/passwd"}).status_code == 422
        assert client.post("/api/admin/warehouse/import-bundle", json={"dry_run": False, "file": "a"}).status_code == 422

        # 并发锁 -> 409
        assert hs_mod._SYNC_LOCK.acquire(blocking=False)
        try:
            r_busy = client.post("/api/admin/warehouse/import-bundle", json={})
            assert r_busy.status_code == 409
        finally:
            hs_mod._SYNC_LOCK.release()

        # 包缺失 -> 404（仅含文件名，不泄漏路径）
        missing_p = tmp_path / "not_exists_dir" / "missing.jsonl.gz"
        monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(missing_p))
        r_404 = client.post("/api/admin/warehouse/import-bundle")
        assert r_404.status_code == 404
        assert "missing.jsonl.gz" in r_404.json()["detail"]
        assert str(tmp_path) not in r_404.json()["detail"]

        # 包体积超限 -> 413
        monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(bundle_path))
        monkeypatch.setattr(hs_mod, "load_settings", lambda: _cfg_with_max_mb(0, bundle_path, bench_path, backup_dir))
        monkeypatch.setattr(admin, "load_settings", lambda: _cfg_with_max_mb(0, bundle_path, bench_path, backup_dir))
        assert client.post("/api/admin/warehouse/import-bundle").status_code == 413
        monkeypatch.undo()
        monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(bundle_path))
        monkeypatch.setenv("HERMES_RECONCILE_BENCHMARK_PATH", str(bench_path))
        monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(backup_dir))

        # 截断包 -> 422
        trunc_p = tmp_path / "trunc_api.jsonl.gz"
        build_synthetic_bundle(trunc_p, truncated=True)
        monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(trunc_p))
        r_trunc = client.post("/api/admin/warehouse/import-bundle")
        assert r_trunc.status_code == 422

        # 对账超差 -> 422 且返回 reconciliation 明细
        bad_p = tmp_path / "bad_api.jsonl.gz"
        build_synthetic_bundle(bad_p, tamper_snapshot_delta=3.5)
        monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(bad_p))
        r_bad = client.post("/api/admin/warehouse/import-bundle")
        assert r_bad.status_code == 422
        assert r_bad.json()["detail"]["reconciliation"]["status"] == "fail"

        # 正式导入（省略请求体亦可）-> 200
        monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(bundle_path))
        r_ok = client.post("/api/admin/warehouse/import-bundle")
        assert r_ok.status_code == 200, r_ok.text
        ok_body = r_ok.json()
        assert ok_body["ok"] is True and ok_body["mode"] == "warehouse"
        assert ok_body["reconciliation"]["status"] == "pass"

        # 导入后 sync-health 为 fresh，且经理仍看不到 file_path
        sh_adm_after = client.get("/api/admin/sync-health").json()["warehouse_sync"]
        assert sh_adm_after["mode"] == "warehouse" and sh_adm_after["status"] == "fresh"
        assert sh_adm_after["reconciliation"]["status"] == "pass"
        _login(client, "经理乙")
        assert client.get("/api/admin/sync-health").json()["warehouse_sync"]["bundle"]["file_path"] is None

        # 3) 主管甲自锁非空 + 视图 B 营销费率取总营销费（25%）+ 驾驶舱板块 2 广告消耗取产品广告费 + 板块 6 列标签「总营销费」
        _login(client, "主管甲")
        ov = client.get("/api/dashboard/overview?days=7&supervisor=主管甲").json()
        assert ov["kpis"]["revenue_cny"] > 0
        # SYN-SH-01 两仓均为 marketing_fee/rev = 25%（产品广告费为 10%）；SYN-TEMU-03 也归主管甲，综合 > 15%
        assert ov["kpis"]["ad_rate_pct"] > 15.0

        shops = client.get("/api/dashboard/shops?days=7&supervisor=主管甲").json()
        sh_01 = next(x for x in shops["items"] if x["shop_name"] == "SYN-SH-01")
        assert sh_01["ad_rate_pct"] == 25.0  # 严格读 marketing_fee_cny (25%) 而非 ad_fee_cny (10%)

        ck_sum = client.get("/api/dashboard/cockpit/summary?date=2026-12-13&supervisor=主管甲").json()
        assert ck_sum["meta"]["data_mode"] == "warehouse"
        assert ck_sum["meta"]["data_freshness"]["warehouse_imported_at"] == ok_body["synced_at"]
        assert ck_sum["orders"]["rows"][0]["order_cnt"]["value"] == 14
        # 板块 2 广告消耗仍读产品广告费（SYN-SH-01 12-13: 120+48=168 + Temu 20 = 188）
        assert ck_sum["shipments"]["rows"][0]["ad_spend_cny"]["value"] == 188.0

        ck_fin = client.get("/api/dashboard/cockpit/finance-monthly?month=2026-12&supervisor=主管甲").json()
        col_map = {c["key"]: c["label"] for c in ck_fin["columns"]}
        assert col_map["marketing_fee_cny"] == "总营销费"

        # 货盘健康与 SKU：主管甲非空，且采用真实 unit_cost_cny=12.5 算月度计提 ¥75.0
        ph = client.get("/api/pallet/health?supervisor=主管甲").json()
        assert ph["summary"]["sku_count"] == 2
        assert ph["summary"]["prov_amount_cny"] == 75.0
        skus = client.get("/api/dashboard/skus?supervisor=主管甲").json()
        sku_001 = next(x for x in skus["items"] if x["sku"] == "SYN-SKU-001")
        assert sku_001["unit_cost_cny"] == 12.5
        assert sku_001["prov_amount_cny"] == 75.0

    eng.dispose()


def test_empty_bundle_rejected_and_preserves_existing_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M5 复核阻塞项 #1 回归断言：0 行空数仓包必须被层 2 门禁拒收并整单回滚，绝不清空既有 10 张经营分析表。"""
    from app.models import OrderDailyMetric, ShipmentDailyMetric, SkuPalletRecord
    from app.services.hermes_bundle_schema import SCHEMA_VERSION, TABLE_NAMES, write_bundle
    from app.services.hermes_sync import ReconciliationFailedError, import_bundle

    eng, sf = _make_session(tmp_path / "empty_guard.db")
    seed_bundle = tmp_path / "seed_ok.jsonl.gz"
    bench_path = tmp_path / "bench.json"
    backup_dir = tmp_path / "backups"
    _, benchmarks = build_synthetic_bundle(seed_bundle)
    bench_path.write_text(json.dumps({"days": benchmarks}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(seed_bundle))
    monkeypatch.setenv("HERMES_RECONCILE_BENCHMARK_PATH", str(bench_path))
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(backup_dir))

    with sf() as db:
        seed_protected_org_and_workflow(db)
        res_ok = import_bundle(db, seed_bundle, actor_name="管理员甲", benchmark_path=bench_path)
        assert res_ok["ok"] is True
        before_ship = db.scalar(select(func.count(ShipmentDailyMetric.id)))
        before_order = db.scalar(select(func.count(OrderDailyMetric.id)))
        before_sku = db.scalar(select(func.count(SkuPalletRecord.id)))
        assert before_ship and before_order and before_sku

    empty_bundle = tmp_path / "empty_zero.jsonl.gz"
    write_bundle(
        empty_bundle,
        {
            "kind": "header",
            "schema_version": SCHEMA_VERSION,
            "extractor_version": "m5.1",
            "extracted_at": "2026-12-15T12:00:00+08:00",
            "params": {"f01_window": []},
            "manifest": {"sources": [], "dept_owner_map": {}, "transition_owners": [], "excluded_platforms": ["temu"]},
        },
        {t: [] for t in TABLE_NAMES},
        reconciliation_snapshot={"filter": {}, "days": {}},
    )

    with sf() as db:
        with pytest.raises(ReconciliationFailedError):
            import_bundle(db, empty_bundle, actor_name="管理员甲", dry_run=False, benchmark_path=bench_path)
        # 既有 10 张表数据完好无损
        assert db.scalar(select(func.count(ShipmentDailyMetric.id))) == before_ship
        assert db.scalar(select(func.count(OrderDailyMetric.id))) == before_order
        assert db.scalar(select(func.count(SkuPalletRecord.id))) == before_sku

    eng.dispose()


def _cfg_with_max_mb(max_mb: int, bundle_path: Path, bench_path: Path, backup_dir: Path):
    from dataclasses import replace
    from app.config import load_settings

    cfg = load_settings()
    return replace(
        cfg,
        hermes_sync_max_bundle_mb=max_mb,
        hermes_sync_bundle_path=bundle_path,
        hermes_reconcile_benchmark_path=bench_path,
        hermes_sync_backup_dir=backup_dir,
    )


def test_m7_sku_pallet_supervisor_fallback_and_dashboard_anchor_and_sort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """M7 回归：Stage 2 sku_pallet 从 shipment_daily 兜底主管 + shops/losses 锚定 MAX(biz_date) + 店铺默认排序 + pallet/health 标识符排除。"""
    from app.database import get_db
    from app.models import LossOrderDetail, ShipmentDailyMetric, ShopListingMetric, SkuPalletRecord
    from app.routers import auth, dashboard, pallet
    from app.services.hermes_bundle_schema import TABLE_COLUMNS
    from app.services.hermes_sync_mappers import OwnerResolverCache, SyncCollector, map_bundle_chunk
    from app.services.response_cache import bump_data_version
    from datetime import datetime, timezone

    eng, Sess = _make_session(tmp_path / "m7_sync_reg.db")
    with Sess() as db:
        seed_protected_org_and_workflow(db)

        # 1) 验证 SyncCollector 从 shipment_daily 累积规范销售员→主管，并在 sku_pallet 得到「未映射」时回退
        owner_cache = OwnerResolverCache.from_db(db)
        collector = SyncCollector()
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

        ship_row = [
            "2026-12-13", "SYN-FB-SHOP", "Shopee", "TH", "海外仓", "纯小货", "正常货盘", "old_60",
            False, "合成外部组", "外部主管戊", "未匹配销售Z(Shopee)", False,
            5, 6, 1200.0, 400.0, 120.0, 60.0, 50.0, 80.0, 150.0, 20.0, 200.0, 140.0, 220.0,
        ]
        mapped_ship = map_bundle_chunk("shipment_daily", TABLE_COLUMNS["shipment_daily"], [ship_row], owner_cache, collector, now_utc)
        assert mapped_ship[0]["supervisor_name"] == "外部主管戊"

        # sku_pallet 中 biz_owner 为空且销售员带不同平台后缀 -> 原解析为「未映射」，必须自动回退为「外部主管戊」
        pallet_row = [
            "TH", "Lazada", "", "SYN-SKU-FB", "纯小货", "海外仓", "正常货盘", "平销款", "",
            "", "", "未匹配销售Z(Lazada)", True,
            90, 80, True, 0.5, 15, 20, 0, 0, 0, 0, 15.0, 40.0, 8.0, False, "正常", "",
        ]
        mapped_pallet = map_bundle_chunk("sku_pallet", TABLE_COLUMNS["sku_pallet"], [pallet_row], owner_cache, collector, now_utc)
        assert mapped_pallet[0]["supervisor_name"] == "外部主管戊"

        # 2) 验证 dashboard_shops & dashboard_losses 锚定到表内 MAX(biz_date)（使用远早于挂钟的历史日期）
        #    以及 dashboard_shops?scene=all 排序把有营收/风险店排在 ¥0 空转店前面
        db.query(ShipmentDailyMetric).delete()
        db.query(LossOrderDetail).delete()
        db.query(ShopListingMetric).delete()
        db.query(SkuPalletRecord).delete()

        # 仅写入 2025-05-10（远早于当前挂钟日期）的发货与亏损行
        db.add_all([
            ShipmentDailyMetric(
                scope_profile="F01", biz_date="2025-05-10", week_label="2025-W19",
                country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
                inventory_bucket="正常货盘", age_bucket="old_60", unit_name="合成业务一组",
                supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SHOP-HEALTHY",
                order_cnt=20, shipped_qty=25, revenue_cny=5000.0, cost_cny=1800.0,
                platform_fee_cny=500.0, ad_fee_cny=300.0, marketing_fee_cny=400.0,
                gross_profit_cny=1200.0, deadstock_profit_cny=900.0, online_profit_cny=1100.0,
            ),
            ShipmentDailyMetric(
                scope_profile="F01", biz_date="2025-05-10", week_label="2025-W19",
                country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
                inventory_bucket="正常货盘", age_bucket="old_60", unit_name="合成业务一组",
                supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-SHOP-RISK",
                order_cnt=10, shipped_qty=10, revenue_cny=2000.0, cost_cny=1200.0,
                platform_fee_cny=300.0, ad_fee_cny=400.0, marketing_fee_cny=500.0,
                gross_profit_cny=-200.0, deadstock_profit_cny=-300.0, online_profit_cny=-150.0,
            ),
        ])
        db.add_all([
            ShopListingMetric(
                shop_name="SYN-SHOP-IDLE-0", country="TH", platform="Shopee", goods_tier="纯小货",
                warehouse_type="海外仓", unit_name="合成业务一组", supervisor_name="主管甲", operator_name="运营甲",
                is_zero_order_7d=True, utilization_7d_pct=0.0,
            ),
            ShopListingMetric(
                shop_name="SYN-SHOP-HEALTHY", country="TH", platform="Shopee", goods_tier="纯小货",
                warehouse_type="海外仓", unit_name="合成业务一组", supervisor_name="主管甲", operator_name="运营甲",
                is_zero_order_7d=False, utilization_7d_pct=100.0,
            ),
            ShopListingMetric(
                shop_name="SYN-SHOP-RISK", country="TH", platform="Shopee", goods_tier="纯小货",
                warehouse_type="海外仓", unit_name="合成业务一组", supervisor_name="主管甲", operator_name="运营甲",
                is_zero_order_7d=False, utilization_7d_pct=100.0,
            ),
        ])
        db.add(
            LossOrderDetail(
                scope_profile="F01", biz_date="2025-05-10", order_id="SYN-OLD-LOSS-1",
                country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
                inventory_bucket="正常货盘", unit_name="合成业务一组", shop_name="SYN-SHOP-RISK",
                supervisor_name="主管甲", operator_name="运营甲", sku="SYN-SKU-L1",
                exempt_label="建议提至3%", shipped_qty=1, revenue_cny=100.0,
                gross_profit_cny=-35.0, ad_fee_cny=40.0, shipping_fee_cny=10.0,
                refund_cny=0.0, loss_driver="营销费率飙升",
            )
        )
        # 含「标识符」虚拟大件 + 正常商品，校验 /api/pallet/health 透传 plm_position 并输出 50.0 天周转
        db.add_all([
            SkuPalletRecord(
                country="TH", platform="Shopee", shop_name="", sku="SYN-TAG-999",
                goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘",
                plm_position="标识符", unit_name="合成业务一组", supervisor_name="主管甲", operator_name="运营甲",
                listing_days=120, stock_age_days=100, daily_sales=0.0, overseas_available_qty=200000,
                unit_cost_cny=0.0002, stock_value_cny=40.0,
            ),
            SkuPalletRecord(
                country="TH", platform="Shopee", shop_name="", sku="SYN-NORM-100",
                goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘",
                plm_position="平销款", unit_name="合成业务一组", supervisor_name="主管甲", operator_name="运营甲",
                listing_days=120, stock_age_days=100, daily_sales=2.0, overseas_available_qty=100,
                unit_cost_cny=20.0, stock_value_cny=2000.0,
            ),
        ])
        db.commit()

    app = FastAPI()
    for rtr in (auth.router, dashboard.router, pallet.router):
        app.include_router(rtr)

    def _override_db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    bump_data_version()

    with TestClient(app) as client:
        _login(client, "经理乙")

        # days=1 锚定到 2025-05-10，绝不返回 0 营收！且风险店 > 健康店 > ¥0 空转店
        r_shops = client.get("/api/dashboard/shops?days=1&scene=all")
        assert r_shops.status_code == 200
        s_items = r_shops.json()["items"]
        assert [x["shop_name"] for x in s_items] == ["SYN-SHOP-RISK", "SYN-SHOP-HEALTHY", "SYN-SHOP-IDLE-0"]
        assert s_items[0]["revenue_cny"] == 2000.0
        assert s_items[1]["revenue_cny"] == 5000.0
        assert s_items[2]["revenue_cny"] == 0.0

        # days=1 锚定到 LossOrderDetail MAX(biz_date) = 2025-05-10
        r_loss = client.get("/api/dashboard/losses?days=1&bucket_filter=normal_loss")
        assert r_loss.status_code == 200
        assert r_loss.json()["summary"]["total_orders"] == 1
        assert r_loss.json()["items"][0]["order_id"] == "SYN-OLD-LOSS-1"

        # /api/pallet/health 透传 plm_position 排除标识符，在库周转精确 50.0 天
        r_ph = client.get("/api/pallet/health")
        assert r_ph.status_code == 200
        assert r_ph.json()["summary"]["onhand_turnover_days"] == 50.0
        assert r_ph.json()["teams"][0]["onhand_turnover_days"] == 50.0

    eng.dispose()
