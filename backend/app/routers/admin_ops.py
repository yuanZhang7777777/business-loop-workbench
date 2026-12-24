"""M10 组织账号全生命周期路由（§5.34：新建员工、编辑资料/角色/别名、批量初始化密码）。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..database import get_db
from ..services.response_cache import invalidate_all
from ..services.task_closure import pending_extension_clause
from ..services.user_offboarding import lock_organization, reroute_extension, validate_supervisor
from ..models import (
    Department,
    ExtensionRequest,
    LoginAttempt,
    SessionToken,
    User,
    UserAlias,
    WorkItem,
)
from ..security import generate_initial_password, hash_password, require_manager_or_admin

router = APIRouter(
    prefix="/api/admin",
    tags=["admin-org"],
    dependencies=[Depends(require_manager_or_admin)],
)

DEFAULT_POSITION_BY_ROLE: dict[str, str] = {
    "operator": "运营",
    "supervisor": "业务主管",
    "manager": "事业部经理",
    "hr": "HRBP",
    "admin": "系统管理员",
}


def _require_sys_admin(actor: User = Depends(require_manager_or_admin)) -> User:
    if actor.role != "admin":
        raise HTTPException(status_code=403, detail="仅系统管理员可执行批量初始化密码操作")
    return actor


def _normalize_aliases(raw_aliases: list[str], display_name: str) -> list[str]:
    """清洗、去重并跳过与员工姓名相同的 ERP 别名。"""
    cleaned: list[str] = []
    seen_lower: set[str] = set()
    display_lower = display_name.strip().lower()
    for item in raw_aliases:
        alias = (item or "").strip()
        if not alias:
            continue
        if len(alias) > 80:
            raise HTTPException(status_code=400, detail=f"ERP 别名「{alias[:20]}...」超过 80 字符上限")
        low = alias.lower()
        if low == display_lower or low in seen_lower:
            continue
        seen_lower.add(low)
        cleaned.append(alias)
    return cleaned


def _check_identity_conflicts(
    db: Session,
    names: list[str],
    exclude_user_id: int | None = None,
) -> None:
    """B3 强唯一性校验：姓名、登录账号与别名在 display_name ∪ login_name ∪ alias 全集大小写不敏感唯一。"""
    lower_set = {n.strip().lower() for n in names if (n or "").strip()}
    if not lower_set:
        return
    u_stmt = select(User).where(
        or_(
            func.lower(User.display_name).in_(lower_set),
            func.lower(User.login_name).in_(lower_set),
        )
    )
    if exclude_user_id is not None:
        u_stmt = u_stmt.where(User.id != exclude_user_id)
    dup_user = db.scalar(u_stmt)
    if dup_user is not None:
        raise HTTPException(
            status_code=409,
            detail=f"姓名/登录账号/别名与已有员工「{dup_user.display_name}（{dup_user.login_name}）」冲突，禁止重名以防 ERP 归属错乱",
        )

    a_stmt = select(UserAlias).where(func.lower(UserAlias.alias).in_(lower_set))
    if exclude_user_id is not None:
        a_stmt = a_stmt.where(UserAlias.user_id != exclude_user_id)
    dup_alias = db.scalar(a_stmt)
    if dup_alias is not None:
        raise HTTPException(status_code=409, detail=f"名称/ERP 别名「{dup_alias.alias}」已被其他员工占用")


def _check_demotion_dependencies(db: Session, target: User) -> None:
    """M5 降级前检查：主管/管理层降级为一线运营前，名下不得残留未交接下属、督办单或待批延期。"""
    sub_cnt = db.scalar(
        select(func.count(User.id)).where(User.supervisor_id == target.id, User.employment_status == "active")
    ) or 0
    sup_item_cnt = db.scalar(
        select(func.count(WorkItem.id)).where(
            WorkItem.supervisor_id == target.id,
            WorkItem.status.notin_(["verified", "failed_archived"]),
        )
    ) or 0
    ext_cnt = db.scalar(
        select(func.count(ExtensionRequest.id)).where(
            ExtensionRequest.approver_id == target.id,
            pending_extension_clause(),
        )
    ) or 0
    if sub_cnt or sup_item_cnt or ext_cnt:
        raise HTTPException(
            status_code=409,
            detail=(
                f"降级前请先完成交接：该员工名下仍有 {sub_cnt} 名在职直属下属、"
                f"{sup_item_cnt} 件未闭环督办待办及 {ext_cnt} 件待批延期申请"
            ),
        )


def _serialize_org_user(db: Session, user: User) -> dict:
    dept_name = ""
    if user.department_id is not None:
        dept = db.get(Department, user.department_id)
        dept_name = dept.name if dept else ""
    sup_name = ""
    if user.supervisor_id is not None:
        sup = db.get(User, user.supervisor_id)
        sup_name = sup.display_name if sup else ""
    aliases = list(
        db.scalars(
            select(UserAlias.alias)
            .where(UserAlias.user_id == user.id, UserAlias.is_active.is_(True))
            .order_by(UserAlias.id)
        )
    )
    return {
        "id": user.id,
        "login_name": user.login_name,
        "display_name": user.display_name,
        "role": user.role,
        "department_id": user.department_id,
        "department_name": dept_name,
        "supervisor_id": user.supervisor_id,
        "supervisor_name": sup_name,
        "position_title": user.position_title,
        "dingtalk_userid": user.dingtalk_userid,
        "aliases": aliases,
        "must_change_password": user.must_change_password,
        "employment_status": user.employment_status,
        "note": user.note,
        "is_admin": user.is_admin,
        "is_hr": user.is_hr,
    }


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(..., min_length=1, max_length=80)
    login_name: str | None = Field(default=None, max_length=80)
    role: str = Field("operator", pattern="^(operator|supervisor|hr|manager|admin)$")
    department_id: int | None = None
    supervisor_id: int | None = None
    position_title: str = Field("", max_length=80)
    dingtalk_userid: str | None = Field(default=None, max_length=100)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field("", max_length=255)
    password_mode: Literal["pinyin_initial", "random"] = "pinyin_initial"


class UpdateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # M6: §5.34 禁止通过 PATCH 修改 display_name，防止破坏 ERP exact_name 归属
    role: str | None = Field(default=None, pattern="^(operator|supervisor|hr|manager|admin)$")
    department_id: int | None = None
    supervisor_id: int | None = None
    position_title: str | None = Field(default=None, max_length=80)
    dingtalk_userid: str | None = Field(default=None, max_length=100)
    aliases: list[str] | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=255)


class BatchResetPasswordsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: str = Field(..., pattern="^(never_logged_in|selected)$")
    user_ids: list[int] = Field(default_factory=list, max_length=200)
    confirm: bool = False
    password_mode: Literal["pinyin_initial", "random"] = "pinyin_initial"


@router.post("/org/users")
def create_org_user(
    payload: CreateUserRequest,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """新建在职员工账号并生成初始临时密码（§5.34 / D0-01：默认姓名拼音首字母小写+123456，可选10位强随机）。"""
    actor = require_manager_or_admin(lock_organization(db, actor))
    if payload.role == "admin" and actor.role != "admin":
        raise HTTPException(status_code=403, detail="仅系统管理员可创建系统管理员账号")

    display_name = payload.display_name.strip()
    if not display_name:
        raise HTTPException(status_code=400, detail="员工姓名不能为空")

    login_name = (payload.login_name or "").strip() or display_name
    clean_aliases = _normalize_aliases(payload.aliases, display_name)
    _check_identity_conflicts(db, [display_name, login_name, *clean_aliases])

    clean_dd = (payload.dingtalk_userid or "").strip() or None
    if clean_dd is not None:
        dup_dd = db.scalar(select(User).where(User.dingtalk_userid == clean_dd))
        if dup_dd is not None:
            raise HTTPException(status_code=409, detail=f"钉钉 UserID「{clean_dd}」已被其他员工绑定")

    if payload.department_id is not None:
        dept = db.get(Department, payload.department_id)
        if dept is None:
            raise HTTPException(status_code=400, detail="目标部门不存在")

    if payload.supervisor_id is not None:
        validate_supervisor(db, payload.supervisor_id)

    temp_pwd = generate_initial_password(display_name, payload.password_mode)
    position_title = payload.position_title.strip() or DEFAULT_POSITION_BY_ROLE[payload.role]

    user = User(
        login_name=login_name,
        display_name=display_name,
        role=payload.role,
        department_id=payload.department_id,
        supervisor_id=payload.supervisor_id,
        is_admin=payload.role in {"admin", "manager"},
        is_hr=payload.role == "hr",
        position_title=position_title,
        dingtalk_userid=clean_dd,
        employment_status="active",
        password_hash=hash_password(temp_pwd),
        must_change_password=False,
        note=payload.note.strip(),
    )
    try:
        db.add(user)
        db.flush()

        for alias in clean_aliases:
            db.add(UserAlias(user_id=user.id, alias=alias, is_active=True))
        db.flush()

        write_audit(
            db,
            actor,
            "org_user_create",
            "user",
            user.id,
            {
                "login_name": user.login_name,
                "display_name": user.display_name,
                "role": user.role,
                "department_id": user.department_id,
                "supervisor_id": user.supervisor_id,
                "aliases": clean_aliases,
                "password_mode": payload.password_mode,
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="员工账号、钉钉 UserID 或 ERP 别名存在并发冲突，请刷新后重试")
    invalidate_all()
    return {
        "ok": True,
        "user": _serialize_org_user(db, user),
        "temp_password": temp_pwd,
        "password_mode": payload.password_mode,
    }


@router.post("/org/users/batch-reset-passwords")
def batch_reset_org_passwords(
    payload: BatchResetPasswordsRequest,
    actor: User = Depends(_require_sys_admin),
    db: Session = Depends(get_db),
):
    """系统管理员专属：批量初始化在职员工初始密码（D0-01 默认拼音首字母+123456，可选随机；跳过本人，不落明文）。"""
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="批量重置密码必须显式确认 confirm=true")
    if payload.scope == "selected" and not payload.user_ids:
        raise HTTPException(status_code=400, detail="按勾选范围重置时 user_ids 不能为空")

    if payload.scope == "never_logged_in":
        candidates = list(
            db.scalars(
                select(User)
                .where(User.employment_status == "active", User.last_login_at.is_(None))
                .order_by(User.id)
                .limit(200)
            )
        )
    else:
        unique_ids = list(dict.fromkeys(payload.user_ids))
        candidates = list(
            db.scalars(
                select(User)
                .where(User.id.in_(unique_ids), User.employment_status == "active")
                .order_by(User.id)
            )
        )

    skipped_self = any(u.id == actor.id for u in candidates)
    targets = [u for u in candidates if u.id != actor.id]

    dept_ids = {u.department_id for u in targets if u.department_id is not None}
    dept_map: dict[int, str] = {}
    if dept_ids:
        dept_map = {
            d.id: d.name
            for d in db.scalars(select(Department).where(Department.id.in_(dept_ids)))
        }

    items: list[dict] = []
    target_ids: list[int] = []
    target_login_names: list[str] = []

    for u in targets:
        temp_pwd = generate_initial_password(u.display_name, payload.password_mode)
        u.password_hash = hash_password(temp_pwd)
        u.must_change_password = False
        target_ids.append(u.id)
        target_login_names.append(u.login_name)
        items.append(
            {
                "user_id": u.id,
                "login_name": u.login_name,
                "display_name": u.display_name,
                "role": u.role,
                "department_name": dept_map.get(u.department_id, "") if u.department_id is not None else "",
                "temp_password": temp_pwd,
            }
        )

    if target_ids:
        db.execute(delete(SessionToken).where(SessionToken.user_id.in_(target_ids)))
        db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.login_name.in_(target_login_names),
                LoginAttempt.success.is_(False),
            )
        )

    write_audit(
        db,
        actor,
        "org_batch_reset_passwords",
        "user",
        "batch",
        {
            "scope": payload.scope,
            "password_mode": payload.password_mode,
            "count": len(items),
            "skipped_self": skipped_self,
            "target_user_ids": target_ids,
        },
    )
    db.commit()
    return {
        "ok": True,
        "count": len(items),
        "skipped_self": skipped_self,
        "password_mode": payload.password_mode,
        "items": items,
    }


@router.patch("/org/users/{user_id}")
def update_org_user(
    user_id: int,
    payload: UpdateUserRequest,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """编辑员工角色、部门、直属主管、职位、钉钉 UserID、ERP 别名与备注（§5.34，禁止修改姓名）。"""
    actor = require_manager_or_admin(lock_organization(db, actor))
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="员工不存在")

    # M7: 操作目标为系统管理员账号时，任何字段均仅允许系统管理员编辑
    if target.role == "admin" and actor.role != "admin":
        raise HTTPException(status_code=403, detail="仅系统管理员可编辑系统管理员账号")

    fields = payload.model_fields_set

    new_role: str | None = None
    if "role" in fields:
        if payload.role is None:
            raise HTTPException(status_code=400, detail="角色不能为空")
        new_role = payload.role
        if target.id == actor.id and new_role != target.role:
            raise HTTPException(status_code=400, detail="禁止修改当前登录账号的自身角色")
        if new_role != target.role and (new_role == "admin" or target.role == "admin") and actor.role != "admin":
            raise HTTPException(status_code=403, detail="仅系统管理员可赋予或撤销系统管理员角色")
        if target.role != "operator" and new_role == "operator":
            _check_demotion_dependencies(db, target)

    if "department_id" in fields and payload.department_id is not None:
        dept = db.get(Department, payload.department_id)
        if dept is None:
            raise HTTPException(status_code=400, detail="目标部门不存在")

    if "supervisor_id" in fields:
        if target.employment_status != "active":
            raise HTTPException(400, "只能调整在职员工的直属主管")
        if payload.supervisor_id == target.id:
            raise HTTPException(status_code=400, detail="不能将员工设为自己的直属主管")
        if payload.supervisor_id is not None:
            validate_supervisor(db, payload.supervisor_id, target.id)

    clean_dd: str | None = None
    if "dingtalk_userid" in fields:
        clean_dd = (payload.dingtalk_userid or "").strip() or None
        if clean_dd is not None:
            dup_dd = db.scalar(
                select(User).where(User.dingtalk_userid == clean_dd, User.id != target.id)
            )
            if dup_dd is not None:
                raise HTTPException(status_code=409, detail=f"钉钉 UserID「{clean_dd}」已被其他员工绑定")

    clean_aliases: list[str] | None = None
    if "aliases" in fields and payload.aliases is not None:
        clean_aliases = _normalize_aliases(payload.aliases, target.display_name)
        _check_identity_conflicts(db, clean_aliases, exclude_user_id=target.id)

    changed: dict[str, object] = {}

    if new_role is not None:
        if new_role != target.role:
            changed["role"] = {"from": target.role, "to": new_role}
        target.role = new_role
        target.is_admin = new_role in {"admin", "manager"}
        target.is_hr = new_role == "hr"

    if "department_id" in fields and payload.department_id != target.department_id:
        changed["department_id"] = {"from": target.department_id, "to": payload.department_id}
        target.department_id = payload.department_id

    migrated_tasks = 0
    if "supervisor_id" in fields and payload.supervisor_id != target.supervisor_id:
        old_sup = target.supervisor_id
        new_sup = payload.supervisor_id
        target.supervisor_id = new_sup

        open_items = list(
            db.scalars(
                select(WorkItem).where(
                    WorkItem.assignee_id == target.id,
                    WorkItem.status.notin_(["verified", "failed_archived"]),
                )
            )
        )
        for wi in open_items:
            if (wi.supervisor_id == old_sup or wi.supervisor_id is None) and wi.supervisor_id != new_sup:
                wi.supervisor_id = new_sup
                migrated_tasks += 1

        pending_exts = list(
            db.scalars(
                select(ExtensionRequest).where(
                    ExtensionRequest.applicant_id == target.id,
                    pending_extension_clause(),
                )
            )
        )
        for ex in pending_exts:
            reroute_extension(db, ex, db.get(WorkItem, ex.work_item_id), new_sup)

        changed["supervisor_id"] = {
            "from": old_sup,
            "to": new_sup,
            "migrated_tasks": migrated_tasks,
        }

    if "position_title" in fields:
        new_title = (payload.position_title or "").strip() or DEFAULT_POSITION_BY_ROLE.get(target.role, "运营")
        if new_title != target.position_title:
            changed["position_title"] = {"from": target.position_title, "to": new_title}
            target.position_title = new_title

    if "dingtalk_userid" in fields and clean_dd != target.dingtalk_userid:
        changed["dingtalk_userid"] = {"from": target.dingtalk_userid, "to": clean_dd}
        target.dingtalk_userid = clean_dd

    try:
        if clean_aliases is not None:
            db.execute(delete(UserAlias).where(UserAlias.user_id == target.id))
            db.flush()
            for alias in clean_aliases:
                db.add(UserAlias(user_id=target.id, alias=alias, is_active=True))
            db.flush()
            changed["aliases"] = clean_aliases

        if "note" in fields:
            new_note = (payload.note or "").strip()
            if new_note != target.note:
                changed["note"] = new_note
                target.note = new_note

        write_audit(
            db,
            actor,
            "org_user_update",
            "user",
            target.id,
            {
                "changed": changed,
                "migrated_tasks": migrated_tasks,
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="钉钉 UserID 或 ERP 别名存在并发冲突，请刷新后重试")
    invalidate_all()
    return {
        "ok": True,
        "user": _serialize_org_user(db, target),
        "migrated_tasks": migrated_tasks,
    }
