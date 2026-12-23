from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import settings
from ..database import get_db
from ..models import PortalLink, SessionToken, User
from ..notifications import is_dry_run_enabled
from ..scope import resolve_data_scope
from ..security import (
    check_brute_force,
    create_session,
    extract_token,
    get_current_user,
    get_session_user,
    hash_password,
    hash_secret,
    record_login_attempt,
    serialize_user,
    validate_password_strength,
    verify_password,
)

router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    login_name: str = Field(..., min_length=1, max_length=80)
    password: str = Field(..., min_length=1, max_length=128)


class DevSwitchRequest(BaseModel):
    user_id: int


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1)
    new_password: str = Field(..., min_length=8, max_length=128)


@router.post("/api/auth/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db), cookie_only: bool = False):
    name = payload.login_name.strip()
    ip = request.client.host if request.client else ""
    check_brute_force(db, name)

    user = db.scalar(select(User).where(User.login_name == name))
    if not user or not verify_password(payload.password, user.password_hash):
        record_login_attempt(db, name, ip, False)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="账号或密码错误")

    if user.employment_status in {"resigned", "transferred_out"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="该账号已离职或调出，禁止登录")

    record_login_attempt(db, name, ip, True)
    token = create_session(db, user, request, response)
    scope = resolve_data_scope(db, user)
    write_audit(db, user, "user_login", "user", user.id, {"ip": ip})
    db.commit()
    return {
        "token": None if cookie_only else token,
        "user": serialize_user(user, scope.to_dict()),
        "dingtalk_dry_run": is_dry_run_enabled(db),
        "dev_quick_login": settings.dev_quick_login,
    }


@router.post("/api/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw = extract_token(request)
    if raw:
        th = hash_secret(raw)
        sess = db.scalar(select(SessionToken).where(SessionToken.token_hash == th))
        if sess:
            db.delete(sess)
            db.commit()
    response.delete_cookie(settings.cookie_name, path="/")
    return {"ok": True}


@router.get("/api/auth/me")
def me(user: User = Depends(get_session_user), db: Session = Depends(get_db)):
    scope = resolve_data_scope(db, user)
    return {
        "user": serialize_user(user, scope.to_dict()),
        "dingtalk_dry_run": is_dry_run_enabled(db),
        "dev_quick_login": settings.dev_quick_login,
    }


@router.get("/api/auth/dev-users")
def list_dev_users(db: Session = Depends(get_db)):
    if not settings.dev_quick_login:
        return {"enabled": False, "users": [], "demo_default_password": None}

    users = list(
        db.scalars(
            select(User)
            .where(User.employment_status == "active")
            .order_by(User.id)
        )
    )
    sub_counts: dict[int, int] = {}
    for u in users:
        if u.supervisor_id:
            sub_counts[u.supervisor_id] = sub_counts.get(u.supervisor_id, 0) + 1

    role_rank = {"manager": 0, "hr": 1, "admin": 2, "supervisor": 3, "operator": 4}
    users.sort(key=lambda u: (role_rank.get(u.role, 9), -sub_counts.get(u.id, 0), u.id))
    out = []
    for u in users:
        out.append(
            {
                "id": u.id,
                "display_name": u.display_name,
                "login_name": u.login_name,
                "role": u.role,
                "position_title": u.position_title,
                "department_name": u.department.name if u.department else "",
                "direct_report_count": sub_counts.get(u.id, 0),
                "can_access_admin": u.role in {"manager", "hr", "admin"} or u.is_admin or u.is_hr,
            }
        )
    return {"enabled": True, "users": out, "demo_default_password": settings.default_demo_password}


@router.post("/api/auth/dev-switch")
def dev_switch(payload: DevSwitchRequest, request: Request, response: Response, db: Session = Depends(get_db), cookie_only: bool = False):
    if not settings.dev_quick_login:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="生产模式已关闭快捷身份切换")
    user = db.get(User, payload.user_id)
    if not user or user.employment_status != "active":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标在职账号不存在")
    token = create_session(db, user, request, response)
    db.commit()
    scope = resolve_data_scope(db, user)
    return {
        "token": None if cookie_only else token,
        "user": serialize_user(user, scope.to_dict()),
        "dingtalk_dry_run": is_dry_run_enabled(db),
        "dev_quick_login": settings.dev_quick_login,
    }


@router.post("/api/auth/change-password")
def change_password(payload: ChangePasswordRequest, request: Request, response: Response,
                    user: User = Depends(get_session_user), db: Session = Depends(get_db)):
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="原密码不正确")
    if payload.new_password == payload.old_password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="新密码不能与原密码相同")
    err = validate_password_strength(payload.new_password)
    if err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err)
    user.password_hash = hash_password(payload.new_password)
    user.must_change_password = False
    db.execute(delete(SessionToken).where(SessionToken.user_id == user.id))
    create_session(db, user, request, response)
    write_audit(db, user, "change_password", "user", user.id)
    db.commit()
    return {"ok": True}


@router.post("/api/auth/mark-guide-seen")
def mark_guide_seen(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.has_seen_guide = True
    db.commit()
    return {"ok": True}


@router.get("/api/portal/links")
def get_portal_links(_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = list(
        db.scalars(
            select(PortalLink)
            .where(PortalLink.is_active.is_(True))
            .order_by(PortalLink.sort_order, PortalLink.id)
        )
    )
    return {
        "items": [
            {
                "id": r.id,
                "category": r.category,
                "name": r.name,
                "description": r.description,
                "url": r.url,
                "badge": r.badge,
                "sort_order": r.sort_order,
                "last_updated_note": r.last_updated_note,
            }
            for r in rows
        ],
        "total": len(rows),
    }
