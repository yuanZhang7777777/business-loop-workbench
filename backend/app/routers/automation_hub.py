"""M7 Hermes 6 大自动化定时任务只读接口路由（§5.24–§5.26）。

从 routers/automation.py 拆出以保持单文件 < 800 行红线，复用 _OwnerResolver 与三层权限裁剪。
"""
from __future__ import annotations

import zlib
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.table_sort import sanitize_json_rows, snapshot_count, snapshot_number, sort_snapshot
from ..models import User
from ..scope import resolve_data_scope
from ..security import get_current_user, require_manager_or_admin
from ..services.automation_logs import JOB_LOG_SPECS, get_job_logs
from ..services.hermes_automation_hub import (
    get_big_goods_20d_snapshot,
    get_daily_blank_snapshot,
    get_monday_reprice_snapshot,
    get_shipped_loss_snapshot,
    get_strategy_registry_snapshot,
    get_weekly_positioning_snapshot,
    public_hub_source,
    select_shipped_date,
)
from ..services.real_data_ingestor import (
    get_unshipped_snapshot,
    public_source_meta,
    select_unshipped_shift,
)
from ..time_utils import bj_now
from .automation import (
    _OwnerResolver,
    _is_visible_in_scope,
    _load_open_snap_work_items,
    _matches_supervisor_filter,
)

router = APIRouter(tags=["automation"])


def _safe_http_url(raw: Any) -> str:
    s = str(raw or "").strip()
    return s if s.startswith(("https://", "http://")) else ""


def _make_shipped_row_key(ship_date: str, shop_name: str, sku: str) -> str:
    raw = f"shipped_reprice:{ship_date}:{shop_name}:{sku}"
    if len(raw) <= 120:
        return raw
    h = f"{zlib.crc32(raw.encode('utf-8')) & 0xFFFFFFFF:08x}"
    return f"{raw[:111]}:{h}"


# ============================================================================
# 1. M7 Hermes 6 大定时任务全景与策略注册表 · §5.24
# ============================================================================


@router.get("/api/automation/cron-hub")
def get_automation_cron_hub(
    user: User = Depends(get_current_user),
):
    """Hermes 6 大核心自动化定时任务（A1–A6）全景与 AIBP00704 策略注册表（§5.24）。"""
    is_sys_admin = user.role == "admin"

    a1 = get_daily_blank_snapshot()
    a2 = get_weekly_positioning_snapshot()
    a3 = get_monday_reprice_snapshot()
    a4 = get_big_goods_20d_snapshot()
    a5_s3 = get_unshipped_snapshot()
    a5_reg = get_strategy_registry_snapshot()
    a6 = get_shipped_loss_snapshot()

    def _job_entry(
        *,
        key: str,
        code: str,
        name: str,
        category: str,
        schedule: str,
        src_pub: dict[str, Any],
        headline: str,
        metrics: list[dict[str, str]],
        link_url: str,
        target_page: str,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "key": key,
            "code": code,
            "name": name,
            "category": category,
            "schedule": schedule,
            "status": src_pub.get("status", "missing"),
            "last_run_at": src_pub.get("generated_at"),
            "biz_date": src_pub.get("data_as_of") or "",
            "age_hours": src_pub.get("age_hours"),
            "stale_after_hours": src_pub.get("stale_after_hours"),
            "file_name": src_pub.get("file_name", ""),
            "headline": headline if src_pub.get("status") not in {"missing", "error"} else (src_pub.get("message") or "数据源未就绪"),
            "metrics": metrics,
            "link_url": _safe_http_url(link_url),
            "target_page": target_page,
        }
        if is_sys_admin and "file_path" in src_pub:
            entry["file_path"] = src_pub["file_path"]
        return entry

    # A1
    a1_src = public_hub_source(a1["source_meta"], include_path=is_sys_admin)
    a1_p = a1["payload"]
    a1_tot = a1_p.get("totals") or {}
    a1_g1 = next((g for g in a1_p.get("groups") or [] if g.get("group") == "集团一部"), {})
    a1_g8 = next((g for g in a1_p.get("groups") or [] if g.get("group") == "集团八部"), {})
    job_a1 = _job_entry(
        key="daily_blank_backfill",
        code="A1",
        name="产品定位 · 每日补空与台账同步",
        category="positioning",
        schedule="每日 06:50 / 07:20",
        src_pub=a1_src,
        headline=f"已核验补空 {a1_tot.get('verified_ids', 0)} 条 · {a1_tot.get('mismatched_count', 0)} 误差",
        metrics=[
            {"label": "一部小货", "value": str(a1_g1.get("small_verified", 0))},
            {"label": "一部大货", "value": str(a1_g1.get("big_verified", 0))},
            {"label": "八部核验", "value": str((a1_g8.get("small_verified", 0) or 0) + (a1_g8.get("big_verified", 0) or 0))},
            {"label": "剩余空值", "value": str(a1_tot.get("remaining_null_rows", 0))},
        ],
        link_url="",
        target_page="pallet.repricing",
    )

    # A2
    a2_src = public_hub_source(a2["source_meta"], include_path=is_sys_admin)
    a2_p = a2["payload"]
    a2_grps = a2_p.get("groups") or []
    a2_exp = sum(int(g.get("expected_orig_ids") or 0) for g in a2_grps)
    a2_ver = sum(int(g.get("verified_orig_ids") or 0) for g in a2_grps)
    a2_mis = sum(int(g.get("mismatched_count") or 0) for g in a2_grps)
    a2_r0 = a2_p.get("r0_sheet") or {}
    job_a2 = _job_entry(
        key="weekly_positioning",
        code="A2",
        name="产品定位 · 每周五全公司 V2 定位修改",
        category="positioning",
        schedule="每周五 09:30 / 15:30 / 18:00",
        src_pub=a2_src,
        headline=f"周期 {a2_p.get('period') or '—'} · 核验 {a2_ver}/{a2_exp} · {a2_mis} 误差",
        metrics=[
            {"label": "4键通过", "value": str(sum(int(g.get("accepted_4keys") or 0) for g in a2_grps))},
            {"label": "硬锁保留", "value": str(sum(int(g.get("plm_hard_locked_ids") or 0) for g in a2_grps))},
            {"label": "R0确认行", "value": str(a2_r0.get("row_count", 0))},
        ],
        link_url=str(a2_r0.get("alidocs_url") or ""),
        target_page="pallet.repricing",
    )

    # A3
    a3_src = public_hub_source(a3["source_meta"], include_path=is_sys_admin)
    a3_p = a3["payload"]
    job_a3 = _job_entry(
        key="monday_reprice",
        code="A3",
        name="每周一 Shopee 5 档拉单清仓 & T1 提价",
        category="reprice",
        schedule="每周一 10:00 / 11:00",
        src_pub=a3_src,
        headline=f"{a3_p.get('batch_count', 0)} 站点批次 · {a3_p.get('total_shops', 0)} 店 · T1 提价 {a3_p.get('total_t1_skus', 0)} SKU",
        metrics=[
            {"label": "清仓行数", "value": str(a3_p.get("clearance_sku_rows", 0))},
            {"label": "覆盖店铺", "value": str(a3_p.get("total_shops", 0))},
            {"label": "T1 提价", "value": str(a3_p.get("total_t1_skus", 0))},
        ],
        link_url=str(a3_p.get("online_sheet_url") or ""),
        target_page="pallet.repricing",
    )

    # A4
    a4_src = public_hub_source(a4["source_meta"], include_path=is_sys_admin)
    a4_p = a4["payload"]
    a4_win = a4_p.get("window") or {}
    a4_diff = a4_p.get("diff") or {}
    val_delta = a4_diff.get("inv_value_delta")
    delta_txt = f"{val_delta:+,.0f} 元" if isinstance(val_delta, (int, float)) else "—"
    plm_to = a4_diff.get("weighted_turnover_plm_after")
    job_a4 = _job_entry(
        key="big_goods_20d_sync",
        code="A4",
        name="大货清仓 · 20 天行动单日更与去化追踪",
        category="clearance",
        schedule="每日 09:38 / 10:25 / 12:15",
        src_pub=a4_src,
        headline=f"第 {a4_win.get('day_index') or '—'}/{a4_win.get('total_days') or 20} 天 · 货值日变动 {delta_txt}",
        metrics=[
            {"label": "大货行数", "value": str(a4_diff.get("sku_row_count", 0))},
            {"label": "已清零", "value": str(a4_diff.get("zero_inv_count", 0))},
            {"label": "PLM周转", "value": f"{plm_to}天" if plm_to is not None else "—"},
        ],
        link_url=str(a4_p.get("workbook_url") or ""),
        target_page="pallet.repricing",
    )

    # A5 (复用 S3 get_unshipped_snapshot)
    a5_meta = dict(a5_s3["source_meta"])
    a5_src = public_source_meta(a5_meta)
    if is_sys_admin:
        a5_src["file_path"] = a5_meta.get("file_path", "")
    a5_cur = select_unshipped_shift(a5_s3)
    a5_total = int(a5_cur.get("total_orders") or 0) if a5_cur else 0
    a5_label = str(a5_cur.get("shift_label") or "") if a5_cur else ""
    a5_void_cnt = sum(int(r.get("pending_orders") or 0) for r in (a5_cur.get("void_shops") or [])) if a5_cur else 0
    a5_exc_cnt = sum(int(r.get("pending_orders") or 0) for r in (a5_cur.get("exception_owners") or [])) if a5_cur else 0
    job_a5 = _job_entry(
        key="unshipped_twice_daily",
        code="A5",
        name="未发货亏损与缺货两班自动化",
        category="loss",
        schedule="每日 08:25 / 16:25",
        src_pub=a5_src,
        headline=f"{a5_label or '最新班次'} · 总单 {a5_total} · 重亏待作废 {a5_void_cnt}",
        metrics=[
            {"label": "本班总单", "value": str(a5_total)},
            {"label": "重亏待作废", "value": str(a5_void_cnt)},
            {"label": "异常待跟进", "value": str(a5_exc_cnt)},
        ],
        link_url="",
        target_page="loss.unshipped",
    )

    # A6
    a6_src = public_hub_source(a6["source_meta"], include_path=is_sys_admin)
    a6_cur = select_shipped_date(a6)
    a6_wm = (a6_cur or {}).get("workbook_summary") or {}
    job_a6 = _job_entry(
        key="shipped_loss_daily",
        code="A6",
        name="已发货亏损订单自动调价日更",
        category="loss",
        schedule="每日 09:25–14:25",
        src_pub=a6_src,
        headline=(
            f"自动达标 {a6_wm.get('succeeded_total_count', 0)} · "
            f"需人工改价 {a6_wm.get('failed_manual_count', 0)} · "
            f"免涨 {a6_wm.get('exempt_loss_count', 0)}"
        ),
        metrics=[
            {"label": "扫描组合", "value": str((a6_cur or {}).get("total_combinations", 0))},
            {"label": "自动达标", "value": str(a6_wm.get("succeeded_total_count", 0))},
            {"label": "需人工改价", "value": str(a6_wm.get("failed_manual_count", 0))},
        ],
        link_url="",
        target_page="loss.shipped",
    )

    jobs = [job_a1, job_a2, job_a3, job_a4, job_a5, job_a6]
    reg_src = public_hub_source(a5_reg["source_meta"], include_path=is_sys_admin)
    reg_p = a5_reg["payload"]

    return {
        "generated_at": bj_now().replace(microsecond=0).isoformat(),
        "summary": {
            "total_jobs": len(jobs),
            "fresh_count": sum(1 for j in jobs if j["status"] == "fresh"),
            "stale_count": sum(1 for j in jobs if j["status"] == "stale"),
            "missing_count": sum(1 for j in jobs if j["status"] in {"missing", "error"}),
            "active_strategy_count": int(reg_p.get("active_count") or 0),
        },
        "jobs": jobs,
        "strategy_registry": {
            "source": reg_src,
            "total": int(reg_p.get("total") or 0),
            "active_count": int(reg_p.get("active_count") or 0),
            "turned_off_count": int(reg_p.get("turned_off_count") or 0),
            "items": reg_p.get("items") or [],
        },
    }


# ============================================================================
# 2. M7 定位更新与自动调价批次全景（A1 + A2 + A3 + A4） · §5.25
# ============================================================================


@router.get("/api/pallet/positioning-updates")
def get_pallet_positioning_updates(
    detail_kind: str = Query("backfill", pattern="^(backfill|ledger_sync|skipped)$"),
    group: str = Query(""),
    search: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query(""),
    sort_dir: str = Query("asc"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """A1 每日补空 + A2 周五定位修改 + A3 周一 5 档拉单调价 + A4 大货 20 天日更（§5.25）。

    公司级汇总（totals/groups/A2/A3/A4）对全员可见；A1 明细行严格按 §3 三层权限裁剪。
    """
    scope = resolve_data_scope(db, user)
    resolver = _OwnerResolver(db)
    a1 = get_daily_blank_snapshot()
    a2 = get_weekly_positioning_snapshot()
    a3 = get_monday_reprice_snapshot()
    a4 = get_big_goods_20d_snapshot()

    a1_p = a1["payload"]
    details_map: dict[str, list[dict[str, Any]]] = a1_p.get("details_by_kind") or {
        "backfill": [],
        "ledger_sync": [],
        "skipped": [],
    }
    grp_q = group.strip()
    kw = search.strip().lower()

    def _scope_and_group(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in rows:
            if scope.level != "all":
                uid, _, _ = resolver.resolve(str(r.get("operator_name") or ""))
                if not _is_visible_in_scope(scope, uid):
                    continue
            if grp_q and r.get("group") != grp_q:
                continue
            out.append(r)
        return out

    by_kind_scoped = {k: _scope_and_group(details_map.get(k) or []) for k in ("backfill", "ledger_sync", "skipped")}
    counts = {k: len(v) for k, v in by_kind_scoped.items()}

    selected_rows = by_kind_scoped[detail_kind]
    if kw:
        selected_rows = [
            r
            for r in selected_rows
            if kw
            in " ".join(
                [
                    str(r.get("sku") or ""),
                    str(r.get("operator_name") or ""),
                    str(r.get("country") or ""),
                    str(r.get("platform") or ""),
                    str(r.get("new_position") or ""),
                    str(r.get("old_position") or ""),
                    str(r.get("rule_source") or ""),
                    str(r.get("note") or ""),
                ]
            ).lower()
        ]
    sort_snapshot(selected_rows, sort_by, sort_dir, {
        "group", "goods_type", "country", "sku", "platform", "operator_name", "daily_sales",
        "new_position", "old_position", "rule_source", "note",
    }, numeric_fields={"daily_sales"})
    total = len(selected_rows)
    start = (page - 1) * page_size
    page_items = sanitize_json_rows(selected_rows[start : start + page_size])

    return {
        "sources": {
            "daily_blank": public_hub_source(a1["source_meta"]),
            "weekly_positioning": public_hub_source(a2["source_meta"]),
            "monday_reprice": public_hub_source(a3["source_meta"]),
            "big_goods_20d": public_hub_source(a4["source_meta"]),
        },
        "daily_blank": {
            "run_date": a1_p.get("run_date", ""),
            "completed_at": a1_p.get("completed_at", ""),
            "status": a1_p.get("status", "missing"),
            "weekly_reference_period": a1_p.get("weekly_reference_period", ""),
            "ledger_active_keys": a1_p.get("ledger_active_keys", 0),
            "totals": a1_p.get("totals") or {},
            "groups": a1_p.get("groups") or [],
            "details": {
                "kind": detail_kind,
                "total": total,
                "page": page,
                "page_size": page_size,
                "counts": counts,
                "items": page_items,
            },
        },
        "weekly_positioning": a2["payload"],
        "monday_reprice": a3["payload"],
        "big_goods_20d": a4["payload"],
        "data_scope": scope.to_dict(),
    }


# ============================================================================
# 3. M7 AIBP00704 已发货亏损自动调价日更（A6） · §5.26
# ============================================================================


@router.get("/api/losses/shipped-automation")
def get_shipped_automation(
    ship_date: str = Query(""),
    supervisor: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """A6 昨日已发货亏损自动调价日更汇总与负责人排行（§5.26，负责人列表按三层权限隔离）。"""
    scope = resolve_data_scope(db, user)
    snap = get_shipped_loss_snapshot()
    source_pub = public_hub_source(snap["source_meta"])
    date_options = (snap.get("payload") or {}).get("date_options") or []

    selected = select_shipped_date(snap, ship_date or None)
    if selected is None:
        return {
            "source": source_pub,
            "date_options": date_options,
            "current": None,
            "data_scope": scope.to_dict(),
        }

    resolver = _OwnerResolver(db)
    sup_q = supervisor.strip()
    owner_summary_out: list[dict[str, Any]] = []
    for row in selected.get("owner_summary") or []:
        uid, match_flag, owner_user = resolver.resolve(row.get("owner_raw", ""), row.get("owner_name", ""))
        if not _is_visible_in_scope(scope, uid):
            continue
        sup_name = row.get("supervisor_name") or resolver.infer_supervisor_name(owner_user)
        if sup_q and not _matches_supervisor_filter(sup_q, sup_name, owner_user, resolver):
            continue
        owner_summary_out.append(
            {
                "group": row.get("group", ""),
                "supervisor_name": sup_name,
                "owner_name": row.get("owner_name", ""),
                "owner_user_id": uid,
                "owner_match": match_flag,
                "problem_type": row.get("problem_type", ""),
                "sku_count": int(row.get("sku_count") or 0),
                "order_cnt": int(row.get("order_cnt") or 0),
                "recalc_loss_cny": row.get("recalc_loss_cny"),
            }
        )
    owner_summary_out.sort(
        key=lambda x: (
            -x["sku_count"],
            x["recalc_loss_cny"] if x["recalc_loss_cny"] is not None else 0.0,
            x["owner_name"],
        )
    )

    return {
        "source": source_pub,
        "date_options": date_options,
        "current": {
            "ship_date": selected.get("ship_date", ""),
            "completed_at": selected.get("completed_at", ""),
            "total_combinations": int(selected.get("total_combinations") or 0),
            "eval_counts": selected.get("eval_counts") or {},
            "zhuting_summary": selected.get("zhuting_summary") or {},
            "workbook_summary": selected.get("workbook_summary") or {},
            "owner_summary": owner_summary_out,
        },
        "data_scope": scope.to_dict(),
    }


@router.get("/api/losses/shipped-automation/items")
def get_shipped_automation_items(
    ship_date: str = Query(""),
    kind: str = Query("failed", pattern="^(failed|auto_ok|exempt)$"),
    owner: str = Query(""),
    supervisor: str = Query(""),
    problem_type: str = Query(""),
    search: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query(""),
    sort_dir: str = Query("asc"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """A6 已发货亏损自动调价日更明细分页（严格三层权限隔离 + 回查 snap:shipped_reprice: 待办）。"""
    scope = resolve_data_scope(db, user)
    snap = get_shipped_loss_snapshot()
    source_pub = public_hub_source(snap["source_meta"])
    selected = select_shipped_date(snap, ship_date or None)
    if selected is None:
        return {
            "kind": kind,
            "ship_date": ship_date,
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "problem_type_options": [],
            "counts": {"failed": 0, "auto_ok": 0, "exempt": 0},
            "source": source_pub,
            "data_scope": scope.to_dict(),
        }

    items_by_kind: dict[str, list[dict[str, Any]]] = selected.get("items") or {}
    raw_rows: list[dict[str, Any]] = items_by_kind.get(kind) or []
    resolver = _OwnerResolver(db)
    counts: dict[str, int] = {}
    for k_name in ("failed", "auto_ok", "exempt"):
        c_cnt = 0
        for kr in items_by_kind.get(k_name) or []:
            k_uid, _, _ = resolver.resolve(kr.get("owner_raw", ""), kr.get("salesperson_raw", "") or kr.get("owner_name", ""))
            if _is_visible_in_scope(scope, k_uid):
                c_cnt += 1
        counts[k_name] = c_cnt

    scoped_rows: list[tuple[dict[str, Any], int | None, str, User | None, str]] = []
    for r in raw_rows:
        uid, match_flag, owner_user = resolver.resolve(
            r.get("owner_raw", ""),
            r.get("salesperson_raw", "") or r.get("owner_name", ""),
        )
        if not _is_visible_in_scope(scope, uid):
            continue
        sup_name = r.get("supervisor_name") or resolver.infer_supervisor_name(owner_user, shop_name=r.get("shop_name", ""))
        scoped_rows.append((r, uid, match_flag, owner_user, sup_name))

    ptype_counter = Counter(r.get("problem_type", "") for r, _, _, _, _ in scoped_rows if r.get("problem_type"))
    problem_type_options = [k for k, _ in ptype_counter.most_common()]

    own_q = owner.strip()
    sup_q = supervisor.strip()
    ptype_q = problem_type.strip()
    kw = search.strip().lower()
    open_snap = _load_open_snap_work_items(db, "shipped_reprice:")

    out_items: list[dict[str, Any]] = []
    for r, uid, match_flag, owner_user, sup_name in scoped_rows:
        if own_q:
            matched_name = owner_user.display_name if owner_user else ""
            if own_q not in {r.get("owner_name", ""), matched_name}:
                continue
        if sup_q and not _matches_supervisor_filter(sup_q, sup_name, owner_user, resolver, r.get("shop_name", "")):
            continue
        if ptype_q and r.get("problem_type") != ptype_q:
            continue
        if kw:
            hay = " ".join(
                [
                    str(r.get("shop_name") or ""),
                    str(r.get("sku") or ""),
                    str(r.get("owner_name") or ""),
                    sup_name,
                    str(r.get("problem_type") or ""),
                    str(r.get("reason_detail") or ""),
                    str(r.get("howto") or ""),
                ]
            ).lower()
            if kw not in hay:
                continue
        rk = r.get("row_key") or _make_shipped_row_key(
            str(selected.get("ship_date", "")), str(r.get("shop_name", "")), str(r.get("sku", ""))
        )
        out_items.append(
            {
                "row_key": rk,
                "ship_date": r.get("ship_date") or selected.get("ship_date", ""),
                "group": r.get("group", ""),
                "owner_name": r.get("owner_name", ""),
                "supervisor_name": sup_name,
                "owner_user_id": uid,
                "owner_match": match_flag,
                "shop_name": r.get("shop_name", ""),
                "sku": r.get("sku", ""),
                "fulfillment": r.get("fulfillment", ""),
                "order_cnt": snapshot_count(r.get("order_cnt", 0)),
                "qty": snapshot_count(r.get("qty", 0)),
                "revenue_cny": r.get("revenue_cny"),
                "orig_profit_cny": r.get("orig_profit_cny"),
                "recalc_profit_cny": r.get("recalc_profit_cny"),
                "problem_type": r.get("problem_type", ""),
                "reason_detail": r.get("reason_detail", ""),
                "howto": r.get("howto", ""),
                "dispatched_item_id": open_snap.get(rk),
            }
        )

    out_items.sort(
        key=lambda x: (
            snapshot_number(x["recalc_profit_cny"]) or 0.0,
            -(x["order_cnt"] or 0),
            str(x["shop_name"]),
            str(x["sku"]),
        )
    )
    sort_snapshot(out_items, sort_by, sort_dir, {
        "ship_date", "group", "owner_name", "supervisor_name", "shop_name", "sku", "fulfillment",
        "order_cnt", "qty", "revenue_cny", "orig_profit_cny", "recalc_profit_cny", "problem_type",
        "reason_detail", "howto",
    }, numeric_fields={"order_cnt", "qty", "revenue_cny", "orig_profit_cny", "recalc_profit_cny"})
    total = len(out_items)
    start = (page - 1) * page_size
    return {
        "kind": kind,
        "ship_date": selected.get("ship_date", ""),
        "items": sanitize_json_rows(out_items[start : start + page_size]),
        "total": total,
        "page": page,
        "page_size": page_size,
        "problem_type_options": problem_type_options,
        "counts": counts,
        "source": source_pub,
        "data_scope": scope.to_dict(),
    }


# ============================================================================
# 4. M10 自动化定时任务运行日志只读查看 · §5.32
# ============================================================================


@router.get("/api/automation/cron-hub/{job_key}/logs")
def get_automation_cron_job_logs(
    job_key: str,
    tail_lines: int = Query(120, ge=10, le=300),
    user: User = Depends(require_manager_or_admin),
):
    """只读查看指定白名单定时任务的运行日志尾部与历史运行回执（§5.32）。"""
    if job_key not in JOB_LOG_SPECS:
        raise HTTPException(status_code=404, detail="未知的定时任务标识")
    return get_job_logs(
        job_key,
        tail_lines=tail_lines,
        include_path=(user.role == "admin"),
    )
