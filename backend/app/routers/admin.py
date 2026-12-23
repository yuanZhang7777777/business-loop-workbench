from __future__ import annotations

import csv
import io
import json
import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..portal_catalog import validate_real_url
from ..config import load_settings
from ..database import get_db
from ..services.task_closure import pending_extension_clause
from ..erp_matcher import resolve_erp_owner
from ..models import (
    AuditEvent,
    Department,
    ErpShopAnomaly,
    ExtensionRequest,
    LoginAttempt,
    NotificationLog,
    PortalLink,
    SessionToken,
    ShipmentDailyMetric,
    SystemSetting,
    UpstreamHealth,
    User,
    UserAlias,
    WorkItem,
    iso_utc,
    utcnow,
)
from ..security import generate_temp_password, hash_password, require_manager_or_admin
from ..services.rollout import rollout_metrics, unassigned_shipment_hints
from ..services.clearance_ledger import ledger_source
from ..services.automation_logs import sanitize_log_line
from ..services.hermes_bundle_schema import BundleValidationError
from ..services.hermes_sync import (
    BundleNotFoundError, BundleTooLargeError, ReconciliationFailedError, SyncBusyError,
    get_warehouse_sync_health, import_bundle,
)
from ..services.effect_recheck import recheck_pending_work_items
from ..services.hermes_automation_hub import refresh_automation_hub_snapshots
from ..services.real_data_ingestor import get_admin_snapshot_health, refresh_all_snapshots

logger = logging.getLogger(__name__)


def _is_sys_admin(user: User) -> bool:
    return user.role == "admin"


def _check_account_target(actor: User, target: User) -> None:
    if _is_sys_admin(target) and not _is_sys_admin(actor):
        raise HTTPException(status_code=403, detail="仅系统管理员可操作系统管理员账号")


def _require_sys_admin(actor: User = Depends(require_manager_or_admin)) -> User:
    if not _is_sys_admin(actor):
        raise HTTPException(status_code=403, detail="仅系统管理员可执行数仓包导入操作")
    return actor

# 严格管理层专属路由：仅经理 / HR / 管理员可访问，主管与一线运营全部返回 403！
router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(require_manager_or_admin)],
)


@router.get("/org/tree")
def get_org_tree(
    unassigned_only: bool = Query(False),
    db: Session = Depends(get_db),
):
    depts = list(db.scalars(select(Department).order_by(Department.depth, Department.id)))
    users = list(db.scalars(select(User).order_by(User.id)))
    dept_map = {d.id: d for d in depts}
    user_map = {u.id: u for u in users}

    aliases_by_uid: dict[int, list[str]] = {}
    for a in db.scalars(select(UserAlias).where(UserAlias.is_active.is_(True))):
        aliases_by_uid.setdefault(a.user_id, []).append(a.alias)

    unassigned_cnt = sum(
        1 for u in users if u.role == "operator" and u.employment_status == "active" and u.supervisor_id is None
    )

    hints = unassigned_shipment_hints(db, users)
    user_rows = []
    for u in users:
        if unassigned_only and not (u.role == "operator" and u.employment_status == "active" and u.supervisor_id is None):
            continue
        sup = user_map.get(u.supervisor_id) if u.supervisor_id else None
        user_rows.append(
            {
                "id": u.id,
                "login_name": u.login_name,
                "display_name": u.display_name,
                "role": u.role,
                "position_title": u.position_title,
                "department_id": u.department_id,
                "department_name": dept_map[u.department_id].name if u.department_id and u.department_id in dept_map else "",
                "supervisor_id": u.supervisor_id,
                "supervisor_name": sup.display_name if sup else "",
                "employment_status": u.employment_status,
                "must_change_password": u.must_change_password,
                "last_login_at": iso_utc(u.last_login_at),
                "is_admin": u.is_admin,
                "is_hr": u.is_hr,
                "aliases": aliases_by_uid.get(u.id, []),
                "shipment_hint": hints.get(u.display_name) if u.supervisor_id is None else None,
                "dingtalk_userid": u.dingtalk_userid or "",
                "note": u.note or "",
            }
        )

    assignable_supervisors = [
        {"id": u.id, "display_name": u.display_name, "role": u.role, "department_name": dept_map[u.department_id].name if u.department_id in dept_map else ""}
        for u in users
        if u.employment_status == "active" and u.role in {"supervisor", "manager"}
    ]

    return {
        "summary": {
            "department_count": len(depts),
            "active_user_count": sum(1 for u in users if u.employment_status == "active"),
            "unassigned_operator_count": unassigned_cnt,
        },
        "departments": [
            {
                "id": d.id,
                "dingtalk_dept_id": d.dingtalk_dept_id,
                "parent_dingtalk_dept_id": d.parent_dingtalk_dept_id,
                "name": d.name,
                "depth": d.depth,
                "dept_path": d.dept_path,
            }
            for d in depts
        ],
        "users": user_rows,
        "assignable_supervisors": assignable_supervisors,
    }


class UpdateSupervisorRequest(BaseModel):
    supervisor_id: int | None = None


@router.patch("/org/users/{user_id}/supervisor")
def update_user_supervisor(
    user_id: int,
    payload: UpdateSupervisorRequest,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="员工不存在")
    _check_account_target(actor, target)
    if payload.supervisor_id == target.id:
        raise HTTPException(status_code=400, detail="不能将员工设为自己的直属主管")

    sup_name = "未指定"
    if payload.supervisor_id is not None:
        sup = db.get(User, payload.supervisor_id)
        if not sup or sup.employment_status != "active":
            raise HTTPException(status_code=400, detail="目标主管不存在或已离职")
        sup_name = sup.display_name

    old_sup = target.supervisor_id
    target.supervisor_id = payload.supervisor_id

    # 同步迁移该员工名下未闭环待办与待批延期的审批人，避免新主管看不见、旧主管仍能验收
    migrated_tasks = 0
    open_items = list(
        db.scalars(
            select(WorkItem).where(
                WorkItem.assignee_id == target.id,
                WorkItem.status.notin_(["verified", "failed_archived"]),
            )
        )
    )
    for wi in open_items:
        if wi.supervisor_id == old_sup or wi.supervisor_id is None:
            wi.supervisor_id = payload.supervisor_id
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
        ex.approver_id = payload.supervisor_id
        ex.escalated_to_managers = payload.supervisor_id is None

    write_audit(
        db,
        actor,
        "org_update_supervisor",
        "user",
        target.id,
        {
            "old_supervisor_id": old_sup,
            "new_supervisor_id": payload.supervisor_id,
            "new_supervisor_name": sup_name,
            "migrated_tasks": migrated_tasks,
        },
    )
    db.commit()
    return {
        "ok": True,
        "user_id": target.id,
        "supervisor_id": target.supervisor_id,
        "supervisor_name": sup_name,
        "migrated_tasks": migrated_tasks,
    }


@router.post("/org/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, actor: User = Depends(require_manager_or_admin), db: Session = Depends(get_db)):
    """管理员一键重置员工密码：生成一次性 10 位随机临时密码、强制首登改密、吊销旧会话并解锁。"""
    target = db.get(User, user_id)
    if not target or target.employment_status != "active":
        raise HTTPException(status_code=404, detail="目标在职员工不存在")
    _check_account_target(actor, target)

    temp_pwd = generate_temp_password(10)
    target.password_hash = hash_password(temp_pwd)
    target.must_change_password = True
    db.execute(delete(SessionToken).where(SessionToken.user_id == target.id))
    db.execute(delete(LoginAttempt).where(LoginAttempt.login_name == target.login_name, LoginAttempt.success.is_(False)))
    write_audit(db, actor, "org_reset_password", "user", target.id, {"login_name": target.login_name})
    db.commit()
    return {
        "ok": True,
        "user_id": target.id,
        "login_name": target.login_name,
        "display_name": target.display_name,
        "temp_password": temp_pwd,
    }


@router.get("/org/accounts-export")
def export_active_accounts(db: Session = Depends(get_db)):
    """导出 51 人在职账号花名册与可见店铺数核对表（绝不导出密码哈希）。"""
    users = list(db.scalars(select(User).where(User.employment_status == "active").order_by(User.id)))
    dept_map = {d.id: d.name for d in db.scalars(select(Department))}
    user_map = {u.id: u.display_name for u in users}
    shop_rows = list(db.execute(select(ShipmentDailyMetric.operator_name, func.count(func.distinct(ShipmentDailyMetric.shop_name))).group_by(ShipmentDailyMetric.operator_name)))
    shop_cnt_map = {str(r[0]): int(r[1]) for r in shop_rows}
    role_cn = {"manager": "事业部经理", "hr": "HRBP", "admin": "系统管理员", "supervisor": "业务主管", "operator": "一线运营"}

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["姓名", "登录账号", "系统角色", "部门", "直属主管", "名下店铺数(核对用)", "首次登录改密状态", "最近登录时间(UTC)"])
    for u in users:
        writer.writerow([
            u.display_name,
            u.login_name,
            role_cn.get(u.role, u.role),
            dept_map.get(u.department_id, "") if u.department_id else "",
            user_map.get(u.supervisor_id, "未指定") if u.supervisor_id else "无/管理层",
            shop_cnt_map.get(u.display_name, 0),
            "待首次改密" if u.must_change_password else "已改密",
            iso_utc(u.last_login_at) or "尚未登录",
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="workbench_accounts_checklist.csv"'},
    )


@router.get("/rollout/metrics")
def get_rollout_metrics(
    period: str = Query("all", pattern="^(all|7d)$"),
    supervisor_id: int | None = Query(None, ge=1),
    db: Session = Depends(get_db),
):
    return rollout_metrics(db, utcnow(), period, supervisor_id)


class DeactivateUserRequest(BaseModel):
    employment_status: str = Field("resigned", pattern="^(resigned|transferred_out|handover)$")
    handover_to_user_id: int | None = None
    note: str = ""


@router.post("/org/users/{user_id}/deactivate")
def deactivate_user(
    user_id: int,
    payload: DeactivateUserRequest,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="员工不存在")
    _check_account_target(actor, target)
    if target.id == actor.id:
        raise HTTPException(status_code=400, detail="不能停用当前登录账号")

    # 检查在途待办、作为主管名下未闭环单及待审批延期申请——有未闭环事项时强制指定接手人，绝不留下孤儿待办
    open_assigned = list(
        db.scalars(
            select(WorkItem).where(
                WorkItem.assignee_id == target.id,
                WorkItem.status.notin_(["verified", "failed_archived"]),
            )
        )
    )
    open_supervised = list(
        db.scalars(
            select(WorkItem).where(
                WorkItem.supervisor_id == target.id,
                WorkItem.status.notin_(["verified", "failed_archived"]),
            )
        )
    )
    pending_approvals = list(
        db.scalars(
            select(ExtensionRequest).where(
                ExtensionRequest.approver_id == target.id,
                pending_extension_clause(),
            )
        )
    )
    subordinates = list(
        db.scalars(select(User).where(User.supervisor_id == target.id, User.employment_status == "active"))
    )

    if (open_assigned or open_supervised or pending_approvals or subordinates) and not payload.handover_to_user_id:
        raise HTTPException(
            status_code=400,
            detail=(
                f"该员工名下仍有 {len(open_assigned)} 件待办、{len(open_supervised)} 件督办单、"
                f"{len(pending_approvals)} 件待批延期及 {len(subordinates)} 名直属下属，请必须选择一位在职接手人完成交接"
            ),
        )

    receiver = None
    if payload.handover_to_user_id:
        if payload.handover_to_user_id == target.id:
            raise HTTPException(status_code=400, detail="交接接收人不能是本人")
        receiver = db.get(User, payload.handover_to_user_id)
        if not receiver or receiver.employment_status != "active":
            raise HTTPException(status_code=400, detail="交接接收人必须为在职员工")

    target.employment_status = payload.employment_status
    target.deactivated_at = utcnow()
    if payload.note.strip():
        target.note = payload.note.strip()

    # 立即吊销历史会话
    db.execute(delete(SessionToken).where(SessionToken.user_id == target.id))

    handed_over_count = 0
    if receiver is not None:
        for wi in open_assigned:
            wi.assignee_id = receiver.id
            wi.original_assignee_name = receiver.display_name
            handed_over_count += 1
        for wi in open_supervised:
            wi.supervisor_id = receiver.id
        for ex in pending_approvals:
            ex.approver_id = receiver.id
        for sub in subordinates:
            sub.supervisor_id = receiver.id

    write_audit(
        db,
        actor,
        "org_user_deactivate",
        "user",
        target.id,
        {
            "status": payload.employment_status,
            "handover_to": payload.handover_to_user_id,
            "handed_over_tasks": handed_over_count,
            "migrated_supervised": len(open_supervised),
            "migrated_subordinates": len(subordinates),
        },
    )
    db.commit()
    return {"ok": True, "user_id": target.id, "employment_status": target.employment_status, "handed_over_tasks": handed_over_count}


# ============================================================================
# ERP 智能认人与异常店铺治理
# ============================================================================

class ErpTestMatchRequest(BaseModel):
    raw_name: str = Field(..., min_length=1, max_length=120)


@router.post("/erp/test-match")
def test_erp_match(payload: ErpTestMatchRequest, db: Session = Depends(get_db)):
    res = resolve_erp_owner(db, payload.raw_name)
    return {
        "raw_name": res.raw_name,
        "normalized_name": res.normalized_name,
        "match_rule": res.match_rule,
        "matched": res.user is not None,
        "user": (
            {
                "id": res.user.id,
                "display_name": res.user.display_name,
                "role": res.user.role,
                "employment_status": res.user.employment_status,
            }
            if res.user
            else None
        ),
    }


@router.get("/erp/anomalies")
def list_erp_anomalies(db: Session = Depends(get_db)):
    rows = list(db.scalars(select(ErpShopAnomaly).order_by(ErpShopAnomaly.status, ErpShopAnomaly.id.desc())))
    user_map = {u.id: u for u in db.scalars(select(User))}
    return {
        "items": [
            {
                "id": r.id,
                "shop_name": r.shop_name,
                "platform": r.platform,
                "country": r.country,
                "erp_salesperson": r.erp_salesperson,
                "anomaly_type": r.anomaly_type,
                "active_sku_count": r.active_sku_count,
                "temp_assignee_id": r.temp_assignee_id,
                "temp_assignee_name": user_map[r.temp_assignee_id].display_name if r.temp_assignee_id and r.temp_assignee_id in user_map else "",
                "status": r.status,
                "note": r.note,
                "detected_at": iso_utc(r.detected_at),
                "resolved_at": iso_utc(r.resolved_at),
            }
            for r in rows
        ]
    }


class ResolveAnomalyRequest(BaseModel):
    assignee_id: int
    bind_as_alias: bool = False
    note: str = ""


@router.post("/erp/anomalies/{anomaly_id}/resolve")
def resolve_erp_anomaly(
    anomaly_id: int,
    payload: ResolveAnomalyRequest,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    anom = db.get(ErpShopAnomaly, anomaly_id)
    if not anom:
        raise HTTPException(status_code=404, detail="异常店铺记录不存在")
    assignee = db.get(User, payload.assignee_id)
    if not assignee or assignee.employment_status != "active":
        raise HTTPException(status_code=400, detail="接手人必须为在职员工")

    anom.temp_assignee_id = assignee.id
    anom.status = "resolved" if payload.bind_as_alias else "temp_covered"
    anom.note = payload.note.strip() or f"已指派 {assignee.display_name} 接手"
    anom.resolved_at = utcnow()

    if payload.bind_as_alias and anom.erp_salesperson:
        exists = db.scalar(select(UserAlias).where(UserAlias.alias == anom.erp_salesperson))
        if not exists:
            db.add(UserAlias(user_id=assignee.id, alias=anom.erp_salesperson, is_active=True))

    write_audit(db, actor, "erp_anomaly_resolve", "erp_shop_anomaly", anom.id, {"assignee": assignee.display_name, "bind_alias": payload.bind_as_alias})
    db.commit()
    return {"ok": True, "id": anom.id, "status": anom.status}


# ============================================================================
# 顶栏「常用入口」真实 URL 配置（严禁假域名）
# ============================================================================

@router.get("/portal/links")
def admin_list_portal_links(db: Session = Depends(get_db)):
    rows = list(db.scalars(select(PortalLink).order_by(PortalLink.sort_order, PortalLink.id)))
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
                "is_active": r.is_active,
                "last_updated_note": r.last_updated_note,
            }
            for r in rows
        ]
    }


class PortalLinkPayload(BaseModel):
    category: str = Field(..., pattern="^(company_system|internal_tool|online_sheet)$")
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field("", max_length=255)
    url: str = Field(..., min_length=8, max_length=500)
    badge: str = Field("", max_length=40)
    sort_order: int = 100
    is_active: bool = True
    last_updated_note: str = Field("", max_length=120)


@router.post("/portal/links")
def create_portal_link(
    payload: PortalLinkPayload,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    clean_url = validate_real_url(payload.url)
    row = PortalLink(
        category=payload.category,
        name=payload.name.strip(),
        description=payload.description.strip(),
        url=clean_url,
        badge=payload.badge.strip(),
        sort_order=payload.sort_order,
        is_active=payload.is_active,
        last_updated_note=payload.last_updated_note.strip(),
    )
    db.add(row)
    db.flush()
    write_audit(db, actor, "portal_link_create", "portal_link", row.id, {"name": row.name, "url": row.url})
    db.commit()
    return {"ok": True, "id": row.id}


@router.patch("/portal/links/{link_id}")
def update_portal_link(
    link_id: int,
    payload: PortalLinkPayload,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    row = db.get(PortalLink, link_id)
    if not row:
        raise HTTPException(status_code=404, detail="入口不存在")
    row.category = payload.category
    row.name = payload.name.strip()
    row.description = payload.description.strip()
    row.url = validate_real_url(payload.url)
    row.badge = payload.badge.strip()
    row.sort_order = payload.sort_order
    row.is_active = payload.is_active
    row.last_updated_note = payload.last_updated_note.strip()
    write_audit(db, actor, "portal_link_update", "portal_link", row.id, {"name": row.name})
    db.commit()
    return {"ok": True, "id": row.id}


@router.delete("/portal/links/{link_id}")
def delete_portal_link(
    link_id: int,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    row = db.get(PortalLink, link_id)
    if not row:
        raise HTTPException(status_code=404, detail="入口不存在")
    name = row.name
    db.delete(row)
    write_audit(db, actor, "portal_link_delete", "portal_link", link_id, {"name": name})
    db.commit()
    return {"ok": True}


# ============================================================================
# 钉钉试运行保护日历、通知队列与审计日志
# ============================================================================

@router.get("/settings")
def get_admin_settings(db: Session = Depends(get_db)):
    notif_row = db.get(SystemSetting, "notification_policy")
    notif = json.loads(notif_row.value_json) if notif_row else {"dingtalk_dry_run": True, "workdays": [1, 2, 3, 4, 5, 6], "daily_push_time": "09:00"}
    return {"notification_policy": notif}


class UpdateNotifPolicyRequest(BaseModel):
    dingtalk_dry_run: bool = True
    workdays: list[int] = Field(default_factory=lambda: [1, 2, 3, 4, 5, 6])
    daily_push_time: str = "09:00"
    holidays: list[str] = Field(default_factory=list)


@router.put("/settings/notifications")
def update_notification_policy(
    payload: UpdateNotifPolicyRequest,
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    row = db.get(SystemSetting, "notification_policy")
    val: dict = {"dingtalk_dry_run": payload.dingtalk_dry_run}
    if row:
        try:
            loaded = json.loads(row.value_json)
            if isinstance(loaded, dict):
                val = loaded
        except (TypeError, ValueError):
            pass
    val.update(payload.model_dump(include=payload.model_fields_set))
    if row:
        row.value_json = json.dumps(val, ensure_ascii=False)
        row.updated_by = actor.display_name
    else:
        db.add(SystemSetting(key="notification_policy", value_json=json.dumps(val, ensure_ascii=False), updated_by=actor.display_name))
    write_audit(db, actor, "update_notification_policy", "system_setting", "notification_policy", {"dingtalk_dry_run": val.get("dingtalk_dry_run")})
    db.commit()
    return {"ok": True}


@router.get("/notifications")
def list_notifications(limit: int = Query(50, ge=5, le=200), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(NotificationLog).order_by(NotificationLog.id.desc()).limit(limit)))
    return {
        "items": [
            {
                "id": r.id,
                "channel": r.channel,
                "recipient_name": r.recipient_name,
                "title": r.title,
                "content": r.content,
                "status": r.status,
                "dry_run": r.dry_run,
                "created_at": iso_utc(r.created_at),
            }
            for r in rows
        ]
    }


@router.get("/audit")
def list_audit_events(limit: int = Query(60, ge=5, le=200), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(limit)))
    return {
        "items": [
            {
                "id": r.id,
                "actor_name": r.actor_name,
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "detail_json": r.detail_json,
                "created_at": iso_utc(r.created_at),
            }
            for r in rows
        ]
    }


@router.get("/sync-health")
def get_hermes_sync_health(
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """Hermes PG16 全量数仓与日更主链同步哨兵（仅管理层可见）。"""
    rows = list(db.scalars(select(UpstreamHealth).order_by(UpstreamHealth.category, UpstreamHealth.id)))
    warehouses = []
    pipelines = []
    for r in rows:
        item = {
            "id": r.id,
            "source_key": r.source_key,
            "source_code": r.source_code,
            "source_name": r.source_name,
            "status": r.status,
            "critical_for_release": r.critical_for_release,
            "schedule_note": r.schedule_note,
            "row_count_note": r.row_count_note,
            "detail": r.detail,
            "last_sync_at": iso_utc(r.last_sync_at),
        }
        if r.category == "warehouse":
            warehouses.append(item)
        else:
            pipelines.append(item)
    state, stamp, entries, _ = ledger_source()
    is_admin = _is_sys_admin(actor)
    snapshots = get_admin_snapshot_health()
    if not is_admin:
        snapshots = [
            {**snap, "file_path": "", "message": sanitize_log_line(
                snap.get("message") or "", redact_paths=True,
                known_roots=(snap["file_path"],) if snap.get("file_path") else (),
            )}
            for snap in snapshots
        ]
    return {
        "all_critical_ready": all(r.status == "ready" for r in rows if r.critical_for_release),
        "warehouses": warehouses,
        "pipelines": pipelines,
        "automation_snapshots": snapshots,
        "clearance_ledger": {
            "state": state, "captured_at": stamp, "total": len(entries),
            "active_count": sum(r["status"] == "启用" for r in entries), "stale_after_hours": 30,
        },
        "warehouse_sync": get_warehouse_sync_health(db, is_sys_admin=is_admin),
    }


class ImportBundleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = False


@router.post("/warehouse/import-bundle")
def import_warehouse_bundle(
    payload: ImportBundleRequest = Body(default_factory=ImportBundleRequest),
    actor: User = Depends(_require_sys_admin),
    db: Session = Depends(get_db),
):
    """系统管理员触发服务端固定路径数仓包原子导入（§5.22，严禁接收任何客户端路径参数）。"""
    cfg = load_settings()
    bundle_path = cfg.hermes_sync_bundle_path
    try:
        res = import_bundle(
            db, bundle_path, actor_name=actor.display_name, actor_id=actor.id,
            dry_run=payload.dry_run, allow_recon_fail=False,
        )
    except BundleNotFoundError:
        raise HTTPException(status_code=404, detail=f"数仓包不存在：{bundle_path.name}")
    except SyncBusyError:
        raise HTTPException(status_code=409, detail="已有数仓包导入任务正在进行，请稍后重试")
    except BundleTooLargeError:
        raise HTTPException(status_code=413, detail=f"数仓包超过大小上限（{cfg.hermes_sync_max_bundle_mb} MB）")
    except ReconciliationFailedError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc), "reconciliation": exc.reconciliation})
    except BundleValidationError as exc:
        raise HTTPException(status_code=422, detail={"message": str(exc), "reconciliation": None})
    except Exception:
        logger.exception("import_warehouse_bundle failed")
        raise HTTPException(status_code=500, detail="数仓包导入失败，请稍后重试或联系系统管理员")
    return {
        "ok": True,
        "dry_run": res["dry_run"],
        "mode": res["mode"],
        "synced_at": res["synced_at"],
        "duration_ms": res["duration_ms"],
        "table_counts": res["table_counts"],
        "reconciliation": res["reconciliation"],
        "owner_match": res["owner_match"],
    }


@router.post("/real-snapshots/refresh")
def refresh_real_automation_snapshots(
    actor: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """管理员手动触发三大实盘自动化快照与 M7 6 大定时任务缓存强制重扫并记录审计日志（§5.13）。"""
    results = refresh_all_snapshots()
    hub_results = refresh_automation_hub_snapshots()
    write_audit(
        db,
        actor,
        "real_snapshot_refresh",
        "real_snapshot",
        "all",
        {"results": results, "automation_hub": hub_results},
    )
    db.commit()
    return {"ok": True, "results": results, "automation_hub": hub_results}


class RecheckEffectsRequest(BaseModel):
    force: bool = False


@router.post("/tasks/recheck-effects")
def trigger_tasks_effect_recheck(payload: RecheckEffectsRequest = Body(default_factory=RecheckEffectsRequest), actor: User = Depends(require_manager_or_admin), db: Session = Depends(get_db)):
    summary = recheck_pending_work_items(db, force=payload.force, actor_name=actor.display_name)
    write_audit(db, actor, "tasks_effect_recheck", "work_item", "batch", {"force": payload.force, **summary})
    db.commit()
    return {"ok": True, **summary}
