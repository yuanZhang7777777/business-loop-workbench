from __future__ import annotations

import json
import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..database import get_db
from ..erp_matcher import resolve_erp_owner
from ..models import (
    ExtensionRequest,
    User,
    WorkBatch,
    WorkItem,
    WorkItemEvent,
    iso_utc,
    utcnow,
)
from ..notifications import queue_notification
from ..scope import DataScope, resolve_data_scope
from ..security import get_current_user, is_manager_or_admin, is_supervisor_plus, require_supervisor_plus
from ..services.effect_evidence import has_verified_effect, reset_verified_effect, task_metrics
from ..services.response_cache import CLOSED_WORK_ITEM_STATUSES, bump_data_version
from ..services.task_closure import lock_work_item, pending_extension_clause, release_closed_task
from ..time_utils import bj_deadline_end_of_day, bj_today

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "pending": {"in_progress", "submitted"},
    "in_progress": {"submitted"},
    "returned": {"in_progress", "submitted"},
    "submitted": {"verified", "returned"},
    "verified": set(),
    "failed_archived": set(),
}

SOURCE_CATEGORY_LABELS = {
    "risk_alert": ">2pp 费率风险",
    "loss_order": "亏损单整改",
    "shop_listing": "刊登与空转店",
    "clearance_lag": "清仓滞后督办",
    "inventory_alert": "货盘库存预警",
    "reprice_failed": "调价失败/锁价兜底",
    "unshipped_loss": "未发货重亏/异常跟进",
    "pallet_accrual": "死库计提预警",
    "manual": "手工派单",
}

TASK_SOURCE_CATEGORY_PATTERN = (
    "^(risk_alert|loss_order|shop_listing|clearance_lag|inventory_alert"
    "|reprice_failed|unshipped_loss|pallet_accrual|manual)$"
)

PAGE_TO_LEGACY_TAB = {
    "perf.overview": "overview",
    "perf.shops": "shops",
    "pallet.health": "skus",
    "pallet.skus": "skus",
    "pallet.panel_trend": "skus",
    "pallet.clearance": "clearance",
    "pallet.repricing": "skus",
    "loss.unshipped": "losses",
    "loss.shipped": "losses",
}

PAGE_DEFAULT_LABELS = {
    "perf.overview": "定位经营总览",
    "perf.shops": "定位店铺数据",
    "pallet.health": "定位货盘健康度",
    "pallet.skus": "定位 SKU 货盘",
    "pallet.panel_trend": "定位极速货盘趋势",
    "pallet.clearance": "定位清仓专项",
    "pallet.repricing": "定位调价失败 SKU",
    "loss.unshipped": "定位未发货异常",
    "loss.shipped": "定位亏损订单",
}

_UNSHIPPED_REF_DAY_RE = re.compile(r"^unshipped:(?:void|exc):(\d{4}-\d{2}-\d{2}):")


def _build_data_link(w: WorkItem, assignee_name: str, metrics: dict) -> dict:
    """为每条整改待办计算确定性的看板定位锚点（唯一真相源，优先取 metrics_json.data_page / highlight_key）。"""
    scat = w.source_category or str(metrics.get("source_category") or "")
    title = w.title or ""
    extra = metrics.get("extra") if isinstance(metrics.get("extra"), dict) else {}

    ref_key = str(metrics.get("ref_key") or "").strip()
    if not ref_key and (w.business_key or "").startswith("snap:"):
        ref_key = w.business_key[5:]

    run_day = str(extra.get("run_day") or "").strip()
    shift = str(extra.get("shift") or extra.get("shift_key") or "").strip()

    if scat == "reprice_failed":
        page = "pallet.repricing"
        search = w.sku or w.shop_name or assignee_name or ""
        scene = str(extra.get("scene") or "open")
        label = "定位调价失败 SKU"
    elif scat == "unshipped_loss":
        page = "loss.unshipped"
        search = w.shop_name or w.sku or assignee_name or ""
        scene = str(extra.get("scene") or "")
        label = "定位未发货异常"
        if not run_day and ref_key:
            m = _UNSHIPPED_REF_DAY_RE.match(ref_key)
            if m:
                run_day = m.group(1)
    elif scat == "pallet_accrual":
        if w.sku:
            default_scene = (
                "prov_pre_warning"
                if ("准计提" in title or "预警" in title or "距门槛" in title)
                else "prov_accrued"
            )
            page = "pallet.skus"
            search = w.sku
            scene = str(extra.get("scene") or default_scene)
            label = "定位月度计提 SKU"
        else:
            page = "pallet.health"
            sup_target = str(extra.get("supervisor_name") or assignee_name or "").strip()
            search = sup_target
            scene = str(extra.get("scene") or "")
            label = "定位货盘健康度"
    elif scat == "loss_order":
        page = "loss.shipped"
        search = w.sku or w.shop_name or ""
        scene = ""
        label = "定位亏损订单"
    elif scat == "clearance_lag":
        page = "pallet.clearance"
        search = w.sku or assignee_name or ""
        scene = ""
        label = "定位清仓专项"
    elif scat == "inventory_alert":
        page = "pallet.skus"
        search = w.sku or w.shop_name or ""
        scene = (
            "aging_120"
            if ("180" in title or "高库龄" in title or "长周期" in title)
            else ("accrual" if "计提" in title else "all")
        )
        label = "定位 SKU 货盘"
    elif scat == "shop_listing":
        page = "perf.shops"
        search = w.shop_name or assignee_name or ""
        scene = "all"
        label = "定位店铺数据"
    elif scat == "risk_alert":
        if w.shop_name:
            page = "perf.shops"
            search = w.shop_name
            scene = "all"
            label = "定位店铺数据"
        else:
            page = "perf.overview"
            search = assignee_name or ""
            scene = ""
            label = "定位经营总览"
    else:
        # 存量或手工派单：无特定业务对象时落到经营总览，带业务对象时保留旧启发式跳转
        if ("亏损" in title) or ("止损" in title):
            page = "loss.shipped"
            search = w.sku or w.shop_name or ""
            scene = ""
            label = "定位亏损订单"
        elif ("清仓" in title) or ("计提" in title):
            page = "pallet.clearance"
            search = w.sku or assignee_name or ""
            scene = ""
            label = "定位清仓专项"
        elif w.sku:
            page = "pallet.skus"
            search = w.sku
            scene = "all"
            label = "定位 SKU 货盘"
        elif w.shop_name:
            page = "perf.shops"
            search = w.shop_name
            scene = "all"
            label = "定位店铺数据"
        else:
            page = "perf.overview"
            search = assignee_name or ""
            scene = ""
            label = "定位经营总览"

    explicit_page = str(metrics.get("data_page") or "").strip()
    if explicit_page in PAGE_TO_LEGACY_TAB:
        if explicit_page != page:
            label = PAGE_DEFAULT_LABELS.get(explicit_page, label)
        page = explicit_page
        if explicit_page == "pallet.panel_trend":
            search = w.sku or ""
            label = PAGE_DEFAULT_LABELS["pallet.panel_trend"]

    explicit_hl = str(metrics.get("highlight_key") or "").strip()
    highlight = explicit_hl or ref_key

    link: dict[str, str] = {
        "page": page,
        "tab": PAGE_TO_LEGACY_TAB.get(page, "overview"),
        "search": search,
        "scene": scene,
        "country": w.country or "",
        "highlight": highlight,
        "label": label,
    }
    if run_day:
        link["run_day"] = run_day
    if shift:
        link["shift"] = shift
    if scat == "pallet_accrual" and page == "pallet.health":
        sup_val = str(extra.get("supervisor_name") or search or "").strip()
        if sup_val:
            link["sup"] = sup_val
    return link


def _compute_allowed_actions(w: WorkItem, user: User | None, has_pending_ext: bool = False) -> list[str]:
    if user is None:
        return []
    actions: list[str] = []
    is_assignee = w.assignee_id == user.id
    is_self_created_personal = w.item_type == "adhoc_task" and w.assignee_id == user.id and w.supervisor_id == user.id
    can_review = (is_supervisor_plus(user) and (not is_assignee or is_manager_or_admin(user))) or is_self_created_personal

    if w.status == "pending" and is_assignee:
        actions.extend(["start", "submit"])
        if not has_pending_ext:
            actions.append("extend")
    elif w.status in {"in_progress", "returned"} and is_assignee:
        actions.append("submit")
        if not has_pending_ext:
            actions.append("extend")
    elif w.status == "submitted":
        if can_review:
            actions.append("verify")
        if is_supervisor_plus(user) and (not is_assignee or is_manager_or_admin(user)):
            actions.append("return")
    return actions


def _load_events_map(db: Session, item_ids: list[int]) -> dict[int, list[dict]]:
    if not item_ids:
        return {}
    rows = list(
        db.scalars(
            select(WorkItemEvent)
            .where(WorkItemEvent.work_item_id.in_(item_ids))
            .order_by(WorkItemEvent.created_at.asc(), WorkItemEvent.id.asc())
        )
    )
    out: dict[int, list[dict]] = {}
    for r in rows:
        out.setdefault(r.work_item_id, []).append(
            {
                "id": r.id,
                "actor_name": r.actor_name,
                "action": r.action,
                "note": r.note,
                "created_at": iso_utc(r.created_at),
            }
        )
    return out


def _serialize_item(
    w: WorkItem,
    user_map: dict[int, User],
    now,
    current_user: User | None = None,
    events_map: dict[int, list[dict]] | None = None,
    pending_ext_ids: set[int] | None = None,
) -> dict:
    assignee = user_map.get(w.assignee_id) if w.assignee_id else None
    sup = user_map.get(w.supervisor_id) if w.supervisor_id else None
    is_overdue = bool(w.deadline_at and w.deadline_at < now and w.status not in {"verified", "failed_archived"})
    metrics = task_metrics(w)
    legacy_observation = w.status == "verified" and w.effect_status != "pending_check" and not has_verified_effect(w)
    assignee_name = assignee.display_name if assignee else w.original_assignee_name
    has_pending_ext = bool(pending_ext_ids and w.id in pending_ext_ids and w.status not in CLOSED_WORK_ITEM_STATUSES)
    evts = (events_map or {}).get(w.id, [])
    latest_submit_note = ""
    for ev in reversed(evts):
        if ev["action"] == "submitted" and ev["note"]:
            latest_submit_note = ev["note"]
            break
    return {
        "id": w.id,
        "batch_id": w.batch_id,
        "item_type": w.item_type,
        "source_category": w.source_category or "manual",
        "source_category_label": SOURCE_CATEGORY_LABELS.get(w.source_category or "manual", "手工派单"),
        "business_key": w.business_key,
        "country": w.country,
        "platform": w.platform,
        "shop_name": w.shop_name,
        "sku": w.sku,
        "title": w.title,
        "assignee_id": w.assignee_id,
        "assignee_name": assignee_name,
        "supervisor_id": w.supervisor_id,
        "supervisor_name": sup.display_name if sup else "",
        "status": w.status,
        "note": w.note,
        "latest_submit_note": latest_submit_note or (w.note if w.status == "submitted" else ""),
        "baseline_metric_label": w.baseline_metric_label,
        "baseline_metric_value": w.baseline_metric_value,
        "current_metric_value": "" if legacy_observation else w.current_metric_value,
        "effect_status": "pending_check" if legacy_observation else w.effect_status,
        "effect_summary": "缺少验收后的回验数据" if legacy_observation else w.effect_summary,
        "deadline_at": iso_utc(w.deadline_at),
        "resolved_at": iso_utc(w.resolved_at),
        "is_overdue": is_overdue,
        "has_pending_extension": has_pending_ext,
        "allowed_actions": _compute_allowed_actions(w, current_user, has_pending_ext),
        "events": evts,
        "metrics": metrics,
        "data_link": _build_data_link(w, assignee_name, metrics),
        "created_at": iso_utc(w.created_at),
        "updated_at": iso_utc(w.updated_at),
    }


def _serialize_extension(ex: ExtensionRequest, wi_map: dict[int, WorkItem], user_map: dict[int, User], current_user: User) -> dict:
    wi = wi_map.get(ex.work_item_id)
    status = "expired" if ex.status == "pending" and (not wi or wi.status in CLOSED_WORK_ITEM_STATUSES) else ex.status
    can_decide = (
        status == "pending"
        and is_supervisor_plus(current_user)
        and ex.applicant_id != current_user.id
        and (is_manager_or_admin(current_user) or ex.approver_id == current_user.id)
    )
    return {
        "id": ex.id,
        "work_item_id": ex.work_item_id,
        "work_item_title": wi.title if wi else f"待办 #{ex.work_item_id}",
        "applicant_id": ex.applicant_id,
        "applicant_name": user_map[ex.applicant_id].display_name if ex.applicant_id in user_map else "",
        "approver_id": ex.approver_id,
        "approver_name": user_map[ex.approver_id].display_name if ex.approver_id and ex.approver_id in user_map else "管理层审批",
        "escalated_to_managers": ex.escalated_to_managers,
        "new_deadline_at": iso_utc(ex.new_deadline_at),
        "reason": ex.reason,
        "status": status,
        "decision_note": ex.decision_note,
        "can_decide": can_decide,
        "created_at": iso_utc(ex.created_at),
        "decided_at": iso_utc(ex.decided_at),
    }


@router.get("/assignees")
def list_dispatchable_assignees(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scope = resolve_data_scope(db, user)
    users = list(db.scalars(select(User).where(User.employment_status == "active").order_by(User.id)))
    out = []
    for u in users:
        if scope.user_ids is not None and u.id not in scope.user_ids:
            continue
        if not is_supervisor_plus(user) and u.id != user.id:
            continue
        out.append(
            {
                "id": u.id,
                "display_name": u.display_name,
                "role": u.role,
                "department_name": u.department.name if u.department else "",
            }
        )
    return {"items": out}


def _scoped_items(rows: list[WorkItem], scope: DataScope) -> list[WorkItem]:
    return [
        w for w in rows
        if scope.user_ids is None
        or w.assignee_id in scope.user_ids
        or w.supervisor_id in scope.user_ids
        or w.original_assignee_name in (scope.display_names or set())
    ]


@router.get("/floating-summary")
def get_floating_todo_summary(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """全局悬浮球与右侧待办速览浮窗：纯净角色分桶（运营仅看「我的待办」；主管/经理看「我要办 / 我要验 / 待批延期」）。"""
    now = utcnow()
    scope = resolve_data_scope(db, user)
    user_map = {u.id: u for u in db.scalars(select(User))}

    all_open = list(
        db.scalars(
            select(WorkItem)
            .where(WorkItem.status.notin_(CLOSED_WORK_ITEM_STATUSES))
            .order_by(WorkItem.id.desc())
        )
    )
    scoped = _scoped_items(all_open, scope)

    pending_exts_all = list(db.scalars(select(ExtensionRequest).where(pending_extension_clause()).order_by(ExtensionRequest.id.desc())))
    pending_ext_item_ids = {ex.work_item_id for ex in pending_exts_all}
    events_map = _load_events_map(db, [w.id for w in scoped])

    status_rank = {"returned": 0, "pending": 1, "in_progress": 2, "submitted": 3}
    all_rect = [
        _serialize_item(w, user_map, now, current_user=user, events_map=events_map, pending_ext_ids=pending_ext_item_ids)
        for w in scoped
    ]
    all_rect.sort(key=lambda x: (0 if x["is_overdue"] else 1, status_rank.get(x["status"], 9), -x["id"]))

    my_todo_tasks = [x for x in all_rect if x["assignee_id"] == user.id and x["status"] in {"pending", "in_progress", "returned"}]
    to_verify_tasks = [x for x in all_rect if "verify" in x["allowed_actions"]]

    wi_map = {w.id: w for w in all_open}
    my_pending_extensions = []
    for ex in pending_exts_all:
        ser = _serialize_extension(ex, wi_map, user_map, user)
        if ser["can_decide"]:
            my_pending_extensions.append(ser)

    cap = 40
    overdue_count = sum(1 for x in all_rect if x["is_overdue"])
    if is_supervisor_plus(user):
        actionable_badge = len(my_todo_tasks) + len(to_verify_tasks) + len(my_pending_extensions)
    else:
        actionable_badge = len(my_todo_tasks)

    return {
        "open_task_count": len(all_rect),
        "my_todo_count": len(my_todo_tasks),
        "to_verify_count": len(to_verify_tasks),
        "pending_extension_count": len(my_pending_extensions),
        "overdue_count": overdue_count,
        "total_badge_count": actionable_badge,
        "truncated": len(all_rect) > cap,
        "my_todo_tasks": my_todo_tasks[:cap],
        "to_verify_tasks": to_verify_tasks[:cap],
        "pending_extensions": my_pending_extensions[:20],
        "open_tasks": all_rect[:cap],
        "data_scope": scope.to_dict(),
    }


@router.get("/items")
def list_task_items(
    status_filter: str = Query("all"),
    source_category: str = Query("all"),
    overdue_only: bool = Query(False),
    search: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scope = resolve_data_scope(db, user)
    now = utcnow()
    user_map = {u.id: u for u in db.scalars(select(User))}

    rows = list(db.scalars(select(WorkItem).order_by(WorkItem.id.desc())))
    scoped = _scoped_items(rows, scope)

    kw = search.strip().lower()
    filtered = []
    for w in scoped:
        if status_filter == "open" and w.status in {"verified", "failed_archived"}:
            continue
        if status_filter not in {"all", "open"} and w.status != status_filter:
            continue
        if source_category != "all" and (w.source_category or "manual") != source_category:
            continue
        is_od = bool(w.deadline_at and w.deadline_at < now and w.status not in {"verified", "failed_archived"})
        if overdue_only and not is_od:
            continue
        if kw and kw not in w.title.lower() and kw not in w.shop_name.lower() and kw not in w.sku.lower() and kw not in w.original_assignee_name.lower():
            continue
        filtered.append(w)

    ext_rows = list(db.scalars(select(ExtensionRequest).order_by(ExtensionRequest.id.desc())))
    wi_map = {w.id: w for w in rows}
    pending_ext_ids = {ex.work_item_id for ex in ext_rows if ex.status == "pending"}
    extensions = []
    for ex in ext_rows:
        if scope.user_ids is not None:
            if ex.applicant_id not in scope.user_ids and ex.approver_id not in scope.user_ids and not is_manager_or_admin(user):
                continue
        extensions.append(_serialize_extension(ex, wi_map, user_map, user))

    events_map = _load_events_map(db, [w.id for w in filtered])
    open_cnt = sum(1 for w in scoped if w.status not in {"verified", "failed_archived"})
    overdue_cnt = sum(1 for w in scoped if w.deadline_at and w.deadline_at < now and w.status not in {"verified", "failed_archived"})
    submitted_cnt = sum(1 for w in scoped if w.status == "submitted")
    verified_cnt = sum(1 for w in scoped if w.status == "verified")
    improved_cnt = sum(1 for w in scoped if w.effect_status == "improved" and has_verified_effect(w))
    pending_ext_cnt = sum(1 for ex in extensions if ex["status"] == "pending")

    return {
        "summary": {
            "total": len(scoped),
            "open": open_cnt,
            "overdue": overdue_cnt,
            "submitted": submitted_cnt,
            "verified": verified_cnt,
            "improved": improved_cnt,
            "pending_extensions": pending_ext_cnt,
        },
        "items": [
            _serialize_item(w, user_map, now, current_user=user, events_map=events_map, pending_ext_ids=pending_ext_ids)
            for w in filtered
        ],
        "extensions": extensions,
        "data_scope": scope.to_dict(),
    }


@router.get("/review-stats")
def get_flow_review_stats(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Tab 2 延期审批与效果复盘：闭环率、改后指标改善率、按时率与分类复盘统计。"""
    scope = resolve_data_scope(db, user)
    now = utcnow()
    user_map = {u.id: u for u in db.scalars(select(User))}

    rows = list(db.scalars(select(WorkItem).order_by(WorkItem.id.desc())))
    scoped = _scoped_items(rows, scope)

    total = len(scoped)
    verified = [w for w in scoped if w.status == "verified"]
    open_rows = [w for w in scoped if w.status not in {"verified", "failed_archived"}]
    overdue_open = [w for w in open_rows if w.deadline_at and w.deadline_at < now]
    on_time_verified = [w for w in verified if w.resolved_at and (not w.deadline_at or w.resolved_at <= w.deadline_at)]
    checked = [w for w in verified if has_verified_effect(w)]
    improved = {w.id for w in checked if w.effect_status == "improved"}

    cat_map: dict[str, dict] = {}
    for w in scoped:
        cat = w.source_category or "manual"
        b = cat_map.setdefault(
            cat,
            {"category": cat, "label": SOURCE_CATEGORY_LABELS.get(cat, cat), "total": 0, "open": 0, "verified": 0, "improved": 0},
        )
        b["total"] += 1
        if w.status == "verified":
            b["verified"] += 1
        elif w.status != "failed_archived":
            b["open"] += 1
        if w.id in improved:
            b["improved"] += 1

    ext_rows = list(db.scalars(select(ExtensionRequest).order_by(ExtensionRequest.id.desc())))
    wi_map = {w.id: w for w in rows}
    extensions = []
    for ex in ext_rows:
        if scope.user_ids is not None:
            if ex.applicant_id not in scope.user_ids and ex.approver_id not in scope.user_ids and not is_manager_or_admin(user):
                continue
        extensions.append(_serialize_extension(ex, wi_map, user_map, user))

    return {
        "kpis": {
            "total": total,
            "verified_count": len(verified),
            "open_count": len(open_rows),
            "overdue_count": len(overdue_open),
            "closure_rate_pct": round(len(verified) / max(1, total) * 100.0, 1) if total else 0.0,
            "on_time_rate_pct": round(len(on_time_verified) / len(verified) * 100.0, 1) if verified else None,
            "effect_improved_count": len(improved),
            "effect_checked_count": len(checked),
            "effect_improved_rate_pct": round(len(improved) / len(checked) * 100.0, 1) if checked else None,
            "pending_extension_count": sum(1 for e in extensions if e["status"] == "pending"),
        },
        "by_category": sorted(cat_map.values(), key=lambda x: -x["total"]),
        "extensions": extensions,
        "data_scope": scope.to_dict(),
    }


class QuickCreateTaskRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=240)
    assignee_name: str = Field("", max_length=80)
    source_category: str = Field("manual", pattern=TASK_SOURCE_CATEGORY_PATTERN)
    shop_name: str = ""
    sku: str = ""
    country: str = ""
    platform: str = ""
    baseline_metric_label: str = ""
    baseline_metric_value: str = ""
    deadline_days: int = Field(2, ge=1, le=30)
    note: str = ""


@router.post("/quick-create")
def quick_create_task(
    payload: QuickCreateTaskRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    scope = resolve_data_scope(db, user)
    now = utcnow()
    target_name = payload.assignee_name.strip() or user.display_name
    match = resolve_erp_owner(db, target_name)
    assignee = match.user

    if not is_supervisor_plus(user):
        if assignee and assignee.id != user.id:
            raise HTTPException(status_code=403, detail="一线运营只能创建本人自查待办，不能给他人派单")
        assignee = user
    else:
        if not assignee:
            raise HTTPException(status_code=400, detail=f"未匹配到在职同事「{target_name}」，请从下拉列表选择")
        if scope.user_ids is not None and assignee.id not in scope.user_ids:
            raise HTTPException(status_code=403, detail=f"无权向本团队外成员「{assignee.display_name}」派单")

    if payload.sku.strip() or payload.shop_name.strip():
        dup = db.scalar(
            select(WorkItem).where(
                WorkItem.assignee_id == assignee.id,
                WorkItem.shop_name == payload.shop_name.strip(),
                WorkItem.sku == payload.sku.strip(),
                WorkItem.status.notin_(["verified", "failed_archived"]),
            )
        )
        if dup:
            raise HTTPException(status_code=409, detail=f"该对象已有进行中的待办（#{dup.id}：{dup.title[:30]}），无需重复新建")

    batch = db.scalar(
        select(WorkBatch).where(WorkBatch.module_type == "adhoc", WorkBatch.batch_date == bj_today().strftime("%Y-%m-%d"))
    )
    if not batch:
        batch = WorkBatch(
            module_type="adhoc",
            title=f"{bj_today().strftime('%Y-%m-%d')} 快速新建待办批次",
            batch_date=bj_today().strftime("%Y-%m-%d"),
            status="executing",
            created_by=user.id,
        )
        db.add(batch)
        db.flush()

    is_self_personal = assignee.id == user.id and not is_supervisor_plus(user)
    wi = WorkItem(
        batch_id=batch.id,
        item_type="adhoc_task",
        source_category=payload.source_category,
        business_key=f"adhoc:{now.strftime('%Y%m%d%H%M%S%f')}:{assignee.id}",
        country=payload.country.strip(),
        platform=payload.platform.strip(),
        shop_name=payload.shop_name.strip(),
        sku=payload.sku.strip(),
        title=payload.title.strip(),
        assignee_id=assignee.id,
        original_assignee_name=assignee.display_name,
        supervisor_id=user.id if is_self_personal else (assignee.supervisor_id or user.id),
        status="pending",
        deadline_at=bj_deadline_end_of_day(payload.deadline_days, base_utc=now),
        note=payload.note.strip(),
        baseline_metric_label=payload.baseline_metric_label.strip(),
        baseline_metric_value=payload.baseline_metric_value.strip(),
        current_metric_value="待次日回流" if payload.baseline_metric_value.strip() else "",
        effect_status="pending_check",
        effect_summary="整改后次日数据回流自动验证效果" if payload.baseline_metric_value.strip() else "",
    )
    db.add(wi)
    db.flush()
    db.add(
        WorkItemEvent(
            work_item_id=wi.id,
            actor_id=user.id,
            actor_name=user.display_name,
            action="created",
            note=payload.note.strip() or ("新建个人自查待办" if is_self_personal else f"由 {user.display_name} 派发"),
        )
    )

    if assignee.id != user.id:
        queue_notification(
            db,
            channel="hermes_bot_dm",
            recipient_name=assignee.display_name,
            recipient_user=assignee,
            title=f"新待办：{wi.title[:48]}",
            content=f"派发人：{user.display_name}\n说明：{wi.note or '请在工作台待办浮窗中核查闭环'}",
            deep_link=f"#/tasks/{wi.id}",
        )
    write_audit(db, user, "task_quick_create", "work_item", wi.id, {"assignee": wi.original_assignee_name})
    db.commit()
    return {"ok": True, "id": wi.id, "assignee_name": wi.original_assignee_name}


class PasteSplitRequest(BaseModel):
    raw_text: str = Field(..., min_length=2)
    deadline_days: int = Field(2, ge=1, le=14)


@router.post("/paste-split")
def paste_split_tasks(
    payload: PasteSplitRequest,
    user: User = Depends(require_supervisor_plus),
    db: Session = Depends(get_db),
):
    scope = resolve_data_scope(db, user)
    now = utcnow()
    deadline_utc = bj_deadline_end_of_day(payload.deadline_days, base_utc=now)
    lines = [ln.strip() for ln in payload.raw_text.splitlines() if ln.strip()]
    if not lines:
        raise HTTPException(status_code=400, detail="未检测到有效行")

    batch = WorkBatch(
        module_type="paste_split",
        title=f"{bj_today().strftime('%Y-%m-%d')} 表格粘贴批量拆单（{len(lines)}行）",
        batch_date=bj_today().strftime("%Y-%m-%d"),
        status="executing",
        created_by=user.id,
    )
    db.add(batch)
    db.flush()

    created = []
    unmatched_rows = []
    for idx, line in enumerate(lines, start=1):
        sep = "\t" if "\t" in line else ","
        cols = [c.strip() for c in line.split(sep, 3)]
        if idx == 1 and any(h in cols[0] for h in ("责任人", "运营", "姓名")):
            continue
        owner_raw = cols[0] if len(cols) >= 1 else ""
        shop = cols[1] if len(cols) >= 2 else ""
        sku = cols[2] if len(cols) >= 3 else ""
        title = cols[3] if len(cols) >= 4 and cols[3] else f"跟进 {shop or sku or owner_raw} 异常整改"

        m = resolve_erp_owner(db, owner_raw)
        assignee = m.user
        if not assignee:
            reason = "该员工已离职，请改派在职同事" if m.match_rule == "departed" else "未匹配到在职花名册"
            unmatched_rows.append({"line": idx, "raw_line": line, "owner": owner_raw, "reason": reason})
            continue
        if scope.user_ids is not None and assignee.id not in scope.user_ids:
            unmatched_rows.append({"line": idx, "raw_line": line, "owner": owner_raw, "reason": "超出当前主管团队权限范围"})
            continue

        wi = WorkItem(
            batch_id=batch.id,
            item_type="adhoc_task",
            source_category="manual",
            business_key=f"paste:{batch.id}:{idx}",
            shop_name=shop,
            sku=sku,
            title=title[:240],
            assignee_id=assignee.id,
            original_assignee_name=assignee.display_name,
            supervisor_id=(assignee.supervisor_id or user.id),
            status="pending",
            deadline_at=deadline_utc,
            metrics_json=json.dumps({"match_rule": m.match_rule, "raw_owner": owner_raw}, ensure_ascii=False),
        )
        db.add(wi)
        db.flush()
        db.add(
            WorkItemEvent(
                work_item_id=wi.id,
                actor_id=user.id,
                actor_name=user.display_name,
                action="created",
                note=f"表格批量拆单派发（原名：{owner_raw}）",
            )
        )
        created.append({"id": wi.id, "assignee": wi.original_assignee_name, "match_rule": m.match_rule, "title": wi.title})
        if assignee.id != user.id:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=assignee.display_name,
                recipient_user=assignee,
                title=f"新待办：{wi.title[:40]}",
                content=f"派单人：{user.display_name}\n店铺：{shop or '-'}\nSKU：{sku or '-'}",
                deep_link=f"#/tasks/{wi.id}",
            )

    write_audit(db, user, "task_paste_split", "work_batch", batch.id, {"created": len(created), "unmatched": len(unmatched_rows)})
    db.commit()
    return {"ok": True, "batch_id": batch.id, "created_count": len(created), "created": created, "unmatched": unmatched_rows}


class UpdateTaskStatusRequest(BaseModel):
    status: str = Field(..., pattern="^(in_progress|submitted|verified|returned|failed_archived)$")
    note: str = ""


@router.post("/items/{item_id}/status")
def update_task_status(
    item_id: int,
    payload: UpdateTaskStatusRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wi = lock_work_item(db, item_id)
    if not wi:
        raise HTTPException(status_code=404, detail="待办事项不存在")

    scope = resolve_data_scope(db, user)
    if scope.user_ids is not None and wi.assignee_id not in scope.user_ids and wi.supervisor_id not in scope.user_ids:
        raise HTTPException(status_code=403, detail="无权操作权限范围外的待办")

    allowed_next = ALLOWED_TRANSITIONS.get(wi.status, set())
    if payload.status not in allowed_next:
        raise HTTPException(status_code=400, detail=f"当前状态「{wi.status}」不允许直接流转为「{payload.status}」")

    is_assignee = wi.assignee_id == user.id
    is_self_personal = wi.item_type == "adhoc_task" and wi.assignee_id == user.id and wi.supervisor_id == user.id

    if payload.status in {"in_progress", "submitted"} and not is_assignee:
        raise HTTPException(status_code=403, detail="仅责任人本人可开始处理或提交验收")
    if payload.status == "verified":
        if not is_supervisor_plus(user) and not is_self_personal:
            raise HTTPException(status_code=403, detail="验收闭环需由主管或管理层确认")
        if is_assignee and not is_self_personal and not is_manager_or_admin(user):
            raise HTTPException(status_code=403, detail="不能自己验收上级派发的待办，请等待审批人验收")
    if payload.status == "returned" and not is_supervisor_plus(user):
        raise HTTPException(status_code=403, detail="仅主管或管理层可退回待办")

    clean_note = payload.note.strip()
    if payload.status in {"submitted", "returned"} and len(clean_note) < 3:
        raise HTTPException(status_code=400, detail="请填写至少 3 个字的处理说明或退回原因")

    wi.status = payload.status
    if clean_note:
        wi.note = clean_note
    if payload.status == "verified":
        wi.resolved_at = utcnow()
        reset_verified_effect(wi)
    if payload.status in CLOSED_WORK_ITEM_STATUSES:
        release_closed_task(db, wi.id)

    action_name = {
        "in_progress": "started",
        "submitted": "submitted",
        "verified": "verified",
        "returned": "returned",
    }.get(payload.status, payload.status)

    db.add(
        WorkItemEvent(
            work_item_id=wi.id,
            actor_id=user.id,
            actor_name=user.display_name,
            action=action_name,
            note=clean_note or ("已开始处理" if payload.status == "in_progress" else "已验收闭环"),
        )
    )

    if payload.status == "submitted" and wi.supervisor_id and wi.supervisor_id != user.id:
        sup = db.get(User, wi.supervisor_id)
        if sup:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=sup.display_name,
                recipient_user=sup,
                title=f"待验收：{user.display_name} 提交了整改结果",
                content=f"事项：{wi.title}\n处理说明：{clean_note}",
                deep_link=f"#/tasks/{wi.id}",
            )
    elif payload.status in {"returned", "verified"} and wi.assignee_id and wi.assignee_id != user.id:
        op = db.get(User, wi.assignee_id)
        if op:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=op.display_name,
                recipient_user=op,
                title=f"待办已{'退回重办' if payload.status == 'returned' else '验收闭环'}：{wi.title[:36]}",
                content=f"审核人：{user.display_name}\n说明：{clean_note or '已通过验收'}",
                deep_link=f"#/tasks/{wi.id}",
            )

    write_audit(db, user, "task_status_update", "work_item", wi.id, {"status": payload.status, "note": clean_note[:120]})
    db.commit()
    if payload.status in CLOSED_WORK_ITEM_STATUSES:
        bump_data_version()
    return {"ok": True, "id": wi.id, "status": wi.status}


class CreateExtensionRequest(BaseModel):
    work_item_id: int
    extra_days: int = Field(2, ge=1, le=14)
    reason: str = Field(..., min_length=3, max_length=255)


@router.post("/extensions")
def create_extension(
    payload: CreateExtensionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    wi = lock_work_item(db, payload.work_item_id)
    if not wi:
        raise HTTPException(status_code=404, detail="待办事项不存在")

    scope = resolve_data_scope(db, user)
    if scope.user_ids is not None and wi.assignee_id not in scope.user_ids and wi.supervisor_id not in scope.user_ids:
        raise HTTPException(status_code=403, detail="无权对权限范围外的待办申请延期")
    if wi.status in {"verified", "failed_archived", "submitted"}:
        raise HTTPException(status_code=400, detail="已提交验收或已闭环的待办无需申请延期")
    if wi.assignee_id != user.id and not is_supervisor_plus(user):
        raise HTTPException(status_code=403, detail="仅责任人本人或主管可提交延期申请")

    existing_pending = db.scalar(
        select(ExtensionRequest).where(
            ExtensionRequest.work_item_id == wi.id,
            ExtensionRequest.status == "pending",
        )
    )
    if existing_pending:
        raise HTTPException(status_code=409, detail="该待办已有待审批的延期申请，请等待审批结果")

    base_dt = max(wi.deadline_at or utcnow(), utcnow())
    new_dt = bj_deadline_end_of_day(payload.extra_days, base_utc=base_dt)

    approver_id = wi.supervisor_id or user.supervisor_id
    if approver_id == user.id:
        approver_id = user.supervisor_id if user.supervisor_id != user.id else None
    escalated = approver_id is None

    ext = ExtensionRequest(
        work_item_id=wi.id,
        applicant_id=user.id,
        approver_id=approver_id,
        escalated_to_managers=escalated,
        new_deadline_at=new_dt,
        reason=payload.reason.strip(),
        status="pending",
    )
    db.add(ext)
    db.flush()
    db.add(
        WorkItemEvent(
            work_item_id=wi.id,
            actor_id=user.id,
            actor_name=user.display_name,
            action="extension_requested",
            note=f"申请顺延 {payload.extra_days} 天：{payload.reason.strip()}",
        )
    )

    if approver_id:
        approver = db.get(User, approver_id)
        if approver:
            queue_notification(
                db,
                channel="hermes_bot_dm",
                recipient_name=approver.display_name,
                recipient_user=approver,
                title=f"延期审批：{user.display_name} 申请顺延 {payload.extra_days} 天",
                content=f"待办：{wi.title}\n理由：{payload.reason.strip()}",
                deep_link=f"#/tasks/{wi.id}",
            )
    else:
        managers = list(db.scalars(select(User).where(User.role == "manager", User.employment_status == "active")))
        for mgr in managers:
            if mgr.id != user.id:
                queue_notification(
                    db,
                    channel="hermes_bot_dm",
                    recipient_name=mgr.display_name,
                    recipient_user=mgr,
                    title=f"上浮延期审批：{user.display_name} 申请顺延 {payload.extra_days} 天",
                    content=f"待办：{wi.title}\n理由：{payload.reason.strip()}",
                    deep_link=f"#/tasks/{wi.id}",
                )

    write_audit(db, user, "extension_request_create", "extension_request", ext.id, {"work_item_id": wi.id, "extra_days": payload.extra_days})
    db.commit()
    return {"ok": True, "id": ext.id, "new_deadline_at": iso_utc(new_dt)}


class DecideExtensionRequest(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected)$")
    decision_note: str = ""


@router.post("/extensions/{ext_id}/decide")
def decide_extension(
    ext_id: int,
    payload: DecideExtensionRequest,
    user: User = Depends(require_supervisor_plus),
    db: Session = Depends(get_db),
):
    item_id = select(ExtensionRequest.work_item_id).where(ExtensionRequest.id == ext_id).scalar_subquery()
    wi = lock_work_item(db, item_id)
    ext = db.get(ExtensionRequest, ext_id, populate_existing=True)
    if not ext or ext.status != "pending":
        raise HTTPException(status_code=404, detail="待审批延期申请不存在或已处理")
    if ext.applicant_id == user.id:
        raise HTTPException(status_code=403, detail="不能审批本人提交的延期申请")

    scope = resolve_data_scope(db, user)
    if scope.user_ids is not None and ext.applicant_id not in scope.user_ids and ext.approver_id != user.id:
        raise HTTPException(status_code=403, detail="无权审批本团队外延期申请")
    if not wi or wi.status in CLOSED_WORK_ITEM_STATUSES:
        raise HTTPException(status_code=409, detail="待办已完结，延期申请已失效")

    ext.status = payload.decision
    ext.decided_by = user.id
    ext.decision_note = payload.decision_note.strip()
    ext.decided_at = utcnow()
    if payload.decision == "approved":
        wi.deadline_at = ext.new_deadline_at

    db.add(
        WorkItemEvent(
            work_item_id=ext.work_item_id,
            actor_id=user.id,
            actor_name=user.display_name,
            action="extension_approved" if payload.decision == "approved" else "extension_rejected",
            note=payload.decision_note.strip() or ("已同意延期" if payload.decision == "approved" else "已驳回延期申请"),
        )
    )

    applicant = db.get(User, ext.applicant_id)
    queue_notification(
        db,
        channel="hermes_bot_dm",
        recipient_name=applicant.display_name if applicant else "申请人",
        recipient_user=applicant,
        title=f"延期申请已{'通过' if payload.decision == 'approved' else '驳回'}",
        content=f"审批人：{user.display_name}\n说明：{payload.decision_note or '无'}",
        deep_link=f"#/tasks/{ext.work_item_id}",
    )
    write_audit(db, user, "extension_request_decide", "extension_request", ext.id, {"decision": payload.decision})
    db.commit()
    return {"ok": True, "id": ext.id, "status": ext.status}
