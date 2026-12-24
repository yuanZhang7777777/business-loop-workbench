"""钉钉通知策略、每日待办汇总及主同步失败管理员私聊。"""
from __future__ import annotations

import argparse
import json
import logging
import threading
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..config import Settings, load_settings
from ..database import build_engine
from ..models import NotificationLog, SystemSetting, User, WorkItem, utcnow
from ..notifications import DAILY_DIGEST_TITLE_PREFIX, SYNC_ALERT_TITLE_PREFIX
from ..time_utils import BJ_TZ, bj_today
from .routine_todos import accepted_versions, routine_day, sync_daily_routine_todos

if TYPE_CHECKING:
    from .dingtalk_dispatcher import DingTalkClient

logger = logging.getLogger(__name__)
_SYNC_ALERT_LOCK = threading.Lock()
DIGEST_OPEN_STATUSES: tuple[str, ...] = ("pending", "in_progress", "returned")


def missing_credentials(cfg: Settings) -> list[str]:
    required = (
        ("DINGTALK_APP_KEY", cfg.dingtalk_app_key),
        ("DINGTALK_APP_SECRET", cfg.dingtalk_app_secret),
        ("DINGTALK_ROBOT_CODE", cfg.dingtalk_robot_code),
    )
    return [name for name, val in required if not (val or "").strip()]


def _notification_policy(db: Session) -> dict:
    row = db.get(SystemSetting, "notification_policy")
    if row is None:
        return {}
    try:
        data = json.loads(row.value_json)
        if isinstance(data, dict):
            return data
    except (TypeError, ValueError):
        logger.warning("通知策略 JSON 解析失败，已切换至试运行")
    return {"dingtalk_dry_run": True}


def effective_system_dry_run(db: Session, cfg: Settings | None = None) -> bool:
    """环境变量 DINGTALK_DRY_RUN=true 为硬底线，数据库开关不可绕过。"""
    return (cfg or load_settings()).dingtalk_dry_run or bool(_notification_policy(db).get("dingtalk_dry_run"))


def enqueue_daily_digest(
    db: Session, *, cfg: Settings | None = None, force: bool = False, dry_run: bool = False,
) -> dict[str, Any]:
    """按北京时间为有未闭环待办的在职员工入队，强制执行只绕过日历。"""
    s = cfg or load_settings()
    today_bj = bj_today()
    today_str = today_bj.isoformat()
    policy = _notification_policy(db)
    sys_dry_run = s.dingtalk_dry_run or bool(policy.get("dingtalk_dry_run"))
    eff_dry_run = bool(dry_run) or sys_dry_run
    summary = {
        "biz_date": today_str, "dry_run": eff_dry_run, "enqueued": 0,
        "skipped_existing": 0, "skipped_allowlist": 0, "total_users_with_open_tasks": 0,
    }
    if not force and ("workdays" in policy or "holidays" in policy):
        if (today_bj.isoweekday() not in policy.get("workdays", [1, 2, 3, 4, 5, 6])
                or today_str in policy.get("holidays", [])):
            return {**summary, "skipped_non_workday": True}

    # 汇总不使用浮窗的短时缓存。同步失败时停止入队，避免发出旧日重复催办。
    sync_daily_routine_todos(db)
    versions = accepted_versions(db, include_all_cards=True)
    day_start_utc = datetime.combine(today_bj, dt_time(0, 0, 0), tzinfo=BJ_TZ).astimezone(timezone.utc).replace(tzinfo=None)
    day_end_utc = day_start_utc + timedelta(days=1)
    now_utc = utcnow()

    open_items = list(
        db.scalars(
            select(WorkItem)
            .where(
                WorkItem.status.in_(DIGEST_OPEN_STATUSES),
                WorkItem.assignee_id.is_not(None),
            )
            .order_by(WorkItem.deadline_at.is_(None).asc(), WorkItem.deadline_at.asc(), WorkItem.id.asc())
        )
    )
    items_by_uid: dict[int, list[WorkItem]] = {}
    # 源不可用时不改卡片，历史叠加的同类自动卡也只催最新业务日。
    latest_daily = {}
    for wi in open_items:
        if wi.item_type == "daily_routine":
            day = routine_day(wi)
            if not day or day < versions.get(wi.source_category, [""])[0]:
                continue
            key = (wi.assignee_id, wi.source_category)
            if key not in latest_daily or day > latest_daily[key][0]:
                latest_daily[key] = (day, wi)
        else:
            items_by_uid.setdefault(wi.assignee_id, []).append(wi)
    for _, wi in latest_daily.values():
        items_by_uid.setdefault(wi.assignee_id, []).append(wi)

    if not items_by_uid:
        return summary

    active_users = list(
        db.scalars(
            select(User)
            .where(User.id.in_(items_by_uid.keys()), User.employment_status == "active")
            .order_by(User.id.asc())
        )
    )
    summary["total_users_with_open_tasks"] = len(active_users)
    allowlist = set(s.dingtalk_test_allowlist)
    target_status = "sandbox_logged" if eff_dry_run else "pending_hermes_bot"
    for user in active_users:
        if allowlist and user.dingtalk_userid not in allowlist:
            summary["skipped_allowlist"] += 1
            continue
        user_items = items_by_uid[user.id]
        already = db.scalar(
            select(NotificationLog.id)
            .where(
                NotificationLog.recipient_user_id == user.id,
                or_(eff_dry_run, NotificationLog.status != "sandbox_logged"),
                or_(
                    NotificationLog.title.like(f"{DAILY_DIGEST_TITLE_PREFIX}{today_str}%"),
                    and_(
                        NotificationLog.title.like("daily_digest%"),
                        NotificationLog.created_at >= day_start_utc,
                        NotificationLog.created_at < day_end_utc,
                    ),
                ),
            )
            .limit(1)
        )
        if already is not None:
            summary["skipped_existing"] += 1
            continue

        overdue_cnt = sum(1 for wi in user_items if wi.deadline_at is not None and wi.deadline_at < now_utc)
        returned_cnt = sum(1 for wi in user_items if wi.status == "returned")
        lines = [
            f"{user.display_name} 你好，截至 {today_str} 你共有 {len(user_items)} 项未闭环工作台待办"
            f"（超期 {overdue_cnt} 项 / 退回重改 {returned_cnt} 项）：",
        ]
        for daily, label in ((False, "正式整改"), (True, "每日自动")):
            group = [w for w in user_items if (w.item_type == "daily_routine") == daily]
            if not group:
                continue
            lines.append(f"{label}（{len(group)} 项）")
            for wi in group[:5]:
                stamp = f"数据 {routine_day(wi) or '日期未知'} " if daily else ""
                title = wi.title.removeprefix("今日") if daily else wi.title
                lines.append(f"- [{wi.status}] {stamp}{title[:60]}  直达：#/tasks/{wi.id}")
            if len(group) > 5:
                lines.append(f"其余 {len(group) - 5} 项请进入工作台待办列表查看：#/tasks")

        db.add(
            NotificationLog(
                channel="hermes_bot_dm",
                recipient_user_id=user.id,
                recipient_name=user.display_name,
                title=f"{DAILY_DIGEST_TITLE_PREFIX}{today_str} 待办催办汇总（{len(user_items)} 项）",
                content="\n".join(lines),
                status=target_status,
                dry_run=eff_dry_run,
                error="",
            )
        )
        summary["enqueued"] += 1

    db.commit()
    return summary


def send_sync_failure_alert(
    db: Session, *, stage: str, detail: str, cfg: Settings | None = None,
    client: DingTalkClient | None = None,
) -> dict[str, Any]:
    """同步失败单独私聊，避免将告警塞进普通待办队列或被合并。"""
    from .automation_logs import sanitize_log_line
    from .dingtalk_dispatcher import DingTalkClient, _cli_file_lock

    s = cfg or load_settings()
    dry_run = effective_system_dry_run(db, s) or bool(missing_credentials(s))
    title = SYNC_ALERT_TITLE_PREFIX + sanitize_log_line(" ".join(stage.split()), redact_paths=True)[:68]
    safe_detail = sanitize_log_line(" ".join(detail.split()), redact_paths=True)[:500]
    body = f"经营闭环工作台同步失败（{title}）\n{safe_detail}\n请检查主同步日志。"
    admins = select(User).where(
        User.role == "admin", User.employment_status == "active",
        User.dingtalk_userid.is_not(None),
    )
    if s.dingtalk_test_allowlist:
        admins = admins.where(User.dingtalk_userid.in_(s.dingtalk_test_allowlist))
    counts = {"sent": 0, "failed": 0, "unknown": 0, "sandbox_logged": 0, "skipped_existing": 0}
    reserved = []
    lock_file = s.workbench_logs_dir / ".sync_alert.lock"
    with _SYNC_ALERT_LOCK, _cli_file_lock(lock_file, blocking=True) as acquired:
        if not acquired:
            return {"ok": False, "error": "sync_alert_locked", "dry_run": dry_run, **counts}
        cutoff = utcnow() - timedelta(minutes=60)
        for admin in db.scalars(admins).all():
            uid = admin.dingtalk_userid.strip()
            if not uid:
                continue
            recent = db.scalar(select(NotificationLog.id).where(
                NotificationLog.recipient_user_id == admin.id, NotificationLog.title == title,
                NotificationLog.created_at >= cutoff,
            ).limit(1))
            if recent is not None:
                counts["skipped_existing"] += 1
                continue
            log = NotificationLog(
                channel="hermes_bot_dm", recipient_user_id=admin.id, recipient_name=admin.display_name,
                title=title, content=body, dry_run=dry_run, status="sandbox_logged" if dry_run else "dispatching",
            )
            db.add(log)
            reserved.append((uid, log))
        if reserved:
            db.commit()

    # 先提交所有收件人的去重占位再释放双锁，网络请求不占用锁。
    for uid, log in reserved:
        if not dry_run:
            client = client or DingTalkClient.from_settings(s)
            try:
                result = client.send_dm(uid, title, body, use_markdown=False)
                log.status = result.status
                log.error = sanitize_log_line(result.error or "", redact_paths=True)[:255]
            except Exception as exc:
                log.status = "unknown"
                log.error = f"告警投递结果不明（{type(exc).__name__}）"
            db.commit()
        counts[log.status] += 1
    return {"ok": not (counts["failed"] or counts["unknown"]), "dry_run": dry_run, **counts}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="工作台主同步失败告警")
    parser.add_argument("action", choices=["alert-sync-failure"])
    parser.add_argument("--stage", required=True)
    parser.add_argument("--detail", required=True)
    args = parser.parse_args(argv)
    cfg = load_settings()
    try:
        engine = build_engine(cfg.database_url)
        try:
            with Session(engine) as db:
                result = send_sync_failure_alert(db, cfg=cfg, stage=args.stage, detail=args.detail)
        finally:
            engine.dispose()
    except Exception as exc:
        result = {"ok": False, "error": type(exc).__name__}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
