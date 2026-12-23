"""M10 自动化运行日志只读查看（§5.32）与钉钉提醒外发器（§5.33）全合成单测（100% 零真实 PII）。"""
from __future__ import annotations

import io
import json
import os
import urllib.error
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker


def _write_json(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _login(client: TestClient, login_name: str, password: str = "SynthPass123") -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"login_name": login_name, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def _build_synthetic_logs_and_receipts(tmp_path: Path, now_iso: str) -> dict[str, Path]:
    today_d, today_d8 = now_iso[:10], now_iso[:10].replace("-", "")
    hermes_logs, wb_logs = tmp_path / "hermes_logs", tmp_path / "workbench_logs"
    auto_root, unshipped_root, sku_data = tmp_path / "hermes_auto", tmp_path / "unshipped_root", tmp_path / "sku_panel_data"
    hermes_logs.mkdir(parents=True, exist_ok=True)
    wb_logs.mkdir(parents=True, exist_ok=True)

    for p, content in {
        hermes_logs / "v2_daily_blank_backfill_cron.log": "line1 ok\nline2 done\n",
        hermes_logs / "v2_weekly_scheduler_cron.log": "weekly start\nweekly done\n",
        hermes_logs / "big_goods_20d_sheet_sync_cron.log": "bg20d sync ok\n",
        hermes_logs / "aibp00704_unshipped_cron.log": "unshipped shift ok\n",
        hermes_logs / "aibp00704_shipped_cron.log": "shipped daily ok\n",
        hermes_logs / "sku_country_panel_web_cron.log": "scwp build ok\n",
        wb_logs / "daily_sync.log": "workbench sync ok\n",
        wb_logs / "dingtalk_dispatch.log": "dispatcher run ok\n",
    }.items():
        p.write_text(content, encoding="utf-8")

    # A1: 12 条历史回执 + 1 条损坏 JSON（验证非致命跳过 & 最多返回 10 条降序）
    for day_idx in range(1, 13):
        run_dir = auto_root / "v2_daily_blank_runtime" / "runs" / f"202612{day_idx:02d}_065000_apply"
        _write_json(run_dir / "summary.json", {
            "status": "completed",
            "run_date": f"2026-12-{day_idx:02d}",
            "completed_at": f"2026-12-{day_idx:02d}T06:55:00+08:00",
            "execution": {"small": {"集团一部": {"planned_ids": 10, "verified_ids": 10, "mismatched_count": 0}}},
            "remaining_null_audit": {"集团一部": {"total_remaining_null_rows": 2}},
        })
    broken_dir = auto_root / "v2_daily_blank_runtime" / "runs" / "20261213_065000_apply"
    broken_dir.mkdir(parents=True, exist_ok=True)
    (broken_dir / "summary.json").write_text("{broken json", encoding="utf-8")

    # A2 / A3 / A4 / A5 / A6 / P1 回执
    _write_json(auto_root / "v2_weekly_runtime" / "weekly_receipts" / f"pos_done_{today_d8}.json", {
        "period": today_d8, "completed_at": now_iso,
        "execution": {"集团一部": {"expected_orig_ids": 100, "verified_orig_ids": 99, "mismatched_count": 1}},
    })
    _write_json(auto_root / "v2_weekly_runtime" / "weekly_receipts" / f"reprice_done_{today_d8}.json", {
        "period": today_d8, "completed_at": now_iso, "status": "completed",
        "clearance_sku_rows": 320, "submitted_batches": [{"bkey": "SYN_TH", "clean_shop_count": 12}],
    })
    _write_json(auto_root / "shopee_reprice_big_goods" / "sheet_20d_sync" / "receipts" / f"sync_receipt_{today_d8}.json", {
        "status": "applied", "run_at": now_iso,
        "window": {"day_index": 5, "total_days": 20},
        "diff_summary": {"sku_row_count": 180, "zero_inv_count": 14},
    })
    _write_json(unshipped_root / today_d / "evening_shift" / "shift_run_manifest.json", {
        "runDay": today_d, "shift": "evening", "completedAt": now_iso, "apply": True,
        "totalOrders": 65, "handoffManifest": {"voidCandidateCount": 4, "exceptionOrderCount": 9},
    })
    _write_json(auto_root / "aibp00704_shipped_daily" / today_d / f"run_{today_d8}_092501" / "shipped_run_manifest.json", {
        "shipDate": today_d, "completedAt": now_iso, "totalCombinations": 88,
        "workbookManifest": {"succeededTotalCount": 70, "failedManualCount": 6},
    })
    _write_json(sku_data / "meta.json", {
        "generatedAt": now_iso, "dataDate": today_d, "rowCount": 12345, "files": {"coreHash": "synhash001122"},
    })

    return {
        "hermes_logs": hermes_logs, "wb_logs": wb_logs, "auto_root": auto_root,
        "unshipped_root": unshipped_root, "sku_data": sku_data,
    }


@pytest.fixture()
def m10_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """隔离 SQLite 库 + 合成多角色账号 + 合成日志/回执目录 + TestClient。"""
    db_path = tmp_path / "m10_test.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DEV_QUICK_LOGIN", "true")
    for k in (
        "DINGTALK_APP_KEY", "DINGTALK_APP_SECRET", "DINGTALK_ROBOT_CODE",
        "DINGTALK_GROUP_ID", "DINGTALK_TEST_ALLOWLIST", "WORKBENCH_PUBLIC_BASE_URL",
    ):
        monkeypatch.delenv(k, raising=False)

    from app.database import build_engine, get_db, init_db
    from app.models import Department, User
    from app.routers import auth, automation_hub, notifications_admin
    from app.security import hash_password
    from app.time_utils import bj_now

    eng = build_engine(db_url)
    init_db(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    pwd = hash_password("SynthPass123")
    with Sess() as db:
        dept = Department(dingtalk_dept_id=8100, name="合成测试部", depth=0, dept_path="合成测试部")
        db.add(dept)
        db.flush()
        admin_u = User(login_name="syn_admin", display_name="合成管理员", role="admin", department_id=dept.id, is_admin=True, dingtalk_userid="syn_dt_admin", password_hash=pwd)
        mgr_u = User(login_name="syn_manager", display_name="合成经理", role="manager", department_id=dept.id, is_admin=False, dingtalk_userid="syn_dt_mgr", password_hash=pwd)
        sup_u = User(login_name="syn_sup", display_name="合成主管", role="supervisor", department_id=dept.id, dingtalk_userid="syn_dt_sup", password_hash=pwd)
        db.add_all([admin_u, mgr_u, sup_u])
        db.flush()
        op_allow = User(login_name="syn_op_a", display_name="合成运营甲", role="operator", department_id=dept.id, supervisor_id=sup_u.id, dingtalk_userid="syn_dt_op_a", password_hash=pwd)
        op_other = User(login_name="syn_op_b", display_name="合成运营乙", role="operator", department_id=dept.id, supervisor_id=sup_u.id, dingtalk_userid="syn_dt_op_b", password_hash=pwd)
        op_unbound = User(login_name="syn_op_c", display_name="合成未绑运营", role="operator", department_id=dept.id, supervisor_id=sup_u.id, dingtalk_userid=None, password_hash=pwd)
        op_resigned = User(login_name="syn_op_d", display_name="合成离职运营", role="operator", department_id=dept.id, supervisor_id=sup_u.id, dingtalk_userid="syn_dt_op_d", employment_status="resigned", password_hash=pwd)
        db.add_all([op_allow, op_other, op_unbound, op_resigned])
        db.commit()
        user_ids = {
            "admin": admin_u.id, "manager": mgr_u.id, "supervisor": sup_u.id,
            "op_a": op_allow.id, "op_b": op_other.id, "op_unbound": op_unbound.id, "op_resigned": op_resigned.id,
        }

    now_iso = (bj_now() - timedelta(minutes=30)).replace(microsecond=0).isoformat()
    dirs = _build_synthetic_logs_and_receipts(tmp_path, now_iso)
    monkeypatch.setenv("HERMES_LOGS_DIR", str(dirs["hermes_logs"]))
    monkeypatch.setenv("WORKBENCH_LOGS_DIR", str(dirs["wb_logs"]))
    monkeypatch.setenv("HERMES_AUTOMATION_ROOT", str(dirs["auto_root"]))
    monkeypatch.setenv("HERMES_PROJECTS_ROOT", str(tmp_path / "no_hermes_proj"))
    monkeypatch.setenv("UNSHIPPED_DELIVERY_ROOT", str(dirs["unshipped_root"]))
    monkeypatch.setenv("SKU_PANEL_WEB_DATA_DIR", str(dirs["sku_data"]))

    app = FastAPI()
    for rtr in (auth.router, automation_hub.router, notifications_admin.router):
        app.include_router(rtr)

    def _override_db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "Session": Sess, "db_url": db_url, "dirs": dirs, "user_ids": user_ids}
    eng.dispose()


# ============================================================================
# A. 自动化任务运行日志只读查看（§5.32）测试
# ============================================================================


def test_all_9_job_logs_and_unknown_404_and_rbac(m10_env):
    client: TestClient = m10_env["client"]
    h_admin, h_mgr = _login(client, "syn_admin"), _login(client, "syn_manager")
    h_sup, h_op = _login(client, "syn_sup"), _login(client, "syn_op_a")

    expected = {
        "daily_blank_backfill": ("A1", 10), "weekly_positioning": ("A2", 1),
        "monday_reprice": ("A3", 1), "big_goods_20d_sync": ("A4", 1),
        "unshipped_twice_daily": ("A5", 1), "shipped_loss_daily": ("A6", 1),
        "sku_panel": ("P1", 1), "workbench_sync": ("S0", 0), "dingtalk_dispatch": ("D0", 0),
    }
    for job_key, (exp_code, exp_hist_len) in expected.items():
        r = client.get(f"/api/automation/cron-hub/{job_key}/logs", headers=h_admin)
        assert r.status_code == 200, f"{job_key}: {r.text}"
        body = r.json()
        assert body["job_key"] == job_key and body["code"] == exp_code
        assert body["status"] == "fresh" and body["line_count"] >= 1
        assert "file_path" in body and len(body["run_history"]) == exp_hist_len

    # A1 历史回执应按时间降序且截断至 10 条（跳过损坏 JSON）
    a1_hist = client.get("/api/automation/cron-hub/daily_blank_backfill/logs", headers=h_mgr).json()["run_history"]
    assert a1_hist[0]["biz_date"] == "2026-12-12" and a1_hist[-1]["biz_date"] == "2026-12-03"

    # 未知 job_key -> 404；越界 tail_lines -> 422；主管 / 运营 -> 403
    assert client.get("/api/automation/cron-hub/not_a_real_job/logs", headers=h_admin).status_code == 404
    assert client.get("/api/automation/cron-hub/daily_blank_backfill/logs?tail_lines=5", headers=h_admin).status_code == 422
    assert client.get("/api/automation/cron-hub/daily_blank_backfill/logs?tail_lines=301", headers=h_admin).status_code == 422
    assert client.get("/api/automation/cron-hub/daily_blank_backfill/logs", headers=h_sup).status_code == 403
    assert client.get("/api/automation/cron-hub/daily_blank_backfill/logs", headers=h_op).status_code == 403


def test_log_tail_truncation_and_256kib_cap_and_alt_log(m10_env):
    client: TestClient = m10_env["client"]
    h_admin = _login(client, "syn_admin")
    hermes_logs: Path = m10_env["dirs"]["hermes_logs"]

    # 行数截断：写入 80 行，取 tail_lines=15
    (hermes_logs / "v2_daily_blank_backfill_cron.log").write_text(
        "\n".join(f"row-{i:03d}" for i in range(1, 81)) + "\n", encoding="utf-8"
    )
    d1 = client.get("/api/automation/cron-hub/daily_blank_backfill/logs?tail_lines=15", headers=h_admin).json()
    assert d1["truncated"] is True and d1["line_count"] == 15
    assert d1["lines"][0] == "row-066" and d1["lines"][-1] == "row-080"

    # 字节上限截断：> 300 KiB 日志仅读末尾 256 KiB 且保留最后一行完整
    big_log = hermes_logs / "aibp00704_shipped_cron.log"
    big_log.write_text("\n".join(f"L{i:05d} " + ("x" * 200) for i in range(2000)) + "\n", encoding="utf-8")
    assert big_log.stat().st_size > 256 * 1024
    d2 = client.get("/api/automation/cron-hub/shipped_loss_daily/logs?tail_lines=20", headers=h_admin).json()
    assert d2["truncated"] is True and d2["line_count"] == 20 and d2["lines"][-1].startswith("L01999 ")

    # monday_reprice 主日志缺失时回退到 alt_log
    (hermes_logs / "v2_weekly_scheduler_cron.log").unlink()
    (hermes_logs / "reprice_effect_tracking_cron.log").write_text("alt reprice ok\n", encoding="utf-8")
    d3 = client.get("/api/automation/cron-hub/monday_reprice/logs", headers=h_admin).json()
    assert d3["status"] == "fresh" and d3["log_file_name"] == "reprice_effect_tracking_cron.log"
    assert d3["lines"] == ["alt reprice ok"]


def test_log_credential_and_non_admin_path_redaction_and_missing_degrade(m10_env):
    client: TestClient = m10_env["client"]
    h_admin, h_mgr = _login(client, "syn_admin"), _login(client, "syn_manager")
    wb_logs, hermes_logs = m10_env["dirs"]["wb_logs"], m10_env["dirs"]["hermes_logs"]

    # 动态构造合成敏感样例（避免触发 PII 静态规则）
    fake_sec, fake_tok, fake_pwd = "syn" + "_secret_val_98765", "syn" + "_tok_val_54321", "syn" + "_pwd_val_11223"
    fake_dsn = "postgresql://synuser:" + fake_pwd + "@127.0.0.1:5432/syn_bi"
    fake_posix, fake_opt, fake_win = "/home/synops/projects/logs/job_out.log", "/opt/synapp/bin/runner.py", "D:\\SynWork\\jobs\\logs\\run.log"

    (wb_logs / "daily_sync.log").write_text(
        "\n".join([
            f"auth appSecret={fake_sec} accessToken={fake_tok}",
            f"Authorization: Bearer {fake_tok}",
            f"db password={fake_pwd} dsn={fake_dsn}",
            f"reading {fake_posix} and {fake_opt} and {fake_win}",
        ]) + "\n",
        encoding="utf-8",
    )

    # 非管理员（manager）：零 file_path + 凭据脱敏 + 路径前缀脱敏为 <path>/
    d_mgr = client.get("/api/automation/cron-hub/workbench_sync/logs", headers=h_mgr).json()
    assert "file_path" not in d_mgr
    joined_mgr = "\n".join(d_mgr["lines"])
    for secret in (fake_sec, fake_tok, fake_pwd, "syn_bi"):
        assert secret not in joined_mgr
    assert "<REDACTED>" in joined_mgr
    for leak in ("/home/synops", "/opt/synapp", "D:\\SynWork"):
        assert leak not in joined_mgr
    for expected_path in ("<path>/job_out.log", "<path>/runner.py", "<path>/run.log"):
        assert expected_path in joined_mgr

    # 管理员（admin）：返回 file_path，但凭据仍必须强脱敏
    d_adm = client.get("/api/automation/cron-hub/workbench_sync/logs", headers=h_admin).json()
    assert "file_path" in d_adm
    joined_adm = "\n".join(d_adm["lines"])
    for secret in (fake_sec, fake_tok, fake_pwd):
        assert secret not in joined_adm
    assert fake_posix in joined_adm

    # 日志缺失时降级返回 200（status=missing, lines=[]），但仍返回 run_history
    (hermes_logs / "aibp00704_unshipped_cron.log").unlink()
    r_miss = client.get("/api/automation/cron-hub/unshipped_twice_daily/logs", headers=h_mgr)
    assert r_miss.status_code == 200
    d_miss = r_miss.json()
    assert d_miss["status"] == "missing" and d_miss["lines"] == [] and d_miss["line_count"] == 0
    assert "file_path" not in d_miss and len(d_miss["run_history"]) == 1

    # 日志超时陈旧 -> status=stale
    stale_log = hermes_logs / "big_goods_20d_sheet_sync_cron.log"
    old_ts = stale_log.stat().st_mtime - (48 * 3600)
    os.utime(stale_log, (old_ts, old_ts))
    assert client.get("/api/automation/cron-hub/big_goods_20d_sync/logs", headers=h_mgr).json()["status"] == "stale"


# ============================================================================
# B. 钉钉提醒外发器与管理接口（§5.33）测试
# ============================================================================


def _seed_pending_notifications(Sess, user_ids: dict[str, int]):
    from app.models import NotificationLog

    with Sess() as db:
        n1 = NotificationLog(channel="hermes_bot_dm", recipient_user_id=user_ids["op_a"], recipient_name="合成运营甲", title="新待办：合成整改 A", content="请尽快处理\n直达链接：#/tasks/101", status="pending_hermes_bot", dry_run=False)
        n2 = NotificationLog(channel="hermes_bot_dm", recipient_user_id=user_ids["op_b"], recipient_name="合成运营乙", title="新待办：合成整改 B", content="请尽快处理\n直达链接：#/tasks/102", status="pending_hermes_bot", dry_run=False)
        n3 = NotificationLog(channel="hermes_bot_dm", recipient_user_id=user_ids["op_a"], recipient_name="合成运营甲", title="历史试运行记录", content="sandbox", status="sandbox_logged", dry_run=True)
        db.add_all([n1, n2, n3])
        db.commit()
        return n1.id, n2.id, n3.id


def test_dispatcher_status_zero_secret_leak_and_rbac(m10_env, monkeypatch: pytest.MonkeyPatch):
    client: TestClient = m10_env["client"]
    _seed_pending_notifications(m10_env["Session"], m10_env["user_ids"])

    syn_key, syn_sec, syn_bot = "syn" + "_key_never_leak", "syn" + "_sec_never_leak", "syn" + "_bot_never_leak"
    monkeypatch.setenv("DINGTALK_APP_KEY", syn_key)
    monkeypatch.setenv("DINGTALK_APP_SECRET", syn_sec)
    monkeypatch.setenv("DINGTALK_ROBOT_CODE", syn_bot)
    monkeypatch.setenv("DINGTALK_TEST_ALLOWLIST", "syn_dt_op_a,syn_dt_admin")
    monkeypatch.setenv("WORKBENCH_PUBLIC_BASE_URL", "https://wb.synth.test/")

    h_mgr, h_sup, h_op = _login(client, "syn_manager"), _login(client, "syn_sup"), _login(client, "syn_op_a")
    r = client.get("/api/admin/notifications/dispatcher-status", headers=h_mgr)
    assert r.status_code == 200
    for secret in (syn_key, syn_sec, syn_bot, "syn_dt_op_a", "syn_dt_admin"):
        assert secret not in r.text

    data = r.json()
    assert data["configured"] is True and data["dry_run"] is True
    assert data["allowlist_enabled"] is True and data["allowlist_count"] == 2
    assert data["public_base_url"] == "https://wb.synth.test" and data["missing_creds"] == []
    assert data["counts"] == {"pending_hermes_bot": 2, "sandbox_logged": 1, "sent": 0, "failed": 0, "unknown": 0}

    assert client.get("/api/admin/notifications/dispatcher-status", headers=h_sup).status_code == 403
    assert client.get("/api/admin/notifications/dispatcher-status", headers=h_op).status_code == 403

    # 非 admin（含 manager）严禁调用 dispatch-now 与 test-send -> 403
    op_a_id = m10_env["user_ids"]["op_a"]
    for hdr in (h_mgr, h_sup, h_op):
        assert client.post("/api/admin/notifications/dispatch-now", json={"dry_run": True}, headers=hdr).status_code == 403
        assert client.post("/api/admin/notifications/test-send", json={"user_id": op_a_id, "dry_run": True}, headers=hdr).status_code == 403

    # extra="forbid" -> 422
    h_adm = _login(client, "syn_admin")
    assert client.post("/api/admin/notifications/dispatch-now", json={"dry_run": True, "unknown_field": 1}, headers=h_adm).status_code == 422
    assert client.post("/api/admin/notifications/test-send", json={"user_id": op_a_id, "dry_run": True, "hack": "x"}, headers=h_adm).status_code == 422


def test_dry_run_and_unconfigured_never_call_http(m10_env, monkeypatch: pytest.MonkeyPatch):
    from app.models import AuditEvent, NotificationLog
    from app.services import dingtalk_dispatcher as dd

    client, Sess = m10_env["client"], m10_env["Session"]
    n1_id, n2_id, _ = _seed_pending_notifications(Sess, m10_env["user_ids"])
    h_adm = _login(client, "syn_admin")
    http_calls: list[str] = []

    def _forbid_http(url: str, payload: dict[str, Any], *, headers=None, timeout=15.0):
        http_calls.append(url)
        raise AssertionError(f"Unexpected HTTP call: {url}")

    monkeypatch.setattr(dd, "_http_post_json", _forbid_http)

    # 1) 系统 DINGTALK_DRY_RUN=true 时，即使请求 dry_run=False 也绝不发 HTTP
    d1 = client.post("/api/admin/notifications/dispatch-now", json={"dry_run": False, "limit": 50}, headers=h_adm).json()
    assert d1["dry_run"] is True and d1["skipped_dry_run"] == 2 and d1["sent"] == 0 and http_calls == []

    # 2) test-send dry_run=True 创建 sandbox_logged 并写审计，不调 HTTP
    r_ts = client.post("/api/admin/notifications/test-send", json={"user_id": m10_env["user_ids"]["op_a"], "dry_run": True}, headers=h_adm)
    assert r_ts.status_code == 200 and r_ts.json()["status"] == "sandbox_logged" and http_calls == []

    # 3) 关闭 DINGTALK_DRY_RUN 但未配凭据：绝不发 HTTP，返回 configured=False
    monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
    d2 = client.post("/api/admin/notifications/dispatch-now", json={"dry_run": False, "limit": 50}, headers=h_adm).json()
    assert d2["ok"] is False and d2["configured"] is False and d2["skipped_unconfigured"] == 2
    assert set(d2["missing_creds"]) == {"DINGTALK_APP_KEY", "DINGTALK_APP_SECRET", "DINGTALK_ROBOT_CODE"}
    assert http_calls == []

    with Sess() as db:
        assert db.get(NotificationLog, n1_id).status == "pending_hermes_bot"
        assert db.get(NotificationLog, n2_id).status == "pending_hermes_bot"
        audits = set(db.scalars(select(AuditEvent.action)))
        assert {"dingtalk_dispatch_now", "dingtalk_test_send"}.issubset(audits)

    assert client.post("/api/admin/notifications/test-send", json={"user_id": m10_env["user_ids"]["op_a"], "dry_run": False}, headers=h_adm).status_code == 400
    assert http_calls == []


def test_allowlist_deep_link_and_three_delivery_states(m10_env, monkeypatch: pytest.MonkeyPatch):
    from app.models import NotificationLog
    from app.services import dingtalk_dispatcher as dd

    client, Sess, uids = m10_env["client"], m10_env["Session"], m10_env["user_ids"]
    n1_id, n2_id, _ = _seed_pending_notifications(Sess, uids)
    h_adm = _login(client, "syn_admin")

    monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
    monkeypatch.setenv("DINGTALK_APP_KEY", "syn_ak_01")
    monkeypatch.setenv("DINGTALK_APP_SECRET", "syn" + "_as_01_val")
    monkeypatch.setenv("DINGTALK_ROBOT_CODE", "syn_bot_01")
    monkeypatch.setenv("DINGTALK_GROUP_ID", "cidSynthGroup001")
    monkeypatch.setenv("DINGTALK_TEST_ALLOWLIST", "syn_dt_op_a")
    monkeypatch.setenv("WORKBENCH_PUBLIC_BASE_URL", "https://wb.synth.test/")

    sent_payloads: list[tuple[str, dict[str, Any]]] = []
    oauth_calls = 0

    def _fake_http(url: str, payload: dict[str, Any], *, headers=None, timeout=15.0):
        nonlocal oauth_calls
        sent_payloads.append((url, payload))
        if url.endswith("/oauth2/accessToken"):
            oauth_calls += 1
            return 200, {"accessToken": "syn_access_tok", "expireIn": 7200}
        if url.endswith("/robot/oToMessages/batchSend"):
            return 200, {"processQueryKey": "pqk_syn_001", "invalidStaffIdList": [], "flowControlledStaffIdList": []}
        if url.endswith("/card/instances/createAndDeliver"):
            return 200, {
                "success": True,
                "result": {
                    "outTrackId": payload["outTrackId"],
                    "deliverResults": [{"spaceId": "cidSynthGroup001", "spaceType": "IM_GROUP", "success": True}],
                },
            }
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr(dd, "_http_post_json", _fake_http)

    # 1) Allowlist 放行 syn_dt_op_a，拦截 syn_dt_op_b（保持 pending_hermes_bot）
    d = client.post("/api/admin/notifications/dispatch-now", json={"dry_run": False, "limit": 50}, headers=h_adm).json()
    assert d["sent"] == 1 and d["skipped_allowlist"] == 1 and d["failed"] == 0 and d["unknown"] == 0 and oauth_calls == 1

    batch_call = next(p for u, p in sent_payloads if u.endswith("/robot/oToMessages/batchSend"))
    assert batch_call["userIds"] == ["syn_dt_op_a"] and batch_call["msgKey"] == "sampleMarkdown"
    assert "https://wb.synth.test/#/tasks/101" in json.loads(batch_call["msgParam"])["text"]

    with Sess() as db:
        assert db.get(NotificationLog, n1_id).status == "sent"
        assert db.get(NotificationLog, n2_id).status == "pending_hermes_bot"

    # test-send 校验：非白名单 / 未绑 dingtalk_userid / 离职 / 不存在 / 白名单放行
    assert client.post("/api/admin/notifications/test-send", json={"user_id": uids["op_b"], "dry_run": False}, headers=h_adm).status_code == 400
    assert client.post("/api/admin/notifications/test-send", json={"user_id": uids["op_unbound"], "dry_run": False}, headers=h_adm).status_code == 400
    assert client.post("/api/admin/notifications/test-send", json={"user_id": uids["op_resigned"], "dry_run": False}, headers=h_adm).status_code == 400
    assert client.post("/api/admin/notifications/test-send", json={"user_id": 999999, "dry_run": False}, headers=h_adm).status_code == 404
    r_ok = client.post("/api/admin/notifications/test-send", json={"user_id": uids["op_a"], "dry_run": False}, headers=h_adm)
    assert r_ok.status_code == 200 and r_ok.json()["status"] == "sent" and r_ok.json()["external_id"] == "pqk_syn_001"

    # 2) 模拟 sent / failed / unknown 三态与群卡片
    dt = dd.DingTalkClient(app_key="syn_ak", app_secret="syn" + "_as_val", robot_code="syn_bot", group_id="cidSynthGroup001")
    res_grp = dt.send_group_card({"syn_dt_op_a": "合成运营甲"}, "群提醒", "正文", "k1")
    assert res_grp.status == "sent" and res_grp.external_id and res_grp.external_id.startswith("wb_")

    monkeypatch.setattr(dd, "_http_post_json", lambda u, p, **kw: (200, {"accessToken": "tok2", "expireIn": 7200}) if u.endswith("/oauth2/accessToken") else (400, {"code": "invalidParameter"}))
    assert dt.send_dm("syn_dt_op_a", "标题", "内容").status == "failed"

    monkeypatch.setattr(dd, "_http_post_json", lambda u, p, **kw: (200, {"processQueryKey": "pqk2", "invalidStaffIdList": ["syn_dt_op_a"]}))
    assert dt.send_dm("syn_dt_op_a", "标题", "内容").status == "failed"

    monkeypatch.setattr(dd, "_http_post_json", lambda u, p, **kw: (400, {"code": "duplicateRequest"}))
    assert dt.send_dm("syn_dt_op_a", "标题", "内容").status == "unknown"

    monkeypatch.setattr(dd, "_http_post_json", lambda u, p, **kw: (500, {"code": "internalError"}))
    assert dt.send_dm("syn_dt_op_a", "标题", "内容").status == "unknown"

    def _raise_timeout(url, payload, **kw):
        raise urllib.error.URLError("timed out")

    monkeypatch.setattr(dd, "_http_post_json", _raise_timeout)
    assert dt.send_dm("syn_dt_op_a", "标题", "内容").status == "unknown"

    assert dd.expand_deep_links("见 https://wb.synth.test/#/tasks/9", "https://wb.synth.test") == "见 https://wb.synth.test/#/tasks/9"


def test_daily_digest_idempotency_and_cli(m10_env):
    from app.models import NotificationLog, WorkBatch, WorkItem, utcnow
    from app.services.dingtalk_dispatcher import DAILY_DIGEST_TITLE_PREFIX, enqueue_daily_digest, main as cli_main

    Sess, uids = m10_env["Session"], m10_env["user_ids"]
    with Sess() as db:
        batch = WorkBatch(module_type="adhoc", title="合成批次", batch_date="2026-12-17", created_by=uids["manager"])
        db.add(batch)
        db.flush()
        db.add_all([
            WorkItem(batch_id=batch.id, business_key="syn:1", title="合成待办1", assignee_id=uids["op_a"], original_assignee_name="合成运营甲", status="pending", deadline_at=utcnow() - timedelta(hours=3)),
            WorkItem(batch_id=batch.id, business_key="syn:2", title="合成待办2", assignee_id=uids["op_a"], original_assignee_name="合成运营甲", status="returned", deadline_at=utcnow() + timedelta(days=1)),
            WorkItem(batch_id=batch.id, business_key="syn:3", title="合成已闭环", assignee_id=uids["op_b"], original_assignee_name="合成运营乙", status="verified"),
            WorkItem(batch_id=batch.id, business_key="syn:4", title="离职待办", assignee_id=uids["op_resigned"], original_assignee_name="合成离职运营", status="pending"),
        ])
        db.commit()

    with Sess() as db:
        res1 = enqueue_daily_digest(db)
        assert res1["enqueued"] == 1 and res1["skipped_existing"] == 0
        logs = list(db.scalars(select(NotificationLog).where(NotificationLog.title.like(f"{DAILY_DIGEST_TITLE_PREFIX}%"))))
        assert len(logs) == 1 and logs[0].recipient_user_id == uids["op_a"] and "#/tasks/" in logs[0].content

    with Sess() as db:
        res2 = enqueue_daily_digest(db)
        assert res2["enqueued"] == 0 and res2["skipped_existing"] == 1

    assert cli_main(["--digest", "--dry-run", "--limit", "20"]) == 0


def test_http_layer_group_queue_policy_override_and_five_counts(m10_env, monkeypatch: pytest.MonkeyPatch):
    from app.models import NotificationLog, SystemSetting
    from app.services import dingtalk_dispatcher as dd

    client, Sess, uids = m10_env["client"], m10_env["Session"], m10_env["user_ids"]
    h_adm = _login(client, "syn_admin")

    class _FakeResp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'{"ok": true}'

    monkeypatch.setattr(dd._NO_REDIRECT_OPENER, "open", lambda req, timeout=15.0: _FakeResp())
    assert dd._http_post_json("https://api.dingtalk.com/v1.0/test", {"a": 1}) == (200, {"ok": True})

    def _raise_http_err(req, timeout=15.0):
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", hdrs=None, fp=io.BytesIO(b'{"code":"invalidParam"}'))

    monkeypatch.setattr(dd._NO_REDIRECT_OPENER, "open", _raise_http_err)
    assert dd._http_post_json("https://api.dingtalk.com/v1.0/test", {"a": 1}) == (400, {"code": "invalidParam"})

    # M2: DINGTALK_DRY_RUN=true 环境变量为硬底线，即使 DB policy=False 也严禁真实外发
    monkeypatch.setenv("DINGTALK_DRY_RUN", "true")
    monkeypatch.setenv("DINGTALK_APP_KEY", "syn_ak_02")
    monkeypatch.setenv("DINGTALK_APP_SECRET", "syn" + "_as_02_val")
    monkeypatch.setenv("DINGTALK_ROBOT_CODE", "syn_bot_02")
    monkeypatch.setenv("DINGTALK_GROUP_ID", "cidSynthGroup002")

    with Sess() as db:
        db.add(SystemSetting(key="notification_policy", value_json=json.dumps({"dingtalk_dry_run": False})))
        db.add_all([
            NotificationLog(channel="dingtalk_group", recipient_user_id=uids["op_a"], recipient_name="合成运营甲", title="群卡片测试", content="请查看 #/tasks/201", status="pending_hermes_bot", dry_run=False),
            NotificationLog(channel="hermes_bot_dm", recipient_user_id=uids["op_b"], recipient_name="合成运营乙", title="限流测试", content="body", status="pending_hermes_bot", dry_run=False),
            NotificationLog(channel="hermes_bot_dm", recipient_user_id=uids["admin"], recipient_name="合成管理员", title="超时测试", content="body", status="pending_hermes_bot", dry_run=False),
            NotificationLog(channel="hermes_bot_dm", recipient_user_id=uids["op_a"], recipient_name="合成运营甲", title="试运行样本", content="body", status="sandbox_logged", dry_run=True),
        ])
        db.commit()

    def _mixed_http(url: str, payload: dict[str, Any], *, headers=None, timeout=15.0):
        if url.endswith("/oauth2/accessToken"):
            return 200, {"accessToken": "tok_mix", "expireIn": 7200}
        if url.endswith("/card/instances/createAndDeliver"):
            return 200, {"success": True, "result": {"outTrackId": payload["outTrackId"], "deliverResults": [{"spaceId": "cidSynthGroup002", "spaceType": "IM_GROUP", "success": True}]}}
        if url.endswith("/robot/oToMessages/batchSend"):
            uid = payload["userIds"][0]
            if uid == "syn_dt_op_b":
                return 200, {"processQueryKey": "pqk_fc", "flowControlledStaffIdList": ["syn_dt_op_b"]}
            if uid == "syn_dt_admin":
                raise TimeoutError("simulated timeout")
            return 200, {"processQueryKey": "pqk_text"}
        raise AssertionError(url)

    monkeypatch.setattr(dd, "_http_post_json", _mixed_http)

    # M2 验证：环境 DINGTALK_DRY_RUN=true 时绝不发 HTTP
    d_floor = client.post("/api/admin/notifications/dispatch-now", json={"dry_run": False, "limit": 50}, headers=h_adm).json()
    assert d_floor["dry_run"] is True and d_floor["sent"] == 0 and d_floor["skipped_dry_run"] == 3

    # M1 验证：关闭环境 dry_run 且开启白名单时，群卡片通道必须被白名单拦截（绝不发整群）
    monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
    monkeypatch.setenv("DINGTALK_TEST_ALLOWLIST", "syn_dt_op_a")
    d_grp_blk = client.post("/api/admin/notifications/dispatch-now", json={"dry_run": False, "limit": 50}, headers=h_adm).json()
    assert d_grp_blk["skipped_allowlist"] == 3 and d_grp_blk["sent"] == 0

    # 关闭白名单后：群卡片 sent + 限流 failed + 超时 unknown + 5 态统计
    monkeypatch.setenv("DINGTALK_TEST_ALLOWLIST", "")
    d_disp = client.post("/api/admin/notifications/dispatch-now", json={"dry_run": False, "limit": 50}, headers=h_adm).json()
    assert d_disp["dry_run"] is False and d_disp["sent"] == 1 and d_disp["failed"] == 1 and d_disp["unknown"] == 1

    r_stat = client.get("/api/admin/notifications/dispatcher-status", headers=h_adm).json()
    assert r_stat["dry_run"] is False
    assert r_stat["counts"] == {"pending_hermes_bot": 0, "sandbox_logged": 1, "sent": 1, "failed": 1, "unknown": 1}

    dt = dd.DingTalkClient(app_key="syn_ak", app_secret="syn" + "_sec_txt", robot_code="syn_bot")
    res_txt = dt.send_dm("syn_dt_op_a", "文本", "纯文本内容", use_markdown=False)
    assert res_txt.status == "sent" and res_txt.external_id == "pqk_text"


def test_review_hardening_b1_b2_m3_m4_atomic_claim_and_redaction(m10_env, monkeypatch: pytest.MonkeyPatch):
    """回归锁死评审发现：B1 原子认领防并发重发/遗留 dispatching 回收、B2 引号含空格凭据与 Basic 脱敏、M3 24h 超龄与离职拦截、M4 路径脱敏。"""
    from datetime import timedelta
    from app.models import NotificationLog, utcnow
    from app.services import automation_logs as al, dingtalk_dispatcher as dd

    Sess, uids = m10_env["Session"], m10_env["user_ids"]

    # B2: quoted 含空格/逗号/分号/& + Authorization Basic + pwd
    samples = [
        ('{"password": "abc def"}', "abc def"),
        ("{'app_secret': 'p,q;r'}", "p,q;r"),
        ('password="se cret"', "se cret"),
        ('secret: "a&b"', "a&b"),
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("pwd=my_secret_123 ok", "my_secret_123"),
    ]
    for raw, leaked in samples:
        out = al.sanitize_log_line(raw, redact_paths=True)
        assert leaked not in out, f"B2 bypass: {raw!r} -> {out!r}"
        assert "<REDACTED>" in out

    # M4: Windows 含空格路径 + /home/lxc 无尾斜杠 + /backup 路径脱敏
    for raw, leaked in [
        (r"C:\Program Files\Hermes\secret\x.log", "Program Files"),
        ("/home/lxc done", "lxc"),
        ("/backup/20261217/db.sqlite ok", "20261217"),
    ]:
        out = al.sanitize_log_line(raw, redact_paths=True)
        assert leaked not in out, f"M4 bypass: {raw!r} -> {out!r}"

    # B1 + M3: 原子认领二次认领失败、遗留 dispatching 回收为 unknown、>24h 积压标 failed 不发 HTTP
    monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
    monkeypatch.setenv("DINGTALK_APP_KEY", "syn_ak_b1")
    monkeypatch.setenv("DINGTALK_APP_SECRET", "syn" + "_as_b1")
    monkeypatch.setenv("DINGTALK_ROBOT_CODE", "syn_bot_b1")
    monkeypatch.setenv("DINGTALK_TEST_ALLOWLIST", "")
    http_calls: list[str] = []

    def _rec_http(url: str, payload: dict[str, Any], *, headers=None, timeout=15.0):
        http_calls.append(url)
        if url.endswith("/oauth2/accessToken"):
            return 200, {"accessToken": "tok_b1", "expireIn": 7200}
        return 200, {"processQueryKey": "pqk_b1"}

    monkeypatch.setattr(dd, "_http_post_json", _rec_http)

    with Sess() as db:
        stale_disp = NotificationLog(
            channel="hermes_bot_dm", recipient_user_id=uids["op_a"], recipient_name="合成运营甲",
            title="中断测试", content="body", status="dispatching", dry_run=False,
            created_at=utcnow() - timedelta(minutes=10),
        )
        old_pend = NotificationLog(
            channel="hermes_bot_dm", recipient_user_id=uids["op_a"], recipient_name="合成运营甲",
            title="历史积压", content="body", status="pending_hermes_bot", dry_run=False,
            created_at=utcnow() - timedelta(hours=30),
        )
        fresh_pend = NotificationLog(
            channel="hermes_bot_dm", recipient_user_id=uids["op_a"], recipient_name="合成运营甲",
            title="新鲜消息", content="body", status="pending_hermes_bot", dry_run=False,
        )
        db.add_all([stale_disp, old_pend, fresh_pend])
        db.commit()
        ids = (stale_disp.id, old_pend.id, fresh_pend.id)

        # 模拟并发：fresh_pend 只能被成功认领一次
        assert dd._atomic_claim_pending(db, ids[2]) is True
        assert dd._atomic_claim_pending(db, ids[2]) is False
        # 复原回 pending 后执行完整外发
        fresh_pend.status = "pending_hermes_bot"
        db.commit()

        res = dd.dispatch_pending_notifications(db, dry_run=False, limit=50)
        assert res["sent"] == 1 and res["failed"] == 1
        assert sum(1 for u in http_calls if u.endswith("/batchSend")) == 1

        # 再次调用不得重发
        res2 = dd.dispatch_pending_notifications(db, dry_run=False, limit=50)
        assert res2["scanned"] == 0 and sum(1 for u in http_calls if u.endswith("/batchSend")) == 1

        db.refresh(stale_disp)
        db.refresh(old_pend)
        db.refresh(fresh_pend)
        assert stale_disp.status == "unknown"
        assert old_pend.status == "failed" and "24" in old_pend.error
        assert fresh_pend.status == "sent"
