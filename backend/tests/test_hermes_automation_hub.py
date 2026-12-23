"""M7 Hermes 6 大自动化定时任务只读解析、降级、三层权限、脱敏与派单回查全合成单测（零真实 PII）。"""
from __future__ import annotations

import json
import os
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker


def _save_xlsx(path: Path, sheets: list[tuple[str, list[list[Any]]]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    for idx, (title, rows) in enumerate(sheets):
        ws = wb.active if idx == 0 else wb.create_sheet(title)
        ws.title = title
        for r in rows:
            ws.append(r)
    wb.save(path)
    wb.close()
    return path


def _write_json(path: Path, obj: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _build_synthetic_automation_root(root: Path, now_iso: str) -> None:
    """在 tmp_path 下构造完整 100% 合成的 A1–A6 产出目录树（绝无真实姓名/订单号/真实文档 ID）。"""
    today_d = now_iso[:10]
    today_d8 = today_d.replace("-", "")

    # A1: 每日补空与台账同步（summary.json + 4 表 Excel）
    a1_run = root / "v2_daily_blank_runtime" / "runs" / f"{today_d8}_065002_apply"
    _write_json(
        a1_run / "summary.json",
        {
            "status": "completed",
            "completed_at": now_iso,
            "run_date": today_d,
            "run_dir": str(a1_run),
            "weekly_reference_period": "20261209",
            "ledger_active_keys": 320,
            "small_goods_plan_summary": {
                "集团一部": {"planned_blank_ids": 12, "skipped_inactive_operator_ids": 2, "by_reason": {"3_align_live_peer": 10, "1_ledger_lock": 2}},
                "集团八部": {"planned_blank_ids": 5, "skipped_inactive_operator_ids": 1, "by_reason": {"3_align_live_peer": 5}},
            },
            "big_goods_plan_summary": {
                "集团一部": {"planned_blank_ids": 3, "skipped_inactive_operator_ids": 1, "by_reason": {"align_top_sales_peer": 3}},
                "集团八部": {"planned_blank_ids": 0, "skipped_inactive_operator_ids": 0, "by_reason": {}},
            },
            "ledger_sync_plan_summary": {
                "集团一部": {"planned_ledger_sync_ids": 1},
                "集团八部": {"planned_ledger_sync_ids": 0},
            },
            "execution": {
                "small": {
                    "集团一部": {"planned_ids": 12, "verified_ids": 12, "mismatched_count": 0, "outside_changed_count": 0},
                    "集团八部": {"planned_ids": 5, "verified_ids": 5, "mismatched_count": 0, "outside_changed_count": 0},
                },
                "big": {
                    "集团一部": {"planned_ids": 3, "verified_ids": 3, "mismatched_count": 0, "outside_changed_count": 0},
                    "集团八部": {"planned_ids": 0, "verified_ids": 0, "mismatched_count": 0, "outside_changed_count": 0},
                },
                "ledger_sync": {
                    "集团一部": {"planned_ids": 1, "verified_ids": 1, "mismatched_count": 0, "outside_changed_count": 0},
                    "集团八部": {"planned_ids": 0, "verified_ids": 0, "mismatched_count": 0, "outside_changed_count": 0},
                },
            },
            "remaining_null_audit": {
                "集团一部": {"total_remaining_null_rows": 7},
                "集团八部": {"total_remaining_null_rows": 3},
            },
        },
    )
    _save_xlsx(
        a1_run / f"V2每日定位补空与台账同步明细_{today_d}.xlsx",
        [
            ("每日补空与台账同步汇总", [["指标项", "集团一部", "集团八部"], ["补空核验", 15, 5]]),
            (
                "本次补空原ID明细",
                [
                    ["所属集团", "货型", "国家", "子SKU", "平台", "销售人员", "原ID", "7天日均单销", "补入定位", "命中规则来源", "首次上架日"],
                    ["集团一部", "小货(2)", "泰国", "SYN-BK-001", "Shopee", "运营甲(Shopee)", "1001", "0.45", "清仓款", "3_align_live_peer", "2026-08-01"],
                    ["集团一部", "大货(1)", "菲律宾", "SYN-BK-002", "TikTok", "运营乙(TikTok)", "1002", 1.2, "利润款", "align_top_sales_peer", "2026-10-10"],
                    ["集团八部", "小货(2)", "越南", "SYN-BK-003", "Shopee", "八部运营甲", "1003", 0.0, "淘汰款", "5_outside_old_dormant", "2026-06-01"],
                    [None, None, None, None, None, None, None, None, None, None, None],
                ],
            ),
            (
                "本次台账同步原ID明细",
                [
                    ["所属集团", "国家", "子SKU", "平台", "销售人员", "原ID", "原定位", "新定位", "同步类型", "台账原因/恢复依据", "台账创建人", "台账行号"],
                    ["集团一部", "泰国", "SYN-LS-001", "Shopee", "运营甲", "2001", "平销款", "淘汰款", "ledger_enable_lock", "合成清仓登记", "运营甲", 18],
                ],
            ),
            (
                "按规则暂跳过与挂起明细",
                [
                    ["所属集团", "货型", "国家", "子SKU", "平台", "销售人员", "原ID", "7天日均单销", "跳过/挂起原因"],
                    ["集团一部", "小货(2)", "马来", "SYN-SK-001", "Lazada", "离职运营丙", "3001", 0.0, "非在职运营跳过"],
                    ["集团八部", "小货(2)", "泰国", "SYN-SK-002", "Shopee", "八部运营乙", "3002", 0.1, "待周更确认"],
                ],
            ),
        ],
    )

    # A2: 每周五 V2 定位修改
    _write_json(
        root / "v2_weekly_runtime" / "weekly_receipts" / f"pos_done_{today_d8}.json",
        {
            "period": today_d8,
            "completed_at": now_iso,
            "run_dir": str(root / "v2_weekly_runtime" / "secret_dir"),
            "execution": {
                "集团一部": {
                    "selected_4keys": 500, "accepted_4keys": 498, "rejected_4keys": 2,
                    "expected_orig_ids": 900, "verified_orig_ids": 890,
                    "plm_hard_locked_eliminated_ids": 10, "mismatched_count": 0, "outside_changed_count": 0,
                },
                "集团八部": {
                    "selected_4keys": 200, "accepted_4keys": 200, "rejected_4keys": 0,
                    "expected_orig_ids": 320, "verified_orig_ids": 318,
                    "plm_hard_locked_eliminated_ids": 2, "mismatched_count": 0, "outside_changed_count": 0,
                },
            },
            "r0_sheet": {
                "online_name": "合成R0确认表",
                "alidocs_url": "https://alidocs.dingtalk.com/i/nodes/SYN_DOC_R0_001",
                "row_count": 4,
                "dm_sent": [{"name": "主管甲", "userid": "syn_u1"}, {"name": "主管乙", "userid": "syn_u2"}],
            },
        },
    )

    # A3: 每周一 Shopee 5 档调价
    _write_json(
        root / "v2_weekly_runtime" / "weekly_receipts" / f"reprice_done_{today_d8}.json",
        {
            "status": "completed",
            "period": today_d8,
            "completed_at": now_iso,
            "clearance_sku_rows": 880,
            "notification": {"online_sheet_url": "https://alidocs.dingtalk.com/i/nodes/SYN_DOC_REP_001"},
            "submitted_batches": [
                {
                    "bkey": "合成账号1_TH", "account": "合成账号1", "site": "TH", "country": "泰国",
                    "strategyId": "SYN-STRAT-TH-01", "clean_shop_count": 15, "skipped_occupied_count": 1,
                    "t1_skus": ["S1", "S2", "S3"],
                    "tiers": {"1": ["S1", "S2", "S3"], "2": ["S4", "S5"], "3": ["S6"], "4": ["S7", "S8", "S9", "S10"], "5": ["S11"]},
                },
                {
                    "bkey": "合成账号2_PH", "account": "合成账号2", "site": "PH", "country": "菲律宾",
                    "strategyId": "SYN-STRAT-PH-01", "clean_shop_count": 10, "skipped_occupied_count": 0,
                    "t1_skus": ["P1", "P2"],
                    "tiers": {"1": ["P1", "P2"], "2": ["P3"], "3": [], "4": ["P4", "P5"], "5": ["P6", "P7"]},
                },
            ],
        },
    )

    # A4: 大货 20 天日更（2 天历史）
    a4_dir = root / "shopee_reprice_big_goods" / "sheet_20d_sync" / "receipts"
    _write_json(
        a4_dir / "sync_receipt_20261215.json",
        {
            "status": "applied",
            "run_at": "2026-12-15T10:00:00+08:00",
            "workbook_url": "https://alidocs.dingtalk.com/i/nodes/SYN_DOC_BG20D_001",
            "note_text": "Day 2 合成更新",
            "window": {"active": True, "day_index": 2, "total_days": 20, "start_date": "2026-12-14", "end_date": "2027-01-02"},
            "diff_summary": {
                "sku_row_count": 200, "zero_inv_count": 20, "gap_gt0_count": 120,
                "inv_total": {"before": 10000, "after": 9800, "delta": -200},
                "inv_value": {"before": 500000, "after": 490000, "delta": -10000},
                "weighted_turnover_plm_days": {"before": 80.5, "after": 79.2},
                "weighted_turnover_b01_days": {"before": 82.0, "after": 81.1},
            },
        },
    )
    _write_json(
        a4_dir / f"sync_receipt_{today_d8}.json",
        {
            "status": "applied",
            "run_at": now_iso,
            "workbook_url": "https://alidocs.dingtalk.com/i/nodes/SYN_DOC_BG20D_001",
            "note_text": "Day 3 合成更新",
            "backup_path": str(a4_dir / "secret_backup.xlsx"),
            "window": {"active": True, "day_index": 3, "total_days": 20, "start_date": "2026-12-14", "end_date": "2027-01-02"},
            "diff_summary": {
                "sku_row_count": 200, "zero_inv_count": 25, "gap_gt0_count": 115,
                "inv_total": {"before": 9800, "after": 9500, "delta": -300},
                "inv_value": {"before": 490000, "after": 475000, "delta": -15000},
                "weighted_turnover_plm_days": {"before": 79.2, "after": 76.8},
                "weighted_turnover_b01_days": {"before": 81.1, "after": 78.4},
            },
        },
    )

    # A5 策略注册表（list 格式）
    _write_json(
        root / "aibp00704_active_strategies_registry.json",
        [
            {"strategyId": "SYN-REG-01", "account": "合成账号1", "pipeline": "unshipped_morning", "pairCount": 60, "submittedAt": now_iso, "turnedOff": False, "turnedOffAt": ""},
            {"strategyId": "SYN-REG-02", "account": "合成账号2", "pipeline": "shipped_daily", "pairCount": 42, "submittedAt": "2026-12-15 09:30:00", "turnedOff": True, "turnedOffAt": "2026-12-15 10:15:00"},
        ],
    )

    # A6 已发货亏损自动调价日更（2 个日期：today_d 与 2026-12-14）
    for sdate, run_sub, fail_cnt, succ_cnt in ((today_d, f"run_{today_d8}_092501", 3, 25), ("2026-12-14", "run_20261215_092501", 1, 18)):
        a6_run = root / "aibp00704_shipped_daily" / sdate / run_sub
        _write_json(
            a6_run / "shipped_run_manifest.json",
            {
                "shipDate": sdate,
                "completedAt": now_iso if sdate == today_d else "2026-12-15 10:00:00",
                "workDir": str(a6_run),
                "totalCombinations": 100,
                "evalCounts": {"重算不亏_无需调价": 70, "重算亏损_需达3%毛利": 20, "免提价_海外仓清仓淘汰款": 10},
                "zhutingSummary": {
                    "candidates": 20, "lt3pct": 8, "ge3pctAlreadyOk": 12,
                    "submittedPairs": 8, "rejectedMarkdownTasks": 0, "reusedFromSameDayUnshipped": 1,
                    "outcomes": {"SUCCESS": 5, "FAILED": 3},
                },
                "workbookManifest": {
                    "workbookName": f"01_昨日已发货亏损自动调价日报_{sdate}.xlsx",
                    "workbookPath": str(a6_run / "dingtalk_handoff" / f"01_昨日已发货亏损自动调价日报_{sdate}.xlsx"),
                    "failedManualCount": fail_cnt,
                    "succeededTotalCount": succ_cnt,
                    "autoRaisedTo3PctCount": 10,
                    "alreadyGe3PctSkipCount": succ_cnt - 10,
                    "exemptLossCount": 10,
                    "dedupUnshippedDispatchedCount": 1,
                },
            },
        )
        _save_xlsx(
            a6_run / "dingtalk_handoff" / f"01_昨日已发货亏损自动调价日报_{sdate}.xlsx",
            [
                (
                    "1_按负责人汇总(需人工改价)",
                    [
                        ["集团", "主管", "通知对象(负责人)", "问题类型", "需人工改价商品数", "涉及昨日亏损发货单数", "昨日重算亏损合计_CNY"],
                        ["集团一部", "主管甲", "运营甲(Shopee)", "商品参与平台活动锁定", 1, 4, "-120.50"],
                        ["集团一部", "主管乙", "运营乙(Shopee)", "同链接5倍限价", 1, 2, "-65.25"],
                        ["集团一部", "未归属", "未匹配外部人", "商品状态异常", 1, 1, "-30.00"],
                    ],
                ),
                (
                    "2_需人工改价明细(活动锁价等)",
                    [
                        ["发货日期", "集团", "主管", "通知对象(负责人)", "店铺", "销售员", "履约类型", "本地子SKU", "昨日发货单数", "昨日售卖件数", "总收入_CNY", "原一次毛利_CNY", "标准营销预算率", "重算一毛_CNY", "问题类型", "具体原因", "怎么处理(大白话)"],
                        [sdate, "集团一部", "主管甲", "运营甲(Shopee)", "SYN-SH-A1", "运营甲(Shopee)", "海外仓", "SYN-SKU-A1", 4, 5, "500.00", "-100.0", "5%", "-120.50", "商品参与平台活动锁定", "活动期间禁改价", "先退出活动再提价至3%"],
                        [sdate, "集团一部", "主管乙", "运营乙(Shopee)", "SYN-SH-B1", "运营乙(Shopee)", "海外仓", "SYN-SKU-B1", 2, 2, "260.00", "-50.0", "5%", "-65.25", "同链接5倍限价", "高低价差超5倍", "拆分链接或调整高价变体"],
                        [sdate, "集团一部", "", "未匹配外部人", "SYN-SH-U1", "未匹配外部人", "国内仓", "SYN-SKU-U1", 1, 1, "80.00", "-20.0", "5%", "-30.00", "商品状态异常", "商品已下架", "核对商品状态"],
                    ],
                ),
                (
                    "3_已自动达标3%明细(免操作)",
                    [
                        ["发货日期", "集团", "部门", "主管", "店铺", "店铺负责人", "销售员", "国家", "履约类型", "实体仓库", "本地子SKU", "发货单数", "售卖件数", "总收入_CNY", "原一次毛利_CNY", "标准营销预算率", "重算一毛_CNY", "执行方式", "策略编号", "结果说明"],
                        [sdate, "集团一部", "合成一部", "主管甲", "SYN-SH-A1", "运营甲", "运营甲", "TH", "海外仓", "TH仓", "SYN-SKU-OK1", 3, 3, "300.00", "-12.0", "5%", "-15.0", "自动提价达标", "SYN-STRAT-1", "已提至3%"],
                    ],
                ),
                (
                    "4_规则免涨留档(新店新品_清淘)",
                    [
                        ["发货日期", "集团", "部门", "主管", "店铺", "店铺负责人", "销售员", "履约类型", "实体仓库", "本地子SKU", "发货单数", "售卖件数", "总收入_CNY", "原一次毛利_CNY", "标准营销预算率", "重算一毛_CNY", "店龄口径", "产品定位或品龄", "免涨原因"],
                        [sdate, "集团一部", "合成二部", "主管乙", "SYN-SH-B1", "运营乙", "运营乙", "海外仓", "PH仓", "SYN-SKU-EX1", 2, 2, "180.00", "-25.0", "5%", "-28.0", "老店", "清仓款", "海外仓清仓/淘汰免涨"],
                    ],
                ),
            ],
        )


@pytest.fixture()
def hub_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离 SQLite 库 + 合成组织（admin/manager/sup_a/sup_b/op_a/op_b）+ 合成自动化目录。"""
    db_path = tmp_path / "hub_test.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")

    from app.database import build_engine, get_db, init_db
    from app.models import Department, User
    from app.routers import admin, auth, automation, automation_hub, dashboard
    from app.security import hash_password
    from app.services.hermes_automation_hub import clear_hub_memory_cache
    from app.services.real_data_ingestor import clear_memory_cache
    from app.time_utils import bj_now

    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    pwd = hash_password("SynthPass123")
    with Sess() as db:
        d_root = Department(dingtalk_dept_id=7000, name="合成事业部", depth=0, dept_path="合成事业部")
        db.add(d_root)
        db.flush()
        d1 = Department(dingtalk_dept_id=7001, parent_dingtalk_dept_id=7000, name="合成一部", depth=1, dept_path="合成事业部-合成一部")
        d2 = Department(dingtalk_dept_id=7002, parent_dingtalk_dept_id=7000, name="合成二部", depth=1, dept_path="合成事业部-合成二部")
        db.add_all([d1, d2])
        db.flush()
        admin_u = User(login_name="管理员甲", display_name="管理员甲", role="admin", department_id=d_root.id, is_admin=True, password_hash=pwd)
        mgr_u = User(login_name="经理甲", display_name="经理甲", role="manager", department_id=d_root.id, is_admin=False, password_hash=pwd)
        sup_a = User(login_name="主管甲", display_name="主管甲", role="supervisor", department_id=d1.id, password_hash=pwd)
        sup_b = User(login_name="主管乙", display_name="主管乙", role="supervisor", department_id=d2.id, password_hash=pwd)
        db.add_all([admin_u, mgr_u, sup_a, sup_b])
        db.flush()
        op_a = User(login_name="运营甲", display_name="运营甲", role="operator", department_id=d1.id, supervisor_id=sup_a.id, password_hash=pwd)
        op_b = User(login_name="运营乙", display_name="运营乙", role="operator", department_id=d2.id, supervisor_id=sup_b.id, password_hash=pwd)
        db.add_all([op_a, op_b])
        db.commit()

    auto_root = tmp_path / "hermes_auto"
    cache_dir = tmp_path / "snap_cache"
    now_iso = (bj_now() - timedelta(hours=1)).replace(microsecond=0).isoformat()
    _build_synthetic_automation_root(auto_root, now_iso)

    monkeypatch.setenv("REAL_SNAPSHOT_ENABLED", "true")
    monkeypatch.setenv("HERMES_AUTOMATION_ROOT", str(auto_root))
    monkeypatch.setenv("HERMES_PROJECTS_ROOT", str(tmp_path / "no_hermes_proj"))
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("REAL_SNAPSHOT_RECHECK_SECONDS", "0")
    monkeypatch.setenv("REPRICE_TRACKING_DIR", str(tmp_path / "empty_s1"))
    monkeypatch.setenv("BIG_GOODS_EXEC_ROOT", str(tmp_path / "empty_s2"))
    monkeypatch.setenv("UNSHIPPED_DELIVERY_ROOT", str(tmp_path / "empty_s3"))
    clear_hub_memory_cache()
    clear_memory_cache()

    app = FastAPI()
    for rtr in (auth.router, automation.router, automation_hub.router, dashboard.router, admin.router):
        app.include_router(rtr)

    def _override_db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {
            "client": client,
            "tmp_path": tmp_path,
            "auto_root": auto_root,
            "cache_dir": cache_dir,
            "today_d": now_iso[:10],
            "now_iso": now_iso,
        }

    clear_hub_memory_cache()
    clear_memory_cache()
    eng.dispose()


def _login(client: TestClient, login_name: str) -> None:
    r = client.post("/api/auth/login", json={"login_name": login_name, "password": "SynthPass123"})
    assert r.status_code == 200, r.text


def test_cron_hub_positioning_updates_and_path_sanitization(hub_env):
    client: TestClient = hub_env["client"]
    tmp_path: Path = hub_env["tmp_path"]
    today_d: str = hub_env["today_d"]

    # 1) 经理视角：全部 6 大任务 + 策略注册表 + 严格路径脱敏（不含 tmp_path 或 file_path）
    _login(client, "经理甲")
    r_hub = client.get("/api/automation/cron-hub")
    assert r_hub.status_code == 200
    hub_text = r_hub.text
    assert str(tmp_path) not in hub_text
    hub_data = r_hub.json()
    assert hub_data["summary"]["total_jobs"] == 6
    assert hub_data["summary"]["fresh_count"] == 5  # A1/A2/A3/A4/A6 fresh，A5(S3 empty) missing
    assert hub_data["summary"]["missing_count"] == 1
    assert hub_data["summary"]["active_strategy_count"] == 1
    assert [j["code"] for j in hub_data["jobs"]] == ["A1", "A2", "A3", "A4", "A5", "A6"]
    assert all("file_path" not in j for j in hub_data["jobs"])
    assert "file_path" not in hub_data["strategy_registry"]["source"]
    assert hub_data["strategy_registry"]["total"] == 2
    assert hub_data["strategy_registry"]["active_count"] == 1
    assert hub_data["strategy_registry"]["turned_off_count"] == 1

    # 系统管理员在 cron-hub 可见 file_path 诊断字段
    _login(client, "管理员甲")
    r_adm = client.get("/api/automation/cron-hub")
    assert r_adm.status_code == 200
    assert "file_path" in r_adm.json()["jobs"][0]
    assert "file_path" in r_adm.json()["strategy_registry"]["source"]

    # 2) /api/pallet/positioning-updates：A1 + A2 + A3 + A4 解析 + 分页筛选 + 路径脱敏
    _login(client, "经理甲")
    r_pos = client.get("/api/pallet/positioning-updates?detail_kind=backfill&page=1&page_size=2")
    assert r_pos.status_code == 200
    assert str(tmp_path) not in r_pos.text
    pos = r_pos.json()
    assert pos["daily_blank"]["run_date"] == today_d
    assert pos["daily_blank"]["totals"]["planned_ids"] == 21
    assert pos["daily_blank"]["totals"]["verified_ids"] == 21
    assert pos["daily_blank"]["totals"]["remaining_null_rows"] == 10
    assert pos["daily_blank"]["totals"]["ledger_sync_ids"] == 1
    assert pos["daily_blank"]["details"]["counts"] == {"backfill": 3, "ledger_sync": 1, "skipped": 2}
    assert pos["daily_blank"]["details"]["total"] == 3
    assert len(pos["daily_blank"]["details"]["items"]) == 2

    # B1 权限红线：主管甲只见本团队（运营甲）的 A1 明细；一线运营乙只见本人名下明细（不可见他人与未匹配行）
    _login(client, "主管甲")
    r_pos_sup = client.get("/api/pallet/positioning-updates?detail_kind=backfill&page=1&page_size=20")
    assert r_pos_sup.status_code == 200
    pos_sup = r_pos_sup.json()["daily_blank"]
    assert pos_sup["totals"]["verified_ids"] == 21  # 公司汇总全员可见
    assert pos_sup["details"]["counts"] == {"backfill": 1, "ledger_sync": 1, "skipped": 0}
    assert [x["sku"] for x in pos_sup["details"]["items"]] == ["SYN-BK-001"]

    _login(client, "运营乙")
    r_pos_op = client.get("/api/pallet/positioning-updates?detail_kind=backfill&page=1&page_size=20")
    assert r_pos_op.status_code == 200
    pos_op = r_pos_op.json()["daily_blank"]
    assert pos_op["details"]["counts"] == {"backfill": 1, "ledger_sync": 0, "skipped": 0}
    assert [x["sku"] for x in pos_op["details"]["items"]] == ["SYN-BK-002"]

    _login(client, "经理甲")
    # 按集团与 detail_kind / search 筛选
    r_g1 = client.get("/api/pallet/positioning-updates?detail_kind=ledger_sync&group=集团一部")
    assert r_g1.status_code == 200
    assert r_g1.json()["daily_blank"]["details"]["total"] == 1
    assert r_g1.json()["daily_blank"]["details"]["items"][0]["old_position"] == "平销款"
    assert r_g1.json()["daily_blank"]["details"]["items"][0]["new_position"] == "淘汰款"

    r_sk = client.get("/api/pallet/positioning-updates?detail_kind=skipped&search=离职运营丙")
    assert r_sk.json()["daily_blank"]["details"]["total"] == 1
    assert r_sk.json()["daily_blank"]["details"]["items"][0]["sku"] == "SYN-SK-001"

    # A2 / A3 / A4 精确核验
    assert pos["weekly_positioning"]["groups"][0]["plm_hard_locked_ids"] == 10
    assert pos["weekly_positioning"]["r0_sheet"]["dm_sent_count"] == 2
    assert pos["monday_reprice"]["batch_count"] == 2
    assert pos["monday_reprice"]["total_shops"] == 25
    assert pos["monday_reprice"]["total_t1_skus"] == 5
    assert pos["monday_reprice"]["tier_totals"] == {"1": 5, "2": 3, "3": 1, "4": 6, "5": 3}
    assert pos["big_goods_20d"]["window"]["day_index"] == 3
    assert pos["big_goods_20d"]["diff"]["inv_value_delta"] == -15000.0
    assert len(pos["big_goods_20d"]["history"]) == 2


def test_shipped_automation_three_tier_scope_and_dispatch_ref_key(hub_env):
    client: TestClient = hub_env["client"]
    tmp_path: Path = hub_env["tmp_path"]
    today_d: str = hub_env["today_d"]

    # 1) 管理层：看全量 3 条（含未匹配外部人）+ 多日期切换
    _login(client, "经理甲")
    r_mgr = client.get("/api/losses/shipped-automation")
    assert r_mgr.status_code == 200
    assert str(tmp_path) not in r_mgr.text
    mgr_body = r_mgr.json()
    assert mgr_body["date_options"] == [today_d, "2026-12-14"]
    assert mgr_body["current"]["workbook_summary"]["failed_manual_count"] == 3
    assert len(mgr_body["current"]["owner_summary"]) == 3

    r_prev = client.get("/api/losses/shipped-automation?ship_date=2026-12-14")
    assert r_prev.json()["current"]["ship_date"] == "2026-12-14"
    assert r_prev.json()["current"]["workbook_summary"]["failed_manual_count"] == 1
    assert r_prev.json()["current"]["workbook_summary"]["recalc_not_loss_count"] == 70

    # M4：后端明确返回 recalc_not_loss_count（从 evalCounts 精确提取，前端不猜）
    r_cur_mgr = client.get("/api/losses/shipped-automation").json()["current"]
    assert r_cur_mgr["workbook_summary"]["recalc_not_loss_count"] == 70

    # Minor 1：超长店铺+SKU row_key 使用 CRC32 防碰撞且 <= 120 字符
    from app.services.hermes_automation_hub import _make_shipped_row_key
    k1 = _make_shipped_row_key("2026-12-15", "S" * 95, "SKU-ALPHA-001")
    k2 = _make_shipped_row_key("2026-12-15", "S" * 95, "SKU-ALPHA-002")
    assert len(k1) <= 120 and len(k2) <= 120 and k1 != k2

    r_items_mgr = client.get("/api/losses/shipped-automation/items?kind=failed")
    assert r_items_mgr.status_code == 200
    assert r_items_mgr.json()["total"] == 3
    assert r_items_mgr.json()["items"][0]["sku"] == "SYN-SKU-A1"  # -120.5 亏损最重排第一
    ref_key_a1 = r_items_mgr.json()["items"][0]["row_key"]
    assert ref_key_a1 == f"shipped_reprice:{today_d}:SYN-SH-A1:SYN-SKU-A1"
    assert r_items_mgr.json()["items"][0]["dispatched_item_id"] is None

    # auto_ok 与 exempt 表
    assert client.get("/api/losses/shipped-automation/items?kind=auto_ok").json()["total"] == 1
    assert client.get("/api/losses/shipped-automation/items?kind=exempt").json()["total"] == 1

    # 2) 主管甲：仅看本团队（运营甲），看不到运营乙与未匹配外部人
    _login(client, "主管甲")
    sup_sum = client.get("/api/losses/shipped-automation").json()
    assert [x["owner_name"] for x in sup_sum["current"]["owner_summary"]] == ["运营甲"]
    sup_items = client.get("/api/losses/shipped-automation/items?kind=failed").json()
    assert sup_items["total"] == 1
    assert sup_items["items"][0]["sku"] == "SYN-SKU-A1"
    assert client.get("/api/losses/shipped-automation/items?kind=exempt").json()["total"] == 0

    # 3) 一线运营乙：只看本人名下，严禁看到运营甲或未匹配行
    _login(client, "运营乙")
    op_sum = client.get("/api/losses/shipped-automation").json()
    assert [x["owner_name"] for x in op_sum["current"]["owner_summary"]] == ["运营乙"]
    op_items = client.get("/api/losses/shipped-automation/items?kind=failed").json()
    assert op_items["total"] == 1
    assert op_items["items"][0]["sku"] == "SYN-SKU-B1"
    assert client.get("/api/losses/shipped-automation/items?kind=exempt").json()["total"] == 1

    # 4) 派单 + snap:shipped_reprice: 回查 + 重复派单去重
    _login(client, "主管甲")
    disp = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "loss.shipped",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": "运营甲",
                    "title": "已发货锁价商品人工改价 SYN-SKU-A1",
                    "source_category": "reprice_failed",
                    "shop_name": "SYN-SH-A1",
                    "sku": "SYN-SKU-A1",
                    "ref_key": ref_key_a1,
                    "data_page": "loss.shipped",
                    "highlight_key": ref_key_a1,
                }
            ],
        },
    )
    assert disp.status_code == 200, disp.text
    wid = disp.json()["item_ids"][0]

    # 再次查询 items，dispatched_item_id 精确回填
    after_items = client.get("/api/losses/shipped-automation/items?kind=failed").json()["items"]
    assert after_items[0]["dispatched_item_id"] == wid

    # 重复派单自动去重
    dup = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "loss.shipped",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": "运营甲",
                    "title": "重复派单测试",
                    "source_category": "reprice_failed",
                    "shop_name": "SYN-SH-A1",
                    "sku": "SYN-SKU-A1",
                    "ref_key": ref_key_a1,
                }
            ],
        },
    )
    assert dup.status_code == 200
    assert dup.json()["created_count"] == 0
    assert dup.json()["skipped_duplicates"] == [ref_key_a1]


def test_degradation_fallback_dict_registry_and_admin_refresh(hub_env, monkeypatch: pytest.MonkeyPatch):
    from app.services.hermes_automation_hub import clear_hub_memory_cache

    client: TestClient = hub_env["client"]
    tmp_path: Path = hub_env["tmp_path"]
    auto_root: Path = hub_env["auto_root"]

    _login(client, "经理甲")
    # 1) 首次触发写入原子磁盘缓存
    assert client.get("/api/automation/cron-hub").status_code == 200

    # 2) 移走目录但保留缓存 -> 优雅降级为 stale 且仍可返回缓存数据（绝不 500）
    moved_root = tmp_path / "hermes_auto_moved"
    shutil.move(str(auto_root), str(moved_root))
    clear_hub_memory_cache()
    r_stale = client.get("/api/pallet/positioning-updates")
    assert r_stale.status_code == 200
    assert r_stale.json()["sources"]["daily_blank"]["status"] == "stale"
    assert r_stale.json()["daily_blank"]["totals"]["verified_ids"] == 21
    assert str(tmp_path) not in r_stale.text

    # 3) 目录与缓存均清空 -> 全部降级为 missing（绝不 500）
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(tmp_path / "empty_cache"))
    clear_hub_memory_cache()
    r_miss = client.get("/api/automation/cron-hub")
    assert r_miss.status_code == 200
    assert r_miss.json()["summary"]["missing_count"] == 6
    assert client.get("/api/losses/shipped-automation").json()["current"] is None
    assert client.get("/api/losses/shipped-automation/items").json()["total"] == 0

    # 4) HERMES_AUTOMATION_ROOT 缺失时，只读回退 HERMES_PROJECTS_ROOT / "output"，并验证 dict 格式策略注册表
    proj_root = tmp_path / "hermes_proj_fb"
    shutil.move(str(moved_root), str(proj_root / "output"))
    _write_json(
        proj_root / "output" / "aibp00704_active_strategies_registry.json",
        {"items": [{"strategy_id": "SYN-DICT-1", "account": "合成账号D", "pipeline": "shipped_daily", "pair_count": 9, "turned_off": False}]},
    )
    monkeypatch.setenv("HERMES_PROJECTS_ROOT", str(proj_root))
    clear_hub_memory_cache()
    r_fb = client.get("/api/automation/cron-hub")
    assert r_fb.status_code == 200
    assert r_fb.json()["summary"]["fresh_count"] == 5
    assert r_fb.json()["strategy_registry"]["total"] == 1
    assert r_fb.json()["strategy_registry"]["items"][0]["strategy_id"] == "SYN-DICT-1"

    # 5) 损坏 JSON 且无缓存 -> status=error，绝不 500 且脱敏不泄路径
    bad_root = tmp_path / "bad_auto"
    bad_reg = bad_root / "aibp00704_active_strategies_registry.json"
    bad_reg.parent.mkdir(parents=True, exist_ok=True)
    bad_reg.write_text("NOT_A_JSON_FILE!!!", encoding="utf-8")
    monkeypatch.setenv("HERMES_AUTOMATION_ROOT", str(bad_root))
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(tmp_path / "bad_cache"))
    clear_hub_memory_cache()
    r_err = client.get("/api/automation/cron-hub")
    assert r_err.status_code == 200
    assert r_err.json()["strategy_registry"]["source"]["status"] == "error"
    assert str(tmp_path) not in r_err.text

    # 6) 管理员调用 POST /api/admin/real-snapshots/refresh 同步清理刷新 automation_hub（并保持 results 长度兼容 3）
    monkeypatch.setenv("HERMES_AUTOMATION_ROOT", str(proj_root / "output"))
    r_ref = client.post("/api/admin/real-snapshots/refresh")
    assert r_ref.status_code == 200
    ref_body = r_ref.json()
    assert ref_body["ok"] is True
    assert len(ref_body["results"]) == 3
    assert set(ref_body["automation_hub"].keys()) == {
        "daily_blank", "weekly_positioning", "monday_reprice",
        "big_goods_20d", "strategy_registry", "shipped_loss_daily",
    }
    assert ref_body["automation_hub"]["daily_blank"] == "fresh"
    assert ref_body["automation_hub"]["shipped_loss_daily"] == "fresh"
