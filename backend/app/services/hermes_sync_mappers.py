"""M5 Stage 2 数仓包行映射器、进程内认人缓存、异常店铺刷新与待办回填。

入库流程约定见 docs/ARCHITECTURE.md §4.4：
- 认人严格采用「组织口径优先、业务口径兜底」（进程内一次性加载 users + user_aliases）
- 10 张经营分析表列映射与 PG16 VARCHAR 安全截断
- P04 货盘写入 unit_cost_cny 并重算 stock_value_cny
- erp_shop_anomalies 仅增量刷新 [hermes_sync] 前缀的 open 行，不动人工已处理行与其他来源行
- sku_pallet_records / loss_order_details 回填未关闭待办 dispatched_item_id
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Sequence

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..erp_matcher import normalize_erp_salesperson
from ..models import (
    ClearanceTargetProgress,
    ErpShopAnomaly,
    FinanceMonthlyMetric,
    JitiDailyTrend,
    LossOrderDetail,
    OrderDailyMetric,
    ShipmentDailyMetric,
    ShopListingMetric,
    SkuDailySaleMetric,
    SkuPalletRecord,
    UpstreamHealth,
    User,
    UserAlias,
    WorkItem,
)
from .hermes_bundle_schema import BUNDLE_TO_DB_TABLE, TABLE_COLUMNS

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CLOSED_WORK_ITEM_STATUSES: tuple[str, ...] = ("verified", "failed_archived")
_HERMES_ANOMALY_PREFIX = "[hermes_sync]"

BUNDLE_TO_MODEL: dict[str, Any] = {
    "shipment_daily": ShipmentDailyMetric,
    "order_daily": OrderDailyMetric,
    "sku_daily": SkuDailySaleMetric,
    "finance_monthly": FinanceMonthlyMetric,
    "loss_orders": LossOrderDetail,
    "sku_pallet": SkuPalletRecord,
    "clearance_targets": ClearanceTargetProgress,
    "jiti_trends": JitiDailyTrend,
    "shop_listing": ShopListingMetric,
    "upstream_batches": UpstreamHealth,
}


def _s(val: Any, max_len: int = 0, default: str = "") -> str:
    out = default if val is None else (str(val).strip() or default)
    return out[:max_len] if (max_len > 0 and len(out) > max_len) else out


def _i(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _f(val: Any, default: float = 0.0) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _b(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "y", "on", "是"}:
        return True
    if s in {"0", "false", "no", "n", "off", "否", ""}:
        return False
    return default


def _parse_iso_to_utc_naive(val: Any, fallback: datetime) -> datetime:
    if not val or not isinstance(val, str):
        return fallback
    s = val.strip()
    if not s:
        return fallback
    try:
        dt = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith("Z") else s)
        return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo is not None else dt
    except ValueError:
        return fallback


@dataclass(frozen=True)
class CachedOwnerHit:
    raw_name: str
    normalized_name: str
    user: User | None
    match_rule: str  # exact_name | exact_alias | suffix_stripped | prefix_match | departed | unmatched


class OwnerResolverCache:
    """进程内一次性加载 User + UserAlias 的认人缓存，避免百万行逐行查库。"""

    def __init__(self, users: Sequence[User], aliases: Sequence[UserAlias]) -> None:
        self._user_by_id: dict[int, User] = {u.id: u for u in users}
        self._active_users: list[User] = [u for u in users if u.employment_status == "active"]
        self._inactive_names: set[str] = {
            u.display_name.strip().lower() for u in users if u.employment_status != "active"
        }
        self._by_exact: dict[str, User] = {}
        for u in self._active_users:
            self._by_exact[u.display_name.strip().lower()] = u
            self._by_exact[u.login_name.strip().lower()] = u
        self._by_alias: dict[str, User] = {}
        for a in aliases:
            if a.is_active:
                u = self._user_by_id.get(a.user_id)
                if u and u.employment_status == "active":
                    self._by_alias[a.alias.strip().lower()] = u

        self._single_cache: dict[str, CachedOwnerHit] = {}
        self._pair_cache: dict[tuple[str, str], tuple[str, str, str]] = {}
        self._seen_salespersons: dict[str, str] = {}

    @classmethod
    def from_db(cls, db: Session) -> OwnerResolverCache:
        users = list(db.scalars(select(User)))
        aliases = list(db.scalars(select(UserAlias).where(UserAlias.is_active.is_(True))))
        return cls(users=users, aliases=aliases)

    def resolve_single(self, raw_name: str) -> CachedOwnerHit:
        raw = (raw_name or "").strip()
        if raw in self._single_cache:
            return self._single_cache[raw]
        norm = normalize_erp_salesperson(raw)
        if not raw:
            hit = CachedOwnerHit(raw, "", None, "unmatched")
            self._single_cache[raw] = hit
            return hit

        raw_lo, norm_lo = raw.lower(), (norm.lower() if norm else "")
        if raw_lo in self._by_exact:
            hit = CachedOwnerHit(raw, norm, self._by_exact[raw_lo], "exact_name")
        elif raw_lo in self._by_alias:
            hit = CachedOwnerHit(raw, norm, self._by_alias[raw_lo], "exact_alias")
        elif norm_lo and norm_lo in self._by_exact:
            hit = CachedOwnerHit(raw, norm, self._by_exact[norm_lo], "suffix_stripped")
        elif norm_lo and norm_lo in self._by_alias:
            hit = CachedOwnerHit(raw, norm, self._by_alias[norm_lo], "suffix_stripped")
        else:
            prefix_user: User | None = None
            if len(norm) >= 2:
                cands = [
                    u for u in self._active_users
                    if len(u.display_name.strip()) >= 2
                    and norm.startswith(u.display_name.strip())
                    and (
                        not norm[len(u.display_name.strip()) :]
                        or not _CJK_RE.match(norm[len(u.display_name.strip())])
                    )
                ]
                if cands:
                    cands.sort(key=lambda u: -len(u.display_name))
                    prefix_user = cands[0]
            if prefix_user is not None:
                hit = CachedOwnerHit(raw, norm, prefix_user, "prefix_match")
            elif raw_lo in self._inactive_names or (norm_lo and norm_lo in self._inactive_names):
                hit = CachedOwnerHit(raw, norm, None, "departed")
            else:
                hit = CachedOwnerHit(raw, norm, None, "unmatched")

        self._single_cache[raw] = hit
        return hit

    def _resolve_biz_owner_fallback(self, biz_owner: str) -> str:
        raw_bo = (biz_owner or "").strip()
        if not raw_bo:
            return "未映射"
        bo_hit = self.resolve_single(raw_bo)
        if bo_hit.user is not None:
            return bo_hit.user.display_name[:64]
        return (bo_hit.normalized_name or raw_bo or "未映射")[:64]

    def resolve_pair(self, salesperson_raw: str, biz_owner: str) -> tuple[str, str, str]:
        """按 §4.5.7「组织口径优先、业务口径兜底」解析 (operator_name, supervisor_name, match_rule)。"""
        sp_raw, bo_raw = (salesperson_raw or "").strip(), (biz_owner or "").strip()
        key = (sp_raw, bo_raw)
        if key in self._pair_cache:
            return self._pair_cache[key]

        sp_hit = self.resolve_single(sp_raw)
        if sp_raw and sp_raw not in self._seen_salespersons:
            self._seen_salespersons[sp_raw] = sp_hit.match_rule

        if sp_hit.user is not None:
            u = sp_hit.user
            operator_name = u.display_name[:64]
            if u.role in {"supervisor", "manager"}:
                supervisor_name = u.display_name[:64]
            elif u.supervisor_id and u.supervisor_id in self._user_by_id:
                sup_u = self._user_by_id[u.supervisor_id]
                supervisor_name = (
                    sup_u.display_name[:64]
                    if sup_u.employment_status == "active"
                    else self._resolve_biz_owner_fallback(bo_raw)
                )
            else:
                supervisor_name = self._resolve_biz_owner_fallback(bo_raw)
        else:
            operator_name = (sp_hit.normalized_name or sp_raw or "未分配")[:64]
            supervisor_name = self._resolve_biz_owner_fallback(bo_raw)

        res = (operator_name, supervisor_name, sp_hit.match_rule)
        self._pair_cache[key] = res
        return res

    def owner_match_summary(self, open_anomalies: int) -> dict[str, int]:
        matched = departed = unmatched = 0
        for rule in self._seen_salespersons.values():
            if rule == "departed":
                departed += 1
            elif rule == "unmatched":
                unmatched += 1
            else:
                matched += 1
        return {
            "distinct_salespersons": len(self._seen_salespersons),
            "matched": matched,
            "unmatched": unmatched,
            "departed": departed,
            "open_anomalies": int(open_anomalies),
        }


@dataclass
class SyncCollector:
    """流式入库过程中累积覆盖区间、表行数与异常店铺候选。"""

    table_counts: dict[str, int] = field(
        default_factory=lambda: {db_tbl: 0 for db_tbl in BUNDLE_TO_DB_TABLE.values()}
    )
    shipment_dates: set[str] = field(default_factory=set)
    order_dates: set[str] = field(default_factory=set)
    sku_daily_dates: set[str] = field(default_factory=set)
    loss_dates: set[str] = field(default_factory=set)
    finance_months: set[str] = field(default_factory=set)
    jiti_dates: set[str] = field(default_factory=set)
    ship_anomalies: dict[tuple[str, str], tuple[str, str, str, str]] = field(default_factory=dict)
    listing_anomalies: dict[tuple[str, str], tuple[str, str, str]] = field(default_factory=dict)
    active_sku_max_date: dict[tuple[str, str], str] = field(default_factory=dict)
    sp_sup_rev: dict[str, dict[str, float]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(float)))
    _week_cache: dict[str, str] = field(default_factory=dict)

    def record_sp_supervisor(self, salesperson_raw: str, supervisor_name: str, revenue_cny: float) -> None:
        if not supervisor_name or supervisor_name == "未映射":
            return
        sp_raw = (salesperson_raw or "").strip()
        norm_sp = normalize_erp_salesperson(sp_raw)
        rev_val = max(0.0, float(revenue_cny or 0.0))
        weight = rev_val if rev_val > 0.0 else 1e-6
        if norm_sp:
            self.sp_sup_rev[norm_sp][supervisor_name] += weight
        if sp_raw and sp_raw != norm_sp:
            self.sp_sup_rev[sp_raw][supervisor_name] += weight

    def best_supervisor_for_sp(self, salesperson_raw: str) -> str | None:
        sp_raw = (salesperson_raw or "").strip()
        norm_sp = normalize_erp_salesperson(sp_raw)
        for key in (norm_sp, sp_raw):
            if not key:
                continue
            sup_map = self.sp_sup_rev.get(key)
            if sup_map:
                return min(sup_map.keys(), key=lambda s: (-sup_map[s], s))
        return None

    def week_label(self, biz_date: str) -> str:
        if biz_date in self._week_cache:
            return self._week_cache[biz_date]
        try:
            iso_y, iso_w, _ = date.fromisoformat(biz_date).isocalendar()
            wk = f"{iso_y}-W{iso_w:02d}"
        except ValueError:
            wk = ""
        self._week_cache[biz_date] = wk
        return wk

    def build_coverage(self, manifest: dict[str, Any], extracted_at: str) -> dict[str, Any]:
        def _dr(dates: set[str]) -> dict[str, Any]:
            if not dates:
                return {}
            ordered = sorted(dates)
            return {"start": ordered[0], "end": ordered[-1], "days": len(ordered)}

        pallet_date: str | None = None
        for src in manifest.get("sources") or []:
            if isinstance(src, dict) and src.get("key") == "P04":
                dr = src.get("date_range")
                if isinstance(dr, list) and dr:
                    pallet_date = str(dr[-1])
                    break
        if pallet_date is None and self.table_counts.get("sku_pallet_records", 0) > 0:
            pallet_date = extracted_at[:10] if len(extracted_at) >= 10 else None

        jiti_cov: dict[str, Any] = {}
        if self.jiti_dates:
            jo = sorted(self.jiti_dates)
            jiti_cov = {"start": jo[0], "end": jo[-1], "count": len(jo)}

        return {
            "shipment": _dr(self.shipment_dates),
            "order": _dr(self.order_dates),
            "sku_daily": _dr(self.sku_daily_dates),
            "loss_orders": _dr(self.loss_dates),
            "finance_months": sorted(self.finance_months),
            "pallet_snapshot_date": pallet_date,
            "jiti": jiti_cov,
        }


def map_bundle_chunk(
    table_name: str,
    columns: Sequence[str],
    raw_rows: Sequence[Sequence[Any]],
    owner_cache: OwnerResolverCache,
    collector: SyncCollector,
    now_utc: datetime,
) -> list[dict[str, Any]]:
    """将一个 bundle 行块映射为可直接 bulk insert 的 ORM 列字典列表。"""
    expected_cols = TABLE_COLUMNS[table_name]
    if tuple(columns) != expected_cols:
        perm = [columns.index(c) for c in expected_cols]
        rows_iter: Sequence[Sequence[Any]] = [[r[i] for i in perm] for r in raw_rows]
    else:
        rows_iter = raw_rows

    out: list[dict[str, Any]] = []
    if table_name == "shipment_daily":
        for r in rows_iter:
            (
                dt_v, sh_v, pl_v, ct_v, wh_v, gt_v, ib_v, ab_v, acc_v, dept_v, bo_v, sp_v, tr_v,
                oc_v, qty_v, rev_v, cost_v, pf_v, fl_v, sf_v, pad_v, mkt_v, ref_v, gp_v, dp_v, op_v,
            ) = r
            bd, sh, pl, ct, sp_raw = _s(dt_v, 12), _s(sh_v, 120), _s(pl_v, 24), _s(ct_v, 16), _s(sp_v, 80)
            op_name, sup_name, rule = owner_cache.resolve_pair(sp_raw, _s(bo_v, 80))
            rev_f = _f(rev_v)
            collector.record_sp_supervisor(sp_raw, sup_name, rev_f)
            if bd:
                collector.shipment_dates.add(bd)
            if sh and rule in {"unmatched", "departed"}:
                ak = (sh, sp_raw or "未分配")
                prev = collector.ship_anomalies.get(ak)
                if prev is None or bd > prev[2]:
                    collector.ship_anomalies[ak] = (pl, ct, bd, rule)
            out.append({
                "scope_profile": "F01", "biz_date": bd, "week_label": collector.week_label(bd),
                "country": ct, "platform": pl, "goods_tier": _s(gt_v, 32, "纯小货"),
                "warehouse_type": _s(wh_v, 24, "海外仓"), "inventory_bucket": _s(ib_v, 24, "正常货盘"),
                "age_bucket": _s(ab_v, 16, "old_60"), "is_accrual": _b(acc_v), "is_transition_dept": _b(tr_v),
                "unit_name": _s(dept_v, 80), "supervisor_name": sup_name, "operator_name": op_name, "shop_name": sh,
                "order_cnt": _i(oc_v), "shipped_qty": _i(qty_v), "revenue_cny": _f(rev_v), "cost_cny": _f(cost_v),
                "platform_fee_cny": _f(pf_v), "first_leg_fee_cny": _f(fl_v), "ad_fee_cny": _f(pad_v),
                "marketing_fee_cny": _f(mkt_v), "refund_cny": _f(ref_v), "shipping_fee_cny": _f(sf_v),
                "gross_profit_cny": _f(gp_v), "deadstock_profit_cny": _f(dp_v), "online_profit_cny": _f(op_v),
            })
    elif table_name == "sku_daily":
        for r in rows_iter:
            (
                dt_v, sh_v, pl_v, ct_v, wh_v, gt_v, ib_v, sku_v, pn_v, cat_v,
                dept_v, bo_v, sp_v, _tr, qty_v, oc_v, rev_v, ref_v, gp_v, dp_v,
            ) = r
            bd, sh, sku, qty, rev = _s(dt_v, 12), _s(sh_v, 120), _s(sku_v, 80), _i(qty_v), _f(rev_v)
            op_name, sup_name, _ = owner_cache.resolve_pair(_s(sp_v, 80), _s(bo_v, 80))
            if bd:
                collector.sku_daily_dates.add(bd)
                if sh and sku and (qty > 0 or rev > 0.0):
                    sk = (sh, sku)
                    if sk not in collector.active_sku_max_date or bd > collector.active_sku_max_date[sk]:
                        collector.active_sku_max_date[sk] = bd
            out.append({
                "biz_date": bd, "platform": _s(pl_v, 24, "Shopee"), "country": _s(ct_v, 16),
                "warehouse_type": _s(wh_v, 24, "海外仓"), "goods_tier": _s(gt_v, 32, "纯小货"),
                "inventory_bucket": _s(ib_v, 24, "正常货盘"), "unit_name": _s(dept_v, 80),
                "supervisor_name": sup_name, "operator_name": op_name, "shop_name": sh, "sku": sku,
                "product_name": _s(pn_v, 120), "category_l1": _s(cat_v, 48), "shipped_qty": qty,
                "order_cnt": _i(oc_v), "revenue_cny": rev, "refund_cny": _f(ref_v),
                "gross_profit_cny": _f(gp_v), "deadstock_profit_cny": _f(dp_v), "data_origin": "warehouse",
            })
    elif table_name == "finance_monthly":
        for r in rows_iter:
            (
                mo_v, sh_v, pl_v, ct_v, wh_v, gt_v, ib_v, dept_v, bo_v, sp_v, _tr,
                rev_v, ref_v, pf_v, mkt_v, pad_v, gp_v, dp_v, oc_v, cov_v, part_v,
            ) = r
            mo = _s(mo_v, 7)
            if mo:
                collector.finance_months.add(mo)
            op_name, sup_name, _ = owner_cache.resolve_pair(_s(sp_v, 80), _s(bo_v, 80))
            out.append({
                "month": mo, "platform": _s(pl_v, 24, "Shopee"), "country": _s(ct_v, 16),
                "warehouse_type": _s(wh_v, 24, "海外仓"), "goods_tier": _s(gt_v, 32, "纯小货"),
                "inventory_bucket": _s(ib_v, 24, "正常货盘"), "unit_name": _s(dept_v, 80),
                "supervisor_name": sup_name, "operator_name": op_name, "shop_name": _s(sh_v, 120),
                "revenue_cny": _f(rev_v), "refund_cny": _f(ref_v), "platform_fee_cny": _f(pf_v),
                "marketing_fee_cny": _f(mkt_v), "product_ad_fee_cny": _f(pad_v), "gross_profit_cny": _f(gp_v),
                "deadstock_profit_cny": _f(dp_v), "order_cnt": _i(oc_v), "covered_days": _i(cov_v),
                "is_partial": _b(part_v), "data_origin": "warehouse",
            })
    elif table_name == "loss_orders":
        for r in rows_iter:
            (
                dt_v, oid_v, sh_v, pl_v, ct_v, wh_v, gt_v, ib_v, sku_v, dept_v, bo_v, sp_v, _tr,
                ns_v, np_v, acc_v, ex_v, qty_v, rev_v, gp_v, ad_v, sf_v, ref_v, drv_v,
            ) = r
            bd = _s(dt_v, 12)
            if bd:
                collector.loss_dates.add(bd)
            op_name, sup_name, _ = owner_cache.resolve_pair(_s(sp_v, 80), _s(bo_v, 80))
            out.append({
                "scope_profile": "F01", "biz_date": bd, "order_id": _s(oid_v, 64), "country": _s(ct_v, 16),
                "platform": _s(pl_v, 24, "Shopee"), "goods_tier": _s(gt_v, 32, "纯小货"),
                "warehouse_type": _s(wh_v, 24, "海外仓"), "inventory_bucket": _s(ib_v, 24, "正常货盘"),
                "unit_name": _s(dept_v, 80), "shop_name": _s(sh_v, 120), "supervisor_name": sup_name,
                "operator_name": op_name, "sku": _s(sku_v, 80), "is_new_shop": _b(ns_v),
                "is_new_product": _b(np_v), "is_accrual": _b(acc_v), "exempt_label": _s(ex_v, 64, "建议提至3%"),
                "shipped_qty": _i(qty_v, 1), "revenue_cny": _f(rev_v), "gross_profit_cny": _f(gp_v),
                "ad_fee_cny": _f(ad_v), "shipping_fee_cny": _f(sf_v), "refund_cny": _f(ref_v),
                "loss_driver": _s(drv_v, 64, "营销费率飙升"), "dispatched_item_id": None,
            })
    elif table_name == "order_daily":
        for r in rows_iter:
            (
                dt_v, sh_v, pl_v, ct_v, wh_v, gt_v, ib_v, dept_v, bo_v, sp_v, _tr,
                oc_v, oa_v, rp_v, loc_v, loa_v,
            ) = r
            bd = _s(dt_v, 12)
            if bd:
                collector.order_dates.add(bd)
            op_name, sup_name, _ = owner_cache.resolve_pair(_s(sp_v, 80), _s(bo_v, 80))
            out.append({
                "biz_date": bd, "platform": _s(pl_v, 24, "Shopee"), "country": _s(ct_v, 16),
                "warehouse_type": _s(wh_v, 24, "海外仓"), "goods_tier": _s(gt_v, 32, "纯小货"),
                "inventory_bucket": _s(ib_v, 24, "正常货盘"), "unit_name": _s(dept_v, 80),
                "supervisor_name": sup_name, "operator_name": op_name, "shop_name": _s(sh_v, 120),
                "order_cnt": _i(oc_v), "order_amount_cny": _f(oa_v), "revised_profit_cny": _f(rp_v),
                "loss_order_cnt": _i(loc_v), "loss_amount_cny": _f(loa_v), "data_origin": "warehouse",
            })
    elif table_name == "sku_pallet":
        for r in rows_iter:
            (
                ct_v, pl_v, sh_v, sku_v, gt_v, wh_v, ib_v, plm_v, rc_v, dept_v, bo_v, sp_v, _tr,
                ld_v, ad_v, bz_v, ds_v, s30_v, oa_v, pp_v, tr_v, lo_v, dom_v, uc_v, to_v, mr_v, acc_v, al_v, tag_v,
            ) = r
            sp_raw_p = _s(sp_v, 80)
            op_name, sup_name, _ = owner_cache.resolve_pair(sp_raw_p, _s(bo_v, 80))
            if sup_name == "未映射":
                fallback_sup = collector.best_supervisor_for_sp(sp_raw_p)
                if fallback_sup:
                    sup_name = fallback_sup[:64]
            wh = _s(wh_v, 24, "海外仓")
            oa, pp, tr, lo, dom = max(0, _i(oa_v)), max(0, _i(pp_v)), max(0, _i(tr_v)), max(0, _i(lo_v)), max(0, _i(dom_v))
            uc_val = _f(uc_v, 0.0) if (uc_v is not None and not isinstance(uc_v, bool)) else 0.0
            uc_store: float | None = uc_val if uc_val > 0.0 else None
            stock_val = round(((oa + pp + lo + tr) if wh == "海外仓" else dom) * (uc_store or 0.0), 2)
            out.append({
                "country": _s(ct_v, 16), "platform": _s(pl_v, 24), "shop_name": _s(sh_v, 120), "sku": _s(sku_v, 80),
                "goods_tier": _s(gt_v, 32, "纯小货"), "warehouse_type": wh, "inventory_bucket": _s(ib_v, 24, "正常货盘"),
                "plm_position": _s(plm_v, 32, "平销款"), "rule_code": _s(rc_v, 48), "unit_name": _s(dept_v, 80),
                "supervisor_name": sup_name, "operator_name": op_name, "listing_days": max(0, _i(ld_v)),
                "stock_age_days": max(0, _i(ad_v)), "is_broken_zero": _b(bz_v), "daily_sales": max(0.0, _f(ds_v)),
                "sales_30d_qty": max(0, _i(s30_v)), "overseas_available_qty": oa, "public_pool_qty": pp,
                "overseas_in_transit_qty": tr, "local_overseas_qty": lo, "unit_cost_cny": uc_store,
                "stock_value_cny": stock_val, "turnover_days": _f(to_v), "margin_rate": _f(mr_v),
                "is_accrual": _b(acc_v), "stock_alert": _s(al_v, 32, "正常"), "special_tag": _s(tag_v, 48),
                "dispatched_item_id": None, "updated_at": now_utc,
            })
    elif table_name == "clearance_targets":
        for r in rows_iter:
            mt_v, dept_v, bo_v, sp_v, _tr, gt_v, tv_v, cv_v, cs_v, ac_v, asv_v, zs_v = r
            op_name, sup_name, _ = owner_cache.resolve_pair(_s(sp_v, 80), _s(bo_v, 80))
            out.append({
                "month_tag": _s(mt_v, 16), "unit_name": _s(dept_v, 80), "supervisor_name": sup_name,
                "operator_name": op_name, "goods_tier": _s(gt_v, 32, "纯小货"), "target_value_cny": _f(tv_v),
                "consumed_value_cny": _f(cv_v), "clearance_sales_cny": _f(cs_v), "accrual_sku_count": _i(ac_v),
                "accrual_stock_value_cny": _f(asv_v), "zero_sales_accrual_count": _i(zs_v),
            })
    elif table_name == "jiti_trends":
        for r in rows_iter:
            dt_v, sc_v, oa_v, pp_v, sv_v, dc_v, zs_v = r
            bd = _s(dt_v, 12)
            if bd:
                collector.jiti_dates.add(bd)
            out.append({
                "biz_date": bd, "sku_count": _i(sc_v), "overseas_avail_qty": _i(oa_v),
                "public_pool_qty": _i(pp_v), "stock_value_cny": _f(sv_v),
                "daily_consumed_cny": _f(dc_v), "zero_sales_count": _i(zs_v),
            })
    elif table_name == "shop_listing":
        for r in rows_iter:
            (
                sh_v, ct_v, pl_v, gt_v, wh_v, dept_v, bo_v, sp_v, _tr, st_v, is3_v, isvn_v,
                od_v, lq_v, tl_v, el_v, hl_v, n90_v, wt_v, wa_v, u7_v, z7_v,
            ) = r
            sh, pl, ct, sp_raw = _s(sh_v, 120), _s(pl_v, 24, "Shopee"), _s(ct_v, 16), _s(sp_v, 80)
            op_name, sup_name, rule = owner_cache.resolve_pair(sp_raw, _s(bo_v, 80))
            if sh and rule in {"unmatched", "departed"}:
                collector.listing_anomalies[(sh, sp_raw or "未分配")] = (pl, ct, rule)
            out.append({
                "shop_name": sh, "country": ct, "platform": pl, "goods_tier": _s(gt_v, 32, "纯小货"),
                "warehouse_type": _s(wh_v, 24, "海外仓"), "unit_name": _s(dept_v, 80), "supervisor_name": sup_name,
                "operator_name": op_name, "shop_status": _s(st_v, 24, "开启"), "is_3pf": _b(is3_v),
                "is_vn3pf": _b(isvn_v), "open_days": _i(od_v, 180), "listing_quota": _i(lq_v, 1000),
                "total_listings": _i(tl_v), "effective_listings": _i(el_v), "hot_listings": _i(hl_v),
                "new_listings_90d": _i(n90_v), "weekly_listing_target": _i(wt_v, 30),
                "weekly_listing_actual": _i(wa_v), "utilization_7d_pct": _f(u7_v),
                "is_zero_order_7d": _b(z7_v), "updated_at": now_utc,
            })
    elif table_name == "upstream_batches":
        for r in rows_iter:
            sk_v, sc_v, cat_v, sn_v, st_v, cr_v, sch_v, rcn_v, det_v, ls_v = r
            out.append({
                "source_key": _s(sk_v, 64), "source_code": _s(sc_v, 16), "category": _s(cat_v, 24, "warehouse"),
                "source_name": _s(sn_v, 140), "status": _s(st_v, 32, "ready"), "critical_for_release": _b(cr_v),
                "schedule_note": _s(sch_v, 64), "row_count_note": _s(rcn_v, 80), "detail": _s(det_v, 255),
                "last_sync_at": _parse_iso_to_utc_naive(ls_v, now_utc),
            })

    db_tbl = BUNDLE_TO_DB_TABLE[table_name]
    collector.table_counts[db_tbl] = collector.table_counts.get(db_tbl, 0) + len(out)
    return out


def refresh_erp_shop_anomalies(db: Session, collector: SyncCollector, now_utc: datetime) -> int:
    """增量刷新 erp_shop_anomalies（§4.5.6 步骤 5），不动 resolved 及非 [hermes_sync] 行。"""
    cutoff_30d = ""
    if collector.shipment_dates:
        cutoff_30d = (date.fromisoformat(max(collector.shipment_dates)) - timedelta(days=29)).isoformat()

    sku_cnt_by_shop: dict[str, int] = defaultdict(int)
    for (shop_name, _sku), max_d in collector.active_sku_max_date.items():
        if not cutoff_30d or max_d >= cutoff_30d:
            sku_cnt_by_shop[shop_name] += 1

    merged: dict[tuple[str, str], tuple[str, str, str]] = {}
    for key, (plat, ctry, max_d, rule) in collector.ship_anomalies.items():
        if not cutoff_30d or max_d >= cutoff_30d:
            merged[key] = (plat, ctry, rule)
    for key, (plat, ctry, rule) in collector.listing_anomalies.items():
        merged.setdefault(key, (plat, ctry, rule))

    existing_rows = list(db.scalars(select(ErpShopAnomaly)))
    by_key: dict[tuple[str, str], list[ErpShopAnomaly]] = defaultdict(list)
    for row in existing_rows:
        by_key[(row.shop_name, row.erp_salesperson)].append(row)

    active_keys = set(merged.keys())
    stale_ids = [
        row.id for row in existing_rows
        if row.status == "open"
        and (row.note or "").startswith(_HERMES_ANOMALY_PREFIX)
        and (row.shop_name, row.erp_salesperson) not in active_keys
    ]
    if stale_ids:
        db.execute(delete(ErpShopAnomaly).where(ErpShopAnomaly.id.in_(stale_ids)))

    for (shop_name, sp_raw), (plat, ctry, rule) in merged.items():
        anomaly_type = "departed" if rule == "departed" else "unmatched"
        sku_cnt = int(sku_cnt_by_shop.get(shop_name, 0))
        note = (
            f"{_HERMES_ANOMALY_PREFIX} 销售员已离职或非在职，请指派接手人"
            if anomaly_type == "departed"
            else f"{_HERMES_ANOMALY_PREFIX} 未匹配到在职花名册，请补充别名或指派接手人"
        )
        matched_rows = by_key.get((shop_name, sp_raw), [])
        if any(r.status != "open" for r in matched_rows):
            continue
        sync_open = next(
            (r for r in matched_rows if r.status == "open" and (r.note or "").startswith(_HERMES_ANOMALY_PREFIX)),
            None,
        )
        if sync_open is not None:
            sync_open.platform, sync_open.country = plat, ctry
            sync_open.anomaly_type, sync_open.active_sku_count = anomaly_type, sku_cnt
            sync_open.note, sync_open.detected_at = note[:255], now_utc
        elif not matched_rows:
            db.add(
                ErpShopAnomaly(
                    shop_name=shop_name[:120], platform=plat[:32], country=ctry[:16],
                    erp_salesperson=sp_raw[:80], anomaly_type=anomaly_type, active_sku_count=sku_cnt,
                    status="open", note=note[:255], detected_at=now_utc,
                )
            )

    db.flush()
    return len(db.scalars(select(ErpShopAnomaly.id).where(ErpShopAnomaly.status == "open")).all())


def backfill_dispatched_item_ids(db: Session) -> dict[str, int]:
    """按 §4.5.6 步骤 6 回填 sku_pallet_records 与 loss_order_details 的 dispatched_item_id。"""
    sku_items = list(
        db.execute(
            select(WorkItem.id, WorkItem.sku, WorkItem.country)
            .where(
                WorkItem.status.notin_(_CLOSED_WORK_ITEM_STATUSES),
                WorkItem.source_category.in_(("pallet_accrual", "inventory_alert", "clearance_lag")),
                WorkItem.sku != "",
            )
            .order_by(WorkItem.id.desc())
        ).all()
    )
    sku_map: dict[tuple[str, str], int] = {}
    for wid, sku, ctry in sku_items:
        sku_map.setdefault((str(sku), str(ctry or "")), int(wid))

    sku_updated = 0
    for (sku, ctry), wid in sku_map.items():
        stmt = update(SkuPalletRecord).where(SkuPalletRecord.sku == sku)
        if ctry:
            stmt = stmt.where(SkuPalletRecord.country == ctry)
        sku_updated += int(db.execute(stmt.values(dispatched_item_id=wid)).rowcount or 0)

    loss_items = list(
        db.execute(
            select(WorkItem.id, WorkItem.shop_name, WorkItem.sku)
            .where(
                WorkItem.status.notin_(_CLOSED_WORK_ITEM_STATUSES),
                WorkItem.source_category == "loss_order",
                WorkItem.shop_name != "",
                WorkItem.sku != "",
            )
            .order_by(WorkItem.id.desc())
        ).all()
    )
    loss_map: dict[tuple[str, str], int] = {}
    for wid, shop_name, sku in loss_items:
        loss_map.setdefault((str(shop_name), str(sku)), int(wid))

    loss_updated = 0
    for (shop_name, sku), wid in loss_map.items():
        res = db.execute(
            update(LossOrderDetail)
            .where(LossOrderDetail.shop_name == shop_name, LossOrderDetail.sku == sku)
            .values(dispatched_item_id=wid)
        )
        loss_updated += int(res.rowcount or 0)

    return {"sku_pallet_records": sku_updated, "loss_order_details": loss_updated}
