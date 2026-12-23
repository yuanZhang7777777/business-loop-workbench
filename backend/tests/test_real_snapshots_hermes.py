"""M5-05 P2-02 三大实盘源 Hermes 生产落盘格式兼容测试（零真实 PII）。"""
from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

import openpyxl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.services.real_snapshot_hermes import map_readback_status, parse_s2_execution_readback
from app.time_utils import bj_now


@pytest.fixture(scope="module", autouse=True)
def _guard_test_env(tmp_path_factory):
    """确保在本模块首次触发 app.config 导入前锁定测试隔离环境变量。"""
    guard_dir = tmp_path_factory.mktemp("wb_snap_hermes_guard")
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{(guard_dir / 'guard.db').as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def _write_s1_pure_json(path: Path, generated_at: str, run_date: str | None = None, p04_date: str = "2026-12-14") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict = {
        "status": "ok",
        "generated_at": generated_at,
        "data_freshness": {"p04_latest_date": p04_date} if p04_date else {},
        "scenario_1_small_clearance": {
            "source_mode": "P04每日7日单销实盘",
            "effective_summary": {
                "sku_count": 210,
                "succeeded_links": 8800,
                "failed_links": 25,
                "avg_price_change_pct": -0.095,
                "delta_daily_pct": 0.185,
            },
            "control_summary": {"sku_count": 10, "delta_daily_pct": -0.11},
        },
        "online_workbook": {"workbook_url": "https://alidocs.dingtalk.com/i/nodes/SYN_HERMES_S1"},
    }
    if run_date:
        payload["run_date"] = run_date
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _write_s2_readback(
    root: Path,
    date8: str,
    finished_at: str,
    *,
    mismatch_counts: bool = False,
) -> Path:
    target = root / "shopee_reprice_big_goods" / f"leadin_{date8}" / f"execution_readback_{date8}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {
            "itemId": 900101,
            "shopName": "SYN-BG-PH-01",
            "shopLeader": "合成主管甲/合成运营甲(XH)",
            "itemSku": "SYN-MAIN-10",
            "variationSku": "SYN-VAR-101",
            "status": 3,
            "price": 179.0,
            "oldPrice": 200.0,
            "margin": 0.08,
            "oldMargin": 0.12,
            "hwcMargin": 0.05,
            "oldHwcMargin": 0.09,
            "responseResult": '{"code":0,"msg":"ok"}',
            "site": "PH",
            "cost": 80.0,
            "operator": "合成运营甲",
        },
        {
            "itemId": 900102,
            "shopName": "SYN-BG-PH-01",
            "shopLeader": "合成主管甲/合成运营甲(XH)",
            "itemSku": "SYN-MAIN-10",
            "variationSku": "SYN-VAR-101",
            "status": 4,
            "price": 179.0,
            "oldPrice": 250.0,
            "margin": 0.06,
            "oldMargin": 0.11,
            "hwcMargin": 0.04,
            "oldHwcMargin": 0.08,
            "responseResult": json.dumps({"code": 1001, "data": {"fail_message": "Shopee price_ratio exceeds 5x limit"}}),
            "site": "PH",
            "cost": 80.0,
            "operator": "合成运营甲",
        },
        {
            "itemId": 900201,
            "shopName": "SYN-BG-TH-02",
            "shopLeader": "合成主管乙/合成运营乙(Shopee)",
            "itemSku": "SYN-MAIN-20",
            "variationSku": "SYN-VAR-202",
            "status": 1,
            "price": 150.0,
            "oldPrice": 180.0,
            "responseResult": "",
            "site": "TH",
            "cost": 65.0,
            "operator": "合成运营乙",
        },
        {
            "itemId": 900202,
            "shopName": "SYN-BG-TH-02",
            "shopLeader": "合成主管乙/合成运营乙(Shopee)",
            "itemSku": "SYN-MAIN-20",
            "variationSku": "SYN-VAR-202",
            "status": 2,
            "price": 150.0,
            "oldPrice": 180.0,
            "responseResult": "",
            "site": "TH",
            "cost": 65.0,
            "operator": "合成运营乙",
        },
        {
            "itemId": 900301,
            "shopName": "SYN-BG-TH-03",
            "shopLeader": "合成主管乙/合成运营乙(Shopee)",
            "itemSku": "SYN-MAIN-30",
            "variationSku": "",
            "status": 5,
            "price": 90.0,
            "oldPrice": 220.0,
            "responseResult": '{"msg":"drop > 50% intercepted"}',
            "site": "TH",
            "cost": 55.0,
            "operator": "合成运营乙",
        },
        {
            # 未识别状态码 99 → 必须计入 failed 且保留原文作 reason
            "itemId": 900401,
            "shopName": "SYN-BG-PH-04",
            "shopLeader": "合成主管甲/合成运营甲(XH)",
            "itemSku": "SYN-MAIN-40",
            "variationSku": "SYN-VAR-401",
            "status": 99,
            "price": 120.0,
            "oldPrice": 150.0,
            "responseResult": '{"msg":"mystery state"}',
            "site": "PH",
            "cost": 40.0,
            "operator": "合成运营甲",
        },
    ]
    payload = {
        "run_start_str": finished_at,
        "finished_at": finished_at,
        "plan_count": 6,
        "approved_count": 5,
        "status_partition_counts": {"3": 1, "4": 1},
        "readback_unique_ids": 6,
        "readback_status_counts": {"3": 99} if mismatch_counts else {"1": 1, "2": 1, "3": 1, "4": 1, "5": 1, "99": 1},
        "readback_rows": rows,
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def _write_s3_hermes_shift(
    root: Path,
    run_day: str,
    folder_name: str,
    generated_at: str,
    *,
    in_handoff: bool = True,
    void_loss: str = "-310.50",
) -> Path:
    shift_dir = root / run_day / folder_name
    shift_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "runDay": run_day,
        "shift": "evening",
        "apply": True,
        "generated_at": generated_at,
        "totalOrders": 120,
        "zhutingSummary": {"candidates": 10, "outcomes": {"SUCCESS": 8, "FAILED": 2, "PENDING": 0}},
        "opsSummary": {"plannedRows": 4, "submittedRows": 4, "succeededRows": 3, "failedOrderIds": ["SYN-OPS-1"]},
        "erpSummary": {"集团一部": {"executedUnblock": 2, "executedDirect": 1, "executedOverseasLoss": 5, "executedOverseasAutoAlloc": 0}},
        "handoffManifest": {"voidCandidateCount": 1, "voidShopCount": 1, "exceptionOrderCount": 1, "s7DirectUploadRowCount": 2},
    }
    (shift_dir / "shift_run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    wb_dir = (shift_dir / "dingtalk_handoff") if in_handoff else shift_dir
    wb_dir.mkdir(parents=True, exist_ok=True)

    wb1 = openpyxl.Workbook()
    ws1 = wb1.active
    ws1.title = "按店铺集中度汇总"
    ws1.append(["集团", "店铺", "店铺负责人", "待决策重亏单数", "其中禁发单数", "直发单数", "海外仓单数", "合计预估亏损_CNY", "单均亏损_CNY", "决策说明"])
    ws1.append(["集团一部", "SYN-SHOP-H1", "合成运营甲(Shopee)", 2, 1, 0, 2, void_loss, "-155.25", "确认作废"])
    wb1.save(wb_dir / "01_重度亏损待主管确认标作废表.xlsx")
    wb1.close()

    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.title = "按负责人汇总"
    ws2.append(["集团", "通知对象", "问题类型", "待处理单数", "怎么处理"])
    ws2.append(["集团一部", "合成运营甲(Shopee)", "活动锁价改不了价", 1, "退出活动重试"])
    wb2.save(wb_dir / "02_异常需人工跟进与跨部调拨表.xlsx")
    wb2.close()

    wb3 = openpyxl.Workbook()
    ws3 = wb3.active
    ws3.title = "本班执行总览"
    ws3.append(["模块", "指标", "数值", "说明"])
    ws3.append(["班次", "日期", run_day, "Hermes格式"])
    wb3.save(wb_dir / "03_本班自动执行回执总览.xlsx")
    wb3.close()
    return wb_dir


def _configure(monkeypatch, s1: Path, s2: Path, s3: Path, cache: Path) -> None:
    from app.services.real_data_ingestor import clear_memory_cache

    monkeypatch.setenv("REAL_SNAPSHOT_ENABLED", "true")
    monkeypatch.setenv("REPRICE_TRACKING_DIR", str(s1))
    monkeypatch.setenv("BIG_GOODS_EXEC_ROOT", str(s2))
    monkeypatch.setenv("UNSHIPPED_DELIVERY_ROOT", str(s3))
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(cache))
    monkeypatch.setenv("REAL_SNAPSHOT_RECHECK_SECONDS", "0")
    clear_memory_cache()


# ============================================================================
# 1. S1 Hermes 纯 JSON latest_effect_report.json 与双文件名优先级
# ============================================================================


def test_s1_hermes_latest_effect_report_and_dual_filename(tmp_path: Path, monkeypatch):
    from app.config import load_settings
    from app.services.real_data_ingestor import get_reprice_tracking_snapshot

    s1_dir = tmp_path / "reprice_effect_tracking"
    cache_dir = tmp_path / "cache"
    now = bj_now().replace(microsecond=0)
    older_iso = (now - timedelta(days=3)).isoformat()
    newer_iso = (now - timedelta(hours=1)).isoformat()

    # 仅存在 Hermes latest_effect_report.json（无 p04_latest_date 时回退 run_date）
    _write_s1_pure_json(s1_dir / "latest_effect_report.json", newer_iso, run_date="2026-12-14", p04_date="")
    _configure(monkeypatch, s1_dir, tmp_path / "s2_empty", tmp_path / "s3_empty", cache_dir)

    snap = get_reprice_tracking_snapshot(settings=load_settings(), force=True)
    assert snap["source_meta"]["status"] == "fresh"
    assert snap["source_meta"]["file_name"] == "latest_effect_report.json"
    assert snap["source_meta"]["data_as_of"] == "2026-12-14"
    assert snap["payload"]["scenarios"][0]["sku_count"] == 210

    # 同时存在较旧的本地 receipt → latest_effect_report.json 仍胜出
    _write_s1_pure_json(s1_dir / "effect_tracking_deploy_receipt_20261210.json", older_iso, p04_date="2026-12-10")
    snap2 = get_reprice_tracking_snapshot(settings=load_settings(), force=True)
    assert snap2["source_meta"]["file_name"] == "latest_effect_report.json"

    # 新增更新的本地 receipt → 本地 receipt 胜出
    newest_iso = now.isoformat()
    _write_s1_pure_json(s1_dir / "effect_tracking_deploy_receipt_20261215.json", newest_iso, p04_date="2026-12-15")
    snap3 = get_reprice_tracking_snapshot(settings=load_settings(), force=True)
    assert snap3["source_meta"]["file_name"] == "effect_tracking_deploy_receipt_20261215.json"


# ============================================================================
# 2. S2 Hermes execution_readback_*.json 状态映射、归因、不一致警告与双格式竞优
# ============================================================================


def test_s2_readback_status_mapping_and_payload_contract(tmp_path: Path, monkeypatch):
    from app.config import load_settings
    from app.services.real_data_ingestor import get_big_goods_exec_snapshot

    assert map_readback_status(1) == ("pending", True)
    assert map_readback_status(2) == ("pending", True)
    assert map_readback_status(3) == ("success", True)
    assert map_readback_status(4) == ("failed", True)
    assert map_readback_status(5) == ("not_entered", True)
    assert map_readback_status("调价成功") == ("success", True)
    assert map_readback_status("FAILED") == ("failed", True)
    assert map_readback_status(77) == ("failed", False)

    now_iso = (bj_now() - timedelta(hours=2)).replace(microsecond=0).isoformat()
    s2_root = tmp_path / "output"
    rb_path = _write_s2_readback(s2_root, "20261214", now_iso, mismatch_counts=True)

    payload = parse_s2_execution_readback(rb_path)
    assert payload["plan_total"] == 6
    assert payload["sku_total"] == 4  # SYN-VAR-101, SYN-VAR-202, SYN-MAIN-30(variationSku为空回退), SYN-VAR-401
    assert payload["sku_with_success"] == 1
    # 逐行计数：3→1 success, 4+99→2 failed, 1+2→2 pending, 5→1 not_entered
    assert payload["status_counts"] == {"success": 1, "failed": 2, "pending": 2, "not_entered": 1}
    assert "不一致" in payload["warning_message"]
    assert payload["data_as_of"] == "2026-12-14"
    assert payload["file_name"] == "execution_readback_20261214.json"

    # 例外行包含 5 条非成功行（含未识别状态 99）
    assert len(payload["exception_rows"]) == 5
    r_5x = next(r for r in payload["exception_rows"] if r["item_model_id"] == "900102")
    assert r_5x["reason"] == "Shopee同链接高低价差/5倍限制"
    assert r_5x["supervisor_name"] == "合成主管甲"
    assert r_5x["operator_name"] == "合成运营甲"
    assert r_5x["sku_row_key"] == "bg:20261214:SYN-VAR-101:PH"
    assert r_5x["product_name"] == ""
    assert r_5x["change_pct"] == pytest.approx(round((179.0 - 250.0) / 250.0 * 100.0, 2))
    assert r_5x["extra"]["cost"] == 80.0
    assert r_5x["extra"]["hwcMargin"] == 0.04

    r_unk = next(r for r in payload["exception_rows"] if r["item_model_id"] == "900401")
    assert r_unk["status"] == "failed"
    assert "99" in r_unk["reason"]

    # 通过 real_data_ingestor 读取：status=fresh 且 warning_message 透出到 source_meta.message
    _configure(monkeypatch, tmp_path / "s1_empty", s2_root, tmp_path / "s3_empty", tmp_path / "cache")
    snap = get_big_goods_exec_snapshot(settings=load_settings(), force=True)
    assert snap["source_meta"]["status"] == "fresh"
    assert snap["source_meta"]["file_name"] == "execution_readback_20261214.json"
    assert "不一致" in snap["source_meta"]["message"]

    # 双格式并存：同日优先本地 big-goods-pricing-request-*（因其带 Excel 明细）
    local_dir = s2_root / "big-goods-pricing-request-20261214"
    local_dir.mkdir(parents=True, exist_ok=True)
    (local_dir / "execution_final_receipt_summary_20261214.json").write_text(
        json.dumps({"generated_at": now_iso, "plan_total": 10, "status_counts": {"调价成功": 10}}),
        encoding="utf-8",
    )
    snap_same_day = get_big_goods_exec_snapshot(settings=load_settings(), force=True)
    assert snap_same_day["source_meta"]["file_name"] == "execution_final_receipt_summary_20261214.json"

    # Hermes 出现更新日期 20261215 → Hermes readback 胜出
    _write_s2_readback(s2_root, "20261215", now_iso)
    snap_newer = get_big_goods_exec_snapshot(settings=load_settings(), force=True)
    assert snap_newer["source_meta"]["file_name"] == "execution_readback_20261215.json"


# ============================================================================
# 3. S3 dingtalk_handoff/ 子目录兼容与指纹变更检测
# ============================================================================


def test_s3_hermes_dingtalk_handoff_subdir_and_fingerprint(tmp_path: Path, monkeypatch):
    from app.config import load_settings
    from app.services.real_data_ingestor import clear_memory_cache, get_unshipped_snapshot

    now_iso = (bj_now() - timedelta(hours=1)).replace(microsecond=0).isoformat()
    s3_root = tmp_path / "aibp00704_unshipped_twice_daily"
    cache_dir = tmp_path / "cache"
    handoff_dir = _write_s3_hermes_shift(
        s3_root,
        "2026-12-14",
        "evening_20261214_170000",
        now_iso,
        in_handoff=True,
        void_loss="-310.50",
    )

    _configure(monkeypatch, tmp_path / "s1_empty", tmp_path / "s2_empty", s3_root, cache_dir)
    snap = get_unshipped_snapshot(settings=load_settings(), force=False)
    assert snap["source_meta"]["status"] == "fresh"
    cur = snap["payload"]["shifts"][0]
    assert cur["run_day"] == "2026-12-14"
    assert cur["shift_label"] == "晚班"
    assert cur["void_shops"][0]["shop_name"] == "SYN-SHOP-H1"
    assert cur["void_shops"][0]["est_loss_cny"] == pytest.approx(-310.50)
    assert len(cur["exception_owners"]) == 1
    assert len(cur["exec_overview"]) == 1

    # 验证缓存指纹包含 dingtalk_handoff 内文件：修改 01 表金额后无需 force 也能自动重解析
    wb1_path = handoff_dir / "01_重度亏损待主管确认标作废表.xlsx"
    wb1 = openpyxl.Workbook()
    ws1 = wb1.active
    ws1.title = "按店铺集中度汇总"
    ws1.append(["集团", "店铺", "店铺负责人", "待决策重亏单数", "其中禁发单数", "直发单数", "海外仓单数", "合计预估亏损_CNY", "单均亏损_CNY", "决策说明"])
    ws1.append(["集团一部", "SYN-SHOP-H1", "合成运营甲(Shopee)", 3, 2, 0, 3, "-520.00", "-173.33", "更新后作废"])
    wb1.save(wb1_path)
    wb1.close()
    clear_memory_cache()

    snap_updated = get_unshipped_snapshot(settings=load_settings(), force=False)
    assert snap_updated["payload"]["shifts"][0]["void_shops"][0]["est_loss_cny"] == pytest.approx(-520.00)

    # 同目录与 dingtalk_handoff/ 同时存在 01 表时，同目录优先
    shift_dir = handoff_dir.parent
    wb_direct = openpyxl.Workbook()
    ws_d = wb_direct.active
    ws_d.title = "按店铺集中度汇总"
    ws_d.append(["集团", "店铺", "店铺负责人", "待决策重亏单数", "其中禁发单数", "直发单数", "海外仓单数", "合计预估亏损_CNY", "单均亏损_CNY", "决策说明"])
    ws_d.append(["集团一部", "SYN-SHOP-DIRECT", "合成运营甲(Shopee)", 1, 1, 0, 1, "-99.00", "-99.00", "同目录优先"])
    wb_direct.save(shift_dir / "01_重度亏损待主管确认标作废表.xlsx")
    wb_direct.close()
    clear_memory_cache()

    snap_direct = get_unshipped_snapshot(settings=load_settings(), force=False)
    assert snap_direct["payload"]["shifts"][0]["void_shops"][0]["shop_name"] == "SYN-SHOP-DIRECT"


# ============================================================================
# 4. API 端到端冒烟（Hermes 三源同构接入 /api/pallet/repricing-tracking* & /api/losses/unshipped-automation）
# ============================================================================


def test_hermes_three_sources_api_smoke(tmp_path: Path, monkeypatch):
    from app.database import build_engine, get_db, init_db
    from app.models import User
    from app.routers import auth, automation
    from app.security import hash_password

    now_iso = (bj_now() - timedelta(hours=1)).replace(microsecond=0).isoformat()
    s1_dir = tmp_path / "reprice_effect_tracking"
    s2_root = tmp_path / "output"
    s3_root = tmp_path / "aibp00704"
    cache_dir = tmp_path / "cache"

    _write_s1_pure_json(s1_dir / "latest_effect_report.json", now_iso)
    _write_s2_readback(s2_root, "20261214", now_iso)
    _write_s3_hermes_shift(s3_root, "2026-12-14", "evening_20261214_170000", now_iso, in_handoff=True)
    _configure(monkeypatch, s1_dir, s2_root, s3_root, cache_dir)

    db_path = tmp_path / "hermes_api_smoke.db"
    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with TestSession() as db:
        mgr = User(
            login_name="syn_hermes_mgr",
            display_name="合成经理甲",
            role="manager",
            is_admin=True,
            employment_status="active",
            password_hash=hash_password("SynPass123"),
        )
        db.add(mgr)
        db.commit()

    test_app = FastAPI()
    test_app.include_router(auth.router)
    test_app.include_router(automation.router)

    def _override_get_db():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()

    test_app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestClient(test_app) as client:
            r_login = client.post("/api/auth/login", json={"login_name": "syn_hermes_mgr", "password": "SynPass123"})
            assert r_login.status_code == 200, r_login.text

            r_rt = client.get("/api/pallet/repricing-tracking")
            assert r_rt.status_code == 200
            body_rt = r_rt.json()
            assert body_rt["sources"]["reprice_tracking"]["status"] == "fresh"
            assert body_rt["sources"]["big_goods_exec"]["status"] == "fresh"
            assert body_rt["big_goods_exec"]["status_counts"]["success"] == 1
            assert body_rt["big_goods_exec"]["status_counts"]["failed"] == 2

            r_exc = client.get("/api/pallet/repricing-tracking/exceptions?status=all&group_by=row")
            assert r_exc.status_code == 200
            assert r_exc.json()["total"] == 5

            r_un = client.get("/api/losses/unshipped-automation")
            assert r_un.status_code == 200
            body_un = r_un.json()
            assert body_un["source"]["status"] == "fresh"
            assert body_un["current"]["void_shops"][0]["shop_name"] == "SYN-SHOP-H1"
    finally:
        eng.dispose()
