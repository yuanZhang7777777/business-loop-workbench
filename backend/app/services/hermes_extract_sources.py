"""M5 Stage 1 辅助源读取器：Excel 极速引擎 + P04 / CT / JT / LS / PG16 台账。

仅标准库 + 可选 python_calamine（优先）/ openpyxl（只读回退）+ 可选 psycopg/psycopg2（--with-pg）；
严禁 import models / database / fastapi / sqlalchemy；严禁硬编码绝对路径或泄漏 DSN/IP。
"""
from __future__ import annotations

import csv
import gzip
import json
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

from .hermes_formulas import (
    classify_goods_tier, classify_inventory_bucket, infer_platform_from_salesperson,
    normalize_country, normalize_platform, normalize_salesperson_key, normalize_warehouse_type,
    parse_date_any, resolve_header_map, safe_float, safe_int, safe_str,
)

REL_DEPT_OWNER_MAP = Path("group1_shop_daily/department_owner_map.csv")
REL_P04_PRIMARY_DIR = Path("clearance_inventory_group1_group8/daily/sources")
REL_P04_FALLBACK_DIR = Path("clearance_daily_plm/cache")
REL_CT_DAILY_DIR = Path("clearance_target_tracking/daily")
REL_JT_HISTORY_DIR = Path("clearance_target_tracking/jiti_history")
REL_LS_WORKBOOK = Path("output/sales_system_yange_sku/listing_stats/full/小货listing统计-全量留存.xlsx")

PG_SUCCESS_STATUSES = frozenset({"ingested_rows", "verified"})
CRITICAL_PIPELINE_KEYS = frozenset({"F01", "O01", "P04"})
_PLM_GROUP_OWNER_FALLBACK: dict[str, str] = {}
_DATE10_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})$")
_DATE10_JSON_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.json$")
_DATE8_RE = re.compile(r"(20\d{6})")
_MD_SUFFIX_RE = re.compile(r"(\d{1,2})\.(\d{1,2})\s*$")


def _src_meta(key: str, label: str, *, latest_file: str = "", file_count: int = 0, date_range: list[str] | None = None, raw_rows: int = 0, warnings: list[str] | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"key": key, "label": label, "latest_file": latest_file, "file_count": file_count, "date_range": date_range or [], "raw_rows": raw_rows, "warnings": warnings or []}
    if extra:
        out.update(extra)
    return out


# --- Excel 极速只读引擎（python_calamine 优先，回退 openpyxl） ---

def _pick_sheet_name(sheet_names: Sequence[str], sheet_name: str | None = None, sheet_prefixes: Sequence[str] = ()) -> str | None:
    if not sheet_names:
        return None
    if sheet_name:
        for nm in sheet_names:
            if nm == sheet_name or nm.strip() == sheet_name:
                return nm
    for pref in sheet_prefixes:
        for nm in sheet_names:
            if nm.strip().startswith(pref):
                return nm
    return sheet_names[0]


def iter_excel_sheet_rows(path: Path, sheet_name: str | None = None, sheet_prefixes: Sequence[str] = (), *, prefer_calamine: bool = True) -> Iterator[Sequence[Any]]:
    """流式读取 Excel 工作表；优先 python_calamine，缺失或异常回退 openpyxl 只读模式。"""
    if prefer_calamine:
        try:
            import python_calamine  # type: ignore[import-not-found]
        except ImportError:
            python_calamine = None
        if python_calamine is not None:
            wb = None
            try:
                wb = python_calamine.CalamineWorkbook.from_path(str(path))
                target = _pick_sheet_name(wb.sheet_names, sheet_name, sheet_prefixes)
                if target is None:
                    return
                sh = wb.get_sheet_by_name(target)
                yield from (sh.iter_rows() if hasattr(sh, "iter_rows") else sh.to_python(skip_empty_area=False))
                return
            except Exception:
                pass
            finally:
                if wb is not None and hasattr(wb, "close"):
                    try:
                        wb.close()
                    except Exception:
                        pass
    import openpyxl

    wb_ox = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if (target := _pick_sheet_name(wb_ox.sheetnames, sheet_name, sheet_prefixes)) is not None:
            yield from wb_ox[target].iter_rows(values_only=True)
    finally:
        wb_ox.close()


def read_dept_owner_map(hermes_root: Path) -> tuple[dict[str, str], list[str]]:
    """读取 group1_shop_daily/department_owner_map.csv → (dept_to_owner, warnings)。"""
    csv_path = hermes_root / REL_DEPT_OWNER_MAP
    if not csv_path.is_file():
        return {}, [f"缺少部门负责人映射表 {csv_path.name}"]
    mapping: dict[str, str] = {}
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fp:
        header: list[str] | None = None
        dept_idx, owner_idx = 0, 1
        for row in csv.reader(fp):
            if not row or not any(str(c).strip() for c in row):
                continue
            if header is None:
                header = [str(c).strip() for c in row]
                if any(h.lower() in {"部门", "department", "dept", "dept_name", "负责人", "owner", "部门负责人"} for h in header):
                    for i, h in enumerate(header):
                        if h in {"部门", "部门名称"} or h.lower() in {"department", "dept", "dept_name"}:
                            dept_idx = i
                        if h in {"负责人", "部门负责人", "业务负责人"} or h.lower() in {"owner", "biz_owner", "dept_owner"}:
                            owner_idx = i
                    continue
            if len(row) > max(dept_idx, owner_idx) and (dept := str(row[dept_idx]).strip()):
                mapping[dept] = str(row[owner_idx]).strip()
    return mapping, []


# --- P04：真仓库存定存汇总（PLM 全量货盘） ---

_P04_COLS: dict[str, tuple[str, ...]] = {
    "sku": ("子SKU", "子sku", "商品编号", "SKU", "sku"), "country": ("国家", "站点", "country"),
    "group": ("集团", "group"), "plm_position": ("产品定位名称", "产品定位", "PLM定位", "plm_position"),
    "salesperson_raw": ("销售员", "负责人", "salesperson"), "dept_group": ("组别", "部门", "dept_name"),
    "dev_dept": ("开发部门", "dev_dept"), "daily_sales": ("单销", "7天日均单销", "日均单销", "daily_sales"),
    "cost_price": ("成本价", "采购成本", "商品成本", "cost_price"), "first_leg_cost": ("头程费用", "头程费", "头程运费", "first_leg_cost"),
    "overseas_avail": ("海外仓可发", "overseas_available_qty"), "public_pool": ("公共池库存", "public_pool_qty"),
    "local_overseas": ("本地海外仓库存", "local_overseas_qty"), "local_overseas_fb": ("本地海外仓可发",),
    "overseas_transit": ("海外仓在途", "overseas_in_transit_qty"), "domestic_real": ("真仓库存", "国内仓可用", "domestic_real_qty"),
    "stock_age": ("海外仓库龄", "真实库龄", "stock_age_days"), "last_listed_at": ("最后一次上架时间", "上架时间", "last_listed_at"),
}


def _find_latest_dated_file(base_dir: Path, pattern: str) -> tuple[str, Path] | None:
    if not base_dir.is_dir():
        return None
    for dstr, dpath in sorted([(e.name, e) for e in base_dir.iterdir() if e.is_dir() and _DATE10_NAME_RE.match(e.name)], reverse=True):
        matches = sorted([p for p in dpath.glob(pattern) if p.is_file() and not p.name.startswith("~$")], key=lambda p: (len(p.name), p.name))
        if matches:
            return dstr, matches[0]
    return None


def _get_val(rec: Mapping[str, Any], candidates: Sequence[str]) -> Any:
    for c in candidates:
        if c in rec and rec[c] is not None and rec[c] != "":
            return rec[c]
    return None


def _iter_p04_dicts(path: Path, *, prefer_calamine: bool = True) -> Iterator[dict[str, Any]]:
    if path.name.endswith((".jsonl.gz", ".gz")):
        with gzip.open(path, "rt", encoding="utf-8-sig") as gz:
            for line in gz:
                if line.strip() and isinstance((obj := json.loads(line)), dict):
                    yield obj
        return
    headers: list[str] | None = None
    for row in iter_excel_sheet_rows(path, prefer_calamine=prefer_calamine):
        if headers is None:
            if any(c is not None and str(c).strip() != "" for c in row):
                headers = [safe_str(c) for c in row]
        elif row and any(c is not None and str(c).strip() != "" for c in row):
            yield {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers)) if headers[i]}


def load_p04_raw(hermes_root: Path, *, prefer_calamine: bool = True, unknown_country: dict[str, int] | None = None) -> tuple[list[dict[str, Any]], dict[tuple[str, str], dict[str, Any]], dict[str, Any]]:
    """读取 P04 最新快照：返回 (集团一部有效行, (sku,country)->{plm_position,listing_days}, source_meta)。"""
    warnings: list[str] = []
    hit = _find_latest_dated_file(hermes_root / REL_P04_PRIMARY_DIR, "summary_group1_group8_raw.jsonl.gz")
    if hit is None:
        hit = _find_latest_dated_file(hermes_root / REL_P04_FALLBACK_DIR, "plm_main_*.xlsx")
        if hit is not None:
            warnings.append("P04 使用兜底文件 plm_main_*.xlsx")
    if hit is None:
        return [], {}, _src_meta("P04", "P04 真仓库存定存汇总", warnings=["未找到 P04 全量货盘快照文件"], extra={"snapshot_date": "", "kept_rows": 0})

    snap_date_str, fpath = hit
    snap_date = date.fromisoformat(snap_date_str)
    active_rows: list[dict[str, Any]] = []
    lookup: dict[tuple[str, str], dict[str, Any]] = {}
    raw_count = 0

    for rec in _iter_p04_dicts(fpath, prefer_calamine=prefer_calamine):
        raw_count += 1
        grp = safe_str(_get_val(rec, _P04_COLS["group"]))
        if (grp and grp != "集团一部") or not (sku := safe_str(_get_val(rec, _P04_COLS["sku"]))):
            continue
        country = normalize_country(_get_val(rec, _P04_COLS["country"]), unknown_tracker=unknown_country)
        plm_pos = safe_str(_get_val(rec, _P04_COLS["plm_position"]))
        stock_age = max(0, safe_int(_get_val(rec, _P04_COLS["stock_age"])))
        last_str = parse_date_any(_get_val(rec, _P04_COLS["last_listed_at"]))
        listing_days = max(0, (snap_date - date.fromisoformat(last_str)).days) if last_str else stock_age

        prev = lookup.get((sku, country))
        if prev is None:
            lookup[(sku, country)] = {"plm_position": plm_pos, "listing_days": listing_days}
        else:
            if (not prev["plm_position"] and plm_pos) or (plm_pos in {"清仓款", "淘汰款"} and prev["plm_position"] not in {"清仓款", "淘汰款"}):
                prev["plm_position"] = plm_pos
            if prev["listing_days"] == 0 and listing_days > 0:
                prev["listing_days"] = listing_days

        oa, pp = max(0, safe_int(_get_val(rec, _P04_COLS["overseas_avail"]))), max(0, safe_int(_get_val(rec, _P04_COLS["public_pool"])))
        lo_raw = _get_val(rec, _P04_COLS["local_overseas"])
        lo = max(0, safe_int(lo_raw if lo_raw is not None else _get_val(rec, _P04_COLS["local_overseas_fb"])))
        transit, dom_real = max(0, safe_int(_get_val(rec, _P04_COLS["overseas_transit"]))), max(0, safe_int(_get_val(rec, _P04_COLS["domestic_real"])))
        daily_sales = max(0.0, safe_float(_get_val(rec, _P04_COLS["daily_sales"])))
        overseas_total = oa + pp + lo + transit
        if overseas_total + dom_real <= 0 and daily_sales <= 0.0:
            continue

        unit_cost = max(0.0, safe_float(_get_val(rec, _P04_COLS["cost_price"])) + safe_float(_get_val(rec, _P04_COLS["first_leg_cost"])))
        wh_type = "海外仓" if overseas_total > 0 else "国内仓"
        active_rows.append({
            "country": country, "sku": sku, "goods_tier": classify_goods_tier(_get_val(rec, _P04_COLS["dev_dept"])),
            "warehouse_type": wh_type, "inventory_bucket": classify_inventory_bucket(wh_type, plm_pos), "plm_position": plm_pos,
            "dept_group": safe_str(_get_val(rec, _P04_COLS["dept_group"])), "salesperson_raw": safe_str(_get_val(rec, _P04_COLS["salesperson_raw"])),
            "listing_days": listing_days, "stock_age_days": stock_age, "daily_sales": daily_sales,
            "overseas_available_qty": oa, "public_pool_qty": pp, "overseas_in_transit_qty": transit,
            "local_overseas_qty": lo, "domestic_real_qty": dom_real, "unit_cost_cny": round(unit_cost, 6),
        })

    meta = _src_meta("P04", "P04 真仓库存定存汇总", latest_file=fpath.name, file_count=1, date_range=[snap_date_str, snap_date_str], raw_rows=raw_count, warnings=warnings, extra={"snapshot_date": snap_date_str, "kept_rows": len(active_rows)})
    return active_rows, lookup, meta


def _load_plm_group_owner_fallback() -> dict[str, str]:
    raw = os.getenv("HERMES_PLM_GROUP_OWNER_FALLBACK", "").strip()
    owners = _PLM_GROUP_OWNER_FALLBACK.copy()
    if raw.startswith(("{", "[")):
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return owners
        pairs = data.items() if isinstance(data, dict) else ()
    else:
        pairs = (part.split("=") for part in re.split("[,，;；]", raw) if part.count("=") == 1)
    for group, owner in pairs:
        if group.strip() and isinstance(owner, str) and owner.strip():
            owners[group.strip()] = owner.strip()
    return owners


def build_p04_pallet_rows(active_raw: Sequence[Mapping[str, Any]], *, dept_owner_map: Mapping[str, str], core_owners: set[str], jiti_sku_set: set[str], sku_country_30d: Mapping[tuple[str, str], Mapping[str, Any]], sp_primary_dept: Mapping[str, str]) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """按 (子SKU, 国家, 销售员) 聚合 P04 行并补齐 F01 30 天维度。"""
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in active_raw:
        key = (str(r["sku"]), str(r["country"]), str(r["salesperson_raw"]))
        if key not in grouped:
            grouped[key] = dict(r)
        else:
            cur = grouped[key]
            cur["daily_sales"] += float(r["daily_sales"])
            for qk in ("overseas_available_qty", "public_pool_qty", "overseas_in_transit_qty", "local_overseas_qty", "domestic_real_qty"):
                cur[qk] += int(r[qk])
            cur["listing_days"] = max(int(cur["listing_days"]), int(r["listing_days"]))
            cur["stock_age_days"] = max(int(cur["stock_age_days"]), int(r["stock_age_days"]))
            if cur["unit_cost_cny"] <= 0 and float(r["unit_cost_cny"]) > 0:
                cur["unit_cost_cny"] = float(r["unit_cost_cny"])
            if cur["warehouse_type"] != "海外仓" and r["warehouse_type"] == "海外仓":
                cur["warehouse_type"] = "海外仓"
                cur["inventory_bucket"] = classify_inventory_bucket("海外仓", cur["plm_position"] or r["plm_position"])

    out_rows: list[dict[str, Any]] = []
    accrual_by_sp: dict[str, dict[str, Any]] = {}
    fallback = _load_plm_group_owner_fallback()
    known_owners = {v for v in dept_owner_map.values() if v} | set(core_owners) | set(fallback.values())
    for _, r in sorted(grouped.items()):
        sku, country, sp_raw = r["sku"], r["country"], r["salesperson_raw"]
        f01_stat = sku_country_30d.get((sku, country)) or {}
        dept_group = safe_str(r.get("dept_group"))
        sp_norm = normalize_salesperson_key(sp_raw)
        # 4 步解析 dept_name / biz_owner（§5.27 #1）：
        # ① dept_group 直查 dept_owner_map
        # ② F01 全窗口/30d sp_primary_dept（原名与规范名）
        # ③ PLM 组别兜底映射 _PLM_GROUP_OWNER_FALLBACK（dept_owner_map 同组别已在①优先）
        # ④ 规范名本身属于已知主管/核心负责人集合 → 直接认作本人
        dept_name = ""
        biz_owner = ""
        if dept_group and dept_group in dept_owner_map:
            dept_name = dept_group
            biz_owner = dept_owner_map[dept_group]
        if not biz_owner:
            cand_dept = sp_primary_dept.get(sp_raw) or (sp_primary_dept.get(sp_norm) if sp_norm else "")
            if cand_dept:
                dept_name = cand_dept
                biz_owner = dept_owner_map.get(cand_dept, "")
        if not biz_owner and dept_group and dept_group in fallback:
            dept_name = dept_name or dept_group
            biz_owner = fallback[dept_group]
        if not biz_owner and sp_norm and sp_norm in known_owners:
            dept_name = dept_name or dept_group
            biz_owner = sp_norm
        if not dept_name:
            dept_name = dept_group
        plat = infer_platform_from_salesperson(sp_raw) or (min(f01_stat["platform_rev"], key=lambda p: (-f01_stat["platform_rev"][p], p)) if f01_stat.get("platform_rev") else "")
        sales_30d, rev_30d = int(f01_stat.get("shipped_qty") or 0), float(f01_stat.get("revenue") or 0.0)
        margin_rate = round(float(f01_stat.get("deadstock_profit") or 0.0) / rev_30d * 100.0, 2) if rev_30d > 1e-9 else 0.0

        oa, pp, lo, transit, dom = int(r["overseas_available_qty"]), int(r["public_pool_qty"]), int(r["local_overseas_qty"]), int(r["overseas_in_transit_qty"]), int(r["domestic_real_qty"])
        onhand, ds = oa + pp + lo, round(float(r["daily_sales"]), 4)
        turnover = round(onhand / ds, 1) if ds > 1e-4 else (999.0 if onhand > 0 else 0.0)
        is_accrual, wh_type = (sku in jiti_sku_set), r["warehouse_type"]
        inv_bucket = classify_inventory_bucket(wh_type, r["plm_position"])
        alert = "即将断货" if (wh_type == "海外仓" and ds >= 2.0 and turnover <= 15.0) else ("零动销预警" if (ds <= 0.0 and onhand > 0) else ("高库龄积压" if int(r["stock_age_days"]) >= 120 else "正常"))

        if is_accrual:
            sp_acc = accrual_by_sp.setdefault(sp_raw, {"accrual_sku_count": 0, "accrual_stock_value_cny": 0.0, "zero_sales_accrual_count": 0})
            sp_acc["accrual_sku_count"] += 1
            sp_acc["accrual_stock_value_cny"] += ((onhand + transit) if wh_type == "海外仓" else dom) * float(r["unit_cost_cny"])
            sp_acc["zero_sales_accrual_count"] += int(ds <= 0.0)

        out_rows.append({
            "country": country, "platform": plat, "shop_name": "", "sku": sku, "goods_tier": r["goods_tier"],
            "warehouse_type": wh_type, "inventory_bucket": inv_bucket, "plm_position": r["plm_position"], "rule_code": "",
            "dept_name": dept_name, "biz_owner": biz_owner, "salesperson_raw": sp_raw,
            "is_transition_dept": (not biz_owner) or (biz_owner not in core_owners),
            "listing_days": int(r["listing_days"]), "stock_age_days": int(r["stock_age_days"]),
            "is_broken_zero": bool(ds > 0.0 or sales_30d > 0), "daily_sales": ds, "sales_30d_qty": sales_30d,
            "overseas_available_qty": oa, "public_pool_qty": pp, "overseas_in_transit_qty": transit,
            "local_overseas_qty": lo, "domestic_real_qty": dom, "unit_cost_cny": round(float(r["unit_cost_cny"]), 6),
            "turnover_days": turnover, "margin_rate": margin_rate, "is_accrual": is_accrual, "stock_alert": alert,
            "special_tag": "计提压货专项" if is_accrual else ("清淘有货" if inv_bucket == "清仓淘汰盘" else ""),
        })
    return out_rows, accrual_by_sp


# --- JT：12.2 计提名单 15 日趋势 ---

def _load_rejected_jiti_dates(jiti_dir: Path) -> set[str]:
    rej_path = jiti_dir / "rejected_dates.json"
    if not rej_path.is_file():
        return set()
    try:
        raw = json.loads(rej_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return set()
    seq = raw if isinstance(raw, list) else (raw.get("rejected_dates") or raw.get("dates") or list(raw.keys()) if isinstance(raw, dict) else [])
    return {d for item in seq if (d := parse_date_any(item))}


def _parse_jiti_day_payload(raw: Any) -> tuple[set[str], int, int, float, int]:
    entries: list[tuple[str, Any]] = []
    if isinstance(raw, dict):
        body: Any = None
        has_container = False
        for ck in ("items", "data", "skus", "rows"):
            if ck in raw and isinstance(raw[ck], (list, dict)):
                body = raw[ck]
                has_container = True
                break
        if has_container and isinstance(body, dict):
            entries = list(body.items())
        elif has_container and isinstance(body, list):
            entries = [
                (safe_str(it.get("sku") or it.get("子SKU")) if isinstance(it, dict) else "", it)
                for it in body
                if isinstance(it, (list, tuple, dict))
            ]
        elif not has_container:
            entries = [(k, v) for k, v in raw.items() if isinstance(v, (list, tuple, dict))]
    elif isinstance(raw, list):
        entries = [
            (safe_str(it.get("sku") or it.get("子SKU")) if isinstance(it, dict) else "", it)
            for it in raw
            if isinstance(it, (list, tuple, dict))
        ]

    sku_set: set[str] = set()
    avail_qty, zero_cnt, stock_val = 0, 0, 0.0
    for key, val in entries:
        if (sku_str := safe_str(key)):
            sku_set.add(sku_str)
            if "|" in sku_str:
                sku_set.add(sku_str.split("|", 1)[0].strip())
        if isinstance(val, (list, tuple)):
            ds = safe_float(val[0]) if len(val) > 0 else 0.0
            qty = max(0, safe_int(val[1])) if len(val) > 1 else 0
            hv = max(0.0, safe_float(val[3])) if len(val) > 3 else 0.0
        elif isinstance(val, dict):
            ds = safe_float(val.get("单销") if "单销" in val else val.get("daily_sales"))
            qty = max(0, safe_int(val.get("在库库存") if "在库库存" in val else val.get("stock_qty") or val.get("overseas_avail_qty")))
            hv = max(0.0, safe_float(val.get("货值") if "货值" in val else val.get("stock_value_cny") or val.get("value")))
        else:
            ds, qty, hv = 0.0, 0, 0.0
        avail_qty += qty
        stock_val += hv
        zero_cnt += int(ds <= 0.0)
    return sku_set, len(entries), avail_qty, stock_val, zero_cnt


def extract_jiti_trends(hermes_root: Path, *, jiti_days: int = 15) -> tuple[list[dict[str, Any]], set[str], dict[str, Any]]:
    """读取最近 jiti_days 个有效日的 12.2 计提快照（跳过 rejected_dates.json 与非日期文件）。"""
    jiti_dir = hermes_root / REL_JT_HISTORY_DIR
    if not jiti_dir.is_dir():
        return [], set(), _src_meta("JT", "12.2 计提名单 15 日趋势", warnings=["未找到 12.2 计提历史目录"])

    rejected = _load_rejected_jiti_dates(jiti_dir)
    valid = sorted([(m.group(1), f) for f in jiti_dir.iterdir() if f.is_file() and (m := _DATE10_JSON_RE.match(f.name)) and m.group(1) not in rejected])
    keep_n = max(1, int(jiti_days))
    window_files = valid[-(keep_n + 1) :]
    trends: list[dict[str, Any]] = []
    latest_skus: set[str] = set()
    prev_val: float | None = None
    raw_total = 0
    jiti_warnings: list[str] = []

    for idx, (dstr, fpath) in enumerate(window_files):
        skus, cnt, qty, val, zcnt = _parse_jiti_day_payload(json.loads(fpath.read_text(encoding="utf-8-sig")))
        raw_total += cnt
        if skus:
            latest_skus = skus
        elif idx == len(window_files) - 1 and cnt > 0 and not latest_skus:
            jiti_warnings.append("最新 12.2 计提快照为纯指标 rows 列表（不含子SKU键），仅更新 15 日趋势曲线")
        trends.append({
            "biz_date": dstr, "sku_count": cnt, "overseas_avail_qty": qty, "public_pool_qty": 0,
            "stock_value_cny": round(val, 6),
            "daily_consumed_cny": round(max(0.0, prev_val - val) if prev_val is not None else 0.0, 6),
            "zero_sales_count": zcnt,
        })
        prev_val = val

    rows = trends[-keep_n:]
    return rows, latest_skus, _src_meta("JT", "12.2 计提名单 15 日趋势", latest_file=window_files[-1][1].name if window_files else "", file_count=len(rows), date_range=[rows[0]["biz_date"], rows[-1]["biz_date"]] if rows else [], raw_rows=raw_total, warnings=jiti_warnings)


# --- CT：清仓月度目标（calculation.json · V6） ---

def extract_clearance_targets(hermes_root: Path, *, dept_owner_map: Mapping[str, str], core_owners: set[str], sp_primary_dept: Mapping[str, str], sp_primary_tier: Mapping[str, str], p04_accrual_by_sp: Mapping[str, Mapping[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """解析最新 dec_run_YYYYMMDD/calculation.json 并按运营聚合月度清仓目标与消耗。"""
    ct_root = hermes_root / REL_CT_DAILY_DIR
    cands = [
        (m.group(1) if (m := _DATE8_RE.search(e.name)) else "", int(e.name.startswith("dec_run_")), e.name, e / "calculation.json")
        for e in (ct_root.iterdir() if ct_root.is_dir() else ())
        if e.is_dir() and (e / "calculation.json").is_file()
    ]
    if not cands:
        return [], _src_meta("CT", "清仓月度目标追踪", warnings=["未找到清仓月度目标 calculation.json"])

    d8, _, _, calc_path = max(cands)
    raw = json.loads(calc_path.read_text(encoding="utf-8-sig"))
    targets_list = raw.get("targets") if isinstance(raw.get("targets"), list) else []
    daily_list = raw.get("daily") if isinstance(raw.get("daily"), list) else []
    by_sp: dict[str, dict[str, Any]] = {}
    dates_seen: list[str] = []

    for t in targets_list:
        if not isinstance(t, dict) or not (sp := safe_str(t.get("salesperson"))):
            continue
        cost_t = next((safe_float(t[tk]) for tk in ("december_cost_target", "monthly_cost_target", "cost_target", "november_cost_target", "target_value_cny") if t.get(tk) is not None), 0.0)
        if cost_t <= 0.0:
            cost_t = next((safe_float(v) for k, v in t.items() if k.endswith("_cost_target") and v is not None), 0.0)
        cur = by_sp.setdefault(sp, {"supervisor": safe_str(t.get("supervisor")), "target": 0.0, "consumed": 0.0, "sales": 0.0})
        cur["target"] += cost_t
        cur["supervisor"] = cur["supervisor"] or safe_str(t.get("supervisor"))

    for drow in daily_list:
        if not isinstance(drow, dict) or not (sp := safe_str(drow.get("salesperson"))):
            continue
        if (dd := parse_date_any(drow.get("date"))):
            dates_seen.append(dd)
        cur = by_sp.setdefault(sp, {"supervisor": safe_str(drow.get("supervisor")), "target": 0.0, "consumed": 0.0, "sales": 0.0})
        cur["consumed"] += safe_float(drow["consumed_cost"]) if drow.get("consumed_cost") is not None else (safe_float(drow.get("taotai_cost")) + safe_float(drow.get("clearance_cost")))
        cur["sales"] += safe_float(drow.get("sales_amount"))

    dates_seen.sort()
    month_tag = dates_seen[-1][:7] if dates_seen else (f"{d8[:4]}-{d8[4:6]}" if len(d8) == 8 else safe_str(raw.get("month"))[:7])
    rows = []
    for sp, info in sorted(by_sp.items()):
        sp_norm = normalize_salesperson_key(sp)
        dept_name = sp_primary_dept.get(sp) or (sp_primary_dept.get(sp_norm, "") if sp_norm else "")
        biz_owner = dept_owner_map.get(dept_name, "") or info["supervisor"]
        acc = p04_accrual_by_sp.get(sp) or {}
        rows.append({
            "month_tag": month_tag, "dept_name": dept_name, "biz_owner": biz_owner, "salesperson_raw": sp,
            "is_transition_dept": (not biz_owner) or (biz_owner not in core_owners),
            "goods_tier": sp_primary_tier.get(sp, "纯小货"),
            "target_value_cny": round(info["target"], 6), "consumed_value_cny": round(info["consumed"], 6),
            "clearance_sales_cny": round(info["sales"], 6), "accrual_sku_count": int(acc.get("accrual_sku_count") or 0),
            "accrual_stock_value_cny": round(float(acc.get("accrual_stock_value_cny") or 0.0), 6),
            "zero_sales_accrual_count": int(acc.get("zero_sales_accrual_count") or 0),
        })
    dr = [dates_seen[0], dates_seen[-1]] if dates_seen else ([f"{d8[:4]}-{d8[4:6]}-{d8[6:8]}"] * 2 if len(d8) == 8 else [])
    return rows, _src_meta("CT", "清仓月度目标追踪", latest_file=f"{calc_path.parent.name}/{calc_path.name}", file_count=1, date_range=dr, raw_rows=len(targets_list) + len(daily_list))


# --- LS：小货 Listing 统计 + 可选 PG16 店铺主档 + F01 近 7 天利用率 ---

def _pick_latest_md_col(headers: Sequence[str], prefixes: Sequence[str]) -> tuple[int | None, str]:
    matched = [(int(m.group(1)), int(m.group(2)), idx, f"{int(m.group(1))}.{int(m.group(2))}") for idx, h in enumerate(headers) if any(h.strip().startswith(p) for p in prefixes) and (m := _MD_SUFFIX_RE.search(h.strip()))]
    if not matched:
        return None, ""
    has_wrap = (12 in {x[0] for x in matched}) and any(x[0] <= 3 for x in matched)
    best = max(matched, key=lambda x: (x[0] + 12 if (has_wrap and x[0] <= 3) else x[0], x[1], x[2]))
    return best[2], best[3]


def _read_sheet_rows(path: Path, sheet_name: str, *, prefer_calamine: bool = True) -> tuple[list[str], list[Sequence[Any]]]:
    headers: list[str] = []
    body: list[Sequence[Any]] = []
    for row in iter_excel_sheet_rows(path, sheet_name=sheet_name, sheet_prefixes=(sheet_name,), prefer_calamine=prefer_calamine):
        if not headers:
            if any(c is not None and str(c).strip() != "" for c in row):
                headers = [safe_str(c) for c in row]
        elif any(c is not None and str(c).strip() != "" for c in row):
            body.append(row)
    return headers, body


def extract_shop_listing(hermes_root: Path, *, dept_owner_map: Mapping[str, str], core_owners: set[str], f01_shop_7d: Mapping[str, Mapping[str, Any]], f01_shop_meta: Mapping[str, Mapping[str, Any]], pg_shop_master: Mapping[str, Mapping[str, Any]] | None = None, prefer_calamine: bool = True, unknown_platform: dict[str, int] | None = None, unknown_country: dict[str, int] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """读取小货 Listing 全量留存（店铺维 + 销售员维）并合并 PG16 店铺主档与 F01 近 7 天利用率。"""
    xlsx_path = hermes_root / REL_LS_WORKBOOK
    warnings: list[str] = []
    sp_weekly: dict[str, tuple[int, int]] = {}
    ls_by_shop: dict[str, dict[str, Any]] = {}
    raw_rows, latest_md = 0, ""

    def _c(r: Sequence[Any], i: int | None) -> Any:
        return r[i] if (i is not None and i < len(r)) else None

    if xlsx_path.is_file():
        sp_h, sp_b = _read_sheet_rows(xlsx_path, "销售员维度-listing", prefer_calamine=prefer_calamine)
        if sp_h:
            sp_cm, _ = resolve_header_map(sp_h, {"salesperson": ("销售员",), "target": ("刊登量目标", "周刊登目标")})
            act_i, _ = _pick_latest_md_col(sp_h, ("实际刊登量",))
            for row in sp_b:
                if (sp := safe_str(_c(row, sp_cm.get("salesperson")))):
                    sp_weekly[sp] = (max(0, safe_int(_c(row, sp_cm.get("target")))), max(0, safe_int(_c(row, act_i))))

        sh_h, sh_b = _read_sheet_rows(xlsx_path, "店铺维度-listing", prefer_calamine=prefer_calamine)
        if sh_h:
            sh_cm, _ = resolve_header_map(sh_h, {"shop_name": ("店铺名称", "店铺"), "salesperson": ("销售员", "店铺负责人"), "supervisor": ("主管", "负责人"), "platform": ("平台", "所属平台"), "country": ("国家", "站点"), "quota": ("刊登额度",), "online": ("在线数量",)})
            hot_i, md1 = _pick_latest_md_col(sh_h, ("①爆款", "爆款"))
            eff_i, md2 = _pick_latest_md_col(sh_h, ("②有效", "有效"))
            new_i, md3 = _pick_latest_md_col(sh_h, ("③刊登量(近三个月）", "③刊登量(近三个月)", "③刊登量"))
            tot_i, md4 = _pick_latest_md_col(sh_h, ("总计",))
            latest_md = md4 or md1 or md2 or md3
            for row in sh_b:
                if not (shop := safe_str(_c(row, sh_cm.get("shop_name")))):
                    continue
                raw_rows += 1
                online_v = max(0, safe_int(_c(row, sh_cm.get("online"))))
                tot_v = max(0, safe_int(_c(row, tot_i))) if tot_i is not None else online_v
                ls_by_shop[shop] = {
                    "salesperson_raw": safe_str(_c(row, sh_cm.get("salesperson"))), "supervisor_raw": safe_str(_c(row, sh_cm.get("supervisor"))),
                    "platform": normalize_platform(_c(row, sh_cm.get("platform")), fallback_text=shop, unknown_tracker=unknown_platform),
                    "country": normalize_country(_c(row, sh_cm.get("country")), shop_name=shop, unknown_tracker=unknown_country),
                    "listing_quota": max(0, safe_int(_c(row, sh_cm.get("quota")))), "total_listings": tot_v or online_v,
                    "effective_listings": max(0, safe_int(_c(row, eff_i))), "hot_listings": max(0, safe_int(_c(row, hot_i))),
                    "new_listings_90d": max(0, safe_int(_c(row, new_i))),
                }
    else:
        warnings.append(f"未找到小货 Listing 统计表 {xlsx_path.name}")

    pg_map = pg_shop_master or {}
    out_rows = []
    for shop in sorted(set(ls_by_shop) | set(pg_map) | set(f01_shop_meta)):
        ls, pg, f01m, f7 = ls_by_shop.get(shop) or {}, pg_map.get(shop) or {}, f01_shop_meta.get(shop) or {}, f01_shop_7d.get(shop) or {}
        plat = ls.get("platform") or normalize_platform(pg.get("platform"), fallback_text=shop) or f01m.get("platform", "")
        country = ls.get("country") or normalize_country(pg.get("country"), shop_name=shop) or f01m.get("country", "")
        sp_raw = ls.get("salesperson_raw") or safe_str(pg.get("salesperson_raw")) or f01m.get("salesperson_raw", "")
        dept_name = safe_str(pg.get("dept_name")) or f01m.get("dept_name", "")
        biz_owner = dept_owner_map.get(dept_name, "") or ls.get("supervisor_raw", "")
        is_3pf = bool(pg["is_3pf"]) if "is_3pf" in pg else ("3pf" in shop.lower())
        wk_tgt, wk_act = sp_weekly.get(sp_raw, (0, 0))
        out_rows.append({
            "shop_name": shop, "country": country, "platform": plat, "goods_tier": f01m.get("goods_tier") or "纯小货",
            "warehouse_type": normalize_warehouse_type(pg.get("warehouse_type")) if pg.get("warehouse_type") else (f01m.get("warehouse_type") or "海外仓"),
            "dept_name": dept_name, "biz_owner": biz_owner, "salesperson_raw": sp_raw,
            "is_transition_dept": (not biz_owner) or (biz_owner not in core_owners),
            "shop_status": safe_str(pg.get("shop_status")) or "开启", "is_3pf": is_3pf,
            "is_vn3pf": bool(pg["is_vn3pf"]) if "is_vn3pf" in pg else (country == "VN" and is_3pf),
            "open_days": int(pg["open_days"]) if (pg.get("open_days") is not None) else 180,
            "listing_quota": int(ls.get("listing_quota") or 0), "total_listings": int(ls.get("total_listings") or 0),
            "effective_listings": int(ls.get("effective_listings") or 0), "hot_listings": int(ls.get("hot_listings") or 0),
            "new_listings_90d": int(ls.get("new_listings_90d") or 0),
            "weekly_listing_target": wk_tgt, "weekly_listing_actual": wk_act,
            "utilization_7d_pct": round(min(100.0, int(f7.get("active_days") or 0) / 7.0 * 100.0), 1),
            "is_zero_order_7d": int(f7.get("order_cnt") or 0) == 0,
        })
    return out_rows, _src_meta("LS", "小货 Listing 与店铺主档", latest_file=xlsx_path.name if xlsx_path.is_file() else "", file_count=int(xlsx_path.is_file()), date_range=[latest_md, latest_md] if latest_md else [], raw_rows=raw_rows, warnings=warnings)


# --- PG16 只读台账与店铺主档（仅 --with-pg 延迟 import，失败优雅降级） ---

def _connect_pg_readonly(dsn: str) -> Any:
    try:
        import psycopg  # type: ignore[import-not-found]
        conn = psycopg.connect(dsn, connect_timeout=8)
    except ImportError:
        import psycopg2  # type: ignore[import-not-found]
        conn = psycopg2.connect(dsn, connect_timeout=8)
    with conn.cursor() as cur:
        cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    conn.commit()
    return conn


def fetch_pg_metadata(hermes_root: Path) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    """查询 PG16 meta.ingest_file_batch 与 dim.erp_shop_master_daily（绝不打印/回传 DSN）。"""
    warnings, batches, shop_master = [], [], {}
    root_str = str(hermes_root)
    added = root_str not in sys.path
    if added:
        sys.path.insert(0, root_str)
    conn = None
    try:
        from scripts.hermes_core_source_ingest import load_pg_dsn  # type: ignore[import-not-found]
        if not (dsn := load_pg_dsn()):
            return batches, shop_master, ["PG16 load_pg_dsn 返回空，已降级为仅文件级健康度"]
        conn = _connect_pg_readonly(dsn)
        with conn.cursor() as cur:
            try:
                cur.execute(
                    "SELECT DISTINCT ON (source_system, dataset_name) "
                    "source_system, dataset_name, status, biz_date, row_count, ingested_at "
                    "FROM meta.ingest_file_batch "
                    "ORDER BY source_system, dataset_name, biz_date DESC NULLS LAST, ingested_at DESC NULLS LAST"
                )
                for r in cur.fetchall():
                    batches.append({
                        "source_system": safe_str(r[0]), "dataset_name": safe_str(r[1]), "status": safe_str(r[2]),
                        "biz_date": parse_date_any(r[3]) or "", "row_count": safe_int(r[4]),
                        "updated_at": r[5].isoformat() if hasattr(r[5], "isoformat") else safe_str(r[5]),
                    })
            except Exception as exc:
                conn.rollback()
                warnings.append(f"读取 PG16 meta.ingest_file_batch 失败（{type(exc).__name__}）")

            try:
                cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='dim' AND table_name='erp_shop_master_daily'")
                avail = {str(r[0]) for r in cur.fetchall()}
                if "shop_name" in avail:
                    dcol = "biz_date" if "biz_date" in avail else ("snapshot_date" if "snapshot_date" in avail else "")
                    want = [c for c in ("shop_name", "platform", "country", "shop_status", "salesperson_raw", "salesperson", "dept_name", "warehouse_type", "open_days", "open_date", "is_3pf", "is_vn3pf") if c in avail]
                    where = f"WHERE {dcol}=(SELECT MAX({dcol}) FROM dim.erp_shop_master_daily)" if dcol else ""
                    cur.execute(f"SELECT {', '.join(want)} FROM dim.erp_shop_master_daily {where}")
                    today_ref = date.today()
                    for row in cur.fetchall():
                        rec = dict(zip(want, row))
                        if not (sname := safe_str(rec.get("shop_name"))):
                            continue
                        od_int: int | None = None
                        if rec.get("open_days") is not None and str(rec["open_days"]).strip() != "":
                            try:
                                od_int = int(round(float(rec["open_days"])))
                            except (TypeError, ValueError):
                                od_int = None
                        if od_int is None and rec.get("open_date") and (od_s := parse_date_any(rec["open_date"])):
                            od_int = max(0, (today_ref - date.fromisoformat(od_s)).days)
                        entry: dict[str, Any] = {
                            "platform": safe_str(rec.get("platform")), "country": safe_str(rec.get("country")),
                            "shop_status": safe_str(rec.get("shop_status")) or "开启",
                            "salesperson_raw": safe_str(rec.get("salesperson_raw") or rec.get("salesperson")),
                            "dept_name": safe_str(rec.get("dept_name")), "warehouse_type": safe_str(rec.get("warehouse_type")),
                            "open_days": od_int,
                            "is_3pf": bool(rec["is_3pf"]) if rec.get("is_3pf") is not None else ("3pf" in sname.lower()),
                        }
                        if rec.get("is_vn3pf") is not None:
                            entry["is_vn3pf"] = bool(rec["is_vn3pf"])
                        shop_master[sname] = entry
            except Exception as exc:
                conn.rollback()
                warnings.append(f"读取 PG16 dim.erp_shop_master_daily 失败（{type(exc).__name__}）")
    except Exception as exc:
        warnings.append(f"PG16 只读连接不可用，已降级为仅文件级健康度（{type(exc).__name__}）")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if added and root_str in sys.path:
            sys.path.remove(root_str)
    return batches, shop_master, warnings


def build_upstream_batches(file_sources: Sequence[Mapping[str, Any]], pg_batches: Sequence[Mapping[str, Any]], *, as_of_date: str, extracted_at: str) -> list[dict[str, Any]]:
    """合并 PG16 meta.ingest_file_batch 与文件源健康度，生成 upstream_batches 表行。"""
    rows: list[dict[str, Any]] = []
    ref_date = date.fromisoformat(as_of_date) if as_of_date and _DATE10_NAME_RE.match(as_of_date) else None
    seen_pg: set[str] = set()
    for b in pg_batches:
        ds, sys_name, b_status, b_date = safe_str(b.get("dataset_name")), safe_str(b.get("source_system")), safe_str(b.get("status")), safe_str(b.get("biz_date"))
        lag_bad = bool(ref_date and b_date and _DATE10_NAME_RE.match(b_date) and (ref_date - date.fromisoformat(b_date)).days > 1)
        skey = f"pg:{ds}"[:64]
        if skey in seen_pg:
            skey = f"pg:{sys_name}:{ds}"[:64]
        seen_pg.add(skey)
        rows.append({
            "source_key": skey, "source_code": sys_name[:16], "category": "warehouse", "source_name": f"{sys_name} / {ds}"[:140],
            "status": "ready" if (b_status in PG_SUCCESS_STATUSES and not lag_bad) else "degraded",
            "critical_for_release": False, "schedule_note": f"PG16 台账 ({b_date or '-'})"[:64],
            "row_count_note": f"{safe_int(b.get('row_count'))} 行"[:80],
            "detail": f"batch_status={b_status or 'unknown'}, biz_date={b_date or '-'}"[:255],
            "last_sync_at": safe_str(b.get("updated_at")) or extracted_at,
        })
    for src in file_sources:
        key, label, latest_file = safe_str(src.get("key")), safe_str(src.get("label")), safe_str(src.get("latest_file"))
        dr, raw_rows, warns = src.get("date_range") or [], safe_int(src.get("raw_rows")), src.get("warnings") or []
        latest_d = safe_str(dr[-1]) if dr else ""
        lag_bad = bool(ref_date and latest_d and _DATE10_NAME_RE.match(latest_d) and (ref_date - date.fromisoformat(latest_d)).days > 1)
        parts = [f"file={latest_file or 'missing'}"] + ([f"range={dr[0]}..{dr[-1]}"] if dr else []) + ([f"warn={warns[0]}"] if warns else [])
        rows.append({
            "source_key": f"file:{key.lower()}"[:64], "source_code": key[:16], "category": "pipeline",
            "source_name": (label or key)[:140], "status": "ready" if (latest_file and raw_rows > 0 and not lag_bad) else "degraded",
            "critical_for_release": key in CRITICAL_PIPELINE_KEYS, "schedule_note": f"文件数 {safe_int(src.get('file_count'))}"[:64],
            "row_count_note": f"{raw_rows} 行"[:80], "detail": "; ".join(parts)[:255], "last_sync_at": extracted_at,
        })
    return rows
