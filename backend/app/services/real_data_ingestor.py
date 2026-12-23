from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import openpyxl

from ..config import Settings, load_settings
from ..time_utils import BJ_TZ, bj_now
from .real_snapshot_hermes import (
    discover_s1_latest,
    discover_s2_hermes_readback,
    find_s3_workbook,
    is_s2_readback_file,
    parse_s2_execution_readback,
)
from .rules_catalog import get_reprice_reason_suggestion

logger = logging.getLogger(__name__)

CACHE_SCHEMA = "real_snapshot.v1"

_DATE8_RE = re.compile(r"(20\d{6})")
_DATE10_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")
_BRACKET_RE = re.compile(r"[\(（\[【][^\)）\]】]*[\)）\]】]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORKDIR_TS_RE = re.compile(r"(20\d{6})_(\d{6})")

SOURCE_SPECS: dict[str, dict[str, Any]] = {
    "reprice_tracking": {
        "key": "reprice_tracking",
        "label": "定位与自动调价效果追踪",
        "env_var": "REPRICE_TRACKING_DIR",
        "stale_after_hours": 192,
    },
    "big_goods_exec": {
        "key": "big_goods_exec",
        "label": "大货20天缺口降价执行回执",
        "env_var": "BIG_GOODS_EXEC_ROOT",
        "stale_after_hours": 168,
    },
    "unshipped_automation": {
        "key": "unshipped_automation",
        "label": "AIBP00704 未发货亏损与缺货自动化",
        "env_var": "UNSHIPPED_DELIVERY_ROOT",
        "stale_after_hours": 14,
    },
}

S2_STATUS_MAP: dict[str, str] = {
    "调价成功": "success",
    "成功": "success",
    "调价失败": "failed",
    "失败": "failed",
    "调价中": "pending",
    "队列中": "pending",
    "未入库/拦截": "not_entered",
    "未入库": "not_entered",
    "拦截": "not_entered",
    "success": "success",
    "failed": "failed",
    "pending": "pending",
    "not_entered": "not_entered",
}

_LOCKS: dict[str, threading.Lock] = {k: threading.Lock() for k in SOURCE_SPECS}
_MEM_CACHE: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


def clear_memory_cache() -> None:
    """清空进程内节流缓存（测试或重置用）。"""
    _MEM_CACHE.clear()


# ============================================================================
# 通用解析与安全工具
# ============================================================================


def _now_iso() -> str:
    return bj_now().replace(microsecond=0).isoformat()


def _mtime_iso(path: Path) -> str:
    ts = path.stat().st_mtime
    return datetime.fromtimestamp(ts, tz=BJ_TZ).replace(microsecond=0).isoformat()


def _parse_bj_datetime(raw: str | None) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            dt = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=BJ_TZ)
            else:
                dt = dt.astimezone(BJ_TZ)
            return dt
        except Exception:
            continue
    return None


def _compute_age_hours(generated_at: str | None) -> float | None:
    dt = _parse_bj_datetime(generated_at)
    if dt is None:
        return None
    delta = (bj_now() - dt).total_seconds() / 3600.0
    return round(max(0.0, delta), 1)


def _date8_to_iso(date8: str) -> str | None:
    if len(date8) == 8 and date8.isdigit():
        return f"{date8[:4]}-{date8[4:6]}-{date8[6:8]}"
    return None


def _extract_date8(name: str) -> str:
    matches = _DATE8_RE.findall(name or "")
    return max(matches) if matches else ""


def _pick_latest_file(files: list[Path]) -> Path | None:
    """按 8 位日期降序、同日最短文件名优先、再按 mtime 降序选取最新文件。"""
    valid: list[Path] = [f for f in files if f.is_file() and not f.name.startswith("~$")]
    if not valid:
        return None

    def _key(p: Path) -> tuple[str, int, int]:
        try:
            mtime_ns = p.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
        return (_extract_date8(p.name), -len(p.name), mtime_ns)

    return max(valid, key=_key)


def _file_fingerprint(paths: list[Path]) -> list[list[Any]]:
    fp: list[list[Any]] = []
    for p in paths:
        try:
            st = p.stat()
            fp.append([str(p), int(st.st_size), int(st.st_mtime_ns)])
        except OSError:
            fp.append([str(p), -1, -1])
    return fp


def _to_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _to_id_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, int) and not isinstance(val, bool):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        if val.is_integer():
            return str(int(val))
        return str(val)
    return str(val).strip()


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return None if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(val, str):
        s = val.strip().replace(",", "").replace("¥", "").replace("￥", "")
        if not s or s.lower() in {"-", "--", "null", "none", "nan", "n/a", "na"}:
            return None
        try:
            f = float(s)
            return None if (math.isnan(f) or math.isinf(f)) else f
        except ValueError:
            return None
    return None


def _to_int(val: Any) -> int | None:
    f = _to_float(val)
    return None if f is None else int(round(f))


def _ratio_to_pct(val: Any, digits: int = 2) -> float | None:
    """将比率（0.1991）转为百分数（19.91）；已带 % 后缀字符串直接解析；null 保持 None。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in {"-", "--", "null", "none", "nan", "n/a", "na"}:
            return None
        if s.endswith("%"):
            f = _to_float(s[:-1])
            return None if f is None else round(f, digits)
        f = _to_float(s)
        return None if f is None else round(f * 100.0, digits)
    f = _to_float(val)
    return None if f is None else round(f * 100.0, digits)


def _parse_pct_text(val: Any, digits: int = 2) -> float | None:
    """解析 '3.0%' 或数值比率：带 % 直接取数，否则 <=1.5 视作比率×100。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s or s.lower() in {"-", "--", "null", "none", "n/a"}:
            return None
        if s.endswith("%"):
            f = _to_float(s[:-1])
            return None if f is None else round(f, digits)
        f = _to_float(s)
        if f is None:
            return None
        return round(f * 100.0, digits) if abs(f) <= 1.5 else round(f, digits)
    f = _to_float(val)
    if f is None:
        return None
    return round(f * 100.0, digits) if abs(f) <= 1.5 else round(f, digits)


def strip_bracket_suffix(name: str) -> str:
    s = (name or "").strip()
    if not s:
        return ""
    return _BRACKET_RE.sub("", s).strip()


def split_supervisor_operator(raw: str) -> tuple[str, str, str]:
    """拆分 '主管/运营(XH)' → (supervisor_name, operator_name, operator_raw)。"""
    s = (raw or "").strip()
    if not s:
        return "", "", ""
    if "/" in s:
        sup_raw, op_raw = s.split("/", 1)
        sup_clean = strip_bracket_suffix(sup_raw)
        op_raw_clean = op_raw.strip()
        op_clean = strip_bracket_suffix(op_raw_clean)
        return sup_clean, op_clean, op_raw_clean
    return "", strip_bracket_suffix(s), s


def parse_json_resilient(path: Path) -> dict[str, Any]:
    """兼容 UTF-8 BOM 与命令行日志包裹（Duration: ... Command output: {...}）的 JSON 解析器。"""
    text = path.read_text(encoding="utf-8-sig")
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        idx = text.find("{")
        if idx < 0:
            raise ValueError(f"JSON 文件 {path.name} 未找到对象起始符 '{{'")
        obj, _ = json.JSONDecoder().raw_decode(text[idx:])
    if not isinstance(obj, dict):
        raise ValueError(f"JSON 根节点非对象：{path.name}")
    return obj


def _find_sheet_by_prefix(wb: openpyxl.Workbook, prefixes: tuple[str, ...]) -> Any | None:
    for prefix in prefixes:
        for name in wb.sheetnames:
            if name.strip().startswith(prefix):
                return wb[name]
    return None


def _iter_sheet_dicts(ws: Any) -> tuple[list[str], list[dict[str, Any]]]:
    """按表头名映射 Excel 行；完全空行自动跳过。"""
    rows_iter = ws.iter_rows(values_only=True)
    header_row = None
    for row in rows_iter:
        if any(cell is not None and str(cell).strip() != "" for cell in row):
            header_row = [str(cell).strip() if cell is not None else "" for cell in row]
            break
    if not header_row:
        return [], []

    records: list[dict[str, Any]] = []
    ncols = len(header_row)
    for row in rows_iter:
        if not row or not any(cell is not None and str(cell).strip() != "" for cell in row):
            continue
        rec: dict[str, Any] = {}
        for i in range(ncols):
            h = header_row[i]
            if not h:
                continue
            rec[h] = row[i] if i < len(row) else None
        records.append(rec)
    return header_row, records


def _get_col(row: dict[str, Any], *candidates: str, prefixes: tuple[str, ...] = (), contains: tuple[str, ...] = (), exclude_contains: tuple[str, ...] = ()) -> Any:
    """按精确名 / 前缀 / 包含关键字灵活查找列值（兼容表头括号说明微调）。"""
    for c in candidates:
        if c in row:
            return row[c]
    for p in prefixes:
        for k, v in row.items():
            if k.startswith(p):
                return v
    for kw in contains:
        for k, v in row.items():
            if kw in k and not any(ex in k for ex in exclude_contains):
                return v
    return None


def _read_cache(cache_path: Path) -> dict[str, Any] | None:
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("schema") == CACHE_SCHEMA and isinstance(data.get("payload"), dict):
            return data
    except Exception as exc:
        logger.warning("读取实盘缓存失败 %s: %s", cache_path.name, exc)
    return None


def _write_cache_atomic(cache_path: Path, source_key: str, fingerprint: list[list[Any]], payload: dict[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cache_path.parent / f".{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    envelope = {
        "schema": CACHE_SCHEMA,
        "source_key": source_key,
        "fingerprint": fingerprint,
        "parsed_at": _now_iso(),
        "payload": payload,
    }
    try:
        tmp_path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, cache_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _sanitize_public_message(msg: str) -> str:
    """兜底脱敏：防止任何服务器文件路径（Windows 盘符或 POSIX 绝对路径）进入非管理员响应。"""
    s = (msg or "").strip()
    if not s:
        return ""
    s = re.sub(r"[A-Za-z]:[\\/][^\s'\"`，,；;）)\]]+", "[已脱敏路径]", s)
    s = re.sub(r"(?<![A-Za-z0-9_:])/(?:home|var|tmp|etc|opt|srv|usr|mnt|data|Users)/[^\s'\"`，,；;）)\]]+", "[已脱敏路径]", s)
    return s


def _build_source_meta(
    source_key: str,
    status: str,
    generated_at: str | None = None,
    data_as_of: str | None = None,
    file_name: str = "",
    file_path: str = "",
    parsed_at: str | None = None,
    row_counts: dict[str, Any] | None = None,
    message: str = "",
    public_message: str | None = None,
) -> dict[str, Any]:
    spec = SOURCE_SPECS[source_key]
    age_hours = _compute_age_hours(generated_at)
    final_status = status
    final_message = message
    final_public_message = message if public_message is None else public_message
    if status == "fresh" and age_hours is not None and age_hours > spec["stale_after_hours"]:
        final_status = "stale"
        stale_msg = f"数据已过期（{age_hours:.1f} 小时前产出，阈值 {spec['stale_after_hours']} 小时）"
        final_message = stale_msg
        final_public_message = stale_msg
    return {
        "key": spec["key"],
        "label": spec["label"],
        "env_var": spec["env_var"],
        "status": final_status,
        "generated_at": generated_at,
        "data_as_of": data_as_of,
        "file_name": file_name,
        "file_path": file_path,
        "parsed_at": parsed_at,
        "age_hours": age_hours,
        "stale_after_hours": spec["stale_after_hours"],
        "row_counts": row_counts or {},
        "message": final_message,
        "public_message": _sanitize_public_message(final_public_message),
    }


def _recompute_source_freshness(meta: dict[str, Any]) -> dict[str, Any]:
    """返回元信息副本并按当前时刻重算 age_hours 与过期状态。"""
    out = dict(meta)
    spec = SOURCE_SPECS[out["key"]]
    age_hours = _compute_age_hours(out.get("generated_at"))
    out["age_hours"] = age_hours
    if out.get("status") == "fresh" and age_hours is not None and age_hours > spec["stale_after_hours"]:
        out["status"] = "stale"
        stale_msg = f"数据已过期（{age_hours:.1f} 小时前产出，阈值 {spec['stale_after_hours']} 小时）"
        out["message"] = stale_msg
        out["public_message"] = stale_msg
    return out


def public_source_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """普通业务接口使用的 source 结构：严禁暴露 file_path / env_var 或异常原文路径。"""
    m = _recompute_source_freshness(meta)
    pub_msg = m.get("public_message")
    if pub_msg is None:
        pub_msg = _sanitize_public_message(str(m.get("message", "")))
    return {
        "key": m["key"],
        "label": m["label"],
        "status": m["status"],
        "generated_at": m.get("generated_at"),
        "data_as_of": m.get("data_as_of"),
        "file_name": m.get("file_name", ""),
        "parsed_at": m.get("parsed_at"),
        "age_hours": m.get("age_hours"),
        "stale_after_hours": m["stale_after_hours"],
        "message": pub_msg,
    }


def _admin_source_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """管理员哨兵使用的完整结构（含 env_var、file_path、row_counts）。"""
    m = _recompute_source_freshness(meta)
    return {
        "key": m["key"],
        "label": m["label"],
        "status": m["status"],
        "env_var": m["env_var"],
        "file_path": m.get("file_path", ""),
        "file_name": m.get("file_name", ""),
        "generated_at": m.get("generated_at"),
        "data_as_of": m.get("data_as_of"),
        "parsed_at": m.get("parsed_at"),
        "age_hours": m.get("age_hours"),
        "stale_after_hours": m["stale_after_hours"],
        "row_counts": m.get("row_counts") or {},
        "message": m.get("message", ""),
    }


# ============================================================================
# S1：定位与自动调价效果追踪（reprice_tracking）
# ============================================================================


def _empty_s1_payload() -> dict[str, Any]:
    return {
        "workbook_url": "",
        "data_freshness": {},
        "scenarios": [],
        "generated_at": None,
        "data_as_of": None,
        "file_name": "",
        "file_path": "",
        "row_counts": {},
    }


def _parse_s1_file(json_path: Path) -> dict[str, Any]:
    raw = parse_json_resilient(json_path)
    freshness = raw.get("data_freshness") if isinstance(raw.get("data_freshness"), dict) else {}
    generated_at = _to_str(raw.get("generated_at")) or _mtime_iso(json_path)
    data_as_of = (
        _to_str(freshness.get("p04_latest_date"))
        or _to_str(raw.get("run_date"))
        or _date8_to_iso(_extract_date8(json_path.name))
        or _mtime_iso(json_path)[:10]
    )
    workbook_url = _to_str((raw.get("online_workbook") or {}).get("workbook_url"))

    scenarios: list[dict[str, Any]] = []

    # 场景 1：小货清仓 T2~T5 降价
    s1_raw = raw.get("scenario_1_small_clearance")
    if isinstance(s1_raw, dict):
        eff = s1_raw.get("effective_summary") or {}
        ctrl = s1_raw.get("control_summary") or {}
        tiers: list[dict[str, Any]] = []
        by_tier = s1_raw.get("by_tier")
        if isinstance(by_tier, dict):
            for tier_name, td in by_tier.items():
                if not isinstance(td, dict):
                    continue
                tiers.append(
                    {
                        "tier": str(tier_name),
                        "sku_count": _to_int(td.get("sku_count")),
                        "succeeded_links": _to_int(td.get("succeeded_links")),
                        "failed_links": _to_int(td.get("failed_links")),
                        "avg_price_change_pct": _ratio_to_pct(td.get("avg_price_change_pct")),
                        "delta_daily_pct": _ratio_to_pct(td.get("delta_daily_pct")),
                        "spot_depleted_pct": _ratio_to_pct(td.get("spot_depleted_pct")),
                        "spot_depleted": _to_float(td.get("spot_depleted")),
                        "weighted_spot_turnover_t0": _to_float(td.get("weighted_spot_turnover_t0")),
                        "weighted_spot_turnover_post": _to_float(td.get("weighted_spot_turnover_post")),
                        "broken_zero_count": _to_int(td.get("broken_zero_count")),
                    }
                )
        scenarios.append(
            {
                "key": "small_clearance",
                "label": "小货清仓 T2~T5 降价",
                "source_mode": _to_str(s1_raw.get("source_mode")),
                "sku_count": _to_int(eff.get("sku_count")),
                "succeeded_links": _to_int(eff.get("succeeded_links")),
                "failed_links": _to_int(eff.get("failed_links")),
                "avg_price_change_pct": _ratio_to_pct(eff.get("avg_price_change_pct")),
                "control_sku_count": _to_int(ctrl.get("sku_count")),
                "headline": {
                    "label": "日销变化",
                    "effective_pct": _ratio_to_pct(eff.get("delta_daily_pct")),
                    "control_pct": _ratio_to_pct(ctrl.get("delta_daily_pct")),
                },
                "metrics": [
                    {
                        "key": "spot_depleted_pct",
                        "label": "现货去化率",
                        "effective": _ratio_to_pct(eff.get("spot_depleted_pct")),
                        "control": _ratio_to_pct(ctrl.get("spot_depleted_pct")),
                        "unit": "pct",
                    },
                    {
                        "key": "spot_depleted",
                        "label": "现货去化件数",
                        "effective": _to_float(eff.get("spot_depleted")),
                        "control": _to_float(ctrl.get("spot_depleted")),
                        "unit": "qty",
                    },
                    {
                        "key": "weighted_spot_turnover_t0",
                        "label": "调前现货周转",
                        "effective": _to_float(eff.get("weighted_spot_turnover_t0")),
                        "control": _to_float(ctrl.get("weighted_spot_turnover_t0")),
                        "unit": "days",
                    },
                    {
                        "key": "weighted_spot_turnover_post",
                        "label": "调后现货周转",
                        "effective": _to_float(eff.get("weighted_spot_turnover_post")),
                        "control": _to_float(ctrl.get("weighted_spot_turnover_post")),
                        "unit": "days",
                    },
                    {
                        "key": "broken_zero_count",
                        "label": "破零 SKU 数",
                        "effective": _to_int(eff.get("broken_zero_count")),
                        "control": _to_int(ctrl.get("broken_zero_count")),
                        "unit": "count",
                    },
                    {
                        "key": "break_zero_rate_pct",
                        "label": "破零率",
                        "effective": _ratio_to_pct(eff.get("break_zero_rate")),
                        "control": _ratio_to_pct(ctrl.get("break_zero_rate")),
                        "unit": "pct",
                    },
                    {
                        "key": "inv_value_depleted",
                        "label": "现货去化货值",
                        "effective": _to_float(eff.get("inv_value_depleted")),
                        "control": _to_float(ctrl.get("inv_value_depleted")),
                        "unit": "cny",
                    },
                    {
                        "key": "recovered_healthy_rate_pct",
                        "label": "恢复健康率",
                        "effective": _ratio_to_pct(eff.get("recovered_healthy_rate")),
                        "control": _ratio_to_pct(ctrl.get("recovered_healthy_rate")),
                        "unit": "pct",
                    },
                ],
                "tiers": tiers,
                "pending_fields": [],
            }
        )

    # 场景 2：大货 0 单销降价 10%
    s2_raw = raw.get("scenario_2_big_goods") or raw.get("scenario_2_big_goods_zero_sales")
    traj_len = 0
    if isinstance(s2_raw, dict):
        eff = s2_raw.get("effective_summary") or {}
        ctrl = s2_raw.get("control_summary") or {}
        trajectory: list[dict[str, Any]] = []
        for item in s2_raw.get("daily_trajectory") or []:
            if not isinstance(item, dict):
                continue
            trajectory.append(
                {
                    "date": _to_str(item.get("date")),
                    "phase": _to_str(item.get("phase")),
                    "all_active_skus": _to_int(item.get("all_active_skus")),
                    "all_order_qty": _to_float(item.get("all_order_qty")),
                    "effective_active_skus": _to_int(item.get("effective_active_skus")),
                    "effective_order_qty": _to_float(item.get("effective_order_qty")),
                    "sum_inv": _to_float(item.get("sum_inv")),
                }
            )
        traj_len = len(trajectory)
        sites: list[dict[str, Any]] = []
        by_site = s2_raw.get("by_site_effective")
        if isinstance(by_site, dict):
            for site_name, sd in by_site.items():
                if not isinstance(sd, dict):
                    continue
                sites.append(
                    {
                        "site": str(site_name),
                        "sku_count": _to_int(sd.get("sku_count")),
                        "succeeded_links": _to_int(sd.get("succeeded_links")),
                        "failed_links": _to_int(sd.get("failed_links")),
                        "b01_pre7_sum_daily": _to_float(sd.get("b01_pre7_sum_daily")),
                        "b01_post_sum_daily": _to_float(sd.get("b01_post_sum_daily")),
                        "delta_daily_pct": _ratio_to_pct(sd.get("b01_delta_daily_pct")),
                        "broken_zero_count": _to_int(sd.get("broken_zero_b01_count")),
                        "stock_depleted_pct": _ratio_to_pct(sd.get("stock_depleted_pct")),
                    }
                )
        scenarios.append(
            {
                "key": "big_goods_zero_sales",
                "label": "大货 0 单销降价 10%",
                "maturity_label": _to_str(s2_raw.get("maturity_label")),
                "sku_count": _to_int(eff.get("sku_count")),
                "succeeded_links": _to_int(eff.get("succeeded_links")),
                "failed_links": _to_int(eff.get("failed_links")),
                "avg_price_change_pct": _ratio_to_pct(eff.get("avg_price_change_pct")),
                "control_sku_count": _to_int(ctrl.get("sku_count")),
                "headline": {
                    "label": "日销变化",
                    "effective_pct": _ratio_to_pct(eff.get("b01_delta_daily_pct")),
                    "control_pct": _ratio_to_pct(ctrl.get("b01_delta_daily_pct")),
                },
                "metrics": [
                    {
                        "key": "b01_pre7_sum_daily",
                        "label": "调前日销",
                        "effective": _to_float(eff.get("b01_pre7_sum_daily")),
                        "control": _to_float(ctrl.get("b01_pre7_sum_daily")),
                        "unit": "qty",
                    },
                    {
                        "key": "b01_post_sum_daily",
                        "label": "调后日销",
                        "effective": _to_float(eff.get("b01_post_sum_daily")),
                        "control": _to_float(ctrl.get("b01_post_sum_daily")),
                        "unit": "qty",
                    },
                    {
                        "key": "break_zero_b01_rate_pct",
                        "label": "破零率",
                        "effective": _ratio_to_pct(eff.get("break_zero_b01_rate")),
                        "control": _ratio_to_pct(ctrl.get("break_zero_b01_rate")),
                        "unit": "pct",
                    },
                    {
                        "key": "stock_depleted_pct",
                        "label": "库存去化率",
                        "effective": _ratio_to_pct(eff.get("stock_depleted_pct")),
                        "control": _ratio_to_pct(ctrl.get("stock_depleted_pct")),
                        "unit": "pct",
                    },
                    {
                        "key": "weighted_turnover_b01_pre7",
                        "label": "调前加权周转",
                        "effective": _to_float(eff.get("weighted_turnover_b01_pre7")),
                        "control": _to_float(ctrl.get("weighted_turnover_b01_pre7")),
                        "unit": "days",
                    },
                    {
                        "key": "weighted_turnover_b01_post",
                        "label": "调后加权周转",
                        "effective": _to_float(eff.get("weighted_turnover_b01_post")),
                        "control": _to_float(ctrl.get("weighted_turnover_b01_post")),
                        "unit": "days",
                    },
                ],
                "trajectory": trajectory,
                "sites": sites,
                "pending_fields": [],
            }
        )

    # 场景 3：小货利润款 T1 提价至 8%
    s3_raw = raw.get("scenario_3_small_profit_raise")
    if isinstance(s3_raw, dict):
        eff = s3_raw.get("effective_summary") or {}
        ctrl = s3_raw.get("control_summary") or {}
        pending_candidates = ["delta_profit_yuan", "weighted_margin_post", "sum_profit_post", "delta_weighted_margin_pp"]
        pending_fields = [k for k in pending_candidates if k in eff and eff.get(k) is None]
        if not pending_fields and not s3_raw.get("has_post_weekly") and not eff.get("has_post_weekly"):
            pending_fields = ["delta_profit_yuan", "weighted_margin_post"]

        scenarios.append(
            {
                "key": "small_profit_raise",
                "label": "小货利润款 T1 提价至 8%",
                "sales_source_label": _to_str(s3_raw.get("sales_source_label")),
                "has_post_weekly": bool(s3_raw.get("has_post_weekly") or eff.get("has_post_weekly")),
                "sku_count": _to_int(eff.get("sku_count")),
                "succeeded_links": _to_int(eff.get("succeeded_links")),
                "failed_links": _to_int(eff.get("failed_links")),
                "avg_price_change_pct": _ratio_to_pct(eff.get("avg_price_change_pct")),
                "control_sku_count": _to_int(ctrl.get("sku_count")),
                "headline": {
                    "label": "销量留存率",
                    "effective_pct": _ratio_to_pct(eff.get("sales_retention_rate")),
                    "control_pct": _ratio_to_pct(ctrl.get("sales_retention_rate")),
                },
                "metrics": [
                    {
                        "key": "margin_old_pct",
                        "label": "海外仓毛利（调前）",
                        "effective": _ratio_to_pct(eff.get("zt_avg_old_hwc_margin")),
                        "control": _ratio_to_pct(ctrl.get("zt_avg_old_hwc_margin")),
                        "unit": "pct",
                    },
                    {
                        "key": "margin_new_pct",
                        "label": "海外仓毛利（调后）",
                        "effective": _ratio_to_pct(eff.get("zt_avg_new_hwc_margin")),
                        "control": _ratio_to_pct(ctrl.get("zt_avg_new_hwc_margin")),
                        "unit": "pct",
                    },
                    {
                        "key": "sum_daily_t0",
                        "label": "调前日销",
                        "effective": _to_float(eff.get("sum_daily_t0")),
                        "control": _to_float(ctrl.get("sum_daily_t0")),
                        "unit": "qty",
                    },
                    {
                        "key": "sum_daily_post",
                        "label": "调后日销",
                        "effective": _to_float(eff.get("sum_daily_post")),
                        "control": _to_float(ctrl.get("sum_daily_post")),
                        "unit": "qty",
                    },
                    {
                        "key": "weighted_margin_t0_pct",
                        "label": "实盘加权毛利（调前）",
                        "effective": _ratio_to_pct(eff.get("weighted_margin_t0")),
                        "control": _ratio_to_pct(ctrl.get("weighted_margin_t0")),
                        "unit": "pct",
                    },
                    {
                        "key": "weighted_margin_post_pct",
                        "label": "实盘加权毛利（调后）",
                        "effective": _ratio_to_pct(eff.get("weighted_margin_post")),
                        "control": _ratio_to_pct(ctrl.get("weighted_margin_post")),
                        "unit": "pct",
                    },
                    {
                        "key": "delta_profit_cny",
                        "label": "周报利润增量",
                        "effective": _to_float(eff.get("delta_profit_yuan")),
                        "control": _to_float(ctrl.get("delta_profit_yuan")),
                        "unit": "cny",
                    },
                ],
                "pending_fields": pending_fields,
            }
        )

    row_counts = {
        "scenarios": len(scenarios),
        "trajectory_days": traj_len,
    }
    for sc in scenarios:
        row_counts[f"{sc['key']}_skus"] = sc.get("sku_count") or 0

    return {
        "workbook_url": workbook_url,
        "data_freshness": freshness,
        "scenarios": scenarios,
        "generated_at": generated_at,
        "data_as_of": data_as_of,
        "file_name": json_path.name,
        "file_path": str(json_path),
        "row_counts": row_counts,
    }


def get_reprice_tracking_snapshot(settings: Settings | None = None, force: bool = False) -> dict[str, Any]:
    """读取 S1 定位与自动调价效果追踪快照（外层统一兜底，永不 500）。"""
    source_key = "reprice_tracking"
    try:
        return _get_reprice_tracking_snapshot_inner(settings=settings, force=force)
    except Exception as exc:
        logger.exception("读取 S1 快照发生未预期异常: %s", exc)
        meta = _build_source_meta(
            source_key,
            "error",
            message=f"调价追踪快照读取异常：{exc}",
            public_message=f"调价效果追踪数据源读取异常（{type(exc).__name__}），请联系管理员核查哨兵",
        )
        return {"source_meta": meta, "payload": _empty_s1_payload()}


def _get_reprice_tracking_snapshot_inner(settings: Settings | None = None, force: bool = False) -> dict[str, Any]:
    cfg = settings or load_settings()
    source_key = "reprice_tracking"
    cache_path = cfg.real_snapshot_cache_dir / f"{source_key}.json"
    mem_key = (source_key, cfg.real_snapshot_enabled, str(cfg.reprice_tracking_dir), str(cfg.real_snapshot_cache_dir))

    with _LOCKS[source_key]:
        if not cfg.real_snapshot_enabled:
            meta = _build_source_meta(source_key, "missing", message="实盘快照接入已关闭（REAL_SNAPSHOT_ENABLED=false）")
            return {"source_meta": meta, "payload": _empty_s1_payload()}

        if not force and cfg.real_snapshot_recheck_seconds > 0 and mem_key in _MEM_CACHE:
            ts, cached_res = _MEM_CACHE[mem_key]
            if (time.monotonic() - ts) < cfg.real_snapshot_recheck_seconds:
                return {"source_meta": _recompute_source_freshness(cached_res["source_meta"]), "payload": cached_res["payload"]}

        latest: Path | None = discover_s1_latest(cfg.reprice_tracking_dir) if cfg.reprice_tracking_dir.is_dir() else None

        cached = _read_cache(cache_path)

        if latest is None:
            if cached is not None:
                cp = cached["payload"]
                meta = _build_source_meta(
                    source_key,
                    "stale",
                    generated_at=cp.get("generated_at"),
                    data_as_of=cp.get("data_as_of"),
                    file_name=cp.get("file_name", ""),
                    file_path=cp.get("file_path", ""),
                    parsed_at=cached.get("parsed_at"),
                    row_counts=cp.get("row_counts"),
                    message="上游目录或回执文件缺失，当前展示本地缓存快照",
                )
                res = {"source_meta": meta, "payload": cp}
            else:
                meta = _build_source_meta(
                    source_key,
                    "missing",
                    file_path=str(cfg.reprice_tracking_dir),
                    message="未找到调价效果追踪回执文件，请检查 REPRICE_TRACKING_DIR",
                )
                res = {"source_meta": meta, "payload": _empty_s1_payload()}
            _MEM_CACHE[mem_key] = (time.monotonic(), res)
            return res

        fp = _file_fingerprint([latest])
        if not force and cached is not None and cached.get("fingerprint") == fp:
            cp = cached["payload"]
            meta = _build_source_meta(
                source_key,
                "fresh",
                generated_at=cp.get("generated_at"),
                data_as_of=cp.get("data_as_of"),
                file_name=cp.get("file_name", latest.name),
                file_path=cp.get("file_path", str(latest)),
                parsed_at=cached.get("parsed_at"),
                row_counts=cp.get("row_counts"),
            )
            res = {"source_meta": meta, "payload": cp}
            _MEM_CACHE[mem_key] = (time.monotonic(), res)
            return res

        try:
            payload = _parse_s1_file(latest)
            parsed_at = _now_iso()
            try:
                _write_cache_atomic(cache_path, source_key, fp, payload)
            except Exception as cache_exc:
                logger.warning("写入 S1 缓存失败: %s", cache_exc)
            meta = _build_source_meta(
                source_key,
                "fresh",
                generated_at=payload.get("generated_at"),
                data_as_of=payload.get("data_as_of"),
                file_name=payload.get("file_name", latest.name),
                file_path=payload.get("file_path", str(latest)),
                parsed_at=parsed_at,
                row_counts=payload.get("row_counts"),
            )
            res = {"source_meta": meta, "payload": payload}
        except Exception as exc:
            logger.exception("解析 S1 实盘文件失败 %s: %s", latest, exc)
            if cached is not None:
                cp = cached["payload"]
                meta = _build_source_meta(
                    source_key,
                    "stale",
                    generated_at=cp.get("generated_at"),
                    data_as_of=cp.get("data_as_of"),
                    file_name=cp.get("file_name", ""),
                    file_path=cp.get("file_path", ""),
                    parsed_at=cached.get("parsed_at"),
                    row_counts=cp.get("row_counts"),
                    message=f"最新回执解析失败，已回退本地缓存：{exc}",
                    public_message=f"最新回执解析失败（{type(exc).__name__}），已回退展示本地缓存快照",
                )
                res = {"source_meta": meta, "payload": cp}
            else:
                meta = _build_source_meta(
                    source_key,
                    "error",
                    file_name=latest.name,
                    file_path=str(latest),
                    message=f"回执文件解析异常：{exc}",
                    public_message=f"回执文件解析异常（{type(exc).__name__}），请联系管理员核查后台哨兵",
                )
                res = {"source_meta": meta, "payload": _empty_s1_payload()}

        _MEM_CACHE[mem_key] = (time.monotonic(), res)
        return res


# ============================================================================
# S2：大货 20 天缺口降价 · 竹亭最终执行回执（big_goods_exec）
# ============================================================================


def _empty_s2_payload() -> dict[str, Any]:
    return {
        "batch_date": "",
        "plan_total": None,
        "sku_total": None,
        "sku_with_success": None,
        "status_counts": {"success": None, "failed": None, "pending": None, "not_entered": None},
        "site_stats": [],
        "reasons": [],
        "sku_summary": {},
        "exception_rows": [],
        "generated_at": None,
        "data_as_of": None,
        "file_name": "",
        "file_path": "",
        "row_counts": {},
    }


def _infer_reason_status(reason: str) -> str:
    r = (reason or "").strip()
    if "队列处理中" in r or "调价中" in r:
        return "pending"
    if "未生成任务" in r or "未入库" in r or "拦截" in r:
        return "not_entered"
    return "failed"


def _discover_s2_files(root: Path) -> tuple[Path | None, Path | None]:
    if not root.is_dir():
        return None, None
    local_json: Path | None = None
    local_xlsx: Path | None = None
    campaign_dirs = [d for d in root.glob("big-goods-pricing-request-*") if d.is_dir()]
    if campaign_dirs:
        json_candidates: list[Path] = []
        for d in campaign_dirs:
            json_candidates.extend(d.glob("execution_final_receipt_summary_*.json"))
        local_json = _pick_latest_file(json_candidates)
        if local_json is not None:
            local_xlsx = _pick_latest_file(
                list(local_json.parent.glob("大货20天缺口降价_竹亭最终执行回执明细_*.xlsx"))
            )
        else:
            xlsx_candidates: list[Path] = []
            for d in campaign_dirs:
                xlsx_candidates.extend(d.glob("大货20天缺口降价_竹亭最终执行回执明细_*.xlsx"))
            local_xlsx = _pick_latest_file(xlsx_candidates)

    readback_json = discover_s2_hermes_readback(root)
    if readback_json is None:
        return local_json, local_xlsx
    if local_json is None and local_xlsx is None:
        return readback_json, None
    local_primary = local_json or local_xlsx
    if local_primary is None:
        return readback_json, None
    local_d8 = max(_extract_date8(local_primary.name), _extract_date8(local_primary.parent.name))
    rb_d8 = max(_extract_date8(readback_json.name), _extract_date8(readback_json.parent.name))
    if rb_d8 > local_d8:
        return readback_json, None
    return local_json, local_xlsx


def _parse_s2_files(summary_json_path: Path | None, xlsx_path: Path | None) -> dict[str, Any]:
    raw_summary = parse_json_resilient(summary_json_path) if summary_json_path else {}

    primary_file = summary_json_path or xlsx_path
    if primary_file is None:
        raise ValueError("S2 缺少可解析的汇总或回执文件")
    date8 = _extract_date8(primary_file.name) or (_extract_date8(xlsx_path.name) if xlsx_path else "")
    data_as_of = _date8_to_iso(date8)

    sku_summary: dict[str, dict[str, Any]] = {}
    exception_rows: list[dict[str, Any]] = []
    reason_status_seen: dict[str, str] = {}
    all_rows_count = 0
    latest_executed_dt: datetime | None = None

    if xlsx_path is not None and xlsx_path.is_file():
        wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
        try:
            # 1) 按SKU执行汇总（提供每个 SKU×站点 的总计划链接数 plan_links）
            ws_sku = _find_sheet_by_prefix(wb, ("按SKU执行汇总",))
            if ws_sku is not None:
                _, sku_recs = _iter_sheet_dicts(ws_sku)
                for rec in sku_recs:
                    sku = _to_str(_get_col(rec, "匹配子SKU", "子SKU", "SKU"))
                    site = _to_str(_get_col(rec, "站点"))
                    if not sku:
                        continue
                    sup_name, op_name, op_raw = split_supervisor_operator(_to_str(_get_col(rec, "主管/运营")))
                    key = f"{sku}|{site}"
                    sku_summary[key] = {
                        "sku": sku,
                        "site": site,
                        "country": _to_str(_get_col(rec, "国家")),
                        "product_name": _to_str(_get_col(rec, "品名", "商品名称")),
                        "supervisor_name": sup_name,
                        "operator_name": op_name,
                        "operator_raw": op_raw,
                        "target_price": _to_float(_get_col(rec, "目标新价(L)", prefixes=("目标新价",))),
                        "plan_links": _to_int(_get_col(rec, "计划链接数")) or 0,
                        "success_links": _to_int(_get_col(rec, "成功数")) or 0,
                        "failed_links": _to_int(_get_col(rec, "失败数")) or 0,
                        "not_entered_links": _to_int(_get_col(rec, "未入库/50%拦截", prefixes=("未入库",))) or 0,
                        "pending_links": _to_int(_get_col(rec, "队列中", "调价中")) or 0,
                    }

            # 2) 失败与未入库明细（回退：全量执行明细中过滤非成功行）
            ws_exc = _find_sheet_by_prefix(wb, ("失败与未入库明细",))
            ws_all = _find_sheet_by_prefix(wb, ("全量执行明细",))
            if ws_all is not None and ws_all.max_row and ws_all.max_row > 1:
                all_rows_count = int(ws_all.max_row) - 1

            target_ws = ws_exc if ws_exc is not None else ws_all
            if target_ws is not None:
                _, exc_recs = _iter_sheet_dicts(target_ws)
                plan_counter_from_all: Counter[tuple[str, str]] = Counter()
                for idx, rec in enumerate(exc_recs):
                    sku = _to_str(_get_col(rec, "匹配子SKU", "子SKU", "SKU"))
                    site = _to_str(_get_col(rec, "站点"))
                    if target_ws is ws_all and sku:
                        plan_counter_from_all[(sku, site)] += 1
                    raw_status = _to_str(_get_col(rec, "执行状态"))
                    norm_status = S2_STATUS_MAP.get(raw_status, "unknown")
                    if target_ws is ws_all and norm_status == "success":
                        continue

                    shop_name = _to_str(_get_col(rec, "店铺名称", "店铺"))
                    country = _to_str(_get_col(rec, "国家"))
                    main_sku = _to_str(_get_col(rec, "主SKU"))
                    product_name = _to_str(_get_col(rec, "品名", "商品名称"))
                    sup_name, op_name, op_raw = split_supervisor_operator(_to_str(_get_col(rec, "主管/运营")))
                    item_model_id = _to_id_str(_get_col(rec, "子产品id", "子产品ID", prefixes=("子产品",)))
                    plan_price_before = _to_float(_get_col(rec, "计划前有效售价"))
                    target_price = _to_float(_get_col(rec, "目标新价(L)", prefixes=("目标新价",)))
                    price_before = _to_float(_get_col(rec, "竹亭实盘调前价"))
                    if price_before is None:
                        price_before = plan_price_before
                    price_after = _to_float(_get_col(rec, "竹亭实盘调后价"))
                    change_pct = _ratio_to_pct(_get_col(rec, "实盘降幅%", prefixes=("实盘降幅",)))
                    reason = _to_str(_get_col(rec, "结果/失败原因归类", "失败原因归类", "原因归类")) or "其他异常"
                    platform_msg = _to_str(_get_col(rec, "平台原始返回"))[:200]
                    executed_at = _to_str(_get_col(rec, "执行时间"))
                    task_id = _to_str(_get_col(rec, "竹亭任务ID"))

                    exec_dt = _parse_bj_datetime(executed_at)
                    if exec_dt is not None and (latest_executed_dt is None or exec_dt > latest_executed_dt):
                        latest_executed_dt = exec_dt

                    reason_status_seen.setdefault(reason, norm_status)
                    batch_tag = date8 or (data_as_of or "").replace("-", "") or "latest"
                    id_part = item_model_id or str(idx + 1)
                    exception_rows.append(
                        {
                            "row_key": f"bg:{batch_tag}:{sku}:{site}:{shop_name}:{id_part}",
                            "sku_row_key": f"bg:{batch_tag}:{sku}:{site}",
                            "shop_name": shop_name,
                            "site": site,
                            "country": country,
                            "main_sku": main_sku,
                            "sku": sku,
                            "product_name": product_name,
                            "supervisor_name": sup_name,
                            "operator_name": op_name,
                            "operator_raw": op_raw,
                            "item_model_id": item_model_id,
                            "price_before": price_before,
                            "target_price": target_price,
                            "price_after": price_after,
                            "change_pct": change_pct,
                            "status": norm_status,
                            "reason": reason,
                            "platform_message": platform_msg,
                            "executed_at": executed_at,
                            "task_id": task_id,
                        }
                    )

                if not sku_summary and plan_counter_from_all:
                    for (sku_k, site_k), cnt in plan_counter_from_all.items():
                        sku_summary[f"{sku_k}|{site_k}"] = {"sku": sku_k, "site": site_k, "plan_links": cnt}
        finally:
            wb.close()

    # 汇总计数：优先取 JSON 摘要，缺失时从明细/SKU汇总推导
    status_counts = {"success": 0, "failed": 0, "pending": 0, "not_entered": 0}
    raw_sc = raw_summary.get("status_counts")
    if isinstance(raw_sc, dict):
        for k, v in raw_sc.items():
            mapped = S2_STATUS_MAP.get(str(k).strip())
            if mapped:
                status_counts[mapped] += _to_int(v) or 0
    else:
        for r in exception_rows:
            if r["status"] in status_counts:
                status_counts[r["status"]] += 1
        if sku_summary:
            status_counts["success"] = sum(int(v.get("success_links") or 0) for v in sku_summary.values())

    plan_total = _to_int(raw_summary.get("plan_total"))
    if plan_total is None:
        plan_total = sum(status_counts.values()) or all_rows_count

    sku_total = _to_int(raw_summary.get("sku_total"))
    if sku_total is None and sku_summary:
        sku_total = len(sku_summary)

    sku_with_success = _to_int(raw_summary.get("sku_with_success"))
    if sku_with_success is None and sku_summary:
        sku_with_success = sum(1 for v in sku_summary.values() if (v.get("success_links") or 0) > 0)

    site_stats: list[dict[str, Any]] = []
    raw_sites = raw_summary.get("site_stats")
    if isinstance(raw_sites, dict):
        for site_code, st in sorted(raw_sites.items()):
            if not isinstance(st, dict):
                continue
            site_stats.append(
                {
                    "site": str(site_code),
                    "total": _to_int(st.get("total")) or 0,
                    "success": _to_int(st.get("调价成功") if "调价成功" in st else st.get("success")) or 0,
                    "failed": _to_int(st.get("调价失败") if "调价失败" in st else st.get("failed")) or 0,
                    "pending": _to_int(st.get("调价中") if "调价中" in st else st.get("pending")) or 0,
                    "not_entered": _to_int(st.get("未入库/拦截") if "未入库/拦截" in st else st.get("not_entered")) or 0,
                }
            )
    elif sku_summary:
        by_site: dict[str, dict[str, int]] = {}
        for v in sku_summary.values():
            sc = v.get("site") or "UNKNOWN"
            cur = by_site.setdefault(sc, {"total": 0, "success": 0, "failed": 0, "pending": 0, "not_entered": 0})
            cur["total"] += int(v.get("plan_links") or 0)
            cur["success"] += int(v.get("success_links") or 0)
            cur["failed"] += int(v.get("failed_links") or 0)
            cur["pending"] += int(v.get("pending_links") or 0)
            cur["not_entered"] += int(v.get("not_entered_links") or 0)
        for site_code, cur in sorted(by_site.items()):
            site_stats.append({"site": site_code, **cur})

    reasons: list[dict[str, Any]] = []
    raw_reasons = raw_summary.get("reason_counts")
    if isinstance(raw_reasons, dict):
        for reason_name, cnt in raw_reasons.items():
            r_clean = str(reason_name).strip()
            if not r_clean or r_clean == "成功":
                continue
            c_int = _to_int(cnt) or 0
            if c_int <= 0:
                continue
            r_status = reason_status_seen.get(r_clean) or _infer_reason_status(r_clean)
            reasons.append(
                {
                    "reason": r_clean,
                    "status": r_status,
                    "count": c_int,
                    "suggestion": get_reprice_reason_suggestion(r_clean),
                }
            )
    else:
        rc = Counter((r["reason"], r["status"]) for r in exception_rows)
        for (r_clean, r_status), c_int in rc.items():
            reasons.append(
                {
                    "reason": r_clean,
                    "status": r_status,
                    "count": int(c_int),
                    "suggestion": get_reprice_reason_suggestion(r_clean),
                }
            )
    reasons.sort(key=lambda x: (-x["count"], x["reason"]))

    generated_at = _to_str(raw_summary.get("generated_at"))
    if not generated_at and latest_executed_dt is not None:
        generated_at = latest_executed_dt.replace(microsecond=0).isoformat()
    if not generated_at:
        generated_at = _mtime_iso(primary_file)

    file_name = xlsx_path.name if xlsx_path else primary_file.name
    file_path = str(xlsx_path or primary_file)

    return {
        "batch_date": date8 or (data_as_of or "").replace("-", ""),
        "plan_total": plan_total,
        "sku_total": sku_total,
        "sku_with_success": sku_with_success,
        "status_counts": status_counts,
        "site_stats": site_stats,
        "reasons": reasons,
        "sku_summary": sku_summary,
        "exception_rows": exception_rows,
        "generated_at": generated_at,
        "data_as_of": data_as_of,
        "file_name": file_name,
        "file_path": file_path,
        "row_counts": {
            "plan_total": plan_total or 0,
            "sku_total": sku_total or 0,
            "exception_rows": len(exception_rows),
            "sku_summary_rows": len(sku_summary),
        },
    }


def get_big_goods_exec_snapshot(settings: Settings | None = None, force: bool = False) -> dict[str, Any]:
    """读取 S2 大货 20 天缺口降价执行回执快照（外层统一兜底，永不 500）。"""
    source_key = "big_goods_exec"
    try:
        return _get_big_goods_exec_snapshot_inner(settings=settings, force=force)
    except Exception as exc:
        logger.exception("读取 S2 快照发生未预期异常: %s", exc)
        meta = _build_source_meta(
            source_key,
            "error",
            message=f"大货调价回执快照读取异常：{exc}",
            public_message=f"大货调价回执数据源读取异常（{type(exc).__name__}），请联系管理员核查哨兵",
        )
        return {"source_meta": meta, "payload": _empty_s2_payload()}


def _get_big_goods_exec_snapshot_inner(settings: Settings | None = None, force: bool = False) -> dict[str, Any]:
    cfg = settings or load_settings()
    source_key = "big_goods_exec"
    cache_path = cfg.real_snapshot_cache_dir / f"{source_key}.json"
    mem_key = (source_key, cfg.real_snapshot_enabled, str(cfg.big_goods_exec_root), str(cfg.real_snapshot_cache_dir))

    with _LOCKS[source_key]:
        if not cfg.real_snapshot_enabled:
            meta = _build_source_meta(source_key, "missing", message="实盘快照接入已关闭（REAL_SNAPSHOT_ENABLED=false）")
            return {"source_meta": meta, "payload": _empty_s2_payload()}

        if not force and cfg.real_snapshot_recheck_seconds > 0 and mem_key in _MEM_CACHE:
            ts, cached_res = _MEM_CACHE[mem_key]
            if (time.monotonic() - ts) < cfg.real_snapshot_recheck_seconds:
                return {"source_meta": _recompute_source_freshness(cached_res["source_meta"]), "payload": cached_res["payload"]}

        summary_json, xlsx_file = _discover_s2_files(cfg.big_goods_exec_root)
        cached = _read_cache(cache_path)

        if summary_json is None and xlsx_file is None:
            if cached is not None:
                cp = cached["payload"]
                meta = _build_source_meta(
                    source_key,
                    "stale",
                    generated_at=cp.get("generated_at"),
                    data_as_of=cp.get("data_as_of"),
                    file_name=cp.get("file_name", ""),
                    file_path=cp.get("file_path", ""),
                    parsed_at=cached.get("parsed_at"),
                    row_counts=cp.get("row_counts"),
                    message="上游大货调价回执目录或文件缺失，当前展示本地缓存快照",
                )
                res = {"source_meta": meta, "payload": cp}
            else:
                meta = _build_source_meta(
                    source_key,
                    "missing",
                    file_path=str(cfg.big_goods_exec_root),
                    message="未找到大货 20 天缺口降价执行回执文件，请检查 BIG_GOODS_EXEC_ROOT",
                )
                res = {"source_meta": meta, "payload": _empty_s2_payload()}
            _MEM_CACHE[mem_key] = (time.monotonic(), res)
            return res

        fp_files = [p for p in (summary_json, xlsx_file) if p is not None]
        fp = _file_fingerprint(fp_files)
        if not force and cached is not None and cached.get("fingerprint") == fp:
            cp = cached["payload"]
            meta = _build_source_meta(
                source_key,
                "fresh",
                generated_at=cp.get("generated_at"),
                data_as_of=cp.get("data_as_of"),
                file_name=cp.get("file_name", ""),
                file_path=cp.get("file_path", ""),
                parsed_at=cached.get("parsed_at"),
                row_counts=cp.get("row_counts"),
                message=str(cp.get("warning_message") or ""),
            )
            res = {"source_meta": meta, "payload": cp}
            _MEM_CACHE[mem_key] = (time.monotonic(), res)
            return res

        try:
            if xlsx_file is None and summary_json is not None and is_s2_readback_file(summary_json):
                payload = parse_s2_execution_readback(summary_json)
            else:
                payload = _parse_s2_files(summary_json, xlsx_file)
            parsed_at = _now_iso()
            try:
                _write_cache_atomic(cache_path, source_key, fp, payload)
            except Exception as cache_exc:
                logger.warning("写入 S2 缓存失败: %s", cache_exc)
            meta = _build_source_meta(
                source_key,
                "fresh",
                generated_at=payload.get("generated_at"),
                data_as_of=payload.get("data_as_of"),
                file_name=payload.get("file_name", ""),
                file_path=payload.get("file_path", ""),
                parsed_at=parsed_at,
                row_counts=payload.get("row_counts"),
                message=str(payload.get("warning_message") or ""),
            )
            res = {"source_meta": meta, "payload": payload}
        except Exception as exc:
            logger.exception("解析 S2 大货执行回执失败: %s", exc)
            if cached is not None:
                cp = cached["payload"]
                meta = _build_source_meta(
                    source_key,
                    "stale",
                    generated_at=cp.get("generated_at"),
                    data_as_of=cp.get("data_as_of"),
                    file_name=cp.get("file_name", ""),
                    file_path=cp.get("file_path", ""),
                    parsed_at=cached.get("parsed_at"),
                    row_counts=cp.get("row_counts"),
                    message=f"最新大货回执解析失败，已回退本地缓存：{exc}",
                    public_message=f"最新大货回执解析失败（{type(exc).__name__}），已回退展示本地缓存快照",
                )
                res = {"source_meta": meta, "payload": cp}
            else:
                pf = xlsx_file or summary_json
                meta = _build_source_meta(
                    source_key,
                    "error",
                    file_name=pf.name if pf else "",
                    file_path=str(pf) if pf else str(cfg.big_goods_exec_root),
                    message=f"大货回执解析异常：{exc}",
                    public_message=f"大货回执文件解析异常（{type(exc).__name__}），请联系管理员核查后台哨兵",
                )
                res = {"source_meta": meta, "payload": _empty_s2_payload()}

        _MEM_CACHE[mem_key] = (time.monotonic(), res)
        return res


# ============================================================================
# S3：AIBP00704 未发货亏损与缺货自动化（unshipped_automation）
# ============================================================================


UNSHIPPED_ORDER_COLUMNS: dict[str, list[dict[str, str]]] = {
    "void": [
        {"key": "order_id", "raw_label": "订单号"},
        {"key": "group", "raw_label": "集团"},
        {"key": "shop_name", "raw_label": "店铺"},
        {"key": "shop_owner", "raw_label": "店铺负责人"},
        {"key": "salesperson", "raw_label": "销售员"},
        {"key": "fulfillment_type", "raw_label": "履约类型"},
        {"key": "warehouse", "raw_label": "实体海外仓"},
        {"key": "is_blocked", "raw_label": "禁止发货"},
        {"key": "gross_profit_cny", "raw_label": "修正一次毛利(CNY)"},
        {"key": "custom_status", "raw_label": "原自定义状态"},
    ],
    "exception": [
        {"key": "order_id", "raw_label": "订单号"},
        {"key": "owner_name", "raw_label": "通知对象"},
        {"key": "group", "raw_label": "集团"},
        {"key": "platform", "raw_label": "所属平台"},
        {"key": "shop_name", "raw_label": "店铺"},
        {"key": "shop_owner", "raw_label": "店铺负责人"},
        {"key": "country", "raw_label": "国家"},
        {"key": "fulfillment_type", "raw_label": "履约类型"},
        {"key": "warehouse", "raw_label": "实体海外仓"},
        {"key": "gross_profit_cny", "raw_label": "修正一次毛利(CNY)"},
        {"key": "problem_type", "raw_label": "问题类型(大白话)"},
        {"key": "howto", "raw_label": "怎么处理(傻瓜步骤)"},
        {"key": "remark", "raw_label": "备注说明"},
    ],
    "zhuting": [
        {"key": "group", "raw_label": "集团"},
        {"key": "zhuting_account", "raw_label": "竹亭工号"},
        {"key": "fulfillment_type", "raw_label": "履约类型"},
        {"key": "shop_name", "raw_label": "店铺"},
        {"key": "sku", "raw_label": "本地子SKU"},
        {"key": "trigger_orders", "raw_label": "触发订单数"},
        {"key": "pre_margin_pct", "raw_label": "提价前在线利润率(%)"},
        {"key": "precheck_type", "raw_label": "在线预检分类"},
        {"key": "strategy_code", "raw_label": "策略编号"},
        {"key": "price_change", "raw_label": "价格变动"},
        {"key": "status", "raw_label": "回执状态"},
        {"key": "result_note", "raw_label": "结果说明"},
    ],
    "ops": [
        {"key": "sku", "raw_label": "子SKU"},
        {"key": "from_salesperson", "raw_label": "减销售员"},
        {"key": "from_warehouse", "raw_label": "减海外仓"},
        {"key": "transfer_qty", "raw_label": "调拨数量"},
        {"key": "to_salesperson", "raw_label": "加销售员"},
        {"key": "to_warehouse", "raw_label": "加海外仓"},
        {"key": "remark", "raw_label": "备注"},
    ],
    "erp": [
        {"key": "group", "raw_label": "集团"},
        {"key": "order_id", "raw_label": "订单号"},
        {"key": "shop_name", "raw_label": "店铺"},
        {"key": "fulfillment_type", "raw_label": "履约类型"},
        {"key": "sync_unblock", "raw_label": "是否同步解禁"},
        {"key": "target_status", "raw_label": "写入目标状态"},
    ],
}


def _safe_filename_token(token: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", (token or "").strip()).strip("_")
    return clean or "shift"


def _resolve_shift_label(shift_dir_name: str, shift_key: str) -> str:
    """优先取本地目录中文名，否则按 noon/morning→午间、evening→晚班 映射（§5.9）。"""
    if _CJK_RE.search(shift_dir_name or ""):
        return shift_dir_name
    low = (shift_key or "").lower()
    if "evening" in low or "17" in low:
        return "晚班"
    if "noon" in low or "morning" in low or "14" in low:
        return "午间"
    return shift_key or shift_dir_name


def _shift_sort_priority(shift_key: str, shift_label: str) -> int:
    low = (shift_key or "").lower()
    if "evening" in low or "晚" in (shift_label or ""):
        return 2
    if "noon" in low or "morning" in low or "午" in (shift_label or ""):
        return 1
    return 0


def _discover_s3_manifest_dirs(root: Path, max_depth: int = 3) -> list[Path]:
    """深度 ≤ 3 递归查找包含 shift_run_manifest.json 的班次目录（无 manifest 目录自动忽略）。"""
    found: list[Path] = []
    if not root.is_dir():
        return found

    def _walk(cur: Path, depth: int) -> None:
        manifest = cur / "shift_run_manifest.json"
        if manifest.is_file():
            found.append(cur)
        if depth >= max_depth:
            return
        try:
            entries = list(cur.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_dir() and not entry.name.startswith("."):
                _walk(entry, depth + 1)

    _walk(root, 0)
    return found


def _parse_s3_shift_dir(shift_dir: Path) -> dict[str, Any]:
    manifest_path = shift_dir / "shift_run_manifest.json"
    manifest = parse_json_resilient(manifest_path)

    run_day = _to_str(manifest.get("runDay") or manifest.get("run_day"))
    if not run_day:
        m = _DATE10_RE.search(str(shift_dir))
        run_day = m.group(1) if m else _mtime_iso(manifest_path)[:10]

    shift_key = _to_str(manifest.get("shift")) or shift_dir.name
    shift_label = _resolve_shift_label(shift_dir.name, shift_key)
    applied = bool(manifest.get("apply", True))
    total_orders = _to_int(manifest.get("totalOrders")) or 0

    wb01 = find_s3_workbook(shift_dir, "01_")
    wb02 = find_s3_workbook(shift_dir, "02_")
    wb03 = find_s3_workbook(shift_dir, "03_")

    # --- 01 表：重度亏损待主管确认标作废 ---
    void_shops: list[dict[str, Any]] = []
    void_orders: list[dict[str, Any]] = []
    erp_search_string = ""
    if wb01 is not None:
        wb = openpyxl.load_workbook(wb01, read_only=True, data_only=True)
        try:
            ws_shop = _find_sheet_by_prefix(wb, ("按店铺集中度汇总",))
            if ws_shop is not None:
                _, recs = _iter_sheet_dicts(ws_shop)
                for rec in recs:
                    shop_name = _to_str(_get_col(rec, "店铺", "店铺名称"))
                    if not shop_name:
                        continue
                    owner_raw = _to_str(_get_col(rec, "店铺负责人", "负责人"))
                    owner_name = strip_bracket_suffix(owner_raw)
                    void_shops.append(
                        {
                            "row_key": f"unshipped:void:{run_day}:{shop_name}",
                            "group": _to_str(_get_col(rec, "集团")),
                            "shop_name": shop_name,
                            "owner_name": owner_name,
                            "owner_raw": owner_raw,
                            "pending_orders": _to_int(_get_col(rec, "待决策重亏单数", "重亏单数")) or 0,
                            "blocked_orders": _to_int(_get_col(rec, "其中禁发单数", "禁发单数", "禁发")) or 0,
                            "direct_orders": _to_int(_get_col(rec, "直发单数", "直发")) or 0,
                            "overseas_orders": _to_int(_get_col(rec, "海外仓单数", "海外仓")) or 0,
                            "est_loss_cny": (
                                round(v, 2)
                                if (v := _to_float(_get_col(rec, "合计预估亏损_CNY", prefixes=("合计预估亏损",)))) is not None
                                else None
                            ),
                            "avg_loss_cny": (
                                round(v, 2)
                                if (v := _to_float(_get_col(rec, "单均亏损_CNY", prefixes=("单均亏损",)))) is not None
                                else None
                            ),
                            "guidance": _to_str(_get_col(rec, "决策与一键操作说明", "决策说明", prefixes=("决策",))),
                        }
                    )
            void_shops.sort(
                key=lambda x: (
                    x["est_loss_cny"] if x["est_loss_cny"] is not None else float("inf"),
                    -x["pending_orders"],
                )
            )

            ws_paste = _find_sheet_by_prefix(wb, ("确认作废_ERP一键粘贴列", "确认作废"))
            if ws_paste is not None:
                _, recs = _iter_sheet_dicts(ws_paste)
                for idx, rec in enumerate(recs):
                    oid = _to_id_str(_get_col(rec, "订单编号", "订单号", prefixes=("订单编号", "订单号")))
                    if idx == 0:
                        erp_str = _to_str(_get_col(rec, prefixes=("ERP搜索框逗号拼接串", "ERP搜索")))
                        if erp_str:
                            erp_search_string = erp_str
                    if not oid:
                        continue
                    shop_owner_raw = _to_str(_get_col(rec, "店铺负责人"))
                    salesperson_raw = _to_str(_get_col(rec, "销售员"))
                    void_orders.append(
                        {
                            "order_id": oid,
                            "group": _to_str(_get_col(rec, "集团")),
                            "shop_name": _to_str(_get_col(rec, "店铺")),
                            "shop_owner": strip_bracket_suffix(shop_owner_raw),
                            "shop_owner_raw": shop_owner_raw,
                            "salesperson": strip_bracket_suffix(salesperson_raw),
                            "salesperson_raw": salesperson_raw,
                            "fulfillment_type": _to_str(_get_col(rec, "履约类型")),
                            "warehouse": _to_str(_get_col(rec, "实体海外仓")),
                            "is_blocked": _to_str(_get_col(rec, "禁止发货")),
                            "gross_profit_cny": (
                                round(v, 2)
                                if (v := _to_float(_get_col(rec, "修正一次毛利_CNY", prefixes=("修正一次毛利",)))) is not None
                                else None
                            ),
                            "custom_status": _to_str(_get_col(rec, "原自定义状态")),
                        }
                    )
                if not erp_search_string and void_orders:
                    erp_search_string = ",".join(r["order_id"] for r in void_orders if r["order_id"])
        finally:
            wb.close()

    # --- 02 表：异常需人工跟进与跨部调拨 ---
    exception_owners: list[dict[str, Any]] = []
    exception_orders: list[dict[str, Any]] = []
    cross_dept_rows_count = 0
    if wb02 is not None:
        wb = openpyxl.load_workbook(wb02, read_only=True, data_only=True)
        try:
            ws_owner = _find_sheet_by_prefix(wb, ("按负责人汇总",))
            if ws_owner is not None:
                _, recs = _iter_sheet_dicts(ws_owner)
                for rec in recs:
                    owner_raw = _to_str(_get_col(rec, "通知对象", prefixes=("通知对象",)))
                    problem_type = _to_str(
                        _get_col(rec, "问题类型", "异常类型", "AI判断类型", prefixes=("问题类型", "异常类型"))
                    )
                    if not owner_raw and not problem_type:
                        continue
                    owner_name = strip_bracket_suffix(owner_raw)
                    exception_owners.append(
                        {
                            "row_key": f"unshipped:exc:{run_day}:{owner_name}:{problem_type}",
                            "group": _to_str(_get_col(rec, "集团")),
                            "owner_name": owner_name,
                            "owner_raw": owner_raw,
                            "problem_type": problem_type,
                            "pending_orders": _to_int(_get_col(rec, "待处理单数")) or 0,
                            "howto": _to_str(_get_col(rec, "怎么处理", "处理建议", "备注说明", prefixes=("怎么处理",))),
                        }
                    )
            exception_owners.sort(key=lambda x: (-x["pending_orders"], x["owner_name"]))

            ws_det = _find_sheet_by_prefix(wb, ("异常订单明细",))
            if ws_det is not None:
                _, recs = _iter_sheet_dicts(ws_det)
                for rec in recs:
                    oid = _to_id_str(_get_col(rec, "订单号", "订单编号"))
                    if not oid:
                        continue
                    owner_raw = _to_str(_get_col(rec, "通知对象", prefixes=("通知对象",)))
                    shop_owner_raw = _to_str(_get_col(rec, "店铺负责人"))
                    salesperson_raw = _to_str(_get_col(rec, "销售员"))
                    exception_orders.append(
                        {
                            "order_id": oid,
                            "owner_name": strip_bracket_suffix(owner_raw),
                            "owner_raw": owner_raw,
                            "group": _to_str(_get_col(rec, "集团")),
                            "platform": _to_str(_get_col(rec, "所属平台", "平台")),
                            "shop_name": _to_str(_get_col(rec, "店铺")),
                            "shop_owner": strip_bracket_suffix(shop_owner_raw),
                            "shop_owner_raw": shop_owner_raw,
                            "salesperson": strip_bracket_suffix(salesperson_raw),
                            "salesperson_raw": salesperson_raw,
                            "country": _to_str(_get_col(rec, "国家")),
                            "fulfillment_type": _to_str(_get_col(rec, "履约类型")),
                            "warehouse": _to_str(_get_col(rec, "实体海外仓")),
                            "gross_profit_cny": (
                                round(v, 2)
                                if (v := _to_float(_get_col(rec, "修正一次毛利_CNY", prefixes=("修正一次毛利",)))) is not None
                                else None
                            ),
                            "ai_category": _to_str(_get_col(rec, "AI判断类型")),
                            "remark": _to_str(_get_col(rec, "备注说明")),
                            "problem_type": _to_str(
                                _get_col(
                                    rec,
                                    "问题类型(大白话)",
                                    "问题类型",
                                    "异常类型",
                                    "AI判断类型",
                                    prefixes=("问题类型", "异常类型"),
                                )
                            ),
                            "howto": _to_str(
                                _get_col(rec, "怎么处理(傻瓜步骤)", "怎么处理", "备注说明", prefixes=("怎么处理",))
                            ),
                        }
                    )

            ws_cross = _find_sheet_by_prefix(wb, ("他部同仓有货",))
            if ws_cross is not None and ws_cross.max_row and ws_cross.max_row > 1:
                cross_dept_rows_count = int(ws_cross.max_row) - 1
        finally:
            wb.close()

    # --- 03 表：本班自动执行回执总览 ---
    exec_overview: list[dict[str, Any]] = []
    zhuting_rows: list[dict[str, Any]] = []
    ops_rows: list[dict[str, Any]] = []
    erp_rows: list[dict[str, Any]] = []
    if wb03 is not None:
        wb = openpyxl.load_workbook(wb03, read_only=True, data_only=True)
        try:
            ws_ov = _find_sheet_by_prefix(wb, ("本班执行总览",))
            if ws_ov is not None:
                _, recs = _iter_sheet_dicts(ws_ov)
                for rec in recs:
                    exec_overview.append(
                        {
                            "module": _to_str(_get_col(rec, "模块")),
                            "metric": _to_str(_get_col(rec, "指标")),
                            "value": _to_str(_get_col(rec, "数值")),
                            "description": _to_str(_get_col(rec, "说明")),
                        }
                    )

            ws_zt = _find_sheet_by_prefix(wb, ("竹亭3%提价回执", "竹亭"))
            if ws_zt is not None:
                _, recs = _iter_sheet_dicts(ws_zt)
                for rec in recs:
                    shop = _to_str(_get_col(rec, "店铺"))
                    sku = _to_str(_get_col(rec, "本地子SKU", "子SKU", "SKU"))
                    if not shop and not sku:
                        continue
                    zhuting_rows.append(
                        {
                            "group": _to_str(_get_col(rec, "集团")),
                            "zhuting_account": _to_str(_get_col(rec, "竹亭工号")),
                            "fulfillment_type": _to_str(_get_col(rec, "履约类型")),
                            "shop_name": shop,
                            "sku": sku,
                            "trigger_orders": _to_int(_get_col(rec, "触发订单数")) or 0,
                            "pre_margin_pct": _parse_pct_text(_get_col(rec, "提价前在线利润率")),
                            "precheck_type": _to_str(_get_col(rec, "在线预检分类")),
                            "strategy_code": _to_str(_get_col(rec, "策略编号")),
                            "price_change": _to_str(_get_col(rec, "价格变动")),
                            "status": _to_str(_get_col(rec, "回执状态")),
                            "result_note": _to_str(_get_col(rec, "结果说明")),
                        }
                    )

            ws_ops = _find_sheet_by_prefix(wb, ("OPS同仓自动调拨明细", "OPS"))
            if ws_ops is not None:
                _, recs = _iter_sheet_dicts(ws_ops)
                for rec in recs:
                    sku = _to_str(_get_col(rec, contains=("子SKU",)))
                    if not sku:
                        continue
                    from_raw = _to_str(_get_col(rec, contains=("减销售员",)))
                    to_raw = _to_str(_get_col(rec, contains=("加销售员",)))
                    ops_rows.append(
                        {
                            "sku": sku,
                            "from_salesperson": strip_bracket_suffix(from_raw),
                            "from_salesperson_raw": from_raw,
                            "from_warehouse": _to_str(_get_col(rec, contains=("减海外仓",), exclude_contains=("库存",))),
                            "transfer_qty": _to_int(_get_col(rec, contains=("减海外仓库存", "调拨数量"))) or 0,
                            "to_salesperson": strip_bracket_suffix(to_raw),
                            "to_salesperson_raw": to_raw,
                            "to_warehouse": _to_str(_get_col(rec, contains=("加海外仓",), exclude_contains=("库存",))),
                            "remark": _to_str(_get_col(rec, "备注")),
                        }
                    )

            ws_erp = _find_sheet_by_prefix(wb, ("ERP自动解禁与转物流明细", "ERP"))
            if ws_erp is not None:
                _, recs = _iter_sheet_dicts(ws_erp)
                for rec in recs:
                    oid = _to_id_str(_get_col(rec, "订单号", "订单编号"))
                    if not oid:
                        continue
                    erp_rows.append(
                        {
                            "group": _to_str(_get_col(rec, "集团")),
                            "order_id": oid,
                            "shop_name": _to_str(_get_col(rec, "店铺")),
                            "fulfillment_type": _to_str(_get_col(rec, "履约类型")),
                            "sync_unblock": _to_str(_get_col(rec, "是否同步解禁")),
                            "target_status": _to_str(_get_col(rec, "写入目标状态")),
                        }
                    )
        finally:
            wb.close()

    # --- 4 路分流汇总（按 §2.5.1 & §5.9 规范）---
    zt = manifest.get("zhutingSummary") or {}
    zt_outcomes = zt.get("outcomes") or {}
    ops = manifest.get("opsSummary") or {}
    ops_failed_by_order = ops.get("failedReasonsByOrder") or {}
    ops_failed_reasons = dict(Counter(str(v) for v in ops_failed_by_order.values() if v))
    ops_failed_cnt = len(ops.get("failedOrderIds") or []) or sum(ops_failed_reasons.values())
    ops_skipped_already = len(ops.get("skippedAlreadyTransferred") or [])

    erp = manifest.get("erpSummary") or {}
    erp_by_group: list[dict[str, Any]] = []
    erp_executed_total = 0
    if isinstance(erp, dict):
        for grp_name, g in erp.items():
            if not isinstance(g, dict):
                continue
            eu = _to_int(g.get("executedUnblock")) or 0
            ed = _to_int(g.get("executedDirect")) or 0
            eo = _to_int(g.get("executedOverseasLoss")) or 0
            ea = _to_int(g.get("executedOverseasAutoAlloc")) or 0
            gt = eu + ed + eo + ea
            erp_executed_total += gt
            erp_by_group.append(
                {
                    "group": str(grp_name),
                    "executed_unblock": eu,
                    "executed_direct": ed,
                    "executed_overseas_loss": eo,
                    "executed_overseas_auto_alloc": ea,
                    "executed_total": gt,
                }
            )

    handoff = manifest.get("handoffManifest") or {}
    void_orders_cnt = _to_int(handoff.get("voidCandidateCount"))
    if void_orders_cnt is None:
        void_orders_cnt = len(void_orders)
    void_shops_cnt = _to_int(handoff.get("voidShopCount"))
    if void_shops_cnt is None:
        void_shops_cnt = len(void_shops)
    exc_orders_cnt = _to_int(handoff.get("exceptionOrderCount"))
    if exc_orders_cnt is None:
        exc_orders_cnt = len(exception_orders)
    cross_dept_cnt = _to_int(handoff.get("s7DirectUploadRowCount"))
    if cross_dept_cnt is None:
        cross_dept_cnt = cross_dept_rows_count

    routes = [
        {
            "key": "zhuting_raise",
            "label": "竹亭 3% 自动提价",
            "stats": {
                "candidates": _to_int(zt.get("candidates")),
                "lt3pct": _to_int(zt.get("lt3pct")),
                "already_ok": _to_int(zt.get("ge3pctAlreadyOk")),
                "submitted_pairs": _to_int(zt.get("submittedPairs")),
                "rejected_markdown": _to_int(zt.get("rejectedMarkdownTasks")),
                "success": _to_int(zt_outcomes.get("SUCCESS")),
                "failed": _to_int(zt_outcomes.get("FAILED")),
                "pending": _to_int(zt_outcomes.get("PENDING")),
            },
        },
        {
            "key": "ops_transfer",
            "label": "OPS 同仓自动调拨",
            "stats": {
                "planned": _to_int(ops.get("plannedRows")),
                "submitted": _to_int(ops.get("submittedRows")),
                "succeeded": _to_int(ops.get("succeededRows")),
                "failed": int(ops_failed_cnt) if ops else None,
                "skipped_already": int(ops_skipped_already) if ops else None,
            },
            "failed_reasons": ops_failed_reasons,
        },
        {
            "key": "erp_release",
            "label": "ERP 自动解禁 / 转物流",
            "stats": {"executed_total": erp_executed_total if erp_by_group else None},
            "by_group": erp_by_group,
        },
        {
            "key": "manual_handoff",
            "label": "转人工处置",
            "stats": {
                "void_orders": int(void_orders_cnt) if void_orders_cnt is not None else None,
                "void_shops": int(void_shops_cnt) if void_shops_cnt is not None else None,
                "exception_orders": int(exc_orders_cnt) if exc_orders_cnt is not None else None,
                "cross_dept_transfer_rows": int(cross_dept_cnt) if cross_dept_cnt is not None else None,
            },
        },
    ]

    generated_at = _to_str(manifest.get("generated_at") or manifest.get("generatedAt"))
    if not generated_at:
        generated_at = _mtime_iso(manifest_path)

    # Hermes 生产 manifest 省略顶层 totalOrders 时，按四路已统计单量汇总兜底（本地含 totalOrders 不受影响）
    if total_orders <= 0:
        fallback_total = (erp_executed_total or 0) + (void_orders_cnt or 0) + (exc_orders_cnt or 0)
        if fallback_total > 0:
            total_orders = fallback_total

    return {
        "run_day": run_day,
        "shift_key": shift_key,
        "shift_label": shift_label,
        "applied": applied,
        "total_orders": total_orders,
        "generated_at": generated_at,
        "file_name": f"{shift_dir.name}/{manifest_path.name}",
        "file_path": str(shift_dir),
        "routes": routes,
        "void_shops": void_shops,
        "void_orders": void_orders,
        "erp_search_string": erp_search_string,
        "exception_owners": exception_owners,
        "exception_orders": exception_orders,
        "exec_overview": exec_overview,
        "zhuting_rows": zhuting_rows,
        "ops_rows": ops_rows,
        "erp_rows": erp_rows,
        "row_counts": {
            "total_orders": total_orders,
            "void_shops": len(void_shops),
            "void_orders": len(void_orders),
            "exception_owners": len(exception_owners),
            "exception_orders": len(exception_orders),
            "zhuting_rows": len(zhuting_rows),
            "ops_rows": len(ops_rows),
            "erp_rows": len(erp_rows),
            "cross_dept_transfer_rows": int(cross_dept_cnt),
        },
    }


def _load_cached_s3_shifts(cache_dir: Path, keep_shifts: int) -> list[tuple[dict[str, Any], str | None]]:
    unshipped_dir = cache_dir / "unshipped"
    if not unshipped_dir.is_dir():
        return []
    items: list[tuple[dict[str, Any], str | None]] = []
    for f in unshipped_dir.glob("*.json"):
        c = _read_cache(f)
        if c and isinstance(c.get("payload"), dict) and c["payload"].get("run_day"):
            items.append((c["payload"], c.get("parsed_at")))
    items.sort(
        key=lambda tup: (
            str(tup[0].get("run_day") or ""),
            str(tup[0].get("generated_at") or ""),
            _shift_sort_priority(str(tup[0].get("shift_key") or ""), str(tup[0].get("shift_label") or "")),
        ),
        reverse=True,
    )
    return items[: max(1, keep_shifts)]


def _empty_s3_payload() -> dict[str, Any]:
    return {
        "shift_options": [],
        "shifts": [],
    }


def get_unshipped_snapshot(
    settings: Settings | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """读取 S3 AIBP00704 未发货两班自动化快照集合（外层统一兜底，永不 500）。"""
    source_key = "unshipped_automation"
    try:
        return _get_unshipped_snapshot_inner(settings=settings, force=force)
    except Exception as exc:
        logger.exception("读取 S3 未发货快照发生未预期异常: %s", exc)
        meta = _build_source_meta(
            source_key,
            "error",
            message=f"未发货快照读取异常：{exc}",
            public_message=f"未发货自动化数据源读取异常（{type(exc).__name__}），请联系管理员核查哨兵",
        )
        return {"source_meta": meta, "payload": _empty_s3_payload()}


def _get_unshipped_snapshot_inner(
    settings: Settings | None = None,
    force: bool = False,
) -> dict[str, Any]:
    cfg = settings or load_settings()
    source_key = "unshipped_automation"
    unshipped_cache_dir = cfg.real_snapshot_cache_dir / "unshipped"
    mem_key = (
        source_key,
        cfg.real_snapshot_enabled,
        str(cfg.unshipped_delivery_root),
        str(cfg.real_snapshot_cache_dir),
        cfg.unshipped_keep_shifts,
    )

    with _LOCKS[source_key]:
        if not cfg.real_snapshot_enabled:
            meta = _build_source_meta(source_key, "missing", message="实盘快照接入已关闭（REAL_SNAPSHOT_ENABLED=false）")
            return {"source_meta": meta, "payload": _empty_s3_payload()}

        if not force and cfg.real_snapshot_recheck_seconds > 0 and mem_key in _MEM_CACHE:
            ts, cached_res = _MEM_CACHE[mem_key]
            if (time.monotonic() - ts) < cfg.real_snapshot_recheck_seconds:
                return {"source_meta": _recompute_source_freshness(cached_res["source_meta"]), "payload": cached_res["payload"]}

        manifest_dirs = _discover_s3_manifest_dirs(cfg.unshipped_delivery_root, max_depth=3)

        if not manifest_dirs:
            cached_shifts = _load_cached_s3_shifts(cfg.real_snapshot_cache_dir, cfg.unshipped_keep_shifts)
            if cached_shifts:
                shifts = [p for p, _ in cached_shifts]
                latest_shift, latest_parsed_at = cached_shifts[0]
                shift_options = [
                    {
                        "run_day": s["run_day"],
                        "shift_key": s["shift_key"],
                        "shift_label": s["shift_label"],
                        "total_orders": s["total_orders"],
                    }
                    for s in shifts
                ]
                meta = _build_source_meta(
                    source_key,
                    "stale",
                    generated_at=latest_shift.get("generated_at"),
                    data_as_of=latest_shift.get("run_day"),
                    file_name=latest_shift.get("file_name", ""),
                    file_path=latest_shift.get("file_path", ""),
                    parsed_at=latest_parsed_at,
                    row_counts={**(latest_shift.get("row_counts") or {}), "shifts": len(shifts)},
                    message="未发货交付目录缺失或无班次清单，当前展示本地缓存快照",
                )
                res = {"source_meta": meta, "payload": {"shift_options": shift_options, "shifts": shifts}}
            else:
                meta = _build_source_meta(
                    source_key,
                    "missing",
                    file_path=str(cfg.unshipped_delivery_root),
                    message="未找到未发货班次清单（shift_run_manifest.json），请检查 UNSHIPPED_DELIVERY_ROOT",
                )
                res = {"source_meta": meta, "payload": _empty_s3_payload()}
            _MEM_CACHE[mem_key] = (time.monotonic(), res)
            return res

        # 预检每个班次目录的 (run_day, shift_key, mtime) 用于倒序截取最新 keep_shifts 班
        candidates: list[tuple[tuple[str, int, int], Path, str, str, str]] = []
        parse_errors: list[str] = []
        for sdir in manifest_dirs:
            mf = sdir / "shift_run_manifest.json"
            try:
                raw_mf = parse_json_resilient(mf)
                rday = _to_str(raw_mf.get("runDay") or raw_mf.get("run_day"))
                if not rday:
                    m = _DATE10_RE.search(str(sdir))
                    rday = m.group(1) if m else _mtime_iso(mf)[:10]
                skey = _to_str(raw_mf.get("shift")) or sdir.name
                slabel = _resolve_shift_label(sdir.name, skey)
                mtime_ns = max(sdir.stat().st_mtime_ns, mf.stat().st_mtime_ns)
                candidates.append(((rday, mtime_ns, _shift_sort_priority(skey, slabel)), sdir, rday, skey, slabel))
            except Exception as exc:
                logger.exception("读取班次 manifest 失败 %s: %s", mf, exc)
                parse_errors.append(f"{sdir.name}: {type(exc).__name__}")

        candidates.sort(key=lambda x: x[0], reverse=True)
        dedup_candidates: list[tuple[Path, str, str, str]] = []
        seen_keys: set[tuple[str, str]] = set()
        for _, sdir, rday, skey, slabel in candidates:
            if (rday, skey) in seen_keys:
                continue
            seen_keys.add((rday, skey))
            dedup_candidates.append((sdir, rday, skey, slabel))
            if len(dedup_candidates) >= max(1, cfg.unshipped_keep_shifts):
                break

        shifts: list[dict[str, Any]] = []
        latest_parsed_at: str | None = None
        fallback_used = False

        for sdir, rday, skey, _slabel in dedup_candidates:
            mf = sdir / "shift_run_manifest.json"
            wb01 = find_s3_workbook(sdir, "01_")
            wb02 = find_s3_workbook(sdir, "02_")
            wb03 = find_s3_workbook(sdir, "03_")
            fp = _file_fingerprint([p for p in (mf, wb01, wb02, wb03) if p is not None])
            cache_file = unshipped_cache_dir / f"{_safe_filename_token(rday)}_{_safe_filename_token(skey)}.json"
            cached = _read_cache(cache_file)

            if not force and cached is not None and cached.get("fingerprint") == fp:
                shifts.append(cached["payload"])
                if latest_parsed_at is None:
                    latest_parsed_at = cached.get("parsed_at")
                continue

            try:
                parsed_shift = _parse_s3_shift_dir(sdir)
                now_ts = _now_iso()
                try:
                    _write_cache_atomic(cache_file, source_key, fp, parsed_shift)
                except Exception as cache_exc:
                    logger.warning("写入 S3 班次缓存失败 %s: %s", cache_file.name, cache_exc)
                shifts.append(parsed_shift)
                if latest_parsed_at is None:
                    latest_parsed_at = now_ts
            except Exception as exc:
                logger.exception("解析 S3 班次目录失败 %s: %s", sdir, exc)
                parse_errors.append(f"{sdir.name}: {type(exc).__name__}")
                if cached is not None:
                    shifts.append(cached["payload"])
                    fallback_used = True
                    if latest_parsed_at is None:
                        latest_parsed_at = cached.get("parsed_at")

        if not shifts:
            cached_shifts = _load_cached_s3_shifts(cfg.real_snapshot_cache_dir, cfg.unshipped_keep_shifts)
            if cached_shifts:
                shifts = [p for p, _ in cached_shifts]
                latest_shift, latest_parsed_at = cached_shifts[0]
                shift_options = [
                    {
                        "run_day": s["run_day"],
                        "shift_key": s["shift_key"],
                        "shift_label": s["shift_label"],
                        "total_orders": s["total_orders"],
                    }
                    for s in shifts
                ]
                meta = _build_source_meta(
                    source_key,
                    "stale",
                    generated_at=latest_shift.get("generated_at"),
                    data_as_of=latest_shift.get("run_day"),
                    file_name=latest_shift.get("file_name", ""),
                    file_path=latest_shift.get("file_path", ""),
                    parsed_at=latest_parsed_at,
                    row_counts={**(latest_shift.get("row_counts") or {}), "shifts": len(shifts)},
                    message=f"班次解析失败，已回退本地缓存：{'; '.join(parse_errors[:2])}",
                    public_message="最新班次解析异常，已回退展示本地缓存快照",
                )
                res = {"source_meta": meta, "payload": {"shift_options": shift_options, "shifts": shifts}}
            else:
                meta = _build_source_meta(
                    source_key,
                    "error",
                    file_path=str(cfg.unshipped_delivery_root),
                    message=f"未发货班次解析异常：{'; '.join(parse_errors[:2]) or '无可用班次'}",
                    public_message="未发货班次解析异常，请联系管理员核查后台哨兵",
                )
                res = {"source_meta": meta, "payload": _empty_s3_payload()}
            _MEM_CACHE[mem_key] = (time.monotonic(), res)
            return res

        latest_shift = shifts[0]
        shift_options = [
            {
                "run_day": s["run_day"],
                "shift_key": s["shift_key"],
                "shift_label": s["shift_label"],
                "total_orders": s["total_orders"],
            }
            for s in shifts
        ]
        status = "stale" if fallback_used else "fresh"
        msg = f"部分班次解析失败已使用缓存：{'; '.join(parse_errors[:2])}" if fallback_used else ""
        pub_msg = "部分班次解析异常，已回退本地缓存快照" if fallback_used else ""
        meta = _build_source_meta(
            source_key,
            status,
            generated_at=latest_shift.get("generated_at"),
            data_as_of=latest_shift.get("run_day"),
            file_name=latest_shift.get("file_name", ""),
            file_path=latest_shift.get("file_path", ""),
            parsed_at=latest_parsed_at or _now_iso(),
            row_counts={**(latest_shift.get("row_counts") or {}), "shifts": len(shifts)},
            message=msg,
            public_message=pub_msg,
        )
        res = {"source_meta": meta, "payload": {"shift_options": shift_options, "shifts": shifts}}
        _MEM_CACHE[mem_key] = (time.monotonic(), res)
        return res


def select_unshipped_shift(
    snapshot: dict[str, Any],
    run_day: str | None = None,
    shift: str | None = None,
) -> dict[str, Any] | None:
    """按 run_day / shift 从 S3 快照中选择目标班次，默认返回最新一班。"""
    shifts: list[dict[str, Any]] = snapshot.get("payload", {}).get("shifts") or []
    if not shifts:
        return None
    rd = (run_day or "").strip()
    sh = (shift or "").strip()
    if not rd and not sh:
        return shifts[0]
    for s in shifts:
        if rd and s.get("run_day") != rd:
            continue
        if sh and sh not in {s.get("shift_key"), s.get("shift_label")}:
            continue
        return s
    # 如果只指定了 run_day 且该日有班次但 shift 不匹配，退回该日最新班次；否则返回 None
    if rd and not sh:
        for s in shifts:
            if s.get("run_day") == rd:
                return s
    return None


# ============================================================================
# 管理员哨兵 & 强制刷新接口支撑（§5.13）
# ============================================================================


def get_admin_snapshot_health(settings: Settings | None = None) -> list[dict[str, Any]]:
    """返回 S1 / S2 / S3 完整健康哨兵列表（仅管理层可见，含 file_path 与 row_counts）。"""
    cfg = settings or load_settings()
    s1 = get_reprice_tracking_snapshot(settings=cfg, force=False)
    s2 = get_big_goods_exec_snapshot(settings=cfg, force=False)
    s3 = get_unshipped_snapshot(settings=cfg, force=False)
    return [
        _admin_source_meta(s1["source_meta"]),
        _admin_source_meta(s2["source_meta"]),
        _admin_source_meta(s3["source_meta"]),
    ]


def refresh_all_snapshots(settings: Settings | None = None) -> list[dict[str, Any]]:
    """强制重新扫描三大实盘源并返回结果摘要。"""
    cfg = settings or load_settings()
    results: list[dict[str, Any]] = []
    for loader in (get_reprice_tracking_snapshot, get_big_goods_exec_snapshot, get_unshipped_snapshot):
        snap = loader(settings=cfg, force=True)
        m = _recompute_source_freshness(snap["source_meta"])
        results.append(
            {
                "key": m["key"],
                "status": m["status"],
                "message": m.get("message", ""),
            }
        )
    return results
