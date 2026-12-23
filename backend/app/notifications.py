from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .config import load_settings
from .models import NotificationLog, SystemSetting, User, utcnow

MERGE_WINDOW_MINUTES = 10
DAILY_DIGEST_TITLE_PREFIX = "daily_digest｜"
SYNC_ALERT_TITLE_PREFIX = "sync_alert｜"


def is_dry_run_enabled(db: Session) -> bool:
    """环境变量 DINGTALK_DRY_RUN=true 为硬安全底线，数据库开关不可绕过（§5.33）。"""
    env_dry = bool(load_settings().dingtalk_dry_run)
    if env_dry:
        return True
    row = db.get(SystemSetting, "notification_policy")
    if row:
        try:
            data = json.loads(row.value_json)
            if "dingtalk_dry_run" in data:
                return bool(data["dingtalk_dry_run"])
        except Exception:
            pass
    return False


def queue_notification(
    db: Session,
    channel: str,
    recipient_name: str,
    title: str,
    content: str,
    recipient_user: User | None = None,
    deep_link: str = "",
) -> NotificationLog:
    """将提醒写入 Hermes 机器人外发队列：
    1. 如实区分状态：试运行为 `sandbox_logged`，正式待推送为 `pending_hermes_bot`（绝不假标已发送）；
    2. 防轰炸合并：10 分钟内同人同渠道有多条未发送提醒时自动合并，避免一次派 50 单连发 50 条私聊。
    """
    dry_run = is_dry_run_enabled(db)
    status = "sandbox_logged" if dry_run else "pending_hermes_bot"
    full_content = content.strip()
    if deep_link:
        full_content = f"{full_content}\n直达链接：{deep_link}" if full_content else f"直达链接：{deep_link}"

    cutoff = utcnow() - timedelta(minutes=MERGE_WINDOW_MINUTES)
    existing = None
    if recipient_user is not None:
        existing = db.scalar(
            select(NotificationLog)
            .where(
                NotificationLog.channel == channel,
                NotificationLog.recipient_user_id == recipient_user.id,
                NotificationLog.status == status,
                NotificationLog.created_at >= cutoff,
                ~NotificationLog.title.startswith(DAILY_DIGEST_TITLE_PREFIX, autoescape=True),
                ~NotificationLog.title.startswith(SYNC_ALERT_TITLE_PREFIX, autoescape=True),
            )
            .order_by(NotificationLog.id.desc())
            .limit(1)
        )

    if existing is not None:
        old_content = existing.content
        merged = db.execute(
            update(NotificationLog)
            .where(NotificationLog.id == existing.id, NotificationLog.status == status,
                   NotificationLog.content == old_content)
            .values(title=f"合并提醒：{recipient_name} 有多条新工作台事项",
                    content=f"{old_content}\n---\n【{title}】\n{full_content}")
            .execution_options(synchronize_session=False)
        )
        db.expire(existing)
        if merged.rowcount == 1:
            return existing
        # 已被外发器认领或另一个请求先行合并，当前提醒必须独立入队。

    log = NotificationLog(
        channel=channel,
        recipient_user_id=recipient_user.id if recipient_user else None,
        recipient_name=recipient_name,
        title=title,
        content=full_content,
        status=status,
        dry_run=dry_run,
        error="",
    )
    db.add(log)
    return log
