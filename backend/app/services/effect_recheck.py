"""P2-03 新来源待办次日自动回验引擎（§5.31）。

覆盖 5 类来源（pallet_accrual / reprice_failed[A6+S2] / unshipped_loss[S3] /
inventory_alert[含 sku_panel] / 既有来源）；严格执行同日防误判护栏，月度计提唯一调用
provisioning.py，非破坏性（严禁改 status/assignee/title/用户表），首次离开 pending_check 追加一条事件。
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import SessionLocal, init_db
from ..models import (
    ClearanceTargetProgress, JitiDailyTrend, LossOrderDetail, ShipmentDailyMetric,
    ShopListingMetric, SkuPalletRecord, SystemSetting, WorkItem,
)
from .dashboard_losses import latest_f01_date, order_loss_totals
from .effect_evidence import (
    bj_date as _bj_date, has_verified_effect as has_verified_effect, pending_effect_items,
    record_effect, task_metrics, valid_day,
)
from .hermes_automation_hub import get_shipped_loss_snapshot
from .provisioning import compute_sku_provision_for_record
from .real_data_ingestor import (
    _date8_to_iso, _shift_sort_priority, get_big_goods_exec_snapshot,
    get_unshipped_snapshot, select_unshipped_shift, strip_bracket_suffix,
)

_WAREHOUSE_SYNC_KEY = "warehouse_sync_status"
_CNY_RE = re.compile(r"([-+]?)\s*[¥￥]\s*([-+]?\d[\d,]*(?:\.\d+)?)")
_DAYS_RE, _PCT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*天"), re.compile(r"([-+]?\d[\d,]*(?:\.\d+)?)\s*%")
_COUNT_RE, _NUM_RE = re.compile(r"(\d[\d,]*)\s*(?:单|条|件)"), re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
_COUNTRY_ALIASES = (
    {"ph", "菲律宾"}, {"th", "泰国"}, {"my", "马来西亚"},
    {"vn", "越南"}, {"br", "巴西"}, {"id", "印尼", "印度尼西亚"}, {"sg", "新加坡"},
)
EvalResult = tuple[str, str, str, str, str]  # (kind, business_day, status, current_value, summary)
_NO_DATA: EvalResult = ("skip_no_data", "", "", "", "")
_SAME_DAY: EvalResult = ("skip_same_day", "", "", "", "")


def _d10(val: Any) -> str:
    s = str(val or "").strip()[:10]
    return s if valid_day(s) else ""


def _fmt(val: float, digits: int = 2) -> str:
    s = f"{float(val):,.{digits}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def _country_match(a: str, b: str) -> bool:
    la, lb = (a or "").strip().lower(), (b or "").strip().lower()
    return bool(la and lb and (la == lb or any(la in g and lb in g for g in _COUNTRY_ALIASES)))


def _fopt(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val) if isinstance(val, (int, float)) else float(str(val).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _first_f(*vals: Any) -> float | None:
    return next((f for v in vals if (f := _fopt(v)) is not None), None)


def _parse_cny(text: str) -> float | None:
    m = _CNY_RE.search(text or "")
    num = _fopt(m.group(2)) if m else None
    return None if num is None else (-abs(num) if (m.group(1) == "-" or num < 0) else num)


def _parse_rx(rx: re.Pattern[str], text: str) -> float | None:
    m = rx.search(text or "")
    return _fopt(m.group(1) if rx.groups else m.group(0)) if m else None


def _compare(cur: float, base: float | None, *, higher_better: bool = False, tol: float = 0.01) -> str:
    if base is None:
        return "unchanged"
    if base <= 0.0:
        return ("improved" if cur > 0.0 else "unchanged") if higher_better else ("unchanged" if cur <= 0.0 else "worsened")
    if not higher_better and cur <= 0.0:
        return "improved"
    r = (cur - base) / base
    if higher_better:
        return "improved" if r > tol else ("worsened" if r < -tol else "unchanged")
    return "improved" if r < -tol else ("worsened" if r > tol else "unchanged")


def _load_meta(wi: WorkItem) -> tuple[dict[str, Any], str]:
    metrics = task_metrics(wi)
    extra = metrics.get("extra") if isinstance(metrics.get("extra"), dict) else {}
    rk = str(metrics.get("ref_key") or "").strip()
    if not rk and (wi.business_key or "").startswith("snap:"):
        rk = wi.business_key[5:].strip()
    return extra, rk


def _turnover(rec: SkuPalletRecord, onhand: int | None = None) -> float | None:
    if rec.turnover_days and rec.turnover_days > 0:
        return round(float(rec.turnover_days), 1)
    qty = onhand if onhand is not None else max(0, int(rec.overseas_available_qty or 0)) + max(0, int(rec.public_pool_qty or 0)) + max(0, int(rec.local_overseas_qty or 0))
    return round(qty / float(rec.daily_sales), 1) if (rec.daily_sales and rec.daily_sales > 0 and qty > 0) else None


def _guard(latest_date: str, created_bj: str, force: bool) -> EvalResult | None:
    return _NO_DATA if not latest_date else (_SAME_DAY if (not force and created_bj and latest_date <= created_bj) else None)


@dataclass
class _RecheckCtx:
    db: Session
    pallet_count: int = 0
    pallet_date: str = ""
    ship_date: str = ""
    loss_date: str = ""
    listing_date: str = ""
    clearance_date: str = ""
    _snaps: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)

    @classmethod
    def build(cls, db: Session) -> _RecheckCtx:
        ctx, wh = cls(db=db), {}
        st = db.get(SystemSetting, _WAREHOUSE_SYNC_KEY)
        try:
            p = json.loads(st.value_json) if (st and st.value_json) else {}
            wh = p if isinstance(p, dict) and p.get("mode") == "warehouse" else {}
        except Exception:
            wh = {}
        cov = wh.get("coverage") if isinstance(wh.get("coverage"), dict) else {}
        wh_as_of = _d10(wh.get("data_as_of")) or _d10(wh.get("extracted_at"))
        ctx.pallet_count = int(db.scalar(select(func.count(SkuPalletRecord.id))) or 0)
        if ctx.pallet_count > 0:
            ctx.pallet_date = _d10(cov.get("pallet_snapshot_date")) or wh_as_of or _bj_date(db.scalar(select(func.max(SkuPalletRecord.updated_at))))
        ctx.ship_date = _d10(db.scalar(select(func.max(ShipmentDailyMetric.biz_date))))
        ctx.loss_date = _d10(latest_f01_date(db))
        if db.scalar(select(func.count(ShopListingMetric.id))) or 0:
            ctx.listing_date = wh_as_of or _bj_date(db.scalar(select(func.max(ShopListingMetric.updated_at))))
        if db.scalar(select(func.count(ClearanceTargetProgress.id))) or 0:
            ctx.clearance_date = wh_as_of or _d10(db.scalar(select(func.max(JitiDailyTrend.biz_date)))) or ctx.ship_date or ctx.pallet_date
        return ctx

    def snap(self, key: str) -> dict[str, Any]:
        if key not in self._snaps:
            self._snaps[key] = {"a6": get_shipped_loss_snapshot, "s2": get_big_goods_exec_snapshot, "s3": get_unshipped_snapshot}[key]()
        return self._snaps[key]

    def find_pallet(self, sku: str, country: str, shop: str = "", *, prefer_os: bool = False) -> SkuPalletRecord | None:
        rows = list(self.db.scalars(select(SkuPalletRecord).where(SkuPalletRecord.sku == sku).order_by(SkuPalletRecord.updated_at.desc(), SkuPalletRecord.id.desc()))) if sku else []
        if country:
            rows = [r for r in rows if _country_match(r.country, country)]
        if not rows:
            return None
        if shop and (by_shop := [r for r in rows if r.shop_name == shop]):
            rows = by_shop
        return next((r for r in rows if r.warehouse_type == "海外仓"), rows[0]) if prefer_os else rows[0]


def _eval_pallet_accrual(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    if ctx.pallet_count <= 0:
        return _NO_DATA
    if g := _guard(ctx.pallet_date, created_bj, force):
        return g
    if not wi.sku:
        op = str(extra.get("operator_name") or (rk.split(":", 2)[2] if rk.startswith("pallet_op:") and rk.count(":") >= 2 else "")).strip()
        sup = str(extra.get("supervisor_name") or (rk.split(":", 2)[2] if rk.startswith("pallet_team:") and rk.count(":") >= 2 else "")).strip()
        if not op and not sup:
            return _NO_DATA
        q = select(SkuPalletRecord).where(SkuPalletRecord.operator_name == op if op else SkuPalletRecord.supervisor_name == sup)
        total = round(sum(compute_sku_provision_for_record(r).prov_amount_cny for r in ctx.db.scalars(q)), 2)
        base = _first_f(extra.get("prov_amount_cny"), _parse_cny(wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
        cur_txt = f"月度计提 ¥{_fmt(total)}"
        if total <= 0:
            return ("evaluated", ctx.pallet_date, "improved", cur_txt, f"最新货盘({ctx.pallet_date})月度计提已清零")
        return ("evaluated", ctx.pallet_date, _compare(total, base), cur_txt, f"最新货盘({ctx.pallet_date}){cur_txt}" + (f"（基线 ¥{_fmt(base)}）" if base is not None else ""))

    rec = ctx.find_pallet(wi.sku, wi.country, wi.shop_name, prefer_os=True)
    if rec is None:
        return ("evaluated", ctx.pallet_date, "improved", "月度计提 ¥0 / 已退出货盘", f"最新货盘({ctx.pallet_date})已无该 SKU 记录，月度计提已清零")
    prov = compute_sku_provision_for_record(rec)
    is_pre = ("准计提" in (wi.baseline_metric_label or "")) or ("准计提" in (wi.title or "")) or (extra.get("projected_prov_amount_cny") is not None)
    cur_prov = prov.prov_amount_cny if (not is_pre or prov.prov_eligible) else prov.prov_pre_amount_cny
    to_val = _turnover(rec, prov.overseas_onhand_qty)
    to_txt = f"{_fmt(to_val, 1)}天" if to_val is not None else "—"
    cur_txt = f"月度计提 ¥{_fmt(cur_prov)} / 周转 {to_txt}"
    if cur_prov <= 0.0:
        return ("evaluated", ctx.pallet_date, "improved", cur_txt, f"最新货盘({ctx.pallet_date})月度计提已清零/退出计提（周转 {to_txt}）")
    base = _first_f(extra.get("projected_prov_amount_cny") if is_pre else extra.get("prov_amount_cny"), _parse_cny(wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
    if base is None:
        return ("evaluated", ctx.pallet_date, "unchanged", cur_txt, f"最新货盘({ctx.pallet_date})月度计提 ¥{_fmt(cur_prov)}（无基线金额）")
    verdict = _compare(cur_prov, base, tol=0.01)
    pct = abs(cur_prov - base) / base * 100.0 if base > 0 else 0.0
    verb = f"降至 ¥{_fmt(cur_prov)}（降幅 {pct:.1f}%）" if verdict == "improved" else (f"升至 ¥{_fmt(cur_prov)}（升幅 {pct:.1f}%）" if verdict == "worsened" else f"持平于 ¥{_fmt(cur_prov)}")
    return ("evaluated", ctx.pallet_date, verdict, cur_txt, f"月度计提由 ¥{_fmt(base)} {verb}，周转 {to_txt}")


def _eval_reprice_a6(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    snap = ctx.snap("a6")
    meta, payload = snap.get("source_meta") or {}, snap.get("payload") or {}
    latest_date, by_date = _d10(payload.get("latest_date") or meta.get("data_as_of")), payload.get("by_date") or {}
    if meta.get("status") in {"missing", "error"} or not latest_date or latest_date not in by_date:
        return _NO_DATA
    if g := _guard(latest_date, created_bj, force):
        return g
    shop, sku = (wi.shop_name or str(extra.get("shop_name") or "")).strip(), (wi.sku or str(extra.get("sku") or "")).strip()
    if rk.startswith("shipped_reprice:") and (not shop or not sku) and len(p := rk.split(":", 3)) >= 4:
        shop, sku = shop or p[2].strip(), sku or p[3].strip()
    if not sku and not shop:
        return _NO_DATA
    report = by_date[latest_date]
    failed = (report.get("items") or {}).get("failed")
    expected = (report.get("workbook_summary") or {}).get("failed_manual_count") or 0
    if not isinstance(failed, list) or len(failed) < expected:
        return _NO_DATA
    matched = [r for r in failed if (not sku or str(r.get("sku") or "").strip().lower() == sku.lower()) and (not shop or str(r.get("shop_name") or "").strip().lower() == shop.lower())]
    if not matched:
        return ("evaluated", latest_date, "improved", f"{latest_date} 已无锁价失败", f"最新已发货日更({latest_date})已无锁价失败")
    cur_loss = sum(abs(_first_f(r.get("recalc_profit_cny"), r.get("orig_profit_cny")) or 0.0) for r in matched)
    cur_orders = sum(int(r.get("order_cnt") or 0) for r in matched)
    base_raw = _first_f(extra.get("recalc_profit_cny"), extra.get("orig_profit_cny"), _parse_cny(wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
    base_loss = abs(base_raw) if base_raw is not None else None
    cur_txt = f"-¥{_fmt(cur_loss)} / {cur_orders}单" if cur_orders > 0 else f"亏损 ¥{_fmt(cur_loss)}"
    note = f"（基线亏损 ¥{_fmt(base_loss)}）" if base_loss is not None else ""
    return ("evaluated", latest_date, _compare(cur_loss, base_loss), cur_txt, f"最新已发货日更({latest_date})仍锁价失败，重算亏损 ¥{_fmt(cur_loss)}{note}")


def _eval_reprice_s2(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    snap = ctx.snap("s2")
    meta, payload = snap.get("source_meta") or {}, snap.get("payload") or {}
    latest_date = _d10(payload.get("data_as_of") or meta.get("data_as_of") or _date8_to_iso(str(payload.get("batch_date") or "")))
    if meta.get("status") in {"missing", "error"} or not latest_date:
        return _NO_DATA
    if g := _guard(latest_date, created_bj, force):
        return g
    parts = rk.split(":") if rk.startswith("bg:") else []
    sku = (wi.sku or (parts[2] if len(parts) >= 3 else "")).strip()
    country = (wi.country or str(extra.get("site") or "") or (parts[3] if len(parts) >= 4 else "")).strip()
    if not sku:
        return _NO_DATA
    cur_cnt = sum(
        1 for r in (payload.get("exception_rows") or [])
        if str(r.get("sku") or "").strip().lower() == sku.lower() and r.get("status") in {"failed", "not_entered", "unknown"}
        and (not country or _country_match(str(r.get("site") or r.get("country") or ""), country))
    )
    if cur_cnt == 0:
        for ss in (payload.get("sku_summary") or {}).values():
            if isinstance(ss, dict) and str(ss.get("sku") or "").strip().lower() == sku.lower() and (not country or _country_match(str(ss.get("site") or ss.get("country") or ""), country)):
                cur_cnt += int(ss.get("failed_links") or 0) + int(ss.get("not_entered_links") or 0)
    if cur_cnt <= 0:
        return ("evaluated", latest_date, "improved", f"{latest_date} 失败清零", f"最新大货竹亭回执({latest_date})失败/未入库已清零")
    base_cnt = float(int(extra.get("failed_links") or 0) + int(extra.get("not_entered_links") or 0)) if ("failed_links" in extra or "not_entered_links" in extra) else _first_f(_parse_rx(_COUNT_RE, wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
    note = f"（基线 {int(base_cnt)} 条）" if base_cnt is not None else ""
    return ("evaluated", latest_date, _compare(float(cur_cnt), base_cnt), f"失败/未入库 {cur_cnt} 条", f"最新大货回执({latest_date})仍余 {cur_cnt} 条异常{note}")


def _eval_reprice_failed(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    if rk.startswith("shipped_reprice:"):
        return _eval_reprice_a6(ctx, wi, extra, rk, created_bj, force)
    if rk.startswith("bg:"):
        return _eval_reprice_s2(ctx, wi, extra, rk, created_bj, force)
    r_s2 = _eval_reprice_s2(ctx, wi, extra, rk, created_bj, force)
    if r_s2[0] == "evaluated":
        return r_s2
    r_a6 = _eval_reprice_a6(ctx, wi, extra, rk, created_bj, force)
    return r_a6 if r_a6[0] == "evaluated" else (_SAME_DAY if "skip_same_day" in (r_s2[0], r_a6[0]) else _NO_DATA)


def _eval_unshipped_loss(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    snap = ctx.snap("s3")
    meta, latest = snap.get("source_meta") or {}, select_unshipped_shift(snap)
    latest_day = _d10(latest.get("run_day")) if latest else ""
    if meta.get("status") in {"missing", "error"} or not latest or not latest_day:
        return _NO_DATA
    skey, slabel = str(latest.get("shift_key") or ""), str(latest.get("shift_label") or latest.get("shift_key") or "")
    item_shift = str(extra.get("shift_key") or extra.get("shift") or "").strip()
    item_prio = _shift_sort_priority(item_shift, item_shift) if item_shift else 0
    is_newer = (not created_bj) or (latest_day > created_bj) or (latest_day == created_bj and item_prio > 0 and _shift_sort_priority(skey, slabel) > item_prio)
    if not force and not is_newer:
        return _SAME_DAY
    base = _first_f(extra.get("pending_orders"), _parse_rx(_COUNT_RE, wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
    if not (rk.startswith("unshipped:exc:") or extra.get("kind") == "exception"):
        parts = rk.split(":", 3) if rk.startswith("unshipped:void:") else []
        shop = (wi.shop_name or str(extra.get("shop_name") or "") or (parts[3] if len(parts) >= 4 else "")).strip()
        if not shop:
            return _NO_DATA
        cur, prefix = sum(int(r.get("pending_orders") or 0) for r in (latest.get("void_shops") or []) if str(r.get("shop_name") or "").strip() == shop), "重亏待作废"
    else:
        parts = rk.split(":", 4) if rk.startswith("unshipped:exc:") else []
        owner = strip_bracket_suffix(str(extra.get("owner_name") or (parts[3] if len(parts) >= 4 else "") or wi.original_assignee_name))
        ptype = str(extra.get("problem_type") or (parts[4] if len(parts) >= 5 else "")).strip()
        if not owner and not ptype:
            return _NO_DATA
        cur = sum(int(r.get("pending_orders") or 0) for r in (latest.get("exception_owners") or []) if (not owner or strip_bracket_suffix(str(r.get("owner_name") or "")) == owner) and (not ptype or str(r.get("problem_type") or "").strip() == ptype))
        prefix = "异常积压"
    if cur <= 0:
        return ("evaluated", latest_day, "improved", f"{latest_day} {slabel} 已清零", f"最新班次({latest_day} {slabel})已清零")
    note = f"（基线 {int(base)} 单）" if base is not None else ""
    return ("evaluated", latest_day, _compare(float(cur), base), f"{cur} 单", f"最新班次({latest_day} {slabel}){prefix} {cur} 单{note}")


def _eval_inventory_alert(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    if ctx.pallet_count <= 0 or not wi.sku:
        return _NO_DATA
    if g := _guard(ctx.pallet_date, created_bj, force):
        return g
    rec = ctx.find_pallet(wi.sku, wi.country, wi.shop_name)
    is_stockout = ("可发" in (wi.baseline_metric_label or "")) or ("断货" in (wi.title or ""))
    if rec is None:
        return (("evaluated", ctx.pallet_date, "unchanged", "海外仓可发 0 件", f"最新货盘({ctx.pallet_date})仍无在库库存") if is_stockout else ("evaluated", ctx.pallet_date, "improved", "在库货值 ¥0（已清空）", f"最新货盘({ctx.pallet_date})该 SKU 库存已清零"))
    sval, to_val = round(float(rec.stock_value_cny or 0.0), 2), _turnover(rec)
    to_txt = f"{_fmt(to_val, 1)}天" if to_val is not None else "—"
    if is_stockout:
        qty = int(rec.overseas_available_qty or 0)
        base_q = _first_f(_parse_rx(_COUNT_RE, wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
        return ("evaluated", ctx.pallet_date, _compare(float(qty), base_q, higher_better=True), f"{qty} 件", f"海外仓可发当前 {qty} 件（货值 ¥{_fmt(sval)}）")
    if rk.startswith("sku_panel:") or ("周转" in (wi.baseline_metric_label or "")):
        base_to = _first_f(extra.get("latestTurnover"), _parse_rx(_DAYS_RE, wi.baseline_metric_value))
        if base_to is not None and to_val is not None:
            return ("evaluated", ctx.pallet_date, _compare(to_val, base_to), f"周转 {to_txt} / 货值 ¥{_fmt(sval)}", f"在库周转由 {_fmt(base_to, 1)}天 变为 {to_txt}（货值 ¥{_fmt(sval)}）")
    base_val = _first_f(extra.get("latestVal"), _parse_cny(wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
    cur_txt = f"货值 ¥{_fmt(sval)} / 周转 {to_txt}"
    if sval <= 0:
        return ("evaluated", ctx.pallet_date, "improved", cur_txt, f"最新货盘({ctx.pallet_date})在库货值已清零")
    note = f"（基线 ¥{_fmt(base_val)}）" if base_val is not None else ""
    return ("evaluated", ctx.pallet_date, _compare(sval, base_val), cur_txt, f"最新货盘({ctx.pallet_date})在库货值 ¥{_fmt(sval)}{note}，周转 {to_txt}")


def _eval_legacy(ctx: _RecheckCtx, wi: WorkItem, extra: dict[str, Any], rk: str, created_bj: str, force: bool) -> EvalResult:
    scat = wi.source_category or ""
    if scat == "loss_order" and (wi.shop_name or wi.sku):
        if g := _guard(ctx.loss_date, created_bj, force):
            return g
        q = select(LossOrderDetail).where(LossOrderDetail.scope_profile == "F01", LossOrderDetail.biz_date == ctx.loss_date)
        if wi.shop_name:
            q = q.where(LossOrderDetail.shop_name == wi.shop_name)
        if wi.sku:
            q = q.where(LossOrderDetail.sku == wi.sku)
        orders, cur_loss = order_loss_totals(ctx.db, q, negative_only=True)
        if not orders:
            return ("evaluated", ctx.loss_date, "improved", f"{ctx.loss_date} 无新增亏损单", f"最新发货日({ctx.loss_date})同店同 SKU 已无新增亏损单")
        base_raw = _first_f(_parse_cny(wi.baseline_metric_value), _parse_rx(_NUM_RE, wi.baseline_metric_value))
        return ("evaluated", ctx.loss_date, _compare(cur_loss, abs(base_raw) if base_raw is not None else None), f"-¥{_fmt(cur_loss)}（{orders}单）", f"最新发货日({ctx.loss_date})仍亏损 ¥{_fmt(cur_loss)}（{orders}单）")
    if scat == "clearance_lag":
        if wi.sku:
            return _eval_inventory_alert(ctx, wi, extra, rk, created_bj, force)
        if g := _guard(ctx.clearance_date, created_bj, force):
            return g
        rows = list(ctx.db.scalars(select(ClearanceTargetProgress).where(ClearanceTargetProgress.operator_name == wi.original_assignee_name))) if wi.original_assignee_name else []
        tgt, cons = sum(float(r.target_value_cny or 0.0) for r in rows), sum(float(r.consumed_value_cny or 0.0) for r in rows)
        if tgt <= 0:
            return _NO_DATA
        cur_pct = round(cons / tgt * 100.0, 1)
        return ("evaluated", ctx.clearance_date, _compare(cur_pct, _parse_rx(_PCT_RE, wi.baseline_metric_value), higher_better=True), f"{cur_pct:.1f}%", f"最新清仓进度 {cur_pct:.1f}%（累计消耗 ¥{_fmt(cons)}）")
    if scat == "shop_listing" and wi.shop_name:
        if g := _guard(ctx.listing_date, created_bj, force):
            return g
        rec = ctx.db.scalar(select(ShopListingMetric).where(ShopListingMetric.shop_name == wi.shop_name))
        if rec is None:
            return _NO_DATA
        if "空转" in (wi.title or "") or "0 单" in (wi.baseline_metric_value or ""):
            return ("evaluated", ctx.listing_date, "improved", "近7天已破零出单", f"店铺 {wi.shop_name} 近 7 天已恢复出单") if not rec.is_zero_order_7d else ("evaluated", ctx.listing_date, "unchanged", "近7天仍为 0 单", f"店铺 {wi.shop_name} 近 7 天仍无出单")
        cur_pct = round(rec.weekly_listing_actual / max(1, rec.weekly_listing_target) * 100.0, 1)
        return ("evaluated", ctx.listing_date, _compare(cur_pct, _parse_rx(_PCT_RE, wi.baseline_metric_value), higher_better=True), f"周刊登率 {cur_pct:.1f}%", f"店铺 {wi.shop_name} 最新周刊登达成率 {cur_pct:.1f}%")
    if scat == "risk_alert" and wi.shop_name:
        if g := _guard(ctx.ship_date, created_bj, force):
            return g
        rows = list(ctx.db.scalars(select(ShipmentDailyMetric).where(ShipmentDailyMetric.biz_date == ctx.ship_date, ShipmentDailyMetric.shop_name == wi.shop_name)))
        if not rows:
            return _NO_DATA
        rev, gp = sum(float(r.revenue_cny or 0.0) for r in rows), sum(float(r.gross_profit_cny or 0.0) for r in rows)
        if (base_cny := _parse_cny(wi.baseline_metric_value)) is not None:
            v = "improved" if gp > base_cny * (0.99 if base_cny < 0 else 1.01) else ("worsened" if gp < base_cny * (1.01 if base_cny < 0 else 0.99) else "unchanged")
            return ("evaluated", ctx.ship_date, v, f"毛利 ¥{_fmt(gp)}", f"最新发货日({ctx.ship_date})店铺毛利 ¥{_fmt(gp)}")
        if (base_pct := _parse_rx(_PCT_RE, wi.baseline_metric_value)) is not None and rev > 0:
            lbl = wi.baseline_metric_label or ""
            if "广告" in lbl or "营销" in lbl:
                cur_p, name, hb = round(sum(float(r.marketing_fee_cny or 0.0) for r in rows) / rev * 100.0, 2), "营销费率", False
            elif "退款" in lbl:
                cur_p, name, hb = round(sum(float(r.refund_cny or 0.0) for r in rows) / rev * 100.0, 2), "退款率", False
            else:
                cur_p, name, hb = round(gp / rev * 100.0, 2), "毛利率", True
            return ("evaluated", ctx.ship_date, _compare(cur_p, base_pct, higher_better=hb), f"{cur_p:.2f}%", f"最新{name} {cur_p:.2f}%（基线 {base_pct:.2f}%）")
    return _NO_DATA


_EVALUATORS: dict[str, Callable[..., EvalResult]] = {
    "pallet_accrual": _eval_pallet_accrual, "reprice_failed": _eval_reprice_failed,
    "unshipped_loss": _eval_unshipped_loss, "inventory_alert": _eval_inventory_alert,
    "loss_order": _eval_legacy, "risk_alert": _eval_legacy, "clearance_lag": _eval_legacy, "shop_listing": _eval_legacy,
}


def recheck_pending_work_items(db: Session, *, force: bool = False, actor_name: str = "系统自动回验") -> dict[str, Any]:
    """扫描待回验待办并与最新真数快照对比，非破坏性回填效果字段与首次回验事件（§5.31）。"""
    items = pending_effect_items(db, force)
    summary: dict[str, int] = {"checked": len(items), "updated": 0, "improved": 0, "unchanged": 0, "worsened": 0, "skipped_same_day": 0, "skipped_no_data": 0}
    if not items:
        return summary
    ctx, actor_clean = _RecheckCtx.build(db), (actor_name or "系统自动回验").strip()[:80]
    for wi in items:
        extra, rk = _load_meta(wi)
        fn = _EVALUATORS.get((wi.source_category or "").strip())
        verified_day = _bj_date(wi.resolved_at) if wi.status == "verified" else ""
        cutoff = verified_day or _bj_date(wi.created_at)
        kind, day, new_st, new_cur, new_sum = fn(ctx, wi, extra, rk, cutoff, force) if fn else _NO_DATA
        # 同班次补查和 force 仅能放宽建单观察，验收后必须取得下一业务日的数据。
        if kind == "skip_same_day" or (kind == "evaluated" and verified_day and day <= verified_day):
            summary["skipped_same_day"] += 1
            continue
        if kind != "evaluated" or new_st not in {"improved", "unchanged", "worsened"}:
            summary["skipped_no_data"] += 1
            continue
        summary[new_st] += 1
        if record_effect(db, wi, actor_clean, day, new_st, new_cur, new_sum):
            summary["updated"] += 1
    if summary["updated"] > 0:
        db.flush()
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P2-03 新来源待办次日自动回验引擎")
    ap.add_argument("--force", action="store_true", help="允许同日观察并复核持平或恶化项，验收后仍需次日数据")
    init_db()
    with SessionLocal() as db:
        summary = recheck_pending_work_items(db, force=bool(ap.parse_args(argv).force), actor_name="系统自动回验(CLI)")
        if summary["updated"] > 0:
            db.commit()
        print(json.dumps({"ok": True, **summary}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
