from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import LoginAttempt, SessionToken, User, utcnow
from .pinyin_utils import name_to_pinyin_initials

PBKDF2_ITERATIONS = 120_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_s, salt, digest_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iter_s))
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def validate_password_strength(password: str) -> str | None:
    if len(password) < 8:
        return "密码长度至少 8 位"
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "密码须同时包含字母与数字"
    return None


def hash_secret(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_temp_password(length: int = 10) -> str:
    """生成易读且符合强度的随机临时密码（含大小写字母与数字，避开 0/O/1/l/I）。"""
    letters_up = "ABCDEFGHJKLMNPQRSTUVWXYZ"
    letters_lo = "abcdefghjkmnpqrstuvwxyz"
    digits = "23456789"
    pool = letters_up + letters_lo + digits
    chars = [
        secrets.choice(letters_up),
        secrets.choice(letters_lo),
        secrets.choice(digits),
        secrets.choice(digits),
    ] + [secrets.choice(pool) for _ in range(max(4, length - 4))]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def generate_pinyin_initial_password(display_name: str) -> str:
    """D0-01 初始密码单点实现：姓名拼音首字母小写 + '123456'（单字名补 'u'、无字母兜底 'wb'，确保 >=8 位含字母数字）。"""
    prefix = name_to_pinyin_initials(display_name, max_len=16)
    if not prefix:
        prefix = "wb"
    elif len(prefix) < 2:
        prefix = f"{prefix}u"
    return f"{prefix}123456"


def generate_initial_password(display_name: str, mode: str = "pinyin_initial") -> str:
    """按指定策略生成员工初始临时密码：'pinyin_initial'（默认）或 'random'（10 位强随机）。"""
    if mode == "random":
        return generate_temp_password(10)
    if mode == "pinyin_initial":
        return generate_pinyin_initial_password(display_name)
    raise ValueError(f"Unsupported initial password mode: {mode}")


def check_brute_force(db: Session, login_name: str) -> None:
    window_start = utcnow() - timedelta(minutes=15)
    fails = db.scalar(
        select(func.count(LoginAttempt.id)).where(
            LoginAttempt.login_name == login_name,
            LoginAttempt.success.is_(False),
            LoginAttempt.at >= window_start,
        )
    ) or 0
    if fails >= 5:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="连续登录失败次数过多，请 15 分钟后再试，或联系管理员在「管理设置」中重置密码并解锁",
        )


def record_login_attempt(db: Session, login_name: str, ip: str, success: bool) -> None:
    db.add(LoginAttempt(login_name=login_name, ip=ip, success=success))
    db.commit()


def create_session(db: Session, user: User, request: Request, response: Response) -> str:
    if user.employment_status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="该账号已停用")
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_secret(raw_token)
    expires = utcnow() + timedelta(days=settings.session_days)
    db.add(SessionToken(user_id=user.id, token_hash=token_hash, expires_at=expires))
    user.last_login_at = utcnow()
    response.set_cookie(
        key=settings.cookie_name,
        value=raw_token,
        secure=request.url.scheme == "https" or settings.workbench_public_base_url.lower().startswith("https://"),
        httponly=True,
        samesite="lax",
        max_age=settings.session_days * 86400,
        path="/",
    )
    return raw_token


def extract_token(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get(settings.cookie_name)


def get_session_user(request: Request, db: Session = Depends(get_db)) -> User:
    raw_token = extract_token(request)
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或会话已失效")

    now = utcnow()
    auth = select(SessionToken.id, SessionToken.last_seen_at, User).join_from(SessionToken, User).where(
        SessionToken.token_hash == hash_secret(raw_token), SessionToken.expires_at > now,
        User.employment_status == "active",
    ).execution_options(populate_existing=True)
    row = db.execute(auth).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话已失效，请重新登录")
    session_id, seen, user = row
    if seen is None or now - seen >= timedelta(minutes=5):
        # 多个请求同时读到旧时间时，仅首个请求实际改写。撤销会话通过删除记录即时生效。
        changed = db.execute(update(SessionToken).where(
            SessionToken.id == session_id, SessionToken.last_seen_at == seen,
        ).values(last_seen_at=now)).rowcount
        db.commit()
        if not changed and db.execute(auth).one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话已失效，请重新登录")
    return user


def get_current_user(user: User = Depends(get_session_user)) -> User:
    return user


def is_manager_or_admin(user: User) -> bool:
    """管理层统一身份：经理 / HR / 系统管理员，顶栏右上角可见 ⚙️ 管理设置，看全盘完整数据。"""
    return user.role in {"manager", "admin", "hr"} or user.is_admin or user.is_hr


def is_supervisor_plus(user: User) -> bool:
    return is_manager_or_admin(user) or user.role == "supervisor"


def require_manager_or_admin(user: User = Depends(get_current_user)) -> User:
    if not is_manager_or_admin(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅管理层（经理 / HR / 管理员）可访问此设置")
    return user


def require_supervisor_plus(user: User = Depends(get_current_user)) -> User:
    if not is_supervisor_plus(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="仅主管或管理层可执行此操作")
    return user


def serialize_user(user: User, data_scope: dict | None = None) -> dict:
    payload = {
        "id": user.id,
        "login_name": user.login_name,
        "display_name": user.display_name,
        "role": user.role,
        "department_id": user.department_id,
        "department_name": user.department.name if user.department else "",
        "supervisor_id": user.supervisor_id,
        "is_admin": user.is_admin,
        "is_hr": user.is_hr,
        "can_access_admin": is_manager_or_admin(user),
        "can_dispatch": is_supervisor_plus(user),
        "position_title": user.position_title,
        "dingtalk_userid": user.dingtalk_userid,
        "employment_status": user.employment_status,
        "must_change_password": user.must_change_password,
        "has_seen_guide": user.has_seen_guide,
    }
    if data_scope is not None:
        payload["data_scope"] = data_scope
    return payload
