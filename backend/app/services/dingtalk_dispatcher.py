"""M10 钉钉提醒外发器（Dispatcher）与每日待办合并催办（§5.33）。

纯标准库 urllib.request 实现钉钉开放平台 HTTPS v1.0 官方接口（零新增三方依赖），
严格内置四重防误发保护：
1. 系统试运行开关（is_dry_run_enabled / DINGTALK_DRY_RUN=true）兜底；
2. 独立环境变量凭据校验（缺任意关键凭据时绝不发 HTTP）；
3. 测试白名单护栏（DINGTALK_TEST_ALLOWLIST 非空时仅放行白名单员工，其余保持队列不动）；
4. 防重发状态语义（明确成功=sent、明确拒发=failed、超时或不确定=unknown 绝不无限重试）。

CLI 用法：
    python -m app.services.dingtalk_dispatcher [--limit 50] [--dry-run] [--digest] [--min-age-seconds 60] [--quiet-empty]
"""
from __future__ import annotations

import argparse
import html
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterator, Literal
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import and_, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings, load_settings
from ..database import build_engine
from ..models import NotificationLog, User, utcnow
from .dingtalk_ops import (
    DAILY_DIGEST_TITLE_PREFIX, DIGEST_OPEN_STATUSES, effective_system_dry_run,
    enqueue_daily_digest, missing_credentials,
)

logger = logging.getLogger(__name__)

API_BASE = "https://api.dingtalk.com/v1.0"
# 钉钉官方公开内置 Markdown 互动卡片模板 ID（非私有密钥）
MARKDOWN_CARD_TEMPLATE = "589420e2-c1e2-46ef-a5ed-b8728e654da9.schema"
STATUS_KEYS: tuple[str, ...] = ("pending_hermes_bot", "sandbox_logged", "sent", "failed", "unknown")
PENDING_MAX_AGE_HOURS = 24
STALE_DISPATCHING_MINUTES = 5
_DISPATCH_LOCK = threading.Lock()

_STAFF_ID_RE = re.compile(r"(?!@all\Z)[\w.@+-]+", re.IGNORECASE)
_GROUP_ID_RE = re.compile(r"cid[A-Za-z0-9+/=_-]+")
_REL_HASH_LINK_RE = re.compile(r"(?<![A-Za-z0-9_./])(#/[A-Za-z0-9_/?=&%-]+)")
_DUPLICATE_CODE_TOKENS: tuple[str, ...] = ("exist", "repeat", "duplicate", "conflict")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """禁止自动跟随 HTTP 重定向，防止鉴权头泄漏。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


@dataclass(frozen=True)
class SendResult:
    status: Literal["sent", "failed", "unknown"]
    external_id: str | None = None
    error: str = ""


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    """使用纯标准库 urllib.request 发起无重定向 JSON POST 请求。"""
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body_bytes, headers=req_headers, method="POST")
    try:
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:
            raw = ""
    try:
        parsed = json.loads(raw) if raw.strip() else None
    except ValueError:
        parsed = None
    return status, parsed


class DingTalkClient:
    """钉钉开放平台 HTTPS v1.0 纯标准库客户端。"""

    def __init__(
        self,
        *,
        app_key: str,
        app_secret: str,
        robot_code: str,
        group_id: str = "",
        timeout: float = 15.0,
    ) -> None:
        self.app_key = (app_key or "").strip()
        self.app_secret = (app_secret or "").strip()
        self.robot_code = (robot_code or "").strip()
        self.group_id = (group_id or "").strip()
        self.timeout = float(timeout)
        self._token: str = ""
        self._token_expires_at: float = 0.0

    @classmethod
    def from_settings(cls, cfg: Settings) -> DingTalkClient:
        return cls(
            app_key=cfg.dingtalk_app_key,
            app_secret=cfg.dingtalk_app_secret,
            robot_code=cfg.dingtalk_robot_code,
            group_id=cfg.dingtalk_group_id,
        )

    def get_access_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires_at:
            return self._token
        if not self.app_key or not self.app_secret:
            return ""
        try:
            status, data = _http_post_json(
                f"{API_BASE}/oauth2/accessToken",
                {"appKey": self.app_key, "appSecret": self.app_secret},
                timeout=min(10.0, self.timeout),
            )
        except (urllib.error.URLError, TimeoutError, OSError):
            return ""
        if status != 200 or not isinstance(data, dict):
            return ""
        tok = data.get("accessToken")
        if not isinstance(tok, str) or not tok.strip():
            return ""
        try:
            expire_in = int(data.get("expireIn") or 0)
        except (TypeError, ValueError):
            expire_in = 0
        self._token_expires_at = time.monotonic() + max(0, expire_in - 60)
        self._token = tok.strip()
        return self._token

    def _send_api(self, path: str, payload: dict[str, Any]) -> dict[str, Any] | SendResult:
        if not self.robot_code:
            return SendResult("failed", error="未配置钉钉机器人编码")
        token = self.get_access_token()
        if not token:
            return SendResult("failed", error="钉钉应用未配置或鉴权失败")
        try:
            status, data = _http_post_json(
                f"{API_BASE}{path}",
                payload,
                headers={"x-acs-dingtalk-access-token": token},
                timeout=self.timeout,
            )
        except (urllib.error.URLError, TimeoutError, OSError):
            return SendResult("unknown", error="钉钉接口网络超时或连接异常")

        if status == 401:
            self._token = ""
            self._token_expires_at = 0.0

        if not isinstance(data, dict):
            return SendResult("unknown", error=f"钉钉返回非预期响应（HTTP {status}）")

        if status == 200:
            return data

        # 重复实例、超时或 5xx 均可能已投递，不能归为可盲目重试的 failed
        if status in {400, 401, 403, 404, 429}:
            err_code = str(data.get("code") or "").strip()
            low = err_code.lower()
            if err_code and not any(tok in low for tok in _DUPLICATE_CODE_TOKENS):
                return SendResult("failed", error=f"钉钉拒绝发送（{err_code[:48]}）")
            return SendResult("unknown", error=f"钉钉返回不确定错误（HTTP {status}）")

        return SendResult("unknown", error=f"钉钉服务异常状态（HTTP {status}）")

    def send_dm(
        self,
        dingtalk_userid: str,
        title: str,
        text: str,
        *,
        use_markdown: bool = True,
    ) -> SendResult:
        uid = (dingtalk_userid or "").strip()
        if not uid or not _STAFF_ID_RE.fullmatch(uid):
            return SendResult("failed", error="钉钉人员标识无效")
        if use_markdown:
            msg_key = "sampleMarkdown"
            msg_param = json.dumps(
                {"title": (title or "工作台提醒")[:80], "text": text},
                ensure_ascii=False,
            )
        else:
            msg_key = "sampleText"
            msg_param = json.dumps({"content": text}, ensure_ascii=False)

        res = self._send_api(
            "/robot/oToMessages/batchSend",
            {
                "robotCode": self.robot_code,
                "userIds": [uid],
                "msgKey": msg_key,
                "msgParam": msg_param,
            },
        )
        if isinstance(res, SendResult):
            return res

        for field, err_msg in (
            ("invalidStaffIdList", "钉钉未接受该收件人"),
            ("flowControlledStaffIdList", "收件人触发钉钉流控"),
        ):
            excluded = res.get(field)
            if excluded is None:
                continue
            if not isinstance(excluded, list):
                return SendResult("unknown", error="钉钉单聊回执结构异常")
            if uid in excluded:
                return SendResult("failed", error=err_msg)

        key = res.get("processQueryKey")
        if isinstance(key, str) and key.strip():
            return SendResult("sent", external_id=key.strip())
        return SendResult("unknown", error="钉钉未返回明确投递回执号")

    def send_group_card(
        self,
        people: dict[str, str],
        title: str,
        markdown_text: str,
        delivery_key: str,
    ) -> SendResult:
        if not _GROUP_ID_RE.fullmatch(self.group_id):
            return SendResult("failed", error="未配置有效的钉钉群标识")
        clean_people: dict[str, str] = {}
        for uid, name in (people or {}).items():
            u_clean = (uid or "").strip()
            if not u_clean or not _STAFF_ID_RE.fullmatch(u_clean):
                return SendResult("failed", error="钉钉群提醒人员标识无效")
            clean_people[u_clean] = str(name or u_clean)

        space = f"dtv1.card//IM_GROUP.{self.group_id}"
        track = "wb_" + uuid5(NAMESPACE_URL, f"{space}/{delivery_key}").hex
        if clean_people:
            at_line = " ".join(
                f"<a atId={uid}>{html.escape(name)}</a>" for uid, name in clean_people.items()
            )
            full_md = f"{at_line}\n\n{markdown_text}"
        else:
            full_md = markdown_text

        deliver_model: dict[str, Any] = {"robotCode": self.robot_code}
        payload: dict[str, Any] = {
            "cardTemplateId": MARKDOWN_CARD_TEMPLATE,
            "outTrackId": track,
            "userIdType": 1,
            "callbackType": "STREAM",
            "openSpaceId": space,
            "imGroupOpenSpaceModel": {"supportForward": False},
            "imGroupOpenDeliverModel": deliver_model,
            "cardData": {
                "cardParamMap": {
                    "title": (title or "工作台提醒")[:80],
                    "markdown": full_md,
                }
            },
        }
        if clean_people:
            deliver_model["atUserIds"] = clean_people
            payload["cardAtUserIds"] = list(clean_people)

        res = self._send_api("/card/instances/createAndDeliver", payload)
        if isinstance(res, SendResult):
            return res

        details = res.get("result")
        if not isinstance(details, dict) or details.get("outTrackId") != track:
            return SendResult("unknown", error="钉钉群卡片回执不匹配")
        destinations = details.get("deliverResults")
        if not isinstance(destinations, list) or len(destinations) != 1:
            return SendResult("unknown", error="钉钉群卡片投递结果缺失")
        dest = destinations[0]
        if not isinstance(dest, dict) or dest.get("spaceId") not in (self.group_id, space):
            return SendResult("unknown", error="钉钉群卡片目标空间不匹配")
        if dest.get("spaceType") != "IM_GROUP":
            return SendResult("unknown", error="钉钉群卡片空间类型异常")
        if dest.get("success") is False:
            return SendResult("failed", error="钉钉未投递到目标群")
        if dest.get("success") is True and res.get("success") is True:
            return SendResult("sent", external_id=track)
        return SendResult("unknown", error="钉钉群卡片投递结果不明确")


@contextmanager
def _cli_file_lock(lock_path: Path, *, blocking: bool = False) -> Iterator[bool]:
    """POSIX 进程锁。常规外发跳过重叠执行，告警等待前一批占位提交。"""
    try:
        import fcntl  # type: ignore[import-not-found]
    except ImportError:
        yield True
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a+", encoding="utf-8")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    finally:
        fh.close()


def _recover_stale_dispatching(db: Session) -> int:
    """B1: 将上次异常中断残留的 dispatching 行转为 unknown，绝不重发。"""
    cutoff = utcnow() - timedelta(minutes=STALE_DISPATCHING_MINUTES)
    res = db.execute(
        update(NotificationLog)
        .where(NotificationLog.status == "dispatching", NotificationLog.created_at <= cutoff)
        .values(status="unknown", error="上次外发中断，状态未知（防重发）")
    )
    recovered = int(res.rowcount or 0)
    if recovered:
        db.commit()
    return recovered


def _atomic_claim_pending(db: Session, row_id: int) -> bool:
    """B1: 单行原子认领 pending_hermes_bot -> dispatching 并立即提交，防止并发重复外发与吞并合并消息。"""
    res = db.execute(
        update(NotificationLog)
        .where(NotificationLog.id == row_id, NotificationLog.status == "pending_hermes_bot")
        .values(status="dispatching", dry_run=False)
    )
    db.commit()
    return int(res.rowcount or 0) == 1


def expand_deep_links(text: str, public_base_url: str) -> str:
    """当 WORKBENCH_PUBLIC_BASE_URL 非空时，将相对深链 #/tasks/123 幂等拼成完整 URL。"""
    base = (public_base_url or "").strip().rstrip("/")
    if not base or not text:
        return text
    return _REL_HASH_LINK_RE.sub(lambda m: f"{base}/{m.group(1)}", text)


def get_dispatcher_status(db: Session, *, cfg: Settings | None = None) -> dict[str, Any]:
    """返回外发器配置态势与队列计数（严禁暴露任何密钥值、前缀或白名单原文）。"""
    s = cfg or load_settings()
    missing = missing_credentials(s)
    counts = {k: 0 for k in STATUS_KEYS}
    rows = db.execute(
        select(NotificationLog.status, func.count(NotificationLog.id)).group_by(NotificationLog.status)
    ).all()
    for st, cnt in rows:
        key = str(st or "")
        if key in counts:
            counts[key] = int(cnt or 0)

    return {
        "configured": len(missing) == 0,
        "dry_run": effective_system_dry_run(db, s),
        "allowlist_enabled": len(s.dingtalk_test_allowlist) > 0,
        "allowlist_count": len(s.dingtalk_test_allowlist),
        "public_base_url": s.workbench_public_base_url,
        "missing_creds": missing,
        "counts": counts,
    }


def dispatch_pending_notifications(
    db: Session,
    *,
    dry_run: bool = False,
    limit: int = 50,
    min_age_seconds: int = 0,
    cfg: Settings | None = None,
    client: DingTalkClient | None = None,
) -> dict[str, Any]:
    """按四重护栏消费 pending_hermes_bot 队列。"""
    s = cfg or load_settings()
    clamped_limit = max(1, min(200, int(limit)))
    missing = missing_credentials(s)
    configured = len(missing) == 0
    sys_dry_run = effective_system_dry_run(db, s)
    eff_dry_run = bool(dry_run) or sys_dry_run
    allowlist = set(s.dingtalk_test_allowlist)
    allowlist_enabled = len(allowlist) > 0

    pending = [NotificationLog.status == "pending_hermes_bot"]
    if min_age_seconds > 0:
        pending.append(NotificationLog.created_at <= utcnow() - timedelta(seconds=min_age_seconds))
    skipped_allowlist = 0
    if allowlist_enabled and not eff_dry_run and configured:
        # 先过滤再分页。EXISTS 对没有收件人的行也明确返回 false，跳过数不漏计。
        eligible = and_(
            NotificationLog.channel != "dingtalk_group",
            select(User.id).where(
                User.id == NotificationLog.recipient_user_id, User.dingtalk_userid.in_(allowlist),
            ).exists(),
        )
        skipped_allowlist = db.scalar(select(func.count(NotificationLog.id)).where(*pending, ~eligible)) or 0
        pending.append(eligible)
    pending_rows = list(db.scalars(
        select(NotificationLog).where(*pending).order_by(NotificationLog.id.asc()).limit(clamped_limit)
    ))
    scanned = len(pending_rows) + skipped_allowlist

    if eff_dry_run:
        return {
            "ok": True,
            "configured": configured,
            "dry_run": True,
            "system_dry_run": sys_dry_run,
            "allowlist_enabled": allowlist_enabled,
            "missing_creds": missing,
            "scanned": scanned,
            "sent": 0,
            "failed": 0,
            "unknown": 0,
            "skipped_dry_run": scanned,
            "skipped_unconfigured": 0,
            "skipped_allowlist": 0,
            "details": [
                {"id": r.id, "channel": r.channel, "action": "dry_run_preview", "status": r.status}
                for r in pending_rows
            ],
        }

    if not configured:
        return {
            "ok": False,
            "configured": False,
            "dry_run": False,
            "system_dry_run": sys_dry_run,
            "allowlist_enabled": allowlist_enabled,
            "missing_creds": missing,
            "scanned": scanned,
            "sent": 0,
            "failed": 0,
            "unknown": 0,
            "skipped_dry_run": 0,
            "skipped_unconfigured": scanned,
            "skipped_allowlist": 0,
            "details": [],
        }

    with _DISPATCH_LOCK:
        _recover_stale_dispatching(db)
        dt_client = client or DingTalkClient.from_settings(s)
        user_ids = {r.recipient_user_id for r in pending_rows if r.recipient_user_id is not None}
        user_map: dict[int, User] = (
            {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}
        )
        age_cutoff = utcnow() - timedelta(hours=PENDING_MAX_AGE_HOURS)

        sent = failed = unknown = 0
        details: list[dict[str, Any]] = []

        for row in pending_rows:
            user = user_map.get(row.recipient_user_id) if row.recipient_user_id is not None else None
            uid = (user.dingtalk_userid or "").strip() if user is not None else ""

            # M1: 白名单模式下严禁投递群卡片，防整群误发；单聊仅放行白名单内人员
            if allowlist_enabled and (row.channel == "dingtalk_group" or not uid or uid not in allowlist):
                skipped_allowlist += 1
                details.append({"id": row.id, "channel": row.channel, "action": "skipped_allowlist", "status": row.status})
                continue

            # B1: 先原子认领并提交，再刷新读取最终正文（防止吞掉 10 分钟窗口内刚合并进来的内容）
            if not _atomic_claim_pending(db, row.id):
                continue
            db.refresh(row)
            rendered_content = expand_deep_links(row.content, s.workbench_public_base_url)

            # M3: 超 24 小时历史积压或收件人已非在职，直接标 failed 不补发
            if row.created_at is not None and row.created_at < age_cutoff:
                res = SendResult("failed", error="超时未发（超过 24 小时），已拦截防补发轰炸")
            elif user is not None and user.employment_status != "active":
                res = SendResult("failed", error="收件人已非在职，跳过外发")
            elif row.channel == "dingtalk_group":
                if not s.dingtalk_group_id:
                    res = SendResult("failed", error="未配置 DINGTALK_GROUP_ID")
                else:
                    people = {uid: user.display_name} if (user is not None and uid) else {}
                    res = dt_client.send_group_card(people, row.title, rendered_content, delivery_key=f"notif_{row.id}")
            else:
                if not uid:
                    res = SendResult("failed", error="收件人未绑定钉钉 UserID")
                else:
                    res = dt_client.send_dm(uid, row.title, rendered_content, use_markdown=True)

            row.status = res.status
            row.dry_run = False
            row.error = (res.error or "")[:255]
            db.commit()

            if res.status == "sent":
                sent += 1
            elif res.status == "failed":
                failed += 1
            else:
                unknown += 1

            details.append({
                "id": row.id,
                "channel": row.channel,
                "action": res.status,
                "status": row.status,
                "external_id": res.external_id,
                "error": row.error,
            })

    return {
        "ok": True,
        "configured": True,
        "dry_run": False,
        "system_dry_run": sys_dry_run,
        "allowlist_enabled": allowlist_enabled,
        "missing_creds": [],
        "scanned": scanned,
        "sent": sent,
        "failed": failed,
        "unknown": unknown,
        "skipped_dry_run": 0,
        "skipped_unconfigured": 0,
        "skipped_allowlist": skipped_allowlist,
        "details": details,
    }


def send_test_notification(
    db: Session,
    target_user: User,
    *,
    dry_run: bool = True,
    cfg: Settings | None = None,
    client: DingTalkClient | None = None,
) -> dict[str, Any]:
    """向单个在职员工发送连通性测试消息并落库 NotificationLog。"""
    s = cfg or load_settings()
    sys_dry_run = effective_system_dry_run(db, s)
    eff_dry_run = bool(dry_run) or sys_dry_run
    body = expand_deep_links(
        f"你好 {target_user.display_name}，这是一条经营闭环工作台钉钉连通性测试消息。\n直达链接：#/tasks",
        s.workbench_public_base_url,
    )
    title = "工作台钉钉连通性测试"

    if eff_dry_run:
        log = NotificationLog(
            channel="hermes_bot_dm",
            recipient_user_id=target_user.id,
            recipient_name=target_user.display_name,
            title=title,
            content=body,
            status="sandbox_logged",
            dry_run=True,
            error="",
        )
        db.add(log)
        db.flush()
        return {
            "ok": True,
            "notification_id": log.id,
            "recipient_user_id": target_user.id,
            "recipient_name": target_user.display_name,
            "dry_run": True,
            "system_dry_run": sys_dry_run,
            "status": log.status,
            "external_id": None,
            "error": "",
        }

    uid = (target_user.dingtalk_userid or "").strip()
    dt_client = client or DingTalkClient.from_settings(s)
    res = dt_client.send_dm(uid, title, body, use_markdown=True)
    log = NotificationLog(
        channel="hermes_bot_dm",
        recipient_user_id=target_user.id,
        recipient_name=target_user.display_name,
        title=title,
        content=body,
        status=res.status,
        dry_run=False,
        error=(res.error or "")[:255],
    )
    db.add(log)
    db.flush()
    return {
        "ok": res.status == "sent",
        "notification_id": log.id,
        "recipient_user_id": target_user.id,
        "recipient_name": target_user.display_name,
        "dry_run": False,
        "system_dry_run": sys_dry_run,
        "status": log.status,
        "external_id": res.external_id,
        "error": log.error,
    }


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="经营闭环工作台 · 钉钉提醒外发器（§5.33）")
    parser.add_argument("--limit", type=int, default=50, help="单次最多消费队列条数（1–200，默认 50）")
    parser.add_argument("--dry-run", action="store_true", help="强制试运行，绝不调用钉钉 HTTP 接口")
    parser.add_argument("--digest", action="store_true", help="先为在职未闭环待办员工生成当日汇总提醒")
    parser.add_argument("--min-age-seconds", type=int, default=0, help="保留新消息合并缓冲时间（秒）")
    parser.add_argument("--quiet-empty", action="store_true", help="成功且无入队和投递结果时静默")
    return parser


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = _build_cli_parser()
    args = parser.parse_args(argv)
    if args.min_age_seconds < 0:
        parser.error("--min-age-seconds 必须大于等于 0")
    cfg = load_settings()
    lock_file = cfg.workbench_logs_dir / ".dingtalk_dispatcher.lock"
    with _cli_file_lock(lock_file) as acquired:
        if not acquired:
            if not args.quiet_empty:
                print(json.dumps({"ok": True, "skipped_locked": True}, ensure_ascii=False))
            return 0
        eng = build_engine(cfg.database_url)
        LocalSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        try:
            with LocalSession() as db:
                digest_res = enqueue_daily_digest(db, cfg=cfg, dry_run=args.dry_run) if args.digest else None
                dispatch_res = dispatch_pending_notifications(
                    db,
                    dry_run=args.dry_run,
                    limit=args.limit,
                    min_age_seconds=args.min_age_seconds,
                    cfg=cfg,
                )
            if (args.quiet_empty and dispatch_res["ok"] and not (digest_res or {}).get("enqueued")
                    and not any(dispatch_res[k] for k in ("sent", "failed", "unknown"))):
                return 0
            summary = {"digest": digest_res, "dispatch": dispatch_res}
            print(json.dumps(summary, ensure_ascii=False))
            return 0 if dispatch_res["ok"] else 1
        finally:
            eng.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
