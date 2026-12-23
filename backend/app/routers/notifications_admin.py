"""M10 钉钉提醒外发器管理路由（§5.33：外发态势查询、手动试跑/派发、单人连通性测试）。"""
from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import load_settings
from ..database import get_db
from ..models import User
from ..security import require_manager_or_admin
from ..services.dingtalk_dispatcher import (
    dispatch_pending_notifications,
    effective_system_dry_run,
    get_dispatcher_status,
    missing_credentials,
    send_test_notification,
)

router = APIRouter(
    prefix="/api/admin/notifications",
    tags=["admin-notifications"],
    dependencies=[Depends(require_manager_or_admin)],
)


def _require_sys_admin(actor: User = Depends(require_manager_or_admin)) -> User:
    if actor.role != "admin":
        raise HTTPException(status_code=403, detail="仅系统管理员可执行钉钉提醒外发或连通性测试操作")
    return actor


class DispatchNowRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dry_run: bool = True
    limit: int = Field(50, ge=1, le=200)


class TestSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: int = Field(..., ge=1)
    dry_run: bool = True


@router.get("/dispatcher-status")
def read_dispatcher_status(db: Session = Depends(get_db)):
    """管理层只读查询钉钉外发器配置态势与队列计数（严禁返回任何密钥值或前缀，§5.33）。"""
    return get_dispatcher_status(db)


@router.post("/dispatch-now")
def trigger_dispatch_now(
    payload: DispatchNowRequest = Body(default_factory=DispatchNowRequest),
    actor: User = Depends(_require_sys_admin),
    db: Session = Depends(get_db),
):
    """系统管理员手动试跑或消费一次 pending_hermes_bot 队列，并记录审计日志（§5.33）。"""
    cfg = load_settings()
    result = dispatch_pending_notifications(
        db,
        dry_run=payload.dry_run,
        limit=payload.limit,
        cfg=cfg,
    )
    write_audit(
        db,
        actor,
        "dingtalk_dispatch_now",
        "notification_queue",
        "batch",
        {
            "requested_dry_run": payload.dry_run,
            "effective_dry_run": result["dry_run"],
            "limit": payload.limit,
            "configured": result["configured"],
            "scanned": result["scanned"],
            "sent": result["sent"],
            "failed": result["failed"],
            "unknown": result["unknown"],
            "skipped_dry_run": result["skipped_dry_run"],
            "skipped_unconfigured": result["skipped_unconfigured"],
            "skipped_allowlist": result["skipped_allowlist"],
        },
    )
    db.commit()
    return result


@router.post("/test-send")
def trigger_test_send(
    payload: TestSendRequest,
    actor: User = Depends(_require_sys_admin),
    db: Session = Depends(get_db),
):
    """系统管理员向指定在职员工发送连通性测试消息并写审计日志（§5.33）。"""
    target = db.get(User, payload.user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="目标员工不存在")
    if target.employment_status != "active":
        raise HTTPException(status_code=400, detail="目标员工非在职状态，无法发送测试提醒")

    cfg = load_settings()
    eff_dry_run = payload.dry_run or effective_system_dry_run(db, cfg)
    if not eff_dry_run:
        missing = missing_credentials(cfg)
        if missing:
            raise HTTPException(status_code=400, detail=f"钉钉外发凭据未配齐：{', '.join(missing)}")
        uid = (target.dingtalk_userid or "").strip()
        if not uid:
            raise HTTPException(status_code=400, detail="目标员工尚未绑定钉钉 UserID（dingtalk_userid）")
        allowlist = set(cfg.dingtalk_test_allowlist)
        if allowlist and uid not in allowlist:
            raise HTTPException(status_code=400, detail="目标员工不在测试白名单（DINGTALK_TEST_ALLOWLIST）内")

    result = send_test_notification(db, target, dry_run=payload.dry_run, cfg=cfg)
    write_audit(
        db,
        actor,
        "dingtalk_test_send",
        "notification_log",
        result["notification_id"],
        {
            "target_user_id": target.id,
            "target_name": target.display_name,
            "requested_dry_run": payload.dry_run,
            "effective_dry_run": result["dry_run"],
            "status": result["status"],
            "error": result["error"],
        },
    )
    db.commit()
    return result
