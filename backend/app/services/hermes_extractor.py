"""M5 Stage 1 数仓抽取 CLI：读取 Hermes 只读目录，聚合 10 张表并流式写出 hermes_bundle.v1。

抽取流程与约束见 docs/ARCHITECTURE.md §4.4：
- 仅标准库 + 可选 python_calamine / openpyxl + 可选 psycopg（--with-pg 时延迟 import）
- 严禁 import models / database / fastapi / sqlalchemy
- 语法兼容 Python >= 3.10，可直接打包到 Hermes /tmp 只读执行
- bundle manifest 仅含文件 basename，严禁写入绝对路径、IP 或 DSN
"""
from __future__ import annotations

import argparse
import calendar
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, BinaryIO, Mapping, Sequence

from .hermes_bundle_schema import EXTRACTOR_VERSION, SCHEMA_VERSION, TABLE_NAMES, sum_core_metrics, write_bundle
from .hermes_extract_sources import (
    build_p04_pallet_rows,
    build_upstream_batches,
    extract_clearance_targets,
    extract_jiti_trends,
    extract_shop_listing,
    fetch_pg_metadata,
    iter_excel_sheet_rows,
    load_p04_raw,
    read_dept_owner_map,
)
from .hermes_formulas import (
    classify_age_bucket,
    classify_exempt_label,
    classify_goods_tier,
    classify_inventory_bucket,
    classify_loss_driver,
    compute_f01_row_metrics,
    normalize_country,
    normalize_platform,
    normalize_salesperson_key,
    normalize_warehouse_type,
    parse_date_any,
    resolve_f01_header_map,
    resolve_header_map,
    safe_float,
    safe_int,
    safe_str,
)

REL_F01_DOWNLOADS_DIR = Path("group1_shop_daily/downloads")
REL_O01_BASES_DIR = Path("_internal/bases")

# O01 读取优先级：主线 -> 精品组 -> 深圳（先到先得去重，§4.5.3）
O01_BASE_SPECS: tuple[tuple[str, str], ...] = (
    ("主线", "主线数据源基础表.xlsx"),
    ("精品组", "精品组数据源-每日追加基础表.xlsx"),
    ("深圳", "深圳团队数据源-每日追加基础表.xlsx"),
)

O01_COLUMN_CANDIDATES: dict[str, tuple[str, ...]] = {
    "biz_date": ("日期", "下单日期", "biz_date"),
    "shop_name": ("店铺名称", "店铺", "shop_name"),
    "country": ("国家", "站点", "country"),
    "order_cnt": ("订单数量", "订单数", "order_cnt"),
    "order_amount_cny": ("总收入(不含运费RMB)", "总收入(RMB)", "订单金额", "总收入"),
    "revised_profit_cny": ("利润", "修正毛利", "revised_profit_cny"),
    "platform": ("平台名称", "所属平台", "平台", "platform"),
    "dept_name": ("部门名称", "部门", "dept_name"),
    "salesperson_raw": ("店铺负责人", "销售员", "salesperson"),
    "warehouse_type": ("数据源", "仓库类型", "履约类型"),
    "biz_owner": ("负责人", "部门负责人", "主管"),
}

_SHIP_MONEY_KEYS: tuple[str, ...] = (
    "revenue_cny", "cost_cny", "platform_fee_cny", "first_leg_fee_cny", "shipping_fee_cny",
    "product_ad_fee_cny", "marketing_fee_cny", "refund_cny", "gross_profit_cny",
    "deadstock_profit_cny", "online_profit_cny",
)
_FIN_MONEY_KEYS: tuple[str, ...] = (
    "revenue_cny", "refund_cny", "platform_fee_cny", "marketing_fee_cny",
    "product_ad_fee_cny", "gross_profit_cny", "deadstock_profit_cny",
)
_LOSS_LINE_ADD_KEYS: tuple[str, ...] = (
    "revenue_cny", "gross_profit_cny", "marketing_fee_cny", "shipping_fee_cny",
    "refund_cny", "cost_cny", "first_leg_fee_cny", "platform_fee_cny",
)

_BJ_TZ = timezone(timedelta(hours=8))
_F01_PREFIX = "send_download_sku_"


def _bj_now_iso() -> str:
    return datetime.now(_BJ_TZ).replace(microsecond=0).isoformat()


def compute_f01_window_start(latest_date_str: str, full_months: int) -> str:
    """最新发货日往前推 N 个完整自然月的 1 日（例：2026-12-13, N=4 → 2026-08-01）。"""
    d = date.fromisoformat(latest_date_str)
    total_months = d.year * 12 + (d.month - 1) - max(1, int(full_months))
    year, month0 = divmod(total_months, 12)
    return f"{year:04d}-{month0 + 1:02d}-01"


def discover_f01_files(hermes_root: Path, f01_full_months: int) -> tuple[list[tuple[str, Path]], list[str]]:
    """发现 F01 下载目录中窗口内的发货全量 Excel（按日期升序）。"""
    dl_dir = hermes_root / REL_F01_DOWNLOADS_DIR
    if not dl_dir.is_dir():
        return [], []
    by_date: dict[str, Path] = {}
    for p in dl_dir.glob(f"{_F01_PREFIX}*.xlsx"):
        if not p.is_file() or p.name.startswith("~$"):
            continue
        dstr = parse_date_any(p.stem[len(_F01_PREFIX) :])
        if dstr and (dstr not in by_date or len(p.name) < len(by_date[dstr].name)):
            by_date[dstr] = p
    if not by_date:
        return [], []
    latest_date = max(by_date.keys())
    window_start = compute_f01_window_start(latest_date, f01_full_months)
    selected = sorted(((d, p) for d, p in by_date.items() if window_start <= d <= latest_date), key=lambda x: x[0])
    return selected, [window_start, latest_date]


def _pick_dominant_dim(candidates: Mapping[tuple[Any, ...], float]) -> tuple[tuple[Any, ...], bool]:
    """同一维度键出现多个销售员/部门时，取收入最大者（并列取字典序最小）。"""
    winner = min(candidates.keys(), key=lambda k: (-candidates[k], k))
    return winner, len({(k[0], k[2]) for k in candidates.keys()}) > 1


def _cell(row: Sequence[Any], idx: int | None) -> Any:
    return row[idx] if (idx is not None and idx < len(row)) else None


def _extract_f01_all(
    f01_files: Sequence[tuple[str, Path]],
    *,
    dept_owner_map: Mapping[str, str],
    core_owners: set[str],
    excluded_platforms: set[str],
    p04_lookup: Mapping[tuple[str, str], Mapping[str, Any]],
    jiti_sku_set: set[str],
    shop_open_days: Mapping[str, int | None],
    sku_days: int,
    loss_days: int,
    prefer_calamine: bool,
    missing_fields: dict[str, list[str]],
    unknown_platform: dict[str, int],
    unknown_country: dict[str, int],
) -> dict[str, Any]:
    """单遍流式读取 F01 窗口内所有发货 Excel，生成 4 张表、官方对账快照与跨源统计。"""
    all_dates = [d for d, _ in f01_files]
    sku_cutoff = set(all_dates[-max(1, sku_days) :]) if all_dates else set()
    loss_cutoff = set(all_dates[-max(1, loss_days) :]) if all_dates else set()
    latest_date = all_dates[-1] if all_dates else ""
    latest_month = latest_date[:7] if latest_date else ""
    if latest_date:
        ld_obj = date.fromisoformat(latest_date)
        recent_30 = {d for d in all_dates if d >= (ld_obj - timedelta(days=29)).isoformat()}
        recent_7 = {d for d in all_dates if d >= (ld_obj - timedelta(days=6)).isoformat()}
    else:
        recent_30, recent_7 = set(), set()

    shipment_rows: list[dict[str, Any]] = []
    sku_daily_rows: list[dict[str, Any]] = []
    recon_days: dict[str, dict[str, float]] = {}
    finance_acc: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    month_days: dict[str, set[str]] = defaultdict(set)

    order_gp_sum: dict[str, float] = defaultdict(float)
    order_o01_meta: dict[str, dict[str, Any]] = {}
    no_oid_f01_gp_by_key: dict[tuple[str, str, str], float] = defaultdict(float)
    loss_line_buf: dict[tuple[str, str, str], dict[str, Any]] = {}

    shop_tier_rev_30d: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    shop_meta_rev_30d: dict[str, dict[tuple[str, str, str, str, str], float]] = defaultdict(lambda: defaultdict(float))
    shop_7d_days: dict[str, set[str]] = defaultdict(set)
    shop_7d_orders: dict[str, set[str]] = defaultdict(set)
    shop_7d_empty: dict[str, int] = defaultdict(int)
    sku_country_30d: dict[tuple[str, str], dict[str, Any]] = {}
    sp_dept_rev_30d: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    sp_dept_rev_all: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    sp_tier_rev_30d: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    dim_conflicts = {"sku_daily": 0, "finance_monthly": 0}
    f01_missing_union: set[str] = set()
    raw_rows_total = 0

    for biz_date, fpath in f01_files:
        month = biz_date[:7]
        month_days[month].add(biz_date)
        in_sku, in_loss, in_30d, in_7d = biz_date in sku_cutoff, biz_date in loss_cutoff, biz_date in recent_30, biz_date in recent_7
        day_ship: dict[tuple[Any, ...], dict[str, Any]] = {}
        day_sku: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
        col_map: dict[str, int] | None = None

        for row in iter_excel_sheet_rows(fpath, sheet_name="发货数据", sheet_prefixes=("发货数据",), prefer_calamine=prefer_calamine):
            if col_map is None:
                if any(c is not None and str(c).strip() != "" for c in row):
                    col_map, miss = resolve_f01_header_map(row)
                    f01_missing_union.update(miss)
                continue
            if not row or not any(c is not None and str(c).strip() != "" for c in row):
                continue

            raw_rows_total += 1
            shop_name = safe_str(_cell(row, col_map.get("shop_name")))
            platform = normalize_platform(_cell(row, col_map.get("platform")), fallback_text=shop_name, unknown_tracker=unknown_platform)
            country = normalize_country(_cell(row, col_map.get("country")), shop_name=shop_name, unknown_tracker=unknown_country)
            wh_type = normalize_warehouse_type(_cell(row, col_map.get("warehouse_type")))
            goods_tier = classify_goods_tier(_cell(row, col_map.get("dev_dept")))
            dept_name = safe_str(_cell(row, col_map.get("dept_name")))
            sp_raw = safe_str(_cell(row, col_map.get("salesperson_raw")))
            sku = safe_str(_cell(row, col_map.get("sku")))
            order_id = safe_str(_cell(row, col_map.get("order_id")))
            shipped_qty = safe_int(_cell(row, col_map.get("shipped_qty")))

            biz_owner = dept_owner_map.get(dept_name, "")
            is_transition = (not biz_owner) or (biz_owner not in core_owners)
            p04_info = p04_lookup.get((sku, country))
            plm_pos = str(p04_info.get("plm_position") or "") if p04_info else ""
            listing_days = p04_info.get("listing_days") if p04_info else None
            inv_bucket = classify_inventory_bucket(wh_type, plm_pos)
            age_bucket = classify_age_bucket(listing_days)
            is_accrual = bool(sku and sku in jiti_sku_set)

            m = compute_f01_row_metrics(row, col_map)
            rev, gp = m["revenue_cny"], m["gross_profit_cny"]

            # 1) shipment_daily
            skey = (biz_date, shop_name, platform, country, wh_type, goods_tier, inv_bucket, age_bucket, is_accrual, dept_name, biz_owner, sp_raw, is_transition)
            srec = day_ship.get(skey)
            if srec is None:
                srec = {"orders": set(), "empty_orders": 0, "shipped_qty": 0, **{k: 0.0 for k in _SHIP_MONEY_KEYS}}
                day_ship[skey] = srec
            if order_id:
                srec["orders"].add(order_id)
            else:
                srec["empty_orders"] += 1
            srec["shipped_qty"] += shipped_qty
            for mk in _SHIP_MONEY_KEYS:
                srec[mk] += m[mk]

            # 2) sku_daily（近 sku_days 天）
            if in_sku and sku:
                kkey = (biz_date, shop_name, wh_type, inv_bucket, sku)
                krec = day_sku.get(kkey)
                if krec is None:
                    krec = {
                        "dims": defaultdict(float), "orders": set(), "empty_orders": 0, "shipped_qty": 0,
                        "revenue_cny": 0.0, "refund_cny": 0.0, "gross_profit_cny": 0.0, "deadstock_profit_cny": 0.0,
                        "product_name": "", "category_l1": "",
                    }
                    day_sku[kkey] = krec
                if not krec["product_name"]:
                    krec["product_name"] = safe_str(_cell(row, col_map.get("product_name")))[:120]
                if not krec["category_l1"]:
                    krec["category_l1"] = safe_str(_cell(row, col_map.get("category_l1")))[:48]
                krec["dims"][(dept_name, biz_owner, sp_raw, is_transition, platform, country, goods_tier)] += rev
                if order_id:
                    krec["orders"].add(order_id)
                else:
                    krec["empty_orders"] += 1
                krec["shipped_qty"] += shipped_qty
                krec["revenue_cny"] += rev
                krec["refund_cny"] += m["refund_cny"]
                krec["gross_profit_cny"] += gp
                krec["deadstock_profit_cny"] += m["deadstock_profit_cny"]

            # 3) 跨日订单毛利与亏损订单归集
            if order_id:
                order_gp_sum[order_id] += gp
                if order_id not in order_o01_meta:
                    order_o01_meta[order_id] = {
                        "order_date": parse_date_any(_cell(row, col_map.get("order_time"))) or biz_date,
                        "shop_name": shop_name, "warehouse_type": wh_type, "platform": platform, "country": country,
                        "goods_tier": goods_tier, "dept_name": dept_name, "biz_owner": biz_owner,
                        "salesperson_raw": sp_raw, "is_transition_dept": is_transition,
                    }
                if in_loss:
                    lkey = (order_id, biz_date, sku)
                    lrec = loss_line_buf.get(lkey)
                    if lrec is None:
                        loss_line_buf[lkey] = {
                            "biz_date": biz_date, "order_id": order_id, "shop_name": shop_name, "platform": platform,
                            "country": country, "warehouse_type": wh_type, "goods_tier": goods_tier,
                            "inventory_bucket": inv_bucket, "sku": sku, "dept_name": dept_name, "biz_owner": biz_owner,
                            "salesperson_raw": sp_raw, "is_transition_dept": is_transition,
                            "is_new_product": bool(listing_days is not None and listing_days <= 60),
                            "is_accrual": is_accrual, "shipped_qty": shipped_qty,
                            **{lk: m[lk] for lk in _LOSS_LINE_ADD_KEYS},
                        }
                    else:
                        lrec["shipped_qty"] += shipped_qty
                        for lk in _LOSS_LINE_ADD_KEYS:
                            lrec[lk] += m[lk]
            elif shop_name:
                odate_fb = parse_date_any(_cell(row, col_map.get("order_time"))) or biz_date
                no_oid_f01_gp_by_key[(odate_fb, shop_name, wh_type)] += gp

            # 4) 全窗口销售员→部门映射 + 近 30 天 / 近 7 天跨表统计
            if sp_raw and dept_name:
                sp_norm = normalize_salesperson_key(sp_raw)
                sp_dept_rev_all[sp_raw][dept_name] += rev
                if sp_norm and sp_norm != sp_raw:
                    sp_dept_rev_all[sp_norm][dept_name] += rev
                if in_30d:
                    sp_dept_rev_30d[sp_raw][dept_name] += rev
                    if sp_norm and sp_norm != sp_raw:
                        sp_dept_rev_30d[sp_norm][dept_name] += rev
            if in_30d:
                if shop_name:
                    shop_tier_rev_30d[shop_name][goods_tier] += rev
                    shop_meta_rev_30d[shop_name][(platform, country, wh_type, dept_name, sp_raw)] += rev
                if sku:
                    sc = sku_country_30d.setdefault((sku, country), {"shipped_qty": 0, "revenue": 0.0, "deadstock_profit": 0.0, "platform_rev": defaultdict(float)})
                    sc["shipped_qty"] += shipped_qty
                    sc["revenue"] += rev
                    sc["deadstock_profit"] += m["deadstock_profit_cny"]
                    if platform:
                        sc["platform_rev"][platform] += rev
                if sp_raw:
                    sp_tier_rev_30d[sp_raw][goods_tier] += rev
            if in_7d and shop_name:
                shop_7d_days[shop_name].add(biz_date)
                if order_id:
                    shop_7d_orders[shop_name].add(order_id)
                else:
                    shop_7d_empty[shop_name] += 1

        # 结算当日 shipment_daily + 卷入 finance_monthly + 官方对账快照
        day_final_ship: list[dict[str, Any]] = []
        for skey, srec in sorted(day_ship.items()):
            bdate, sname, plat, ctry, wh, gtier, ibucket, abucket, acc_flag, dname, bowner, sp_r, trans_flag = skey
            ord_cnt = len(srec["orders"]) + srec["empty_orders"]
            row_out = {
                "biz_date": bdate, "shop_name": sname, "platform": plat, "country": ctry, "warehouse_type": wh,
                "goods_tier": gtier, "inventory_bucket": ibucket, "age_bucket": abucket, "is_accrual": acc_flag,
                "dept_name": dname, "biz_owner": bowner, "salesperson_raw": sp_r, "is_transition_dept": trans_flag,
                "order_cnt": ord_cnt, "shipped_qty": srec["shipped_qty"],
                **{k: round(srec[k], 6) for k in _SHIP_MONEY_KEYS},
            }
            day_final_ship.append(row_out)

            fkey = (month, sname, wh, gtier, ibucket)
            frec = finance_acc.setdefault(fkey, {"dims": defaultdict(float), "order_cnt": 0, **{k: 0.0 for k in _FIN_MONEY_KEYS}})
            frec["dims"][(dname, bowner, sp_r, trans_flag, plat, ctry)] += srec["revenue_cny"]
            frec["order_cnt"] += ord_cnt
            for mk in _FIN_MONEY_KEYS:
                frec[mk] += srec[mk]

        shipment_rows.extend(day_final_ship)
        recon_days[biz_date] = sum_core_metrics(
            r for r in day_final_ship if (not r["is_transition_dept"]) and (r["platform"].lower() not in excluded_platforms)
        )

        for (bdate, sname, wh, ibucket, sku_code), krec in sorted(day_sku.items()):
            winner, has_conflict = _pick_dominant_dim(krec["dims"])
            if has_conflict:
                dim_conflicts["sku_daily"] += 1
            dname, bowner, sp_r, trans_flag, plat, ctry, gtier = winner
            sku_daily_rows.append({
                "biz_date": bdate, "shop_name": sname, "platform": plat, "country": ctry, "warehouse_type": wh,
                "goods_tier": gtier, "inventory_bucket": ibucket, "sku": sku_code,
                "product_name": krec["product_name"], "category_l1": krec["category_l1"],
                "dept_name": dname, "biz_owner": bowner, "salesperson_raw": sp_r, "is_transition_dept": trans_flag,
                "shipped_qty": krec["shipped_qty"], "order_cnt": len(krec["orders"]) + krec["empty_orders"],
                "revenue_cny": round(krec["revenue_cny"], 6), "refund_cny": round(krec["refund_cny"], 6),
                "gross_profit_cny": round(krec["gross_profit_cny"], 6), "deadstock_profit_cny": round(krec["deadstock_profit_cny"], 6),
            })

    # 结算 finance_monthly
    latest_is_partial = bool(latest_date and (ld := date.fromisoformat(latest_date)).day < calendar.monthrange(ld.year, ld.month)[1])
    finance_rows = []
    for (mo, sname, wh, gtier, ibucket), frec in sorted(finance_acc.items()):
        winner, has_conflict = _pick_dominant_dim(frec["dims"])
        if has_conflict:
            dim_conflicts["finance_monthly"] += 1
        dname, bowner, sp_r, trans_flag, plat, ctry = winner
        finance_rows.append({
            "month": mo, "shop_name": sname, "platform": plat, "country": ctry, "warehouse_type": wh,
            "goods_tier": gtier, "inventory_bucket": ibucket, "dept_name": dname, "biz_owner": bowner,
            "salesperson_raw": sp_r, "is_transition_dept": trans_flag,
            **{k: round(frec[k], 6) for k in _FIN_MONEY_KEYS},
            "order_cnt": frec["order_cnt"], "covered_days": len(month_days[mo]),
            "is_partial": bool(mo == latest_month and latest_is_partial),
        })

    # 结算跨日订单真毛利与亏损订单（O01 下单日 F01 真毛利 + 亏损归集 + loss_orders）
    o01_f01_gp_by_key: dict[tuple[str, str, str], float] = defaultdict(float, no_oid_f01_gp_by_key)
    for oid, total_gp in order_gp_sum.items():
        meta = order_o01_meta[oid]
        okey = (meta["order_date"], meta["shop_name"], meta["warehouse_type"])
        o01_f01_gp_by_key[okey] += total_gp

    losing_orders = {oid: gp for oid, gp in order_gp_sum.items() if gp < -1e-9}
    o01_loss_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for oid, total_gp in losing_orders.items():
        meta = order_o01_meta[oid]
        okey = (meta["order_date"], meta["shop_name"], meta["warehouse_type"])
        b = o01_loss_by_key.get(okey)
        if b is None:
            o01_loss_by_key[okey] = {"loss_order_cnt": 1, "loss_amount_cny": total_gp, "meta": meta}
        else:
            b["loss_order_cnt"] += 1
            b["loss_amount_cny"] += total_gp

    loss_rows = []
    for _, lrec in sorted(loss_line_buf.items()):
        if lrec["order_id"] not in losing_orders:
            continue
        od = shop_open_days.get(lrec["shop_name"])
        is_new_shop = bool(od is not None and od <= 60)
        loss_rows.append({
            "biz_date": lrec["biz_date"], "order_id": lrec["order_id"], "shop_name": lrec["shop_name"],
            "platform": lrec["platform"], "country": lrec["country"], "warehouse_type": lrec["warehouse_type"],
            "goods_tier": lrec["goods_tier"], "inventory_bucket": lrec["inventory_bucket"], "sku": lrec["sku"],
            "dept_name": lrec["dept_name"], "biz_owner": lrec["biz_owner"], "salesperson_raw": lrec["salesperson_raw"],
            "is_transition_dept": lrec["is_transition_dept"], "is_new_shop": is_new_shop,
            "is_new_product": lrec["is_new_product"], "is_accrual": lrec["is_accrual"],
            "exempt_label": classify_exempt_label(lrec["warehouse_type"], lrec["inventory_bucket"], is_new_shop, lrec["is_new_product"]),
            "shipped_qty": lrec["shipped_qty"], "revenue_cny": round(lrec["revenue_cny"], 6),
            "gross_profit_cny": round(lrec["gross_profit_cny"], 6), "ad_fee_cny": round(lrec["marketing_fee_cny"], 6),
            "shipping_fee_cny": round(lrec["shipping_fee_cny"], 6), "refund_cny": round(lrec["refund_cny"], 6),
            "loss_driver": classify_loss_driver(lrec["revenue_cny"], lrec["marketing_fee_cny"], lrec["cost_cny"], lrec["first_leg_fee_cny"], lrec["refund_cny"], lrec["platform_fee_cny"]),
        })

    shop_primary_tier = {s: min(tm, key=lambda t: (-tm[t], t)) for s, tm in shop_tier_rev_30d.items() if tm}
    shop_meta_30d: dict[str, dict[str, str]] = {}
    for s, mm in shop_meta_rev_30d.items():
        if mm:
            plat, ctry, wh, dname, sp_r = min(mm, key=lambda k: (-mm[k], k))
            shop_meta_30d[s] = {"platform": plat, "country": ctry, "warehouse_type": wh, "dept_name": dname, "salesperson_raw": sp_r, "goods_tier": shop_primary_tier.get(s, "纯小货")}
    if f01_missing_union:
        missing_fields["F01"] = sorted(f01_missing_union)

    sp_primary_dept: dict[str, str] = {}
    for sp_k, dm in sp_dept_rev_all.items():
        if dm:
            sp_primary_dept[sp_k] = min(dm, key=lambda d: (-dm[d], d))
    for sp_k, dm in sp_dept_rev_30d.items():
        if dm:
            sp_primary_dept[sp_k] = min(dm, key=lambda d: (-dm[d], d))
    for sp_k, dept_v in list(sp_primary_dept.items()):
        sp_norm = normalize_salesperson_key(sp_k)
        if sp_norm and sp_norm not in sp_primary_dept:
            sp_primary_dept[sp_norm] = dept_v

    return {
        "shipment_daily": shipment_rows, "sku_daily": sku_daily_rows, "finance_monthly": finance_rows,
        "loss_orders": loss_rows, "recon_days": recon_days,
        "o01_loss_by_key": o01_loss_by_key, "o01_f01_gp_by_key": dict(o01_f01_gp_by_key),
        "shop_primary_tier": shop_primary_tier, "shop_meta_30d": shop_meta_30d,
        "shop_7d_summary": {s: {"active_days": len(shop_7d_days[s]), "order_cnt": len(shop_7d_orders[s]) + shop_7d_empty[s]} for s in set(shop_7d_days) | set(shop_7d_orders)},
        "sku_country_30d": sku_country_30d,
        "sp_primary_dept": sp_primary_dept,
        "sp_primary_tier": {sp: min(tm, key=lambda t: (-tm[t], t)) for sp, tm in sp_tier_rev_30d.items() if tm},
        "dim_conflicts": dim_conflicts, "raw_rows": raw_rows_total,
    }


def _extract_o01_order_daily(
    hermes_root: Path,
    *,
    window_start: str,
    dept_owner_map: Mapping[str, str],
    core_owners: set[str],
    shop_primary_tier: Mapping[str, str],
    o01_loss_by_key: Mapping[tuple[str, str, str], Mapping[str, Any]],
    o01_f01_gp_by_key: Mapping[tuple[str, str, str], float] | None = None,
    prefer_calamine: bool,
    missing_fields: dict[str, list[str]],
    unknown_platform: dict[str, int],
    unknown_country: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any], int]:
    """按 主线 → 精品组 → 深圳 顺序读 O01 三表，先到先得去重，并合入 F01 下单日真毛利与跨日亏损归集。"""
    f01_gp_map = o01_f01_gp_by_key or {}
    bases_dir = hermes_root / REL_O01_BASES_DIR
    kept_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    dropped: dict[str, int] = {label: 0 for label, _ in O01_BASE_SPECS}
    warnings: list[str] = []
    missing_union: set[str] = set()
    files_found: list[str] = []
    dates_seen: list[str] = []
    raw_rows = 0

    for src_label, fname in O01_BASE_SPECS:
        fpath = bases_dir / fname
        if not fpath.is_file():
            warnings.append(f"缺少 O01 基础表 {fname}")
            continue
        files_found.append(fname)
        col_map: dict[str, int] | None = None
        for row in iter_excel_sheet_rows(fpath, sheet_name="数据源", sheet_prefixes=("数据源",), prefer_calamine=prefer_calamine):
            if col_map is None:
                if any(c is not None and str(c).strip() != "" for c in row):
                    col_map, miss = resolve_header_map(row, O01_COLUMN_CANDIDATES)
                    missing_union.update(miss)
                continue
            if not row or not any(c is not None and str(c).strip() != "" for c in row):
                continue
            raw_rows += 1
            bdate = parse_date_any(_cell(row, col_map.get("biz_date")))
            sname = safe_str(_cell(row, col_map.get("shop_name")))
            if not bdate or not sname or (window_start and bdate < window_start):
                continue
            wh = normalize_warehouse_type(_cell(row, col_map.get("warehouse_type")))
            okey = (bdate, sname, wh)
            if okey in kept_map:
                dropped[src_label] += 1
                continue
            dates_seen.append(bdate)
            dname = safe_str(_cell(row, col_map.get("dept_name")))
            bowner = dept_owner_map.get(dname, "") or safe_str(_cell(row, col_map.get("biz_owner")))
            # §5.27 #2：O01 海外仓原始「利润」受外币成本未折算污染，海外仓一律用 F01 下单日真毛利替代；
            # 国内仓优先用 F01 真毛利，无 F01 行时回退 O01 原始「利润」。
            if wh == "海外仓":
                rev_profit_cny = float(f01_gp_map.get(okey, 0.0))
            elif okey in f01_gp_map:
                rev_profit_cny = float(f01_gp_map[okey])
            else:
                rev_profit_cny = safe_float(_cell(row, col_map.get("revised_profit_cny")))
            kept_map[okey] = {
                "biz_date": bdate, "shop_name": sname,
                "platform": normalize_platform(_cell(row, col_map.get("platform")), fallback_text=sname, unknown_tracker=unknown_platform),
                "country": normalize_country(_cell(row, col_map.get("country")), shop_name=sname, unknown_tracker=unknown_country),
                "warehouse_type": wh, "goods_tier": shop_primary_tier.get(sname, "纯小货"),
                "inventory_bucket": "正常货盘", "dept_name": dname, "biz_owner": bowner,
                "salesperson_raw": safe_str(_cell(row, col_map.get("salesperson_raw"))),
                "is_transition_dept": (not bowner) or (bowner not in core_owners),
                "order_cnt": safe_int(_cell(row, col_map.get("order_cnt"))),
                "order_amount_cny": round(safe_float(_cell(row, col_map.get("order_amount_cny"))), 6),
                "revised_profit_cny": round(rev_profit_cny, 6),
                "loss_order_cnt": 0, "loss_amount_cny": 0.0,
            }

    orphan_rows = 0
    for okey, loss_info in sorted(o01_loss_by_key.items()):
        odate, sname, wh = okey
        if window_start and odate < window_start:
            continue
        loss_cnt = int(loss_info["loss_order_cnt"])
        loss_amt = round(min(0.0, float(loss_info["loss_amount_cny"])), 6)
        if okey in kept_map:
            kept_map[okey]["loss_order_cnt"] = loss_cnt
            kept_map[okey]["loss_amount_cny"] = loss_amt
        else:
            orphan_rows += 1
            meta = loss_info["meta"]
            dates_seen.append(odate)
            kept_map[okey] = {
                "biz_date": odate, "shop_name": sname, "platform": meta["platform"], "country": meta["country"],
                "warehouse_type": wh, "goods_tier": shop_primary_tier.get(sname, meta["goods_tier"]),
                "inventory_bucket": "正常货盘", "dept_name": meta["dept_name"], "biz_owner": meta["biz_owner"],
                "salesperson_raw": meta["salesperson_raw"], "is_transition_dept": meta["is_transition_dept"],
                "order_cnt": 0, "order_amount_cny": 0.0, "revised_profit_cny": 0.0,
                "loss_order_cnt": loss_cnt, "loss_amount_cny": loss_amt,
            }

    if missing_union:
        missing_fields["O01"] = sorted(missing_union)
    rows = [kept_map[k] for k in sorted(kept_map)]
    dates_seen.sort()
    dedup_stat = {"kept": len(rows) - orphan_rows, "dropped_by_source": dropped}
    src_meta = {
        "key": "O01", "label": "O01 下单日基础表", "latest_file": files_found[0] if files_found else "",
        "file_count": len(files_found), "date_range": [dates_seen[0], dates_seen[-1]] if dates_seen else [],
        "raw_rows": raw_rows, "warnings": warnings,
    }
    return rows, dedup_stat, src_meta, orphan_rows


# ============================================================================
# 顶层编排与 CLI 入口
# ============================================================================


def extract_hermes_bundle(
    hermes_root: Path | str,
    dest: Path | str | BinaryIO,
    *,
    f01_full_months: int | None = None,
    sku_days: int | None = None,
    loss_days: int | None = None,
    jiti_days: int | None = None,
    with_pg: bool = False,
    transition_owners: Sequence[str] | None = None,
    excluded_platforms: Sequence[str] | None = None,
    prefer_calamine: bool = True,
) -> dict[str, Any]:
    """只读抽取 Hermes 全量上游源并流式输出 hermes_bundle.v1（返回摘要，不含绝对路径）。"""
    from ..config import load_settings

    cfg = load_settings()
    root = Path(hermes_root)
    f01_months_eff = cfg.hermes_f01_full_months if f01_full_months is None else max(1, int(f01_full_months))
    sku_days_eff = cfg.hermes_sku_daily_lookback_days if sku_days is None else max(1, int(sku_days))
    loss_days_eff = cfg.hermes_loss_detail_lookback_days if loss_days is None else max(1, int(loss_days))
    jiti_days_eff = cfg.hermes_jiti_trend_days if jiti_days is None else max(1, int(jiti_days))
    trans_list = list(cfg.hermes_transition_owners if transition_owners is None else transition_owners)
    excl_list = [p.strip().lower() for p in (cfg.hermes_summary_excluded_platforms if excluded_platforms is None else excluded_platforms) if p.strip()]

    extracted_at = _bj_now_iso()
    missing_fields: dict[str, list[str]] = {}
    unknown_platform: dict[str, int] = {}
    unknown_country: dict[str, int] = {}
    top_warnings: list[str] = []

    dept_owner_map, dept_warns = read_dept_owner_map(root)
    top_warnings.extend(dept_warns)
    core_owners_sorted = sorted({v for v in dept_owner_map.values() if v} - set(trans_list))
    core_owners_set = set(core_owners_sorted)

    pg_batches: list[dict[str, Any]] = []
    pg_shop_master: dict[str, dict[str, Any]] = {}
    if with_pg:
        pg_batches, pg_shop_master, pg_warns = fetch_pg_metadata(root)
        top_warnings.extend(pg_warns)
    shop_open_days = {s: info.get("open_days") for s, info in pg_shop_master.items()}

    jiti_rows, jiti_sku_set, jiti_meta = extract_jiti_trends(root, jiti_days=jiti_days_eff)
    p04_raw, p04_lookup, p04_meta = load_p04_raw(root, prefer_calamine=prefer_calamine, unknown_country=unknown_country)

    f01_files, f01_window = discover_f01_files(root, f01_months_eff)
    window_start = f01_window[0] if f01_window else ""
    latest_f01_date = f01_window[1] if len(f01_window) == 2 else ""

    f01_res = _extract_f01_all(
        f01_files, dept_owner_map=dept_owner_map, core_owners=core_owners_set, excluded_platforms=set(excl_list),
        p04_lookup=p04_lookup, jiti_sku_set=jiti_sku_set, shop_open_days=shop_open_days,
        sku_days=sku_days_eff, loss_days=loss_days_eff, prefer_calamine=prefer_calamine,
        missing_fields=missing_fields, unknown_platform=unknown_platform, unknown_country=unknown_country,
    )
    f01_meta = {
        "key": "F01", "label": "F01 发货全量", "latest_file": f01_files[-1][1].name if f01_files else "",
        "file_count": len(f01_files), "date_range": f01_window, "raw_rows": f01_res["raw_rows"],
        "warnings": [] if f01_files else ["未找到 F01 发货全量文件"],
    }

    order_daily_rows, o01_dedup, o01_meta, o01_orphans = _extract_o01_order_daily(
        root, window_start=window_start, dept_owner_map=dept_owner_map, core_owners=core_owners_set,
        shop_primary_tier=f01_res["shop_primary_tier"], o01_loss_by_key=f01_res["o01_loss_by_key"],
        o01_f01_gp_by_key=f01_res["o01_f01_gp_by_key"],
        prefer_calamine=prefer_calamine, missing_fields=missing_fields,
        unknown_platform=unknown_platform, unknown_country=unknown_country,
    )
    sku_pallet_rows, p04_accrual_by_sp = build_p04_pallet_rows(
        p04_raw, dept_owner_map=dept_owner_map, core_owners=core_owners_set, jiti_sku_set=jiti_sku_set,
        sku_country_30d=f01_res["sku_country_30d"], sp_primary_dept=f01_res["sp_primary_dept"],
    )
    ct_rows, ct_meta = extract_clearance_targets(
        root, dept_owner_map=dept_owner_map, core_owners=core_owners_set,
        sp_primary_dept=f01_res["sp_primary_dept"], sp_primary_tier=f01_res["sp_primary_tier"],
        p04_accrual_by_sp=p04_accrual_by_sp,
    )
    ls_rows, ls_meta = extract_shop_listing(
        root, dept_owner_map=dept_owner_map, core_owners=core_owners_set,
        f01_shop_7d=f01_res["shop_7d_summary"], f01_shop_meta=f01_res["shop_meta_30d"],
        pg_shop_master=pg_shop_master, prefer_calamine=prefer_calamine,
        unknown_platform=unknown_platform, unknown_country=unknown_country,
    )
    sources_meta = [f01_meta, o01_meta, p04_meta, ct_meta, jiti_meta, ls_meta]
    upstream_rows = build_upstream_batches(sources_meta, pg_batches, as_of_date=latest_f01_date, extracted_at=extracted_at)

    header = {
        "kind": "header", "schema_version": SCHEMA_VERSION, "extractor_version": EXTRACTOR_VERSION,
        "extracted_at": extracted_at,
        "params": {"f01_window": f01_window, "f01_full_months": f01_months_eff, "sku_days": sku_days_eff, "loss_days": loss_days_eff, "jiti_days": jiti_days_eff},
        "manifest": {
            "sources": sources_meta, "dept_owner_map": dept_owner_map, "core_owners": core_owners_sorted,
            "transition_owners": trans_list, "excluded_platforms": excl_list, "missing_fields": missing_fields,
            "o01_dedup": o01_dedup, "o01_loss_orphan_rows": o01_orphans, "dim_conflicts": f01_res["dim_conflicts"],
            "unknown_values": {"platform": unknown_platform, "country": unknown_country}, "warnings": top_warnings,
        },
    }
    recon_snapshot = {"filter": {"core_owners": core_owners_sorted, "excluded_platforms": excl_list}, "days": f01_res["recon_days"]}
    tables_map = {
        "shipment_daily": f01_res["shipment_daily"], "sku_daily": f01_res["sku_daily"],
        "finance_monthly": f01_res["finance_monthly"], "loss_orders": f01_res["loss_orders"],
        "order_daily": order_daily_rows, "sku_pallet": sku_pallet_rows,
        "clearance_targets": ct_rows, "jiti_trends": jiti_rows,
        "shop_listing": ls_rows, "upstream_batches": upstream_rows,
    }
    row_counts = write_bundle(dest, header, [(t, tables_map[t]) for t in TABLE_NAMES], reconciliation_snapshot=recon_snapshot)
    return {
        "schema_version": SCHEMA_VERSION, "extracted_at": extracted_at, "f01_window": f01_window,
        "row_counts": row_counts, "reconciliation_days": len(f01_res["recon_days"]), "warnings": top_warnings,
    }


def main(argv: Sequence[str] | None = None) -> int:
    from ..config import load_settings

    cfg = load_settings()
    parser = argparse.ArgumentParser(description="M5 Stage 1 Hermes 真数仓只读抽取工具")
    parser.add_argument("--hermes-root", default=cfg.hermes_projects_root, help="Hermes 上游项目根目录")
    parser.add_argument("--out", default=str(cfg.hermes_sync_bundle_path), help="输出路径（传 - 写到 stdout）")
    parser.add_argument("--with-pg", action="store_true", help="启用 PG16 只读台账与店铺主档读取")
    parser.add_argument("--f01-full-months", type=int, default=cfg.hermes_f01_full_months)
    parser.add_argument("--sku-days", type=int, default=cfg.hermes_sku_daily_lookback_days)
    parser.add_argument("--loss-days", type=int, default=cfg.hermes_loss_detail_lookback_days)
    parser.add_argument("--jiti-days", type=int, default=cfg.hermes_jiti_trend_days)
    args = parser.parse_args(list(argv) if argv is not None else None)

    dest: Path | BinaryIO = sys.stdout.buffer if args.out == "-" else Path(args.out)
    summary = extract_hermes_bundle(
        hermes_root=Path(args.hermes_root), dest=dest,
        f01_full_months=args.f01_full_months, sku_days=args.sku_days,
        loss_days=args.loss_days, jiti_days=args.jiti_days, with_pg=bool(args.with_pg),
    )
    print(f"[hermes_extractor] done window={summary['f01_window']} recon_days={summary['reconciliation_days']} counts={summary['row_counts']}", file=sys.stderr)
    if int(summary["row_counts"].get("shipment_daily", 0)) <= 0:
        print("[hermes_extractor] ERROR: 未抽取到任何 F01 发货明细行，退出码 1（防止产出空包）", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
