"""M5 P2-02 三大实盘自动化产出的 Hermes 生产格式兼容解析器。

格式兼容约定见 docs/ARCHITECTURE.md §4.2：
- S1：兼容纯 JSON `latest_effect_report.json` 与本地日志包裹 `effect_tracking_deploy_receipt_*.json`
- S2：解析 `shopee_reprice_big_goods/leadin_YYYYMMDD/execution_readback_YYYYMMDD.json` 为与
      `real_data_ingestor._parse_s2_files` 完全同构的载荷
- S3：支持 `01_/02_/03_*.xlsx` 位于 `shift_dir` 或 `shift_dir/dingtalk_handoff/` 子目录（同目录优先）
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from ..time_utils import BJ_TZ
from .rules_catalog import get_reprice_reason_suggestion

_DATE8_RE = re.compile(r"(20\d{6})")
_BRACKET_RE = re.compile(r"[\(（\[【][^\)）\]】]*[\)）\]】]")

_SITE_TO_COUNTRY_ZH: dict[str, str] = {
    "PH": "菲律宾",
    "TH": "泰国",
    "MY": "马来西亚",
    "VN": "越南",
    "BR": "巴西",
    "ID": "印尼",
    "SG": "新加坡",
}

_INT_STATUS_MAP: dict[int, str] = {
    1: "pending",      # 待审
    2: "pending",      # 调价中
    3: "success",      # 调价成功
    4: "failed",       # 调价失败
    5: "not_entered",  # 未入库/拦截
}

_STR_STATUS_MAP: dict[str, str] = {
    "1": "pending",
    "2": "pending",
    "3": "success",
    "4": "failed",
    "5": "not_entered",
    "待审": "pending",
    "调价中": "pending",
    "队列中": "pending",
    "pending": "pending",
    "processing": "pending",
    "成功": "success",
    "调价成功": "success",
    "success": "success",
    "失败": "failed",
    "调价失败": "failed",
    "failed": "failed",
    "error": "failed",
    "未入库": "not_entered",
    "未入库/拦截": "not_entered",
    "拦截": "not_entered",
    "not_entered": "not_entered",
    "skip": "not_entered",
    "skipped": "not_entered",
}


# ============================================================================
# 基础轻量工具（避免循环 import real_data_ingestor）
# ============================================================================


def _extract_date8(text: str) -> str:
    matches = _DATE8_RE.findall(text or "")
    return max(matches) if matches else ""


def _date8_to_iso(date8: str) -> str | None:
    if len(date8) == 8 and date8.isdigit():
        return f"{date8[:4]}-{date8[4:6]}-{date8[6:8]}"
    return None


def _mtime_iso(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=BJ_TZ).replace(microsecond=0).isoformat()


def _parse_bj_dt(raw: str | None) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    for fmt in (None, "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
        try:
            dt = datetime.fromisoformat(s) if fmt is None else datetime.strptime(s, fmt)
            return dt.replace(tzinfo=BJ_TZ) if dt.tzinfo is None else dt.astimezone(BJ_TZ)
        except Exception:
            continue
    return None


def _pick_latest_simple(files: list[Path]) -> Path | None:
    valid = [f for f in files if f.is_file() and not f.name.startswith("~$")]
    if not valid:
        return None

    def _key(p: Path) -> tuple[str, int, int]:
        try:
            mt = p.stat().st_mtime_ns
        except OSError:
            mt = 0
        return (_extract_date8(p.name), -len(p.name), mt)

    return max(valid, key=_key)


def _parse_json_lenient(path: Path) -> dict[str, Any]:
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


def _to_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _to_id_str(val: Any) -> str:
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        return str(int(val)) if val.is_integer() else str(val)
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


def _strip_bracket(name: str) -> str:
    s = (name or "").strip()
    return _BRACKET_RE.sub("", s).strip() if s else ""


def _split_leader(raw: str) -> tuple[str, str, str]:
    """与 real_data_ingestor.split_supervisor_operator 完全一致的负责人拆分。"""
    s = (raw or "").strip()
    if not s:
        return "", "", ""
    if "/" in s:
        sup_raw, op_raw = s.split("/", 1)
        return _strip_bracket(sup_raw), _strip_bracket(op_raw.strip()), op_raw.strip()
    return "", _strip_bracket(s), s


# ============================================================================
# S1：双文件名发现（effect_tracking_deploy_receipt_*.json + latest_effect_report.json）
# ============================================================================


def _s1_freshness_key(path: Path) -> tuple[float, str, int]:
    """按 内容生成时间/业务日期 → 文件名日期 → mtime 排序（§4.2）。"""
    try:
        st = path.stat()
        mtime_s = float(st.st_mtime)
        mtime_ns = int(st.st_mtime_ns)
    except OSError:
        mtime_s = 0.0
        mtime_ns = 0

    file_d8 = _extract_date8(path.name)
    ts_val = mtime_s
    date8 = file_d8

    try:
        raw = _parse_json_lenient(path)
        gen_str = _to_str(raw.get("generated_at"))
        run_date = _to_str(raw.get("run_date")) or _to_str((raw.get("data_freshness") or {}).get("p04_latest_date"))
        gen_dt = _parse_bj_dt(gen_str)
        run_dt = _parse_bj_dt(run_date)
        if gen_dt is not None:
            ts_val = gen_dt.timestamp()
            date8 = gen_dt.strftime("%Y%m%d")
        elif run_dt is not None:
            ts_val = run_dt.timestamp()
            date8 = run_dt.strftime("%Y%m%d")
        if run_dt is not None and not date8:
            date8 = run_dt.strftime("%Y%m%d")
    except Exception:
        pass

    return (ts_val, date8, mtime_ns)


def discover_s1_latest(reprice_dir: Path) -> Path | None:
    """发现 S1 最新文件：同时支持本地 effect_tracking_deploy_receipt_*.json 与 Hermes latest_effect_report.json。"""
    if not reprice_dir.is_dir():
        return None
    receipts = list(reprice_dir.glob("effect_tracking_deploy_receipt_*.json"))
    best_receipt = _pick_latest_simple(receipts)
    latest_report = reprice_dir / "latest_effect_report.json"
    has_latest_report = latest_report.is_file()

    if best_receipt is None and not has_latest_report:
        return None
    if best_receipt is not None and not has_latest_report:
        return best_receipt
    if best_receipt is None and has_latest_report:
        return latest_report
    assert best_receipt is not None
    return max([best_receipt, latest_report], key=_s1_freshness_key)


# ============================================================================
# S2：Hermes execution_readback_*.json 发现与同构解析（§4.5.11 · V5）
# ============================================================================


def is_s2_readback_file(path: Path | None) -> bool:
    return path is not None and path.name.startswith("execution_readback_") and path.suffix.lower() == ".json"


def _s2_path_date8(path: Path) -> str:
    return max(_extract_date8(path.name), _extract_date8(path.parent.name))


def discover_s2_hermes_readback(root: Path) -> Path | None:
    """发现 Hermes 大货调价回读文件 shopee_reprice_big_goods/leadin_*/execution_readback_*.json。"""
    if not root.is_dir():
        return None
    candidates: list[Path] = []
    search_bases = [root / "shopee_reprice_big_goods", root]
    for base in search_bases:
        if not base.is_dir():
            continue
        for leadin_dir in base.glob("leadin_*"):
            if not leadin_dir.is_dir():
                continue
            for fp in leadin_dir.glob("execution_readback_*.json"):
                if fp.is_file() and not fp.name.startswith("~$"):
                    candidates.append(fp)
    if not candidates:
        return None

    def _key(p: Path) -> tuple[str, int, int]:
        try:
            mt = p.stat().st_mtime_ns
        except OSError:
            mt = 0
        return (_s2_path_date8(p), -len(p.name), mt)

    return max(candidates, key=_key)


def map_readback_status(raw_status: Any) -> tuple[str, bool]:
    """V5 状态映射：1/2→pending, 3→success, 4→failed, 5→not_entered；未识别→failed(recognized=False)。"""
    if raw_status is None or isinstance(raw_status, bool):
        return "failed", False
    if isinstance(raw_status, (int, float)):
        if isinstance(raw_status, float) and (math.isnan(raw_status) or math.isinf(raw_status) or not raw_status.is_integer()):
            return "failed", False
        iv = int(raw_status)
        if iv in _INT_STATUS_MAP:
            return _INT_STATUS_MAP[iv], True
        return "failed", False
    s = str(raw_status).strip()
    if not s:
        return "failed", False
    if s in _STR_STATUS_MAP:
        return _STR_STATUS_MAP[s], True
    low = s.lower()
    if low in _STR_STATUS_MAP:
        return _STR_STATUS_MAP[low], True
    return "failed", False


def _extract_response_message(response_result: Any) -> str:
    """解析 responseResult（JSON 字符串 / dict / 纯文本），提取可读报错文案。"""
    if response_result is None:
        return ""
    obj: Any = response_result
    if isinstance(response_result, str):
        text = response_result.strip()
        if not text:
            return ""
        if text.startswith("{") or text.startswith("["):
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                return text[:200]
        else:
            return text[:200]

    def _walk(node: Any) -> str:
        if isinstance(node, dict):
            for k in (
                "fail_message",
                "failMessage",
                "error_msg",
                "errorMsg",
                "error_message",
                "errorMessage",
                "message",
                "msg",
                "error",
                "reason",
                "detail",
            ):
                val = node.get(k)
                if isinstance(val, str) and val.strip():
                    return val.strip()
            for nested_key in ("data", "result", "response", "body"):
                if nested_key in node:
                    sub = _walk(node[nested_key])
                    if sub:
                        return sub
        elif isinstance(node, list):
            for item in node:
                sub = _walk(item)
                if sub:
                    return sub
        return ""

    extracted = _walk(obj)
    if extracted:
        return extracted[:200]
    if isinstance(response_result, str):
        return response_result.strip()[:200]
    return json.dumps(response_result, ensure_ascii=False)[:200]


def _classify_readback_reason(
    platform_msg: str,
    norm_status: str,
    raw_status: Any,
    recognized: bool,
) -> str:
    if not recognized:
        raw_text = _to_str(raw_status) or "空"
        return f"未知状态({raw_text})"
    if norm_status == "pending":
        return "队列处理中(调价中)"
    if norm_status == "not_entered":
        return "竹亭未生成任务(3PF未入库/降幅>50%或无变化)"
    if norm_status == "success":
        return "成功"

    low = platform_msg.lower()
    if any(k in low for k in ("5倍", "5x", "price_ratio", "price ratio", "高低价差", "max/min", "5 times")):
        return "Shopee同链接高低价差/5倍限制"
    if any(k in low for k in ("缓存", "cache", "未同步")):
        return "活动已退出但竹亭折扣缓存未同步"
    if any(k in low for k in ("活动", "promotion", "promo", "campaign", "discount", "ongoing", "锁价", "锁定")):
        return "商品参与平台活动锁定"
    if any(k in low for k in ("下架", "不存在", "状态异常", "not found", "deleted", "banned", "invalid item", "unlist")):
        return "商品状态异常/已下架/变体不存在"
    if any(k in low for k in ("最低价", "min price", "min_price", "minimum price", "<5")):
        return "Shopee平台最低价限制(<5)"
    if any(k in low for k in ("分期", "installment", "<1000")):
        return "信用卡分期最低价门槛(<1000)"
    if any(k in low for k in ("spx", "物流渠道", "logistics", "shipping channel")):
        return "店铺物流渠道联动限制(SPX)"
    return platform_msg[:80] if platform_msg else "其他异常"


def parse_s2_execution_readback(path: Path) -> dict[str, Any]:
    """解析 Hermes S2 execution_readback_YYYYMMDD.json 为与 _parse_s2_files 完全同构的载荷。"""
    raw = _parse_json_lenient(path)
    readback_rows = raw.get("readback_rows") if isinstance(raw.get("readback_rows"), list) else []

    date8 = _s2_path_date8(path)
    finished_at = _to_str(raw.get("finished_at"))
    run_start_str = _to_str(raw.get("run_start_str"))
    if not date8:
        dt_fb = _parse_bj_dt(finished_at) or _parse_bj_dt(run_start_str)
        date8 = dt_fb.strftime("%Y%m%d") if dt_fb else ""
    data_as_of = _date8_to_iso(date8) or _mtime_iso(path)[:10]
    batch_tag = date8 or data_as_of.replace("-", "") or "latest"
    executed_default = finished_at or run_start_str

    status_counts = {"success": 0, "failed": 0, "pending": 0, "not_entered": 0}
    site_map: dict[str, dict[str, int]] = {}
    sku_summary: dict[str, dict[str, Any]] = {}
    all_skus: set[str] = set()
    skus_with_success: set[str] = set()
    exception_rows: list[dict[str, Any]] = []

    for idx, rec in enumerate(readback_rows):
        if not isinstance(rec, dict):
            continue
        raw_status = rec.get("status")
        norm_status, recognized = map_readback_status(raw_status)
        status_counts[norm_status] += 1

        item_sku = _to_str(rec.get("itemSku") or rec.get("item_sku"))
        var_sku = _to_str(rec.get("variationSku") or rec.get("variation_sku"))
        sku = var_sku or item_sku
        site = _to_str(rec.get("site")).upper()
        country = _SITE_TO_COUNTRY_ZH.get(site, site)
        shop_name = _to_str(rec.get("shopName") or rec.get("shop_name"))
        leader_raw = _to_str(rec.get("shopLeader") or rec.get("shop_leader")) or _to_str(rec.get("operator"))
        sup_name, op_name, op_raw = _split_leader(leader_raw)
        item_id = _to_id_str(rec.get("itemId") or rec.get("item_id"))

        price_before = _to_float(rec.get("oldPrice") if "oldPrice" in rec else rec.get("old_price"))
        target_price = _to_float(rec.get("price"))
        price_after = target_price if norm_status == "success" else None
        change_pct = (
            round((target_price - price_before) / price_before * 100.0, 2)
            if (target_price is not None and price_before is not None and price_before > 0)
            else None
        )

        # 站点统计
        s_key = site or "UNKNOWN"
        st_bucket = site_map.setdefault(
            s_key,
            {"site": s_key, "total": 0, "success": 0, "failed": 0, "pending": 0, "not_entered": 0},
        )
        st_bucket["total"] += 1
        st_bucket[norm_status] += 1

        # SKU 维汇总
        if sku:
            all_skus.add(sku)
            if norm_status == "success":
                skus_with_success.add(sku)
            ss_key = f"{sku}|{site}"
            ss = sku_summary.setdefault(
                ss_key,
                {
                    "sku": sku,
                    "site": site,
                    "country": country,
                    "product_name": "",
                    "supervisor_name": sup_name,
                    "operator_name": op_name,
                    "operator_raw": op_raw,
                    "target_price": target_price,
                    "plan_links": 0,
                    "success_links": 0,
                    "failed_links": 0,
                    "not_entered_links": 0,
                    "pending_links": 0,
                },
            )
            ss["plan_links"] += 1
            ss[f"{norm_status}_links"] += 1

        if norm_status == "success":
            continue

        platform_msg = _extract_response_message(rec.get("responseResult"))
        reason = _classify_readback_reason(platform_msg, norm_status, raw_status, recognized)
        id_part = item_id or str(idx + 1)
        extra = {
            "margin": _to_float(rec.get("margin")),
            "oldMargin": _to_float(rec.get("oldMargin")),
            "hwcMargin": _to_float(rec.get("hwcMargin")),
            "oldHwcMargin": _to_float(rec.get("oldHwcMargin")),
            "cost": _to_float(rec.get("cost")),
            "operator": _to_str(rec.get("operator")),
            "itemId": item_id,
        }
        exception_rows.append(
            {
                "row_key": f"bg:{batch_tag}:{sku}:{site}:{shop_name}:{id_part}",
                "sku_row_key": f"bg:{batch_tag}:{sku}:{site}",
                "shop_name": shop_name,
                "site": site,
                "country": country,
                "main_sku": item_sku,
                "sku": sku,
                "product_name": "",
                "supervisor_name": sup_name,
                "operator_name": op_name,
                "operator_raw": op_raw,
                "item_model_id": item_id,
                "price_before": price_before,
                "target_price": target_price,
                "price_after": price_after,
                "change_pct": change_pct,
                "status": norm_status,
                "reason": reason,
                "platform_message": platform_msg,
                "executed_at": executed_default,
                "task_id": "",
                "extra": extra,
            }
        )

    # 校验顶层 readback_status_counts 与逐行汇总是否一致（不一致时以逐行为准并记录 message）
    warning_msg = ""
    declared_sc = raw.get("readback_status_counts")
    if isinstance(declared_sc, dict) and declared_sc:
        declared_norm = {"success": 0, "failed": 0, "pending": 0, "not_entered": 0}
        for k, v in declared_sc.items():
            mapped, _ = map_readback_status(k)
            declared_norm[mapped] += _to_int(v) or 0
        if declared_norm != status_counts:
            warning_msg = (
                f"readback_status_counts({declared_norm}) 与逐行汇总({status_counts})不一致，已以逐行为准"
            )

    reason_counter = Counter((r["reason"], r["status"]) for r in exception_rows)
    reasons = [
        {
            "reason": r_name,
            "status": r_status,
            "count": int(cnt),
            "suggestion": get_reprice_reason_suggestion(r_name),
        }
        for (r_name, r_status), cnt in reason_counter.items()
    ]
    reasons.sort(key=lambda x: (-x["count"], x["reason"]))

    plan_total = _to_int(raw.get("plan_count"))
    if plan_total is None:
        plan_total = len(readback_rows)

    generated_at = finished_at or run_start_str or _mtime_iso(path)
    site_stats = [site_map[k] for k in sorted(site_map.keys())]

    return {
        "batch_date": batch_tag,
        "plan_total": plan_total,
        "sku_total": len(all_skus),
        "sku_with_success": len(skus_with_success),
        "status_counts": status_counts,
        "site_stats": site_stats,
        "reasons": reasons,
        "sku_summary": sku_summary,
        "exception_rows": exception_rows,
        "generated_at": generated_at,
        "data_as_of": data_as_of,
        "file_name": path.name,
        "file_path": str(path),
        "warning_message": warning_msg,
        "row_counts": {
            "plan_total": plan_total or 0,
            "sku_total": len(all_skus),
            "exception_rows": len(exception_rows),
            "sku_summary_rows": len(sku_summary),
            "readback_rows": len(readback_rows),
        },
    }


# ============================================================================
# S3：兼容 shift_dir 与 shift_dir/dingtalk_handoff/ 查找 01_/02_/03_*.xlsx
# ============================================================================


def find_s3_workbook(shift_dir: Path, prefix: str) -> Path | None:
    """在班次同目录优先查找 01_/02_/03_*.xlsx，未命中再查 dingtalk_handoff/ 子目录。"""
    direct = _pick_latest_simple(list(shift_dir.glob(f"{prefix}*.xlsx")))
    if direct is not None:
        return direct
    handoff = shift_dir / "dingtalk_handoff"
    if handoff.is_dir():
        return _pick_latest_simple(list(handoff.glob(f"{prefix}*.xlsx")))
    return None
