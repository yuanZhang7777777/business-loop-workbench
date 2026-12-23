"""无人值守同步与外发。仅用合成数据、隔离数据库和模拟的外部边界。"""
import csv
import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event, select

from hermes_sync_fixtures import build_synthetic_bundle
from test_automation_logs_and_dingtalk import _login, m10_env

DSN_ERRORS = "连接postgresql+psycopg://reader:SYNsuffix@db.invalid/test 失败，postgresql+psycopg://u:pa'ss@db.invalid/test"


@pytest.fixture()
def live(m10_env, monkeypatch):
    from app.config import load_settings
    from app.services import dingtalk_dispatcher as dd

    posted = []

    def post(url, payload, **kwargs):
        posted.append((url, payload))
        if url.endswith("/accessToken"):
            return 200, {"accessToken": "synthetic", "expireIn": 3600}
        assert url.endswith("/batchSend")
        return 200, {"processQueryKey": "synthetic"}

    monkeypatch.setattr(dd, "_http_post_json", post)
    cfg = replace(load_settings(), dingtalk_dry_run=False, dingtalk_app_key="synthetic",
                  dingtalk_app_secret="syn", dingtalk_robot_code="synthetic",
                  dingtalk_test_allowlist=("syn_dt_op_a",))
    with m10_env["Session"]() as db:
        yield db, m10_env["user_ids"], cfg, posted


def pending(recipient, age=120, channel="hermes_bot_dm"):
    from app.models import NotificationLog, utcnow
    return NotificationLog(channel=channel, recipient_user_id=recipient, recipient_name="合成",
                           title="合成提醒", content="SYN", status="pending_hermes_bot",
                           dry_run=False, created_at=utcnow() - timedelta(seconds=age))


def test_allowlist_before_limit(live):
    from app.services.dingtalk_dispatcher import dispatch_pending_notifications
    db, ids, cfg, posted = live
    blocked = [pending(ids["op_b"]) for _ in range(60)]
    allowed = [pending(ids["op_a"]) for _ in range(2)]
    db.add_all(blocked + allowed)
    db.commit()
    result = dispatch_pending_notifications(db, cfg=cfg, limit=50)
    assert (result["sent"], result["scanned"], result["skipped_allowlist"]) == (2, 62, 60)
    assert [p["userIds"] for _, p in posted if "userIds" in p] == [["syn_dt_op_a"]] * 2
    db.expire_all()
    assert all(row.status == "pending_hermes_bot" for row in blocked)
    assert all(row.status == "sent" for row in allowed)


def test_age_cutoff_group_unbound_and_immediate_dispatch(live):
    from app.services.dingtalk_dispatcher import dispatch_pending_notifications
    db, ids, cfg, posted = live
    fresh, old = pending(ids["op_a"], 5), pending(ids["op_a"])
    blocked = [pending(None), pending(ids["op_a"], channel="dingtalk_group"), pending(ids["op_b"], 5)]
    db.add_all([fresh, old, *blocked])
    db.commit()
    result = dispatch_pending_notifications(db, cfg=cfg, min_age_seconds=60)
    assert (result["sent"], result["scanned"], result["skipped_allowlist"]) == (1, 3, 2)
    assert old.status == "sent" and fresh.status == "pending_hermes_bot"
    assert dispatch_pending_notifications(db, cfg=cfg)["sent"] == 1
    assert fresh.status == "sent" and all(r.status == "pending_hermes_bot" for r in blocked)
    assert len([url for url, _ in posted if url.endswith("/batchSend")]) == 2


def test_cli_quiet_empty_and_errors(live, monkeypatch, capsys):
    from app.services import dingtalk_dispatcher as dd
    db, ids, cfg, _ = live
    monkeypatch.setattr(dd, "load_settings", lambda: cfg)
    db.add(pending(ids["op_a"], 5))
    db.commit()
    assert dd.main(["--min-age-seconds", "60", "--quiet-empty"]) == 0
    assert capsys.readouterr().out == ""
    assert dd.main(["--quiet-empty"]) == 0
    assert json.loads(capsys.readouterr().out)["dispatch"]["sent"] == 1
    monkeypatch.setattr(dd, "load_settings", lambda: replace(cfg, dingtalk_robot_code=""))
    assert dd.main(["--quiet-empty"]) == 1
    assert not json.loads(capsys.readouterr().out)["dispatch"]["ok"]
    with pytest.raises(SystemExit) as err:
        dd.main(["--min-age-seconds", "-1"])
    assert err.value.code == 2


def add_open_items(db, ids):
    from app.models import WorkBatch, WorkItem
    batch = WorkBatch(module_type="adhoc", title="合成", batch_date="2026-12-20", created_by=ids["admin"])
    db.add(batch)
    db.flush()
    for name in ("op_a", "op_b", "op_resigned"):
        db.add(WorkItem(batch_id=batch.id, business_key=f"syn:{name}", title="合成待办",
                        assignee_id=ids[name], original_assignee_name=name, status="pending"))
    db.commit()


def test_digest_cli_dry_run_never_leaks_into_live_queue(live, monkeypatch, capsys):
    from app.models import NotificationLog
    from app.services import dingtalk_dispatcher as dd
    db, ids, cfg, posted = live
    add_open_items(db, ids)
    monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
    monkeypatch.setenv("DINGTALK_APP_KEY", cfg.dingtalk_app_key)
    monkeypatch.setenv("DINGTALK_APP_SECRET", cfg.dingtalk_app_secret)
    monkeypatch.setenv("DINGTALK_ROBOT_CODE", cfg.dingtalk_robot_code)
    assert dd.main(["--digest", "--dry-run"]) == 0
    digest = json.loads(capsys.readouterr().out)["digest"]
    assert dd.main([]) == 0
    assert not posted and digest["dry_run"] and digest["enqueued"] == 2
    assert db.scalars(select(NotificationLog.status)).all() == ["sandbox_logged"] * 2
    assert all(db.scalars(select(NotificationLog.dry_run)))


def test_live_digest_after_sandbox(live, monkeypatch, capsys):
    from app.models import NotificationLog
    from app.services import dingtalk_dispatcher as dd
    db, ids, cfg, posted = live
    add_open_items(db, ids)
    monkeypatch.setattr(dd, "load_settings", lambda: cfg)
    assert dd.main(["--digest", "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["digest"]["enqueued"] == 1 and not posted
    assert dd.main(["--digest", "--limit", "100"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["digest"]["enqueued"] == result["dispatch"]["sent"] == 1
    assert posted[-1][1]["userIds"] == ["syn_dt_op_a"]
    assert db.scalars(select(NotificationLog.status).order_by(NotificationLog.id)).all() == ["sandbox_logged", "sent"]
    assert dd.enqueue_daily_digest(db, cfg=cfg)["skipped_existing"] == 1


@pytest.mark.parametrize("kind", ["digest", "alert"])
def test_regular_notification_preserves_system_title(live, monkeypatch, kind):
    from app.models import NotificationLog, User
    from app.notifications import queue_notification
    from app.services import dingtalk_ops as ops
    db, ids, cfg, _ = live
    if kind == "digest":
        monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
        add_open_items(db, ids)
        assert ops.enqueue_daily_digest(db, cfg=cfg)["enqueued"] == 1
    else:
        cfg = replace(cfg, dingtalk_dry_run=True, dingtalk_test_allowlist=())
        assert ops.send_sync_failure_alert(db, stage="import", detail="test", cfg=cfg)["sandbox_logged"] == 1
    system = db.scalars(select(NotificationLog)).one()
    title, body = system.title, system.content
    user = db.get(User, system.recipient_user_id)
    task = queue_notification(db, system.channel, user.display_name, "合成待办", "SYN", user)
    db.commit()
    db.refresh(system)
    assert task.id != system.id and task.status == system.status
    assert (system.title, system.content) == (title, body)
    if kind == "digest":
        assert ops.enqueue_daily_digest(db, cfg=cfg)["skipped_existing"] == 1
    else:
        assert ops.send_sync_failure_alert(db, stage="import", detail="test", cfg=cfg)["skipped_existing"] == 1


@pytest.mark.parametrize("race", ["dispatch", "merge"])
def test_competing_notification_writes(live, m10_env, monkeypatch, race):
    from app.models import NotificationLog, User
    from app.notifications import queue_notification
    from app.services.dingtalk_dispatcher import dispatch_pending_notifications
    db, ids, cfg, posted = live
    monkeypatch.setenv("DINGTALK_DRY_RUN", "false")
    original = pending(ids["op_a"])
    original.content = "original"
    db.add(original)
    db.commit()
    user = db.get(User, ids["op_a"])
    scalar = db.scalar

    def interleave(*args, **kwargs):
        candidate = scalar(*args, **kwargs)
        if isinstance(candidate, NotificationLog):
            assert candidate.content == "original"
            with m10_env["Session"]() as other:
                if race == "dispatch":
                    assert dispatch_pending_notifications(other, cfg=cfg)["sent"] == 1
                else:
                    queued = queue_notification(other, original.channel, "SYN", "B", "concurrent", user)
                    assert queued.id == original.id and "concurrent" in queued.content
                    other.commit()
        return candidate

    monkeypatch.setattr(db, "scalar", interleave)
    new = queue_notification(db, original.channel, "SYN", "A", "additional", user)
    db.commit()
    db.expire_all()
    assert new.id != original.id and new.content == "additional"
    if race == "dispatch":
        assert original.status == "sent" and original.content == "original"
        assert dispatch_pending_notifications(db, cfg=cfg)["sent"] == 1
        assert [json.loads(p["msgParam"])["text"] for _, p in posted if "msgParam" in p] == ["original", "additional"]
    else:
        assert original.content == "original\n---\n【B】\nconcurrent"


def test_digest_holidays_workdays_and_force(live):
    from app.models import NotificationLog, SystemSetting
    from app.services.dingtalk_dispatcher import enqueue_daily_digest
    from app.time_utils import bj_today
    db, ids, cfg, _ = live
    add_open_items(db, ids)
    today = bj_today()
    policy = SystemSetting(key="notification_policy", value_json="{}")
    db.add(policy)
    for rules in ({"workdays": [today.isoweekday() % 7 + 1]},
                  {"workdays": list(range(1, 8)), "holidays": [today.isoformat()]}):
        policy.value_json = json.dumps(rules)
        db.commit()
        result = enqueue_daily_digest(db, cfg=cfg)
        assert result["skipped_non_workday"] and result["enqueued"] == 0
        assert db.scalar(select(NotificationLog)) is None
    forced = enqueue_daily_digest(db, cfg=cfg, force=True)
    assert (forced["enqueued"], forced["skipped_allowlist"]) == (1, 1)
    assert db.scalars(select(NotificationLog.recipient_user_id)).all() == [ids["op_a"]]


def test_digest_sunday_requires_explicit_calendar(live, monkeypatch):
    from app.models import NotificationLog, SystemSetting
    from app.services import dingtalk_ops as ops
    db, ids, cfg, _ = live
    add_open_items(db, ids)
    monkeypatch.setattr(ops, "bj_today", lambda: date(2026, 12, 20))
    result = ops.enqueue_daily_digest(db, cfg=cfg)
    assert (result["enqueued"], result["skipped_allowlist"]) == (1, 1)
    assert db.scalars(select(NotificationLog.recipient_user_id)).all() == [ids["op_a"]]
    policy = SystemSetting(key="notification_policy", value_json='{"holidays": []}')
    db.add(policy)
    db.commit()
    assert ops.enqueue_daily_digest(db, cfg=cfg)["skipped_non_workday"]
    policy.value_json = '{"workdays": [7]}'
    db.commit()
    assert ops.enqueue_daily_digest(db, cfg=cfg)["skipped_existing"] == 1


def test_calendar_survives_partial_policy_update(live, m10_env):
    from app.models import SystemSetting
    from app.routers import admin
    from app.services.dingtalk_ops import enqueue_daily_digest
    from app.time_utils import bj_today
    db, ids, cfg, _ = live
    add_open_items(db, ids)
    today = bj_today()
    saved = {"workdays": [today.isoweekday()], "holidays": [today.isoformat()], "dingtalk_dry_run": True}
    db.add(SystemSetting(key="notification_policy", value_json=json.dumps(saved)))
    db.commit()
    client = m10_env["client"]
    client.app.include_router(admin.router)
    headers = _login(client, "syn_admin")
    patch = {"dingtalk_dry_run": False, "daily_push_time": "09:15"}
    assert client.put("/api/admin/settings/notifications", headers=headers, json=patch).status_code == 200
    assert client.get("/api/admin/settings", headers=headers).json()["notification_policy"] == {**saved, **patch}
    db.expire_all()
    assert enqueue_daily_digest(db, cfg=cfg)["skipped_non_workday"]
    assert client.put("/api/admin/settings/notifications", headers=headers, json={"holidays": []}).status_code == 200
    db.expire_all()
    result = enqueue_daily_digest(db, cfg=cfg)
    assert result["enqueued"] == 1 and not result["dry_run"]


@pytest.mark.parametrize("existing", [True, False])
def test_time_only_policy_update_preserves_unconfigured_calendar(live, m10_env, monkeypatch, existing):
    from app.models import SystemSetting
    from app.routers import admin
    from app.services import dingtalk_ops as ops
    db, ids, cfg, _ = live
    add_open_items(db, ids)
    if existing:
        db.add(SystemSetting(key="notification_policy", value_json='{"dingtalk_dry_run": false}'))
        db.commit()
    client = m10_env["client"]
    client.app.include_router(admin.router)
    response = client.put("/api/admin/settings/notifications", headers=_login(client, "syn_admin"),
                          json={"daily_push_time": "09:15"})
    assert response.status_code == 200
    db.expire_all()
    saved = json.loads(db.get(SystemSetting, "notification_policy").value_json)
    assert saved == {"daily_push_time": "09:15", "dingtalk_dry_run": not existing}
    monkeypatch.setattr(ops, "bj_today", lambda: date(2026, 12, 20))
    assert ops.enqueue_daily_digest(db, cfg=cfg)["enqueued"] == 1


def test_concurrent_sync_alert_reserves_once(live, m10_env):
    from app.models import NotificationLog
    from app.services.dingtalk_ops import send_sync_failure_alert
    db, ids, cfg, posted = live
    cfg = replace(cfg, dingtalk_test_allowlist=())
    start = threading.Barrier(2)
    flushing = threading.Barrier(2)

    def send():
        with m10_env["Session"]() as session:
            @event.listens_for(session, "before_flush", once=True)
            def pause_before_reservation(*_):
                # 旧逻辑可双双到达 INSERT，新逻辑只允许一方占位。
                try:
                    flushing.wait(timeout=0.5)
                except threading.BrokenBarrierError:
                    return

            start.wait(timeout=5)
            return send_sync_failure_alert(session, cfg=cfg, stage="reconcile", detail="SYN")

    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(send) for _ in range(2)]
        results = [job.result(timeout=10) for job in jobs]
    assert sorted(r["sent"] for r in results) == [0, 1]
    assert sum(r["skipped_existing"] for r in results) == 1
    assert len([url for url, _ in posted if url.endswith("/batchSend")]) == 1
    assert db.scalars(select(NotificationLog.recipient_user_id)).all() == [ids["admin"]]


def test_alert_lock_ends_after_reservation_before_http(live, monkeypatch):
    from app.services import dingtalk_dispatcher as dd, dingtalk_ops as ops
    db, _, cfg, _ = live
    sequence = []

    def flock(fd, op):
        assert os.path.samestat(os.fstat(fd), (cfg.workbench_logs_dir / ".sync_alert.lock").stat())
        sequence.append(("flock", op))

    @event.listens_for(db, "after_commit")
    def committed(session):
        sequence.append(("commit", ops._SYNC_ALERT_LOCK.locked()))

    def send_dm(*args, **kwargs):
        sequence.append(("http", ops._SYNC_ALERT_LOCK.locked()))
        return dd.SendResult("sent")

    # Windows 下替换 POSIX 系统调用，仍走实际开文件、加解锁和数据库提交逻辑。
    fake = SimpleNamespace(flock=flock, LOCK_EX=2, LOCK_NB=4, LOCK_UN=8)
    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "fcntl", fake)
        result = ops.send_sync_failure_alert(
            db, stage="publish", detail="SYN", cfg=replace(cfg, dingtalk_test_allowlist=()),
            client=SimpleNamespace(send_dm=send_dm),
        )
    assert result["sent"] == 1
    assert sequence == [("flock", 2), ("commit", True), ("flock", 8), ("http", False), ("commit", False)]


def test_driver_dsn_hidden_in_log_alert_and_http(live):
    from app.models import NotificationLog
    from app.services.automation_logs import sanitize_log_line
    from app.services.dingtalk_ops import send_sync_failure_alert
    db, _, cfg, posted = live
    detail = "postgresql+psycopg://syn:secret_pw@db.invalid/syn_db"
    send_sync_failure_alert(db, cfg=replace(cfg, dingtalk_test_allowlist=()), stage="import", detail=f"{detail} {DSN_ERRORS}")
    assert len(posted) == 2
    for value in (db.scalars(select(NotificationLog.content)).one(), posted[-1][1]["msgParam"]):
        assert "连接<REDACTED> 失败，<REDACTED>" in value
        assert all(fragment not in value for fragment in ("secret_pw", "SYNsuffix", "ss@", "db.invalid"))
    assert sanitize_log_line(DSN_ERRORS) == "连接<REDACTED> 失败，<REDACTED>"
    assert sanitize_log_line("连接https://u:pa'ss@db.invalid") == "连接https://<REDACTED>@db.invalid"
    for scheme in ("postgresql+psycopg", "mysql+pymysql", "mongodb+srv", "redis", "mssql+pyodbc"):
        assert sanitize_log_line(detail.replace("postgresql+psycopg", scheme)) == "<REDACTED>"
    for sep in (",", ";", ")"):
        q_dsn = f"postgresql://reader@db.invalid/db?password=abc{sep}SYNsuffix"
        assert sanitize_log_line(q_dsn) == "<REDACTED>" and "SYNsuffix" not in sanitize_log_line(q_dsn)


def test_alert_admin_only_redaction_and_dedup(live):
    from app.models import NotificationLog, User, utcnow
    from app.services.dingtalk_ops import send_sync_failure_alert
    db, ids, cfg, posted = live
    for name in ("op_b", "op_resigned", "op_unbound"):
        db.get(User, ids[name]).role = "admin"
    db.commit()
    cfg = replace(cfg, dingtalk_test_allowlist=("syn_dt_admin", "syn_dt_op_d", "syn_dt_op_a", "syn_dt_mgr"))
    detail = "token=synthetic_secret /srv/private/sync.log"

    def alert(stage):
        return send_sync_failure_alert(db, cfg=cfg, stage=stage, detail=detail)

    assert alert("extract")["sent"] == 1
    row = db.scalars(select(NotificationLog)).one()
    assert row.recipient_user_id == ids["admin"] and row.title == "sync_alert｜extract"
    assert row.status == "sent" and not row.dry_run and row.channel == "hermes_bot_dm"
    assert len(posted) == 2 and posted[-1][1]["userIds"] == ["syn_dt_admin"]
    assert row.content in json.loads(posted[-1][1]["msgParam"]).values()
    assert "synthetic_secret" not in row.content and "/srv/private" not in row.content
    row.created_at = utcnow() - timedelta(minutes=59)
    db.commit()
    assert alert("extract")["sent"] == 0 and len(posted) == 2
    assert alert("reconcile")["sent"] == 1
    row.created_at = utcnow() - timedelta(minutes=61)
    db.commit()
    assert alert("extract")["sent"] == 1
    assert db.scalars(select(NotificationLog.recipient_user_id)).all() == [ids["admin"]] * 3
    cfg = replace(cfg, dingtalk_test_allowlist=())
    assert alert("import")["sent"] == 2
    assert {p["userIds"][0] for _, p in posted if "userIds" in p} == {"syn_dt_admin", "syn_dt_op_b"}


@pytest.mark.parametrize("guard", ["environment", "policy", "credentials"])
def test_alert_sandbox_zero_http(live, guard):
    from app.models import NotificationLog, SystemSetting
    from app.services.dingtalk_ops import send_sync_failure_alert
    db, ids, cfg, posted = live
    db.add(SystemSetting(key="notification_policy", value_json=json.dumps({"dingtalk_dry_run": guard == "policy"})))
    db.commit()
    cfg = replace(cfg, dingtalk_test_allowlist=(), dingtalk_dry_run=guard == "environment",
                  dingtalk_app_secret="" if guard == "credentials" else cfg.dingtalk_app_secret)
    result = send_sync_failure_alert(db, cfg=cfg, stage="import", detail="synthetic")
    assert result["sent"] == 0 and not posted
    row = db.scalars(select(NotificationLog)).one()
    assert row.status == "sandbox_logged" and row.dry_run and row.recipient_user_id == ids["admin"]


def test_alert_cli_without_credentials(live, capsys):
    from app.models import NotificationLog
    from app.services.dingtalk_ops import main
    db, ids, _, posted = live
    assert main(["alert-sync-failure", "--stage", "extract", "--detail", "secret=syn-hidden"]) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["sandbox_logged"] == 1 and "syn-hidden" not in output
    assert not posted and db.scalars(select(NotificationLog.recipient_user_id)).all() == [ids["admin"]]


def test_import_prunes_only_old_auth_records(live, tmp_path, monkeypatch):
    from app.models import SessionToken, LoginAttempt, utcnow
    from app.services import hermes_sync
    db, ids, _, _ = live
    monkeypatch.setenv("HERMES_SYNC_BACKUP_DIR", str(tmp_path / "backup"))
    bundle, days = build_synthetic_bundle(tmp_path / "syn.jsonl.gz")
    bench = tmp_path / "bench.json"
    bench.write_text(json.dumps({"days": days}), encoding="utf-8")
    now = utcnow()
    monkeypatch.setattr(hermes_sync, "utcnow", lambda: now)
    for age in (-1, 7, 8):
        db.add(SessionToken(user_id=ids["admin"], token_hash=f"syn{age}", expires_at=now - timedelta(days=age)))
    for age in (1, 30, 31):
        db.add(LoginAttempt(login_name=f"syn{age}", at=now - timedelta(days=age)))
    db.commit()
    hermes_sync.import_bundle(db, bundle, benchmark_path=bench, dry_run=True)
    assert len(db.scalars(select(SessionToken)).all()) == len(db.scalars(select(LoginAttempt)).all()) == 3
    result = hermes_sync.import_bundle(db, bundle, benchmark_path=bench)
    assert result["ok"] and result["maintenance"] == {"pruned_sessions": 1, "pruned_login_attempts": 1}
    assert set(db.scalars(select(SessionToken.token_hash))) == {"syn-1", "syn7"}
    assert set(db.scalars(select(LoginAttempt.login_name))) == {"syn1", "syn30"}

    # 第二条 DELETE 失败时，清理整体回滚，主同步已提交。
    db.add(SessionToken(user_id=ids["admin"], token_hash="syn9", expires_at=now - timedelta(days=9)))
    db.add(LoginAttempt(login_name="syn32", at=now - timedelta(days=32)))
    db.connection().exec_driver_sql(
        "CREATE TRIGGER block_prune BEFORE DELETE ON login_attempts BEGIN SELECT RAISE(ABORT, 'synthetic'); END"
    )
    db.commit()
    result = hermes_sync.import_bundle(db, bundle, benchmark_path=bench)
    assert result["ok"] and result["maintenance"] == {}
    assert "syn9" in db.scalars(select(SessionToken.token_hash)).all()
    assert "syn32" in db.scalars(select(LoginAttempt.login_name)).all()


def ledger_rows():
    from app.services.clearance_ledger import COLUMNS
    return [[""] * 11, list(COLUMNS), [""] * 11] + [
        ["", "SYN", "TH", "", "", status, "", "", "", "private", ""] for status in ("启用", "停用")
    ]


@pytest.mark.parametrize("transient", ["info", "export-csv"])
def test_ledger_retries_atomic_validation(tmp_path, monkeypatch, transient):
    from app.services import clearance_ledger_sync as sync
    from app.services.clearance_ledger import SHEET_ID
    target = tmp_path / "ledger.json"
    target.write_bytes(b"previous")
    rows = ledger_rows() + [ledger_rows()[3]] * 496
    calls, delays, ranges = [], [], []
    monkeypatch.setenv("DWS_BIN", "syn-dws")

    def export(cmd, *, cwd, **kwargs):
        assert cmd[0] == "syn-dws" and target.read_bytes() == b"previous"
        calls.append(cmd[2])
        if cmd[2] == transient and calls.count(transient) < 3:
            raise subprocess.CalledProcessError(1, cmd)
        if cmd[2] == "info":
            return json.dumps(dict(success=True, id=SHEET_ID, name="淘汰清仓台账", visibility="visible",
                                   nonEmptyRange=dict(lastRow=501, range="A1:K501"))).encode()
        ranges.append(cmd[cmd.index("--range") + 1])
        with (cwd / cmd[cmd.index("--output") + 1]).open("w", encoding="utf8", newline="") as f:
            csv.writer(f).writerows(rows[:500] if len(ranges) == 1 else rows[500:])
        return b""

    replacements = []
    atomic_replace = os.replace

    def record_replace(src, dest):
        assert src.parent == target.parent and src != target and dest == target
        if os.name != "nt":
            assert src.stat().st_mode & 0o777 == 0o600
        replacements.append(dest)
        atomic_replace(src, dest)

    monkeypatch.setattr(os, "replace", record_replace)
    monkeypatch.setattr(subprocess, "check_output", export)
    sync.refresh(target, sleep_fn=delays.append)
    assert replacements == [target]
    assert delays == [2, 4] and ranges == ["A1:K500", "A501:K501"]
    assert calls[-1] == "info" and calls.count("info") == (4 if transient == "info" else 2)
    assert json.loads(target.read_bytes())["row_count"] == 501 and b"private" not in target.read_bytes()
    previous = target.read_bytes()
    delays.clear()

    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr=b"private")

    monkeypatch.setattr(subprocess, "check_output", fail)
    with pytest.raises(subprocess.CalledProcessError):
        sync.refresh(target, sleep_fn=delays.append)
    assert delays == [2, 4] and target.read_bytes() == previous and replacements == [target]
    assert list(tmp_path.iterdir()) == [target]


def test_ledger_cli_no_secret_or_path(tmp_path, monkeypatch, capsys):
    from app.services import clearance_ledger_sync as sync
    target = tmp_path / "private-ledger.json"
    monkeypatch.setenv("DWS_BIN", str(tmp_path / "private-dws"))

    def fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd, stderr=b"private")

    monkeypatch.setattr(subprocess, "check_output", fail)
    assert sync.main(["--out", str(target), "--retries", "1"]) == 1
    output = capsys.readouterr()
    assert not json.loads(output.out)["ok"] and "private" not in output.out + output.err
    assert not target.exists()


@pytest.mark.parametrize("failure", ["empty", "short", "invalid"])
def test_ledger_invalid_export_never_replaces_snapshot(tmp_path, monkeypatch, failure):
    from app.services import clearance_ledger_sync as sync
    target = tmp_path / "ledger.json"
    target.write_bytes(b"previous")
    rows = ledger_rows()
    if failure == "empty":
        rows[3][1] = rows[4][1] = ""
    elif failure == "short":
        rows.pop()
    else:
        rows[3][5] = "SYN"

    def sheet(directory, command, *args):
        if command == "info":
            return dict(success=True, id=sync.SHEET_ID, name="淘汰清仓台账", visibility="visible",
                        nonEmptyRange=dict(lastRow=5, range="A1:K5"))
        with (directory / args[-1]).open("w", encoding="utf8", newline="") as f:
            csv.writer(f).writerows(rows)

    monkeypatch.setattr(sync, "_sheet", sheet)
    with pytest.raises(ValueError):
        sync.refresh(target)
    assert target.read_bytes() == b"previous" and list(tmp_path.iterdir()) == [target]


def test_ledger_health_read_only(m10_env, tmp_path, monkeypatch):
    from app import config
    from app.routers import admin
    from app.services.clearance_ledger import build_snapshot
    path = tmp_path / "private-ledger.json"
    monkeypatch.setattr(config, "settings", replace(config.settings, clearance_ledger_path=path))
    monkeypatch.setattr(admin, "get_admin_snapshot_health", lambda: [])
    monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(tmp_path / "empty.gz"))
    client = m10_env["client"]
    client.app.include_router(admin.router)
    headers = _login(client, "syn_manager")

    def health():
        response = client.get("/api/admin/sync-health", headers=headers)
        assert response.status_code == 200
        return response.json()["clearance_ledger"]

    assert health()["state"] == "missing"
    path.write_text("{}", encoding="utf-8")
    assert health()["state"] == "invalid"
    for age, state in ((1, "ready"), (31, "stale")):
        stamp = datetime.now(timezone.utc) - timedelta(hours=age)
        rows = ledger_rows() + [ledger_rows()[3]]
        path.write_text(json.dumps(build_snapshot(rows, stamp)), encoding="utf-8")
        assert health() == {"state": state, "captured_at": stamp.isoformat(), "total": 3,
                            "active_count": 2, "stale_after_hours": 30}


def test_snapshot_paths_admin_only(live, m10_env, monkeypatch, tmp_path):
    from app.models import User
    from app.routers import admin
    from app import config
    db, ids, _, _ = live
    db.get(User, ids["op_b"]).role = "hr"
    db.commit()
    monkeypatch.setattr(config, "settings", replace(config.settings, clearance_ledger_path=tmp_path / "absent"))
    monkeypatch.setenv("HERMES_SYNC_BUNDLE_PATH", str(tmp_path / "absent.gz"))
    paths = ["/srv/syn-private/one.csv", r"Z:\syn-private\two.xlsx", "/tmp/syn-private/three.json"]
    snapshots = [{"file_path": p, "message": f"读取失败 {p} {DSN_ERRORS}", "key": str(i)} for i, p in enumerate(paths)]
    monkeypatch.setattr(admin, "get_admin_snapshot_health", lambda: snapshots)
    client = m10_env["client"]
    client.app.include_router(admin.router)
    for role in ("syn_manager", "syn_op_b", "syn_admin"):
        response = client.get("/api/admin/sync-health", headers=_login(client, role))
        assert response.status_code == 200
        rows = response.json()["automation_snapshots"]
        assert len(rows) == 3
        if role == "syn_admin":
            assert [r["file_path"] for r in rows] == paths
        else:
            assert all(r["file_path"] == "" and "读取失败" in r["message"] for r in rows)
            assert all("连接<REDACTED> 失败，<REDACTED>" in r["message"] for r in rows)
            assert all(fragment not in response.text for fragment in ("syn-private", "SYNsuffix", "ss@", "db.invalid"))


def test_cron_guardrails():
    ops = Path(__file__).resolve().parents[2] / "scripts" / "ops"
    cron = (ops / "hermes-business-loop-workbench-sync.cron").read_text(encoding="utf8").splitlines()
    assert {'SHELL=/bin/bash', 'CRON_TZ=Asia/Shanghai', 'MAILTO=""',
            'PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'} <= set(cron)
    for key in ("WB", "LOG_DIR", "ENV_FILE", "EXTRACT_PY", "DWS_BIN"):
        assert f'{key}="@{key}@"' in cron
    sync = [line for line in cron if "daily_sync.sh" in line]
    assert {line.split(" *")[0] for line in sync} == {"45 8,14", "15 10"}
    assert all("nice -n 10 ionice -c2 -n7 timeout -k 60s 25m" in line for line in sync)
    assert any(s.startswith("15 9 ") and "--digest --limit 100" in s for s in cron)
    assert any(s.startswith("*/5 8-22 ") and "--limit 50 --min-age-seconds 60 --quiet-empty" in s for s in cron)


def test_ops_scripts(tmp_path):
    """用合成 venv 验证脚本顺序、失败码、告警失败隔离和环境覆盖，无需生产权限。"""
    scripts = Path(__file__).resolve().parents[2] / "scripts" / "ops"
    bash = shutil.which("bash")
    if os.name == "nt" and shutil.which("git"):
        git_bash = Path(shutil.which("git")).resolve().parents[1] / "bin" / "bash.exe"
        if git_bash.exists():
            bash = str(git_bash)
    if not bash:
        pytest.skip("需要 Bash 执行 Linux 调度脚本")
    root = tmp_path / "syn app"
    bindir = root / "venv" / "bin"
    bindir.mkdir(parents=True)
    (root / "backend").mkdir()
    mocks = {
        "flock": """
if [[ "$1" == -n ]]; then
    [[ "$2" == 9 && -f "$WB/data/locks/workbench_sync.lock" ]]
    if [[ "$FAIL" == locked ]]; then exit 1; fi
else
    [[ "$*" == "-w 300 9" && -f "$WB/data/locks/dingtalk_dispatch_wrapper.lock" ]]
fi
""",
        "extract-py": """
[[ "$PYTHONPATH" == "$WB/backend:$HERMES_PROJECTS_ROOT" ]]
[[ "$3" == app.services.hermes_extractor ]]
export EXTRACTED=true
exec "$WB/venv/bin/python" "$@"
""",
        "python": """
[[ "$1" == -B && "$DWS_BIN" == override && "$SYNTHETIC" == test ]]
if [[ "$2" == -c ]]; then echo "$WB/bundle.jsonl.gz"; exit 0; fi
echo "$*" >> "$WB/calls"
if [[ "$3" == app.services.hermes_extractor ]]; then
    [[ "$EXTRACTED" == true && "$4" == --with-pg && "$5" == --out ]]
    [[ "$7" == --hermes-root && "$8" == "$HERMES_PROJECTS_ROOT" ]]
    echo new > "$6"
elif [[ "$3" == app.services.hermes_reconcile || "$3" == app.services.hermes_sync ]]; then
    [[ "$4" == --bundle && -s "$5" ]]
    if [[ "$FAIL" == timeout || ( "$FAIL" == import_timeout && "$3" == app.services.hermes_sync ) ]]; then sleep 4; fi
elif [[ "$3" == app.services.dingtalk_ops ]]; then
    exit 99
fi
if [[ "$3" == "app.services.$FAIL" ]]; then exit 42; fi
""",
    }
    for name, body in mocks.items():
        tool = bindir / name
        tool.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf8", newline="\n")
        tool.chmod(0o700)
    envfile = root / "test.cfg"
    env = dict(os.environ, WB=root.as_posix(), ENV_FILE=envfile.as_posix(), DWS_BIN="override",
               EXTRACT_PY=(bindir / "extract-py").as_posix(), HERMES_PROJECTS_ROOT=(root / "upstream").as_posix(),
               PATH=str(bindir) + os.pathsep + os.environ["PATH"], FAIL="")
    env.pop("STAGE_TIMEOUT", None)
    calls, bundle = root / "calls", root / "bundle.jsonl.gz"

    def run(name, *args):
        return subprocess.run([bash, (scripts / name).as_posix(), *args], env=env, capture_output=True, timeout=15)

    for name in ("daily_sync.sh", "dingtalk_dispatch.sh"):
        result = run(name)
        assert result.returncode != 0 and b"ENV_FILE" in result.stderr
    envfile.write_text(
        "SYNTHETIC=test\nDWS_BIN=from_file\nEXTRACT_PY=from_file\n"
        'if [[ "$FAIL" == publish ]]; then mv() { return 23; }; fi\n'
        'timeout() {\n'
        '    if [[ -z "$FAIL" ]]; then\n'
        '        if [[ "$*" == *hermes_extractor* && "$3" != 900 ]]; then return 98; fi\n'
        '        if [[ "$*" == *hermes_reconcile* && "$3" != 120 ]]; then return 98; fi\n'
        '        if [[ "$*" == *hermes_sync* && "$3" != 360 ]]; then return 98; fi\n'
        '    fi\n'
        '    command timeout "$@" || return $?\n'
        '    if [[ "$FAIL" == import_term && "$*" == *app.services.hermes_sync* ]]; then kill -TERM "$BASHPID"; fi\n'
        '    if [[ "$FAIL" == import_int && "$*" == *app.services.hermes_sync* ]]; then kill -INT "$BASHPID"; fi\n'
        '}\n',
        encoding="utf8", newline="\n",
    )
    env["FAIL"] = "locked"
    locked = run("daily_sync.sh")
    assert locked.returncode == 0 and locked.stderr and not calls.exists()
    steps = ["hermes_extractor", "hermes_reconcile", "hermes_sync", "clearance_ledger_sync"]
    for i, stage in enumerate(["extract", "reconcile", "import", "ledger", "success"]):
        calls.write_text("", encoding="utf8")
        bundle.write_bytes(b"previous")
        env["FAIL"] = steps[i] if i < 4 else ""
        result = run("daily_sync.sh")
        assert result.returncode == (42 if i < 3 else 0), result.stderr
        lines = calls.read_text(encoding="utf8").splitlines()
        assert [line.split()[2].split(".")[-1] for line in lines] == steps[:i+1] + (["dingtalk_ops"] if i < 3 else [])
        if i < 3:
            assert f"alert-sync-failure --stage {stage} --detail daily_sync exit=42" in lines[-1]
        assert bundle.read_bytes().strip() == (b"previous" if i < 3 else b"new")
        assert not list(root.glob(".daily-sync.*"))
    bundle.write_bytes(b"previous")
    env.update(FAIL="timeout", STAGE_TIMEOUT="1")
    timed = run("daily_sync.sh")
    assert timed.returncode == 124, timed.stderr
    assert "alert-sync-failure --stage reconcile --detail daily_sync exit=124" in calls.read_text(encoding="utf8").splitlines()[-1]
    assert bundle.read_bytes() == b"previous" and not list(root.glob(".daily-sync.*"))
    env.update(FAIL="publish", STAGE_TIMEOUT="420")
    failed = run("daily_sync.sh")
    assert failed.returncode == 23, failed.stderr
    assert "alert-sync-failure --stage publish --detail daily_sync exit=23" in calls.read_text(encoding="utf8").splitlines()[-1]
    (retained,) = root.glob(".daily-sync.*/bundle.jsonl.gz")
    assert retained.read_bytes().strip() == b"new" and bundle.read_bytes() == b"previous"
    for mode, code in (("import_term", 143), ("import_int", 130), ("import_timeout", 124)):
        before = set(root.glob(".daily-sync.*/bundle.jsonl.gz"))
        env.update(FAIL=mode, STAGE_TIMEOUT="1" if mode == "import_timeout" else "420")
        interrupted = run("daily_sync.sh")
        assert interrupted.returncode == code, interrupted.stderr
        last = calls.read_text(encoding="utf8").splitlines()[-1]
        assert f"alert-sync-failure --stage import --detail daily_sync exit={code}" in last
        (staged,) = set(root.glob(".daily-sync.*/bundle.jsonl.gz")) - before
        assert staged.read_bytes().strip() == b"new" and bundle.read_bytes() == b"previous"
    env["FAIL"] = ""
    envfile.write_text("SYNTHETIC=test\nDWS_BIN=override\n", encoding="utf8", newline="\n")
    assert run("dingtalk_dispatch.sh", "--digest", "--limit", "100").returncode == 0
    assert calls.read_text(encoding="utf8").splitlines()[-1] == "-B -m app.services.dingtalk_dispatcher --digest --limit 100"


def test_digest_sqlite326_order_without_nulls_last(live):
    from app.models import NotificationLog, WorkBatch, WorkItem, utcnow
    from app.services.dingtalk_ops import enqueue_daily_digest
    db, ids, cfg, _ = live
    batch = WorkBatch(module_type="adhoc", title="SYN-SQL326", batch_date="2026-12-21", created_by=ids["manager"])
    db.add(batch)
    db.flush()
    db.add_all([
        WorkItem(batch_id=batch.id, business_key="syn:null-dl", title="无截止日事项",
                 assignee_id=ids["op_a"], original_assignee_name="合成运营甲", status="pending", deadline_at=None),
        WorkItem(batch_id=batch.id, business_key="syn:soon-dl", title="紧急截止日事项",
                 assignee_id=ids["op_a"], original_assignee_name="合成运营甲", status="pending",
                 deadline_at=utcnow() + timedelta(hours=1)),
    ])
    db.commit()
    executed_sql: list[str] = []
    event.listen(db.get_bind(), "before_cursor_execute", lambda _c, _cur, stmt, *_a: executed_sql.append(stmt))
    res = enqueue_daily_digest(db, cfg=cfg)
    assert res["enqueued"] == 1
    assert all("NULLS LAST" not in s.upper() for s in executed_sql)
    body = db.scalars(select(NotificationLog.content)).one()
    assert body.index("紧急截止日事项") < body.index("无截止日事项")
