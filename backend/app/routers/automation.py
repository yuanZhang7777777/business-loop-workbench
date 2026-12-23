from __future__ import annotations

from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..services.table_sort import join_search_text, sanitize_json_rows, snapshot_count, sort_snapshot
from ..erp_matcher import OwnerMatchResult, resolve_erp_owner
from ..models import ShopListingMetric, User, WorkItem
from ..scope import DataScope, allowed_shop_names, resolve_data_scope
from ..security import get_current_user
from ..services.real_data_ingestor import (
    UNSHIPPED_ORDER_COLUMNS,
    get_big_goods_exec_snapshot,
    get_reprice_tracking_snapshot,
    get_unshipped_snapshot,
    public_source_meta,
    select_unshipped_shift,
)
from ..services.rules_catalog import get_reprice_reason_suggestion, get_repricing_rules_catalog

router = APIRouter(tags=["automation"])

_COUNTRY_ALIASES: dict[str, set[str]] = {
    "PH": {"PH", "菲律宾"},
    "TH": {"TH", "泰国"},
    "MY": {"MY", "马来西亚"},
    "VN": {"VN", "越南"},
    "BR": {"BR", "巴西"},
    "ID": {"ID", "印尼", "印度尼西亚"},
    "SG": {"SG", "新加坡"},
}


def _country_tokens(value: str) -> set[str]:
    v = (value or "").strip()
    if not v:
        return set()
    up = v.upper()
    for code, aliases in _COUNTRY_ALIASES.items():
        if up == code or v in aliases:
            return {a.lower() for a in aliases}
    return {v.lower()}


class _OwnerResolver:
    """请求级记忆化认人器：复用 erp_matcher.resolve_erp_owner，避免逐行重复查库。"""

    def __init__(self, db: Session):
        self.db = db
        self._cache: dict[str, OwnerMatchResult] = {}
        self.users_by_id: dict[int, User] = {u.id: u for u in db.scalars(select(User))}
        self._shop_sup_map: dict[str, str] | None = None

    def resolve(self, raw_name: str, fallback_name: str = "") -> tuple[int | None, str, User | None]:
        candidates = [c.strip() for c in (raw_name, fallback_name) if c and c.strip()]
        seen: set[str] = set()
        for cand in candidates:
            key = cand.lower()
            if key in seen:
                continue
            seen.add(key)
            if key not in self._cache:
                self._cache[key] = resolve_erp_owner(self.db, cand)
            res = self._cache[key]
            if res.user is not None:
                return res.user.id, "matched", res.user
        return None, "unmatched", None

    def infer_supervisor_name(self, owner_user: User | None, shop_name: str = "") -> str:
        if owner_user is not None:
            if owner_user.supervisor_id and owner_user.supervisor_id in self.users_by_id:
                sup = self.users_by_id[owner_user.supervisor_id]
                if sup.employment_status == "active":
                    return sup.display_name
            if owner_user.role in {"supervisor", "manager"}:
                return owner_user.display_name
        if shop_name:
            if self._shop_sup_map is None:
                rows = self.db.execute(select(ShopListingMetric.shop_name, ShopListingMetric.supervisor_name)).all()
                self._shop_sup_map = {str(r[0]): str(r[1]) for r in rows if r[0] and r[1]}
            return self._shop_sup_map.get(shop_name, "")
        return ""


def _load_open_snap_work_items(db: Session, ref_prefix: str) -> dict[str, int]:
    """查询未关闭的 snap:<ref_key> 待办，返回 ref_key -> work_item.id 映射。"""
    rows = db.execute(
        select(WorkItem.business_key, WorkItem.id)
        .where(
            WorkItem.status.notin_(["verified", "failed_archived"]),
            WorkItem.business_key.like(f"snap:{ref_prefix}%"),
        )
        .order_by(WorkItem.id.desc())
    ).all()
    mapping: dict[str, int] = {}
    for bkey, wid in rows:
        if not bkey or not bkey.startswith("snap:"):
            continue
        ref_key = bkey[5:]
        if ref_key not in mapping:
            mapping[ref_key] = int(wid)
    return mapping


def _is_visible_in_scope(scope: DataScope, owner_user_id: int | None) -> bool:
    """§3 权限红线：管理层看全量（含未匹配行）；主管/运营只看权限范围内且已匹配到人的行。"""
    if scope.level == "all" or scope.user_ids is None:
        return True
    if owner_user_id is None:
        return False
    return owner_user_id in scope.user_ids


def _matches_supervisor_filter(
    supervisor_filter: str,
    row_sup_name: str,
    owner_user: User | None,
    resolver: _OwnerResolver,
    shop_name: str = "",
) -> bool:
    sup = supervisor_filter.strip()
    if not sup:
        return True
    if row_sup_name == sup:
        return True
    inferred = resolver.infer_supervisor_name(owner_user, shop_name=shop_name)
    if inferred == sup:
        return True
    if owner_user is not None and owner_user.display_name == sup:
        return True
    return False


# ============================================================================
# 1. 定位与自动调价追踪（S1 + S2） · §5.6 / §5.7 / §5.8
# ============================================================================


@router.get("/api/pallet/repricing-tracking")
def get_repricing_tracking(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """合并 S1 三场景效果追踪 + S2 大货 20 天缺口降价执行回执汇总（§5.6）。"""
    scope = resolve_data_scope(db, user)
    s1 = get_reprice_tracking_snapshot()
    s2 = get_big_goods_exec_snapshot()
    s1_p = s1["payload"]
    s2_p = s2["payload"]

    return {
        "sources": {
            "reprice_tracking": public_source_meta(s1["source_meta"]),
            "big_goods_exec": public_source_meta(s2["source_meta"]),
        },
        "workbook_url": s1_p.get("workbook_url") or "",
        "data_freshness": s1_p.get("data_freshness") or {},
        "scenarios": s1_p.get("scenarios") or [],
        "big_goods_exec": {
            "plan_total": s2_p.get("plan_total"),
            "sku_total": s2_p.get("sku_total"),
            "sku_with_success": s2_p.get("sku_with_success"),
            "status_counts": s2_p.get("status_counts") or {"success": None, "failed": None, "pending": None, "not_entered": None},
            "site_stats": s2_p.get("site_stats") or [],
            "reasons": s2_p.get("reasons") or [],
        },
        "data_scope": scope.to_dict(),
    }


@router.get("/api/pallet/repricing-tracking/exceptions")
def get_repricing_tracking_exceptions(
    status: str = Query("open", pattern="^(open|failed|pending|not_entered|all)$"),
    reason: str = Query(""),
    site: str = Query(""),
    country: str = Query(""),
    supervisor: str = Query(""),
    operator: str = Query(""),
    search: str = Query(""),
    group_by: str = Query("sku", pattern="^(sku|row)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query(""),
    sort_dir: str = Query("asc"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """大货 20 天缺口降价失败/未入库兜底清单，按三层权限裁剪并回查在途待办（§5.7）。"""
    scope = resolve_data_scope(db, user)
    s2 = get_big_goods_exec_snapshot()
    s2_p = s2["payload"]
    source_pub = public_source_meta(s2["source_meta"])

    raw_rows: list[dict[str, Any]] = s2_p.get("exception_rows") or []
    sku_summary: dict[str, dict[str, Any]] = s2_p.get("sku_summary") or {}
    batch_date: str = s2_p.get("batch_date") or "latest"

    resolver = _OwnerResolver(db)
    scoped_rows: list[tuple[dict[str, Any], int | None, str, User | None]] = []
    for r in raw_rows:
        uid, match_flag, owner_user = resolver.resolve(r.get("operator_raw", ""), r.get("operator_name", ""))
        if not _is_visible_in_scope(scope, uid):
            continue
        scoped_rows.append((r, uid, match_flag, owner_user))

    reason_counter = Counter(r["reason"] for r, _, _, _ in scoped_rows if r.get("reason"))
    reason_options = [k for k, _ in reason_counter.most_common()]

    allowed_statuses = {
        "open": {"failed", "not_entered", "unknown"},
        "failed": {"failed"},
        "pending": {"pending"},
        "not_entered": {"not_entered"},
        "all": {"failed", "pending", "not_entered", "unknown"},
    }[status]

    reason_q = reason.strip()
    site_tokens = _country_tokens(site or country)
    sup_q = supervisor.strip()
    op_q = operator.strip()
    kw = search.strip().lower()

    filtered: list[tuple[dict[str, Any], int | None, str, User | None]] = []
    for r, uid, match_flag, owner_user in scoped_rows:
        if r.get("status") not in allowed_statuses:
            continue
        if reason_q and r.get("reason") != reason_q:
            continue
        if site_tokens:
            row_site_tokens = _country_tokens(r.get("site", "")) | _country_tokens(r.get("country", ""))
            if not (site_tokens & row_site_tokens):
                continue
        if sup_q and not _matches_supervisor_filter(sup_q, r.get("supervisor_name", ""), owner_user, resolver, r.get("shop_name", "")):
            continue
        if op_q:
            matched_op_name = owner_user.display_name if owner_user else ""
            if op_q not in {r.get("operator_name", ""), matched_op_name}:
                continue
        if kw:
            hay = " ".join(
                [
                    r.get("sku", ""),
                    r.get("main_sku", ""),
                    r.get("product_name", ""),
                    r.get("shop_name", ""),
                    r.get("supervisor_name", ""),
                    r.get("operator_name", ""),
                    r.get("reason", ""),
                    r.get("item_model_id", ""),
                ]
            ).lower()
            if kw not in hay:
                continue
        filtered.append((r, uid, match_flag, owner_user))

    open_snap = _load_open_snap_work_items(db, "bg:")

    if group_by == "row":
        status_rank = {"failed": 0, "not_entered": 1, "pending": 2}
        row_items: list[dict[str, Any]] = []
        for r, uid, match_flag, _owner_user in filtered:
            sku_rk = r.get("sku_row_key") or f"bg:{batch_date}:{r.get('sku', '')}:{r.get('site', '')}"
            rk = r.get("row_key") or sku_rk
            row_items.append(
                {
                    "row_key": rk,
                    "sku_row_key": sku_rk,
                    "sku": r.get("sku", ""),
                    "main_sku": r.get("main_sku", ""),
                    "product_name": r.get("product_name", ""),
                    "site": r.get("site", ""),
                    "country": r.get("country", ""),
                    "shop_name": r.get("shop_name", ""),
                    "supervisor_name": r.get("supervisor_name", ""),
                    "operator_name": r.get("operator_name", ""),
                    "owner_user_id": uid,
                    "owner_match": match_flag,
                    "item_model_id": r.get("item_model_id", ""),
                    "price_before": r.get("price_before"),
                    "target_price": r.get("target_price"),
                    "price_after": r.get("price_after"),
                    "change_pct": r.get("change_pct"),
                    "status": r.get("status", "failed"),
                    "reason": r.get("reason", ""),
                    "suggestion": get_reprice_reason_suggestion(r.get("reason", "")),
                    "platform_message": (r.get("platform_message") or "")[:200],
                    "executed_at": r.get("executed_at", ""),
                    "dispatched_item_id": open_snap.get(rk) or open_snap.get(sku_rk),
                }
            )
        row_items.sort(key=lambda x: (status_rank.get(x["status"], 9), str(x["sku"]),
                                      str(x["shop_name"]), str(x["item_model_id"])))
        sort_snapshot(row_items, sort_by, sort_dir, {
            "sku", "site", "shop_name", "item_model_id", "price_before", "target_price", "price_after",
            "change_pct", "status", "reason", "platform_message", "executed_at", "operator_name",
        }, numeric_fields={"price_before", "target_price", "price_after", "change_pct"})
        total = len(row_items)
        start = (page - 1) * page_size
        return {
            "items": sanitize_json_rows(row_items[start : start + page_size]),
            "total": total,
            "page": page,
            "page_size": page_size,
            "group_by": "row",
            "reason_options": reason_options,
            "source": source_pub,
            "data_scope": scope.to_dict(),
        }

    # 默认按 SKU × 站点 聚合
    grouped: dict[tuple[str, str], list[tuple[dict[str, Any], int | None, str, User | None]]] = {}
    for entry in filtered:
        r = entry[0]
        grouped.setdefault((r.get("sku", ""), r.get("site", "")), []).append(entry)

    sku_items: list[dict[str, Any]] = []
    for (sku, site_code), entries in grouped.items():
        first_row, first_uid, first_match, _ = entries[0]
        # 优先使用已匹配到人的代表行
        rep_row, rep_uid, rep_match = first_row, first_uid, first_match
        for r, uid, match_flag, _ in entries:
            if uid is not None:
                rep_row, rep_uid, rep_match = r, uid, match_flag
                break

        sum_meta = sku_summary.get(f"{sku}|{site_code}") or {}
        plan_links = snapshot_count(sum_meta.get("plan_links") or len(entries))
        failed_links = sum(1 for r, _, _, _ in entries if r.get("status") == "failed")
        pending_links = sum(1 for r, _, _, _ in entries if r.get("status") == "pending")
        not_entered_links = sum(1 for r, _, _, _ in entries if r.get("status") == "not_entered")

        reasons_map = dict(Counter(r.get("reason", "") for r, _, _, _ in entries if r.get("reason")))
        top_reason = max(reasons_map.items(), key=lambda kv: kv[1])[0] if reasons_map else ""
        shop_names = list(dict.fromkeys(r.get("shop_name", "") for r, _, _, _ in entries if r.get("shop_name")))

        target_price = rep_row.get("target_price")
        if target_price is None:
            target_price = sum_meta.get("target_price")

        sku_row_key = rep_row.get("sku_row_key") or f"bg:{batch_date}:{sku}:{site_code}"
        sku_items.append(
            {
                "row_key": sku_row_key,
                "sku": sku,
                "main_sku": rep_row.get("main_sku", ""),
                "product_name": rep_row.get("product_name") or sum_meta.get("product_name", ""),
                "site": site_code,
                "country": rep_row.get("country") or sum_meta.get("country", ""),
                "shop_names": shop_names,
                "supervisor_name": rep_row.get("supervisor_name") or sum_meta.get("supervisor_name", ""),
                "operator_name": rep_row.get("operator_name") or sum_meta.get("operator_name", ""),
                "owner_user_id": rep_uid,
                "owner_match": rep_match,
                "plan_links": plan_links,
                "failed_links": failed_links,
                "pending_links": pending_links,
                "not_entered_links": not_entered_links,
                "top_reason": top_reason,
                "reasons": reasons_map,
                "suggestion": get_reprice_reason_suggestion(top_reason),
                "target_price": target_price,
                "dispatched_item_id": open_snap.get(sku_row_key),
            }
        )

    sku_items.sort(
        key=lambda x: (
            -(x["failed_links"] + x["not_entered_links"] + x["pending_links"]),
            -(x["plan_links"] or 0),
            str(x["sku"]),
            str(x["site"]),
        )
    )
    sort_snapshot(sku_items, sort_by, sort_dir, {
        "sku", "site", "operator_name", "plan_links", "failed_links", "pending_links",
        "not_entered_links", "target_price", "top_reason",
    }, numeric_fields={"plan_links", "failed_links", "pending_links", "not_entered_links", "target_price"})
    total = len(sku_items)
    start = (page - 1) * page_size
    return {
        "items": sanitize_json_rows(sku_items[start : start + page_size]),
        "total": total,
        "page": page,
        "page_size": page_size,
        "group_by": "sku",
        "reason_options": reason_options,
        "source": source_pub,
        "data_scope": scope.to_dict(),
    }


@router.get("/api/pallet/repricing-rules")
def get_repricing_rules(
    _user: User = Depends(get_current_user),
):
    """定位、自动调价、12/7 免涨与 12/11 月度计提规则速查（§5.8）。"""
    return get_repricing_rules_catalog()


# ============================================================================
# 2. AIBP00704 未发货亏损与缺货自动化（S3） · §5.9 / §5.10
# ============================================================================


@router.get("/api/losses/unshipped-automation")
def get_unshipped_automation(
    run_day: str = Query(""),
    shift: str = Query(""),
    supervisor: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """AIBP00704 未发货两班自动化 4 路分流战果、重亏待作废店铺与异常负责人汇总（§5.9）。"""
    scope = resolve_data_scope(db, user)
    snap = get_unshipped_snapshot()
    source_pub = public_source_meta(snap["source_meta"])
    shift_options = snap["payload"].get("shift_options") or []

    selected = select_unshipped_shift(snap, run_day=run_day or None, shift=shift or None)
    if selected is None:
        return {
            "source": source_pub,
            "shift_options": shift_options,
            "current": None,
            "data_scope": scope.to_dict(),
        }

    resolver = _OwnerResolver(db)
    open_snap = _load_open_snap_work_items(db, "unshipped:")
    sup_q = supervisor.strip()
    cur_run_day = selected.get("run_day", "")

    void_shops_out: list[dict[str, Any]] = []
    for row in selected.get("void_shops") or []:
        uid, match_flag, owner_user = resolver.resolve(row.get("owner_raw", ""), row.get("owner_name", ""))
        if not _is_visible_in_scope(scope, uid):
            continue
        decider_name = resolver.infer_supervisor_name(owner_user, shop_name=row.get("shop_name", ""))
        if sup_q and not _matches_supervisor_filter(sup_q, decider_name, owner_user, resolver, row.get("shop_name", "")):
            continue
        rk = row.get("row_key") or f"unshipped:void:{cur_run_day}:{row.get('shop_name', '')}"
        void_shops_out.append(
            {
                "row_key": rk,
                "group": row.get("group", ""),
                "shop_name": row.get("shop_name", ""),
                "owner_name": row.get("owner_name", ""),
                "owner_user_id": uid,
                "owner_match": match_flag,
                "decider_name": decider_name,
                "pending_orders": int(row.get("pending_orders") or 0),
                "blocked_orders": int(row.get("blocked_orders") or 0),
                "direct_orders": int(row.get("direct_orders") or 0),
                "overseas_orders": int(row.get("overseas_orders") or 0),
                "est_loss_cny": row.get("est_loss_cny"),
                "avg_loss_cny": row.get("avg_loss_cny"),
                "guidance": row.get("guidance", ""),
                "dispatched_item_id": open_snap.get(rk),
            }
        )
    void_shops_out.sort(
        key=lambda x: (
            x["est_loss_cny"] if x["est_loss_cny"] is not None else float("inf"),
            -x["pending_orders"],
        )
    )

    exc_owners_out: list[dict[str, Any]] = []
    for row in selected.get("exception_owners") or []:
        uid, match_flag, owner_user = resolver.resolve(row.get("owner_raw", ""), row.get("owner_name", ""))
        if not _is_visible_in_scope(scope, uid):
            continue
        if sup_q and not _matches_supervisor_filter(sup_q, "", owner_user, resolver):
            continue
        rk = row.get("row_key") or f"unshipped:exc:{cur_run_day}:{row.get('owner_name', '')}:{row.get('problem_type', '')}"
        alt_rk = f"unshipped:exc:{cur_run_day}:{row.get('owner_raw', '')}:{row.get('problem_type', '')}"
        exc_owners_out.append(
            {
                "row_key": rk,
                "group": row.get("group", ""),
                "owner_name": row.get("owner_name", ""),
                "owner_user_id": uid,
                "owner_match": match_flag,
                "problem_type": row.get("problem_type", ""),
                "pending_orders": int(row.get("pending_orders") or 0),
                "howto": row.get("howto", ""),
                "dispatched_item_id": open_snap.get(rk) or open_snap.get(alt_rk),
            }
        )
    exc_owners_out.sort(key=lambda x: (-x["pending_orders"], x["owner_name"], x["problem_type"]))

    return {
        "source": source_pub,
        "shift_options": shift_options,
        "current": {
            "run_day": cur_run_day,
            "shift_key": selected.get("shift_key", ""),
            "shift_label": selected.get("shift_label", ""),
            "applied": bool(selected.get("applied", True)),
            "total_orders": int(selected.get("total_orders") or 0),
            "routes": selected.get("routes") or [],
            "void_shops": void_shops_out,
            "exception_owners": exc_owners_out,
            "exec_overview": selected.get("exec_overview") or [],
        },
        "data_scope": scope.to_dict(),
    }


def _clean_order_row(row: dict[str, Any], allowed_keys: list[str], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {k: row.get(k) for k in allowed_keys}
    if extra:
        out.update(extra)
    return out


@router.get("/api/losses/unshipped-automation/orders")
def get_unshipped_automation_orders(
    run_day: str = Query(""),
    shift: str = Query(""),
    kind: str = Query("void", pattern="^(void|exception|zhuting|ops|erp)$"),
    shop: str = Query(""),
    owner: str = Query(""),
    problem_type: str = Query(""),
    supervisor: str = Query(""),
    search: str = Query(""),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort_by: str = Query(""),
    sort_dir: str = Query("asc"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """未发货各明细表规范化分页查询，严格按三层权限裁剪（§5.10）。"""
    scope = resolve_data_scope(db, user)
    snap = get_unshipped_snapshot()
    source_pub = public_source_meta(snap["source_meta"])
    selected = select_unshipped_shift(snap, run_day=run_day or None, shift=shift or None)

    columns = UNSHIPPED_ORDER_COLUMNS[kind]
    col_keys = [c["key"] for c in columns]
    raw_labels = {c["key"]: c["raw_label"] for c in columns}

    if selected is None:
        resp: dict[str, Any] = {
            "kind": kind,
            "run_day": run_day,
            "shift_key": shift,
            "shift_label": "",
            "items": [],
            "total": 0,
            "page": page,
            "page_size": page_size,
            "columns": columns,
            "raw_labels": raw_labels,
            "source": source_pub,
            "data_scope": scope.to_dict(),
        }
        if kind == "void":
            resp["erp_search_string"] = ""
        return resp

    resolver = _OwnerResolver(db)
    shop_q = shop.strip()
    owner_q = owner.strip()
    ptype_q = problem_type.strip()
    sup_q = supervisor.strip()
    kw = search.strip().lower()

    # 为无直接负责人列的 03 表（zhuting / erp）构造权限可见店铺集合
    visible_shops: set[str] | None = None
    if scope.level != "all" and kind in {"zhuting", "erp"}:
        visible_shops = set(allowed_shop_names(db, scope) or set())
        for vs in selected.get("void_shops") or []:
            uid, _, _ = resolver.resolve(vs.get("owner_raw", ""), vs.get("owner_name", ""))
            if _is_visible_in_scope(scope, uid) and vs.get("shop_name"):
                visible_shops.add(vs["shop_name"])
        for eo in selected.get("exception_orders") or []:
            uid, _, _ = resolver.resolve(eo.get("owner_raw", ""), eo.get("shop_owner_raw", "") or eo.get("owner_name", ""))
            if _is_visible_in_scope(scope, uid) and eo.get("shop_name"):
                visible_shops.add(eo["shop_name"])

    filtered_items: list[dict[str, Any]] = []

    if kind == "void":
        for r in selected.get("void_orders") or []:
            uid, match_flag, owner_user = resolver.resolve(
                r.get("shop_owner_raw", "") or r.get("salesperson_raw", ""),
                r.get("shop_owner", "") or r.get("salesperson", ""),
            )
            if not _is_visible_in_scope(scope, uid):
                continue
            if shop_q and r.get("shop_name") != shop_q:
                continue
            if owner_q:
                matched_name = owner_user.display_name if owner_user else ""
                if owner_q not in {r.get("shop_owner", ""), r.get("salesperson", ""), matched_name}:
                    continue
            if sup_q and not _matches_supervisor_filter(sup_q, "", owner_user, resolver, r.get("shop_name", "")):
                continue
            if kw and kw not in join_search_text(r, (
                "order_id", "shop_name", "shop_owner", "salesperson", "warehouse", "custom_status",
            )):
                continue
            filtered_items.append(_clean_order_row(r, col_keys, {"owner_user_id": uid, "owner_match": match_flag}))

    elif kind == "exception":
        for r in selected.get("exception_orders") or []:
            uid, match_flag, owner_user = resolver.resolve(
                r.get("owner_raw", "") or r.get("shop_owner_raw", ""),
                r.get("owner_name", "") or r.get("shop_owner", ""),
            )
            if not _is_visible_in_scope(scope, uid):
                continue
            if shop_q and r.get("shop_name") != shop_q:
                continue
            if owner_q:
                matched_name = owner_user.display_name if owner_user else ""
                if owner_q not in {r.get("owner_name", ""), r.get("shop_owner", ""), r.get("salesperson", ""), matched_name}:
                    continue
            if ptype_q and r.get("problem_type") != ptype_q:
                continue
            if sup_q and not _matches_supervisor_filter(sup_q, "", owner_user, resolver, r.get("shop_name", "")):
                continue
            if kw and kw not in join_search_text(r, (
                "order_id", "shop_name", "owner_name", "problem_type", "howto", "remark",
            )):
                continue
            filtered_items.append(_clean_order_row(r, col_keys, {"owner_user_id": uid, "owner_match": match_flag}))

    elif kind == "zhuting":
        for r in selected.get("zhuting_rows") or []:
            if visible_shops is not None and r.get("shop_name") not in visible_shops:
                continue
            if shop_q and r.get("shop_name") != shop_q:
                continue
            if kw and kw not in join_search_text(r, (
                "shop_name", "sku", "status", "precheck_type", "result_note",
            )):
                continue
            filtered_items.append(_clean_order_row(r, col_keys))

    elif kind == "ops":
        for r in selected.get("ops_rows") or []:
            to_uid, _, to_user = resolver.resolve(r.get("to_salesperson_raw", ""), r.get("to_salesperson", ""))
            from_uid, _, from_user = resolver.resolve(r.get("from_salesperson_raw", ""), r.get("from_salesperson", ""))
            if scope.level != "all":
                if not (_is_visible_in_scope(scope, to_uid) or _is_visible_in_scope(scope, from_uid)):
                    continue
            if owner_q:
                names = {
                    r.get("to_salesperson", ""),
                    r.get("from_salesperson", ""),
                    to_user.display_name if to_user else "",
                    from_user.display_name if from_user else "",
                }
                if owner_q not in names:
                    continue
            if sup_q:
                if not (
                    _matches_supervisor_filter(sup_q, "", to_user, resolver)
                    or _matches_supervisor_filter(sup_q, "", from_user, resolver)
                ):
                    continue
            if kw and kw not in join_search_text(r, (
                "sku", "from_salesperson", "to_salesperson", "from_warehouse", "to_warehouse", "remark",
            )):
                continue
            filtered_items.append(_clean_order_row(r, col_keys))

    elif kind == "erp":
        for r in selected.get("erp_rows") or []:
            if visible_shops is not None and r.get("shop_name") not in visible_shops:
                continue
            if shop_q and r.get("shop_name") != shop_q:
                continue
            if kw and kw not in join_search_text(r, (
                "order_id", "shop_name", "group", "target_status",
            )):
                continue
            filtered_items.append(_clean_order_row(r, col_keys))

    sort_snapshot(filtered_items, sort_by, sort_dir, col_keys,
                  numeric_fields={"gross_profit_cny", "trigger_orders", "pre_margin_pct", "transfer_qty"})
    total = len(filtered_items)
    start = (page - 1) * page_size
    page_items = sanitize_json_rows(filtered_items[start : start + page_size])

    resp = {
        "kind": kind,
        "run_day": selected.get("run_day", ""),
        "shift_key": selected.get("shift_key", ""),
        "shift_label": selected.get("shift_label", ""),
        "items": page_items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "columns": columns,
        "raw_labels": raw_labels,
        "source": source_pub,
        "data_scope": scope.to_dict(),
    }
    if kind == "void":
        is_unfiltered_full = scope.level == "all" and not any([shop_q, owner_q, sup_q, kw])
        if is_unfiltered_full and selected.get("erp_search_string"):
            resp["erp_search_string"] = selected["erp_search_string"]
        else:
            resp["erp_search_string"] = ",".join(str(r["order_id"]) for r in filtered_items
                                                 if r.get("order_id") not in (None, ""))
    return resp
