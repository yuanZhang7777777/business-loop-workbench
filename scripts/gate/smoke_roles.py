#!/usr/bin/env python3
"""Read-only, port-free four-role FastAPI TestClient smoke gate.

Runs entirely inside an isolated temporary SQLite database with 100% synthetic data
and isolated temp snapshot/cache directories. Never touches ports 18092/5174 and
never writes to backend/data/workbench.db or backend/data/.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SMOKE_ENDPOINTS: tuple[str, ...] = (
    "/api/health",
    "/api/dashboard/overview",
    "/api/dashboard/cockpit/summary",
    "/api/pallet/health",
    "/api/automation/cron-hub",
    "/api/plugins/registry",
    "/api/plugins/sku-panel/status",
    "/api/tasks/floating-summary",
)

# 管理层专属端点：manager/admin 必须 200（manager 零路径泄漏），supervisor/operator 必须 403
MANAGER_ADMIN_SMOKE_ENDPOINTS: tuple[str, ...] = (
    "/api/admin/sync-health",
    "/api/automation/cron-hub/workbench_sync/logs",
    "/api/admin/notifications/dispatcher-status",
)

FORBIDDEN_NON_ADMIN_TOKENS: tuple[str, ...] = (
    "E:\\Project",
    "E:/Project",
    "/home/lxc",
    "file_path",
)

SYNTHETIC_PASSWORD = "SynthSmoke#2026"


def find_repo_root(start: Path | None = None) -> Path:
    cur = (start or Path(__file__).resolve()).resolve()
    if cur.is_file():
        cur = cur.parent
    for cand in (cur, *cur.parents):
        if (cand / "AGENTS.md").is_file() and (cand / "backend").is_dir():
            return cand
    return Path.cwd().resolve()


def _ensure_backend_on_path(repo_root: Path) -> None:
    backend_dir = str((repo_root / "backend").resolve())
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)


def _seed_synthetic_smoke_db(db) -> list[dict[str, str]]:
    from app.models import (
        Department,
        FinanceMonthlyMetric,
        OrderDailyMetric,
        ShipmentDailyMetric,
        SkuDailySaleMetric,
        SkuPalletRecord,
        UpstreamHealth,
        User,
        WorkBatch,
        WorkItem,
        utcnow,
    )
    from app.security import hash_password

    pwd_hash = hash_password(SYNTHETIC_PASSWORD)
    dept_root = Department(
        dingtalk_dept_id=9900, parent_dingtalk_dept_id=None, name="合成事业部", depth=0, dept_path="合成事业部"
    )
    db.add(dept_root)
    db.flush()
    dept_a = Department(
        dingtalk_dept_id=9901, parent_dingtalk_dept_id=9900, name="合成一部", depth=1, dept_path="合成事业部-合成一部"
    )
    db.add(dept_a)
    db.flush()

    mgr = User(
        login_name="smoke_manager",
        display_name="合成经理甲",
        role="manager",
        department_id=dept_root.id,
        is_admin=False,
        position_title="经理",
        dingtalk_userid="syn_smoke_mgr",
        password_hash=pwd_hash,
    )
    adm = User(
        login_name="smoke_admin",
        display_name="合成管理员甲",
        role="admin",
        department_id=dept_root.id,
        is_admin=True,
        position_title="系统管理员",
        dingtalk_userid="syn_smoke_adm",
        password_hash=pwd_hash,
    )
    sup = User(
        login_name="smoke_supervisor",
        display_name="合成主管甲",
        role="supervisor",
        department_id=dept_a.id,
        is_admin=False,
        position_title="主管",
        dingtalk_userid="syn_smoke_sup",
        password_hash=pwd_hash,
    )
    db.add_all([mgr, adm, sup])
    db.flush()

    op = User(
        login_name="smoke_operator",
        must_change_password=True,
        display_name="合成运营甲",
        role="operator",
        department_id=dept_a.id,
        supervisor_id=sup.id,
        is_admin=False,
        position_title="运营",
        dingtalk_userid="syn_smoke_op",
        password_hash=pwd_hash,
    )
    db.add(op)
    db.flush()

    today = date(2026, 12, 15)
    for offset in range(7):
        d = today - timedelta(days=offset)
        d_str = d.isoformat()
        db.add(
            ShipmentDailyMetric(
                scope_profile="F01",
                biz_date=d_str,
                week_label="2026-W50",
                platform="Shopee",
                country="TH",
                unit_name="合成一部",
                supervisor_name="合成主管甲",
                operator_name="合成运营甲",
                shop_name="SYN-SHOP-01",
                goods_tier="纯小货",
                warehouse_type="海外仓",
                inventory_bucket="正常货盘",
                order_cnt=20,
                shipped_qty=24,
                revenue_cny=4000.0,
                cost_cny=1800.0,
                gross_profit_cny=600.0,
                platform_fee_cny=320.0,
                first_leg_fee_cny=200.0,
                ad_fee_cny=240.0,
                marketing_fee_cny=260.0,
                refund_cny=80.0,
                shipping_fee_cny=100.0,
                deadstock_profit_cny=520.0,
                online_profit_cny=420.0,
            )
        )
        db.add(
            OrderDailyMetric(
                biz_date=d_str,
                platform="Shopee",
                country="TH",
                unit_name="合成一部",
                supervisor_name="合成主管甲",
                operator_name="合成运营甲",
                shop_name="SYN-SHOP-01",
                goods_tier="纯小货",
                warehouse_type="海外仓",
                inventory_bucket="正常货盘",
                order_cnt=22,
                order_amount_cny=4400.0,
                revised_profit_cny=480.0,
                loss_order_cnt=1,
                loss_amount_cny=-15.0,
            )
        )
        db.add(
            SkuDailySaleMetric(
                biz_date=d_str,
                platform="Shopee",
                country="TH",
                unit_name="合成一部",
                supervisor_name="合成主管甲",
                operator_name="合成运营甲",
                shop_name="SYN-SHOP-01",
                goods_tier="纯小货",
                warehouse_type="海外仓",
                inventory_bucket="正常货盘",
                sku="SYN-SKU-100",
                product_name="合成测试商品",
                category_l1="合成类目",
                shipped_qty=12,
                order_cnt=10,
                revenue_cny=2000.0,
                refund_cny=40.0,
                gross_profit_cny=280.0,
                deadstock_profit_cny=240.0,
            )
        )

    db.add(
        FinanceMonthlyMetric(
            month="2026-12",
            platform="Shopee",
            country="TH",
            unit_name="合成一部",
            supervisor_name="合成主管甲",
            operator_name="合成运营甲",
            shop_name="SYN-SHOP-01",
            goods_tier="纯小货",
            warehouse_type="海外仓",
            inventory_bucket="正常货盘",
            order_cnt=140,
            revenue_cny=28000.0,
            refund_cny=560.0,
            platform_fee_cny=2240.0,
            marketing_fee_cny=1820.0,
            product_ad_fee_cny=1680.0,
            gross_profit_cny=4200.0,
            deadstock_profit_cny=3640.0,
            covered_days=15,
            is_partial=True,
        )
    )
    db.add(
        SkuPalletRecord(
            sku="SYN-SKU-100",
            country="TH",
            platform="Shopee",
            shop_name="SYN-SHOP-01",
            goods_tier="纯小货",
            warehouse_type="海外仓",
            inventory_bucket="正常货盘",
            plm_position="利润款",
            unit_name="合成一部",
            supervisor_name="合成主管甲",
            operator_name="合成运营甲",
            overseas_available_qty=120,
            stock_value_cny=3600.0,
            daily_sales=2.0,
            turnover_days=60.0,
            listing_days=90,
            stock_age_days=75,
            sales_30d_qty=60,
            unit_cost_cny=30.0,
            is_accrual=False,
        )
    )
    db.add(
        UpstreamHealth(
            source_key="smoke_f01",
            source_code="F01",
            category="warehouse",
            source_name="合成发货源",
            status="ready",
            row_count_note="7 rows",
            detail="synthetic smoke seed",
            last_sync_at=utcnow(),
        )
    )
    batch = WorkBatch(
        module_type="dashboard_dispatch",
        title="合成冒烟批次",
        batch_date=today.isoformat(),
        created_by=mgr.id,
    )
    db.add(batch)
    db.flush()
    db.add(
        WorkItem(
            batch_id=batch.id,
            item_type="report_followup",
            source_category="manual",
            business_key="smoke:SYN-SKU-100",
            country="TH",
            platform="Shopee",
            shop_name="SYN-SHOP-01",
            sku="SYN-SKU-100",
            title="合成整改项",
            assignee_id=op.id,
            original_assignee_name="合成运营甲",
            supervisor_id=sup.id,
            status="pending",
            note="合成冒烟验证",
            deadline_at=utcnow() + timedelta(days=3),
        )
    )
    db.commit()

    return [
        {"role": "manager", "login_name": "smoke_manager", "is_admin": False},
        {"role": "supervisor", "login_name": "smoke_supervisor", "is_admin": False},
        {"role": "operator", "login_name": "smoke_operator", "is_admin": False},
        {"role": "admin", "login_name": "smoke_admin", "is_admin": True},
    ]


def _clear_service_caches() -> None:
    try:
        from app.services.response_cache import clear_response_cache
        clear_response_cache()
    except Exception:
        pass
    try:
        from app.services.hermes_automation_hub import clear_hub_memory_cache
        clear_hub_memory_cache()
    except Exception:
        pass
    try:
        from app.services.sku_panel_plugin import clear_sku_panel_cache
        clear_sku_panel_cache()
    except Exception:
        pass


def run_smoke_roles(repo_root: Path, *, work_dir: Path | None = None) -> dict[str, Any]:
    _ensure_backend_on_path(repo_root)

    managed_tmp = tempfile.TemporaryDirectory(prefix="wb_smoke_") if work_dir is None else None
    base_tmp = Path(managed_tmp.name) if managed_tmp is not None else work_dir
    assert base_tmp is not None
    base_tmp.mkdir(parents=True, exist_ok=True)
    db_file = (base_tmp / "smoke_workbench.db").resolve()
    db_url = f"sqlite:///{db_file.as_posix()}"

    env_overrides = {
        "DATABASE_URL": db_url,
        "DINGTALK_DRY_RUN": "true",
        "DEV_QUICK_LOGIN": "false",
        "REAL_SNAPSHOT_CACHE_DIR": str(base_tmp / "cache"),
        "HERMES_AUTOMATION_ROOT": str(base_tmp / "empty_automation"),
        "SKU_PANEL_WEB_DATA_DIR": str(base_tmp / "empty_sku_data"),
        "SKU_PANEL_WEB_ASSETS_DIR": str(base_tmp / "empty_sku_assets"),
        "REPRICE_TRACKING_DIR": str(base_tmp / "empty_s1"),
        "BIG_GOODS_EXEC_ROOT": str(base_tmp / "empty_s2"),
        "UNSHIPPED_DELIVERY_ROOT": str(base_tmp / "empty_s3"),
        "HERMES_PROJECTS_ROOT": str(base_tmp / "empty_hermes"),
        "HERMES_SYNC_BUNDLE_PATH": str(base_tmp / "empty_bundle.jsonl.gz"),
        "HERMES_RECONCILE_BENCHMARK_PATH": str(base_tmp / "empty_bench.json"),
    }
    saved_env = {k: os.environ.get(k) for k in env_overrides}
    os.environ.update(env_overrides)

    eng = None
    prev_override = None
    has_prev_override = False
    try:
        from fastapi.testclient import TestClient
        from sqlalchemy.orm import sessionmaker

        from app.database import build_engine, get_db, init_db
        from app.main import app

        eng = build_engine(db_url)
        init_db(target_engine=eng)
        local_session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

        with local_session() as db:
            accounts = _seed_synthetic_smoke_db(db)

        def _override_get_db():
            db = local_session()
            try:
                yield db
            finally:
                db.close()

        has_prev_override = get_db in app.dependency_overrides
        prev_override = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = _override_get_db
        _clear_service_caches()

        checks: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []

        for acc in accounts:
            client = TestClient(app)
            login_resp = client.post(
                "/api/auth/login",
                json={"login_name": acc["login_name"], "password": SYNTHETIC_PASSWORD},
            )
            if login_resp.status_code != 200:
                failures.append(
                    {
                        "role": acc["role"],
                        "endpoint": "/api/auth/login",
                        "status": login_resp.status_code,
                        "reason": f"login failed: {login_resp.text[:160]}",
                    }
                )
                continue

            token = login_resp.json().get("token", "")
            headers = {"Authorization": f"Bearer {token}"} if token else {}

            for ep in SMOKE_ENDPOINTS:
                resp = client.get(ep, headers=headers)
                leaked: list[str] = []
                if not acc["is_admin"]:
                    body = resp.text
                    for tok in FORBIDDEN_NON_ADMIN_TOKENS:
                        if tok in body:
                            leaked.append(tok)

                ok = resp.status_code == 200 and not leaked
                entry = {
                    "role": acc["role"],
                    "endpoint": ep,
                    "status": resp.status_code,
                    "leaked_tokens": leaked,
                    "ok": ok,
                }
                checks.append(entry)
                if not ok:
                    reason = (
                        f"HTTP {resp.status_code}"
                        if resp.status_code != 200
                        else f"non-admin path leak: {leaked}"
                    )
                    failures.append({**entry, "reason": reason})

            is_mgr_or_adm = acc["role"] in ("manager", "admin")
            for ep in MANAGER_ADMIN_SMOKE_ENDPOINTS:
                resp = client.get(ep, headers=headers)
                expected = 200 if is_mgr_or_adm else 403
                leaked = []
                if expected == 200 and not acc["is_admin"]:
                    body = resp.text
                    # §5.21 sync-health 为非 sys-admin 显式返回 warehouse_sync.bundle.file_path=null
                    tokens_to_check = (
                        tuple(t for t in FORBIDDEN_NON_ADMIN_TOKENS if t != "file_path")
                        if ep == "/api/admin/sync-health"
                        else FORBIDDEN_NON_ADMIN_TOKENS
                    )
                    for tok in tokens_to_check:
                        if tok in body:
                            leaked.append(tok)
                    if ep == "/api/admin/sync-health":
                        ws_fp = ((resp.json().get("warehouse_sync") or {}).get("bundle") or {}).get("file_path")
                        if ws_fp is not None:
                            leaked.append("warehouse_sync.bundle.file_path!=null")
                ok = resp.status_code == expected and not leaked
                entry = {
                    "role": acc["role"],
                    "endpoint": ep,
                    "status": resp.status_code,
                    "expected_status": expected,
                    "leaked_tokens": leaked,
                    "ok": ok,
                }
                checks.append(entry)
                if not ok:
                    reason = (
                        f"HTTP {resp.status_code} (expected {expected})"
                        if resp.status_code != expected
                        else f"non-admin path leak: {leaked}"
                    )
                    failures.append({**entry, "reason": reason})

            if acc["role"] == "operator":
                changed = client.post("/api/auth/change-password", headers=headers, json={
                    "old_password": SYNTHETIC_PASSWORD, "new_password": "SmokeChanged_942",
                })
                if changed.status_code != 200 or client.get("/api/auth/me").json()["user"]["must_change_password"]:
                    failures.append({"role": "operator", "reason": "self-service password change failed"})

        return {
            "ok": len(failures) == 0,
            "roles_tested": [a["role"] for a in accounts],
            "total_checks": len(checks),
            "passed_checks": sum(1 for c in checks if c["ok"]),
            "failures": failures,
        }
    finally:
        _clear_service_caches()
        try:
            from app.database import get_db
            from app.main import app

            if has_prev_override:
                app.dependency_overrides[get_db] = prev_override
            else:
                app.dependency_overrides.pop(get_db, None)
        except Exception:
            pass
        if eng is not None:
            eng.dispose()
        for k, v in saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if managed_tmp is not None:
            managed_tmp.cleanup()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only port-free four-role TestClient smoke gate")
    p.add_argument("--repo", type=Path, help="Repository root (auto-detected by default)")
    p.add_argument("--json", action="store_true", help="Emit JSON output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo_root = (args.repo or find_repo_root()).resolve()
    result = run_smoke_roles(repo_root)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif result["ok"]:
        print(
            f"[PASS] Smoke roles: {result['passed_checks']}/{result['total_checks']} checks passed "
            f"across {len(result['roles_tested'])} roles ({', '.join(result['roles_tested'])}), 0 non-admin path leaks"
        )
    else:
        print(f"[FAIL] Smoke roles: {len(result['failures'])} failure(s):")
        for fail in result["failures"]:
            print(f"  - [{fail['role']}] {fail['endpoint']}: {fail['reason']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
