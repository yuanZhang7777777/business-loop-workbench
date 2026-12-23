"""M7 Hermes 6 大自动化定时任务只读解析与原子缓存（A1/A2/A3/A4/A5 策略注册表/A6）。

只读解析约定见 docs/ARCHITECTURE.md §4.3：只读解析 HERMES_AUTOMATION_ROOT（缺失回退
HERMES_PROJECTS_ROOT/output），路径默认只从 config.py 读取；原子磁盘缓存 + 四态降级 + 路径脱敏。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import zlib
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from typing import Any, Callable

import openpyxl

from ..config import Settings, load_settings
from .real_data_ingestor import (
    _compute_age_hours, _date8_to_iso, _extract_date8, _file_fingerprint,
    _find_sheet_by_prefix, _get_col, _iter_sheet_dicts, _mtime_iso, _now_iso,
    _sanitize_public_message, _to_float, _to_int, _to_str, strip_bracket_suffix,
)

logger = logging.getLogger(__name__)
CACHE_SCHEMA = "automation_hub.v2"
_DATE10_RE = re.compile(r"^(20\d{2}-\d{2}-\d{2})$")
_RUN_TS_RE = re.compile(r"(20\d{6})_(\d{6})")

HUB_SOURCE_SPECS: dict[str, dict[str, Any]] = {
    "daily_blank": {"key": "daily_blank", "label": "每日定位补空与台账同步", "stale_after_hours": 30},
    "weekly_positioning": {"key": "weekly_positioning", "label": "每周五 V2 定位修改", "stale_after_hours": 192},
    "monday_reprice": {"key": "monday_reprice", "label": "每周一 Shopee 5 档拉单调价", "stale_after_hours": 192},
    "big_goods_20d": {"key": "big_goods_20d", "label": "大货清仓 20 天行动单日更", "stale_after_hours": 30},
    "strategy_registry": {"key": "strategy_registry", "label": "AIBP00704 策略注册表", "stale_after_hours": 30},
    "shipped_loss_daily": {"key": "shipped_loss_daily", "label": "已发货亏损自动调价日更", "stale_after_hours": 30},
}
_LOCKS: dict[str, threading.Lock] = {k: threading.Lock() for k in HUB_SOURCE_SPECS}
_MEM_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}


def clear_hub_memory_cache() -> None:
    _MEM_CACHE.clear()


def _i0(val: Any, default: int = 0) -> int:
    v = _to_int(val)
    return default if v is None else v


def _ropt(val: Any, digits: int = 2) -> float | None:
    v = _to_float(val)
    return None if v is None else round(v, digits)


def _resolve_root(cfg: Settings) -> Path:
    if cfg.hermes_automation_root.is_dir():
        return cfg.hermes_automation_root
    fb = Path(cfg.hermes_projects_root) / "output"
    return fb if fb.is_dir() else cfg.hermes_automation_root


def _read_json_any(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for ch in ("{", "["):
            if (idx := text.find(ch)) >= 0:
                return json.JSONDecoder().raw_decode(text[idx:])[0]
        raise ValueError(f"JSON 无法解析：{path.name}")


def _sheet_rows(wb: openpyxl.Workbook, prefixes: tuple[str, ...]) -> list[dict[str, Any]]:
    ws = _find_sheet_by_prefix(wb, prefixes)
    return _iter_sheet_dicts(ws)[1] if ws is not None else []


def _apply_stale(key: str, status: str, generated_at: str | None, msg: str) -> tuple[str, float | None, str, int]:
    limit = HUB_SOURCE_SPECS.get(key, {}).get("stale_after_hours", 30)
    age = _compute_age_hours(generated_at)
    if status == "fresh" and age is not None and age > limit:
        status, msg = "stale", f"数据已过期（{age:.1f} 小时前产出，阈值 {limit} 小时）"
    return status, age, msg, limit


def _build_meta(key: str, status: str, **kw: Any) -> dict[str, Any]:
    spec, gen_at = HUB_SOURCE_SPECS[key], kw.get("generated_at")
    status, age, msg, limit = _apply_stale(key, status, gen_at, str(kw.get("message") or ""))
    return {
        "key": spec["key"], "label": spec["label"], "status": status, "generated_at": gen_at,
        "data_as_of": kw.get("data_as_of"), "file_name": kw.get("file_name", ""),
        "file_path": kw.get("file_path", ""), "parsed_at": kw.get("parsed_at"),
        "age_hours": age, "stale_after_hours": limit, "message": msg,
    }


def public_hub_source(meta: dict[str, Any], *, include_path: bool = False) -> dict[str, Any]:
    """脱敏 source 元信息；非管理员绝不返回 file_path 或异常路径原文。"""
    status, age, msg, limit = _apply_stale(meta.get("key", ""), meta.get("status", "missing"), meta.get("generated_at"), str(meta.get("message") or ""))
    out: dict[str, Any] = {
        "key": meta.get("key", ""), "label": meta.get("label", ""), "status": status,
        "generated_at": meta.get("generated_at"), "data_as_of": meta.get("data_as_of"),
        "file_name": meta.get("file_name", ""), "parsed_at": meta.get("parsed_at"),
        "age_hours": age, "stale_after_hours": meta.get("stale_after_hours", limit),
        "message": _sanitize_public_message(msg),
    }
    if include_path:
        out["file_path"] = meta.get("file_path", "")
    return out


def _read_disk_cache(cache_path: Path) -> dict[str, Any] | None:
    if not cache_path.is_file():
        return None
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("schema") == CACHE_SCHEMA and isinstance(data.get("payload"), dict) else None
    except Exception as exc:
        logger.warning("读取自动化中心缓存失败 %s: %s", cache_path.name, exc)
        return None


def _write_disk_cache(cache_path: Path, key: str, fp: list[list[Any]], payload: dict[str, Any], meta: dict[str, Any]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.parent / f".{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tmp.write_text(json.dumps({"schema": CACHE_SCHEMA, "source_key": key, "fingerprint": fp, "parsed_at": _now_iso(), "meta": meta, "payload": payload}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cache_path)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _load_source(
    key: str, discover_fn: Callable[[Path], tuple[list[Path], Any]],
    parse_fn: Callable[[list[Path], Any], tuple[dict[str, Any], dict[str, Any]]],
    empty_fn: Callable[[], dict[str, Any]], *, cfg: Settings | None = None, force: bool = False,
) -> dict[str, Any]:
    s = cfg or load_settings()
    if not s.real_snapshot_enabled:
        return {"source_meta": _build_meta(key, "missing", message="实盘快照功能已关闭"), "payload": empty_fn()}
    root, cache_path = _resolve_root(s), s.real_snapshot_cache_dir / "automation_hub" / f"{key}.json"
    mem_key, now_mono, ttl = (key, str(root)), time.monotonic(), max(0, s.real_snapshot_recheck_seconds)
    if not force and mem_key in _MEM_CACHE and (now_mono - _MEM_CACHE[mem_key][0]) < ttl:
        return _MEM_CACHE[mem_key][1]

    with _LOCKS[key]:
        if not force and mem_key in _MEM_CACHE and (now_mono - _MEM_CACHE[mem_key][0]) < ttl:
            return _MEM_CACHE[mem_key][1]
        disk = _read_disk_cache(cache_path)
        try:
            paths, ctx = discover_fn(root)
        except Exception as exc:
            logger.warning("扫描 %s 失败: %s", key, exc)
            paths, ctx = [], None

        if not paths:
            if disk is not None:
                m = {**(disk.get("meta") or _build_meta(key, "stale")), "status": "stale", "message": "数据源目录暂不可达，已回退本地缓存"}
                res = {"source_meta": m, "payload": disk["payload"]}
            else:
                res = {"source_meta": _build_meta(key, "missing", message="未发现对应自动化任务产出"), "payload": empty_fn()}
            _MEM_CACHE[mem_key] = (now_mono, res)
            return res

        fp = _file_fingerprint(paths)
        if not force and disk is not None and disk.get("fingerprint") == fp and isinstance(disk.get("meta"), dict):
            res = {"source_meta": disk["meta"], "payload": disk["payload"]}
            _MEM_CACHE[mem_key] = (now_mono, res)
            return res

        try:
            payload, meta_kw = parse_fn(paths, ctx)
            meta = _build_meta(key, "fresh", parsed_at=_now_iso(), **meta_kw)
            try:
                _write_disk_cache(cache_path, key, fp, payload, meta)
            except Exception as exc:
                logger.warning("写入自动化中心缓存失败 %s: %s", key, exc)
            res = {"source_meta": meta, "payload": payload}
        except Exception as exc:
            logger.warning("解析自动化源 %s 失败: %s", key, exc)
            if disk is not None:
                m = {**(disk.get("meta") or _build_meta(key, "stale")), "status": "stale", "message": f"最新回执解析失败，已回退缓存（{type(exc).__name__}）"}
                res = {"source_meta": m, "payload": disk["payload"]}
            else:
                res = {"source_meta": _build_meta(key, "error", message=f"解析异常（{type(exc).__name__}）"), "payload": empty_fn()}
        _MEM_CACHE[mem_key] = (now_mono, res)
        return res


# --- A1: 每日定位补空与淘汰台账同步 ---

def _discover_daily_blank(root: Path) -> tuple[list[Path], Any]:
    runs_dir = root / "v2_daily_blank_runtime" / "runs"
    if not runs_dir.is_dir():
        return [], None
    cands = [
        (((f"{m.group(1)}_{m.group(2)}" if (m := _RUN_TS_RE.search(d.name)) else _extract_date8(d.name)), d.name, int(sp.stat().st_mtime_ns)), sp)
        for d in runs_dir.iterdir()
        if d.is_dir() and d.name.endswith("_apply") and (sp := d / "summary.json").is_file()
    ]
    if not cands:
        return [], None
    sp = max(cands, key=lambda x: x[0])[1]
    xl = sorted(
        [p for p in sp.parent.glob("V2每日定位补空与台账同步明细_*.xlsx") if p.is_file() and not p.name.startswith("~$")],
        key=lambda p: (_extract_date8(p.name), -len(p.name), p.stat().st_mtime_ns),
    )
    xp = xl[-1] if xl else None
    return ([sp, xp] if xp else [sp]), xp


def _parse_blank_excel(xlsx_path: Path | None) -> dict[str, list[dict[str, Any]]]:
    details: dict[str, list[dict[str, Any]]] = {"backfill": [], "ledger_sync": [], "skipped": []}
    if xlsx_path is None or not xlsx_path.is_file():
        return details
    specs = (
        ("backfill", ("本次补空原ID明细",), True, ("补入定位", "新定位"), (), ("命中规则来源", "规则来源"), ("首次上架日", "备注")),
        ("ledger_sync", ("本次台账同步原ID明细",), False, ("新定位",), ("原定位",), ("同步类型",), ("台账原因/恢复依据", "原因")),
        ("skipped", ("按规则暂跳过与挂起明细",), True, (), (), (), ("跳过/挂起原因", "原因")),
    )
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        for kind, prefs, has_gt, new_c, old_c, rule_c, note_c in specs:
            for row in _sheet_rows(wb, prefs):
                details[kind].append({
                    "group": _to_str(_get_col(row, "所属集团", "集团")),
                    "goods_type": _to_str(_get_col(row, "货型")) if has_gt else "",
                    "country": _to_str(_get_col(row, "国家")), "sku": _to_str(_get_col(row, "子SKU", "SKU")),
                    "platform": _to_str(_get_col(row, "平台")), "operator_name": _to_str(_get_col(row, "销售人员", "销售员")),
                    "daily_sales": _ropt(_get_col(row, "7天日均单销", "单销"), 2) if has_gt else None,
                    "new_position": _to_str(_get_col(row, *new_c)) if new_c else "",
                    "old_position": _to_str(_get_col(row, *old_c)) if old_c else "",
                    "rule_source": _to_str(_get_col(row, *rule_c)) if rule_c else "",
                    "note": _to_str(_get_col(row, *note_c)) if note_c else "",
                })
    finally:
        wb.close()
    return details


def _parse_daily_blank(paths: list[Path], xlsx_path: Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    sp = paths[0]
    raw = _read_json_any(sp)
    if not isinstance(raw, dict):
        raise ValueError("A1 summary.json 根节点非对象")
    ex = raw.get("execution") or {}
    sm_e, bg_e, ls_e = ex.get("small") or {}, ex.get("big") or {}, ex.get("ledger_sync") or {}
    sm_p, bg_p, ls_p = raw.get("small_goods_plan_summary") or {}, raw.get("big_goods_plan_summary") or {}, raw.get("ledger_sync_plan_summary") or {}
    rem_null = raw.get("remaining_null_audit") or {}

    groups: list[dict[str, Any]] = []
    tot_p = tot_v = tot_mis = tot_out = tot_null = tot_ls = 0
    for grp in dict.fromkeys(["集团一部", "集团八部", *sm_e, *bg_e, *sm_p, *rem_null]):
        if grp not in sm_e and grp not in bg_e and grp not in sm_p and grp not in rem_null:
            continue
        se, be, le = sm_e.get(grp) or {}, bg_e.get(grp) or {}, ls_e.get(grp) or {}
        sp_g, bp_g, lp_g = sm_p.get(grp) or {}, bg_p.get(grp) or {}, ls_p.get(grp) or {}
        s_p, s_v = _i0(se.get("planned_ids"), _i0(sp_g.get("planned_blank_ids"))), _i0(se.get("verified_ids"))
        b_p, b_v = _i0(be.get("planned_ids"), _i0(bp_g.get("planned_blank_ids"))), _i0(be.get("verified_ids"))
        l_p, l_v = _i0(le.get("planned_ids"), _i0(lp_g.get("planned_ledger_sync_ids"))), _i0(le.get("verified_ids"))
        r_null = _i0((rem_null.get(grp) or {}).get("total_remaining_null_rows"))
        reasons: dict[str, int] = {}
        for rmap in (sp_g.get("by_reason"), bp_g.get("by_reason")):
            if isinstance(rmap, dict):
                for rk, rv in rmap.items():
                    reasons[str(rk)] = reasons.get(str(rk), 0) + _i0(rv)
        tot_p += s_p + b_p + l_p
        tot_v += s_v + b_v + l_v
        tot_mis += sum(_i0(x.get("mismatched_count")) for x in (se, be, le))
        tot_out += sum(_i0(x.get("outside_changed_count")) for x in (se, be, le))
        tot_null += r_null
        tot_ls += l_p
        groups.append({
            "group": grp, "small_planned": s_p, "small_verified": s_v, "big_planned": b_p, "big_verified": b_v,
            "ledger_sync_planned": l_p, "remaining_null": r_null,
            "skipped_inactive": _i0(sp_g.get("skipped_inactive_operator_ids")) + _i0(bp_g.get("skipped_inactive_operator_ids")),
            "by_reason": reasons,
        })
    completed_at = _to_str(raw.get("completed_at")) or _mtime_iso(sp)
    run_date = _to_str(raw.get("run_date")) or completed_at[:10]
    payload = {
        "run_date": run_date, "completed_at": completed_at, "status": _to_str(raw.get("status")) or "completed",
        "weekly_reference_period": _to_str(raw.get("weekly_reference_period")), "ledger_active_keys": _i0(raw.get("ledger_active_keys")),
        "totals": {"planned_ids": tot_p, "verified_ids": tot_v, "mismatched_count": tot_mis, "outside_changed_count": tot_out, "remaining_null_rows": tot_null, "ledger_sync_ids": tot_ls},
        "groups": groups, "details_by_kind": _parse_blank_excel(xlsx_path),
    }
    return payload, {"generated_at": completed_at, "data_as_of": run_date or None, "file_name": sp.name, "file_path": str(sp)}


# --- A2 周五定位 / A3 周一 5 档调价 / A4 大货 20 天日更 ---

def _pick_latest_receipt(folder: Path, pattern: str) -> Path | None:
    if not folder.is_dir():
        return None
    files = [p for p in folder.glob(pattern) if p.is_file() and not p.name.startswith("~$")]
    return max(files, key=lambda p: (_extract_date8(p.name), -len(p.name), p.stat().st_mtime_ns)) if files else None


def _parse_weekly_pos(paths: list[Path], _ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    p = paths[0]
    raw = _read_json_any(p)
    if not isinstance(raw, dict):
        raise ValueError("A2 pos_done 根节点非对象")
    ex = raw.get("execution") or {}
    groups = [
        {
            "group": grp, "selected_4keys": _i0(g.get("selected_4keys")), "accepted_4keys": _i0(g.get("accepted_4keys")),
            "rejected_4keys": _i0(g.get("rejected_4keys")), "expected_orig_ids": _i0(g.get("expected_orig_ids")),
            "verified_orig_ids": _i0(g.get("verified_orig_ids")),
            "plm_hard_locked_ids": _i0(g.get("plm_hard_locked_eliminated_ids", g.get("plm_hard_locked_ids"))),
            "mismatched_count": _i0(g.get("mismatched_count")), "outside_changed_count": _i0(g.get("outside_changed_count")),
        }
        for grp in dict.fromkeys(["集团一部", "集团八部", *ex])
        if isinstance((g := ex.get(grp)), dict)
    ]
    r0, period, completed_at = raw.get("r0_sheet") or {}, _to_str(raw.get("period")) or _extract_date8(p.name), _to_str(raw.get("completed_at")) or _mtime_iso(p)
    dm_sent = r0.get("dm_sent")
    payload = {
        "period": period, "completed_at": completed_at, "groups": groups,
        "r0_sheet": {
            "online_name": _to_str(r0.get("online_name")), "alidocs_url": _to_str(r0.get("alidocs_url")),
            "row_count": _i0(r0.get("row_count")), "dm_sent_count": len(dm_sent) if isinstance(dm_sent, list) else _i0(r0.get("dm_sent_count")),
        },
    }
    return payload, {"generated_at": completed_at, "data_as_of": _date8_to_iso(period) or completed_at[:10], "file_name": p.name, "file_path": str(p)}


def _parse_monday_reprice(paths: list[Path], _ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    p = paths[0]
    raw = _read_json_any(p)
    if not isinstance(raw, dict):
        raise ValueError("A3 reprice_done 根节点非对象")
    batches, tier_totals, total_shops, total_t1 = [], {str(k): 0 for k in range(1, 6)}, 0, 0
    for b in raw.get("submitted_batches") or []:
        if not isinstance(b, dict):
            continue
        t1_raw, tr = b.get("t1_skus"), (b.get("tiers") if isinstance(b.get("tiers"), dict) else {})
        t1_cnt = len(t1_raw) if isinstance(t1_raw, list) else _i0(t1_raw)
        tc = {k: (len(tr[k]) if isinstance(tr.get(k), list) else _i0(tr.get(k))) for k in ("1", "2", "3", "4", "5")}
        for k, v in tc.items():
            tier_totals[k] += v
        cs = _i0(b.get("clean_shop_count"))
        total_shops, total_t1 = total_shops + cs, total_t1 + t1_cnt
        batches.append({
            "bkey": _to_str(b.get("bkey")), "account": _to_str(b.get("account")), "site": _to_str(b.get("site")),
            "country": _to_str(b.get("country")), "strategy_id": _to_str(b.get("strategyId") or b.get("strategy_id")),
            "clean_shop_count": cs, "skipped_occupied_count": _i0(b.get("skipped_occupied_count")),
            "t1_sku_count": t1_cnt, "tier_counts": tc,
        })
    period, completed_at = _to_str(raw.get("period")) or _extract_date8(p.name), _to_str(raw.get("completed_at")) or _mtime_iso(p)
    payload = {
        "period": period, "completed_at": completed_at, "status": _to_str(raw.get("status")) or "completed",
        "clearance_sku_rows": _i0(raw.get("clearance_sku_rows")),
        "online_sheet_url": _to_str((raw.get("notification") or {}).get("online_sheet_url") or raw.get("online_sheet_url")),
        "batch_count": len(batches), "total_shops": total_shops, "total_t1_skus": total_t1,
        "tier_totals": tier_totals, "batches": batches,
    }
    return payload, {"generated_at": completed_at, "data_as_of": _date8_to_iso(period) or completed_at[:10], "file_name": p.name, "file_path": str(p)}


def _discover_big_goods_20d(root: Path) -> tuple[list[Path], Any]:
    rdir = root / "shopee_reprice_big_goods" / "sheet_20d_sync" / "receipts"
    if not rdir.is_dir():
        return [], None
    by_date: dict[str, Path] = {}
    for p in rdir.glob("sync_receipt_*.json"):
        if not p.is_file() or p.name.startswith("~$"):
            continue
        d8 = _extract_date8(p.name) or p.stem
        prev = by_date.get(d8)
        if prev is None or (len(p.name), -p.stat().st_mtime_ns) < (len(prev.name), -prev.stat().st_mtime_ns):
            by_date[d8] = p
    return [by_date[k] for k in sorted(by_date)], None


def _parse_big_goods_20d(paths: list[Path], _ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    def _nv(ds: dict[str, Any], grp_k: str, sub_k: str, flat_k: str) -> Any:
        sub = ds.get(grp_k)
        return sub.get(sub_k) if isinstance(sub, dict) and sub_k in sub else ds.get(flat_k)

    history, latest_raw, lp = [], {}, paths[-1]
    for p in paths:
        raw = _read_json_any(p)
        if not isinstance(raw, dict):
            continue
        w, ds = raw.get("window") or {}, raw.get("diff_summary") or raw.get("diff") or {}
        history.append({
            "date": _date8_to_iso(_extract_date8(p.name)) or _to_str(raw.get("run_at"))[:10],
            "day_index": _to_int(w.get("day_index")),
            "inv_value_after": _ropt(_nv(ds, "inv_value", "after", "inv_value_after"), 2),
            "inv_value_delta": _ropt(_nv(ds, "inv_value", "delta", "inv_value_delta"), 2),
            "zero_inv_count": _i0(ds.get("zero_inv_count")), "gap_gt0_count": _i0(ds.get("gap_gt0_count")),
            "weighted_turnover_plm_after": _ropt(_nv(ds, "weighted_turnover_plm_days", "after", "weighted_turnover_plm_after"), 1),
        })
        if p == lp:
            latest_raw = raw
    w, ds = latest_raw.get("window") or {}, latest_raw.get("diff_summary") or latest_raw.get("diff") or {}
    run_at = _to_str(latest_raw.get("run_at")) or _mtime_iso(lp)
    payload = {
        "status": _to_str(latest_raw.get("status")) or "applied", "run_at": run_at,
        "note_text": _to_str(latest_raw.get("note_text")), "workbook_url": _to_str(latest_raw.get("workbook_url")),
        "window": {"active": bool(w.get("active", False)), "day_index": _to_int(w.get("day_index")), "total_days": _i0(w.get("total_days"), 20), "start_date": _to_str(w.get("start_date")), "end_date": _to_str(w.get("end_date"))},
        "diff": {
            "sku_row_count": _i0(ds.get("sku_row_count")), "zero_inv_count": _i0(ds.get("zero_inv_count")), "gap_gt0_count": _i0(ds.get("gap_gt0_count")),
            **{f"inv_total_{s}": _to_int(_nv(ds, "inv_total", s, f"inv_total_{s}")) for s in ("before", "after", "delta")},
            **{f"inv_value_{s}": _ropt(_nv(ds, "inv_value", s, f"inv_value_{s}"), 2) for s in ("before", "after", "delta")},
            **{f"weighted_turnover_plm_{s}": _ropt(_nv(ds, "weighted_turnover_plm_days", s, f"weighted_turnover_plm_{s}"), 1) for s in ("before", "after")},
            **{f"weighted_turnover_b01_{s}": _ropt(_nv(ds, "weighted_turnover_b01_days", s, f"weighted_turnover_b01_{s}"), 1) for s in ("before", "after")},
        },
        "history": history,
    }
    return payload, {"generated_at": run_at, "data_as_of": _date8_to_iso(_extract_date8(lp.name)) or run_at[:10], "file_name": lp.name, "file_path": str(lp)}


# --- A5 策略注册表 / A6 已发货亏损自动调价日更 ---

def _parse_strategy_registry(paths: list[Path], _ctx: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    p = paths[0]
    raw = _read_json_any(p)
    if isinstance(raw, list):
        seq = raw
    elif isinstance(raw, dict):
        cand = raw.get("items") or raw.get("strategies") or raw.get("records")
        seq = cand if isinstance(cand, list) else [v for v in raw.values() if isinstance(v, dict)]
    else:
        seq = []
    items, ts_cands = [], []
    for it in seq:
        if not isinstance(it, dict):
            continue
        sub_at, off_at = _to_str(it.get("submittedAt") or it.get("submitted_at")), _to_str(it.get("turnedOffAt") or it.get("turned_off_at"))
        ts_cands.extend(t for t in (sub_at, off_at) if t)
        items.append({
            "strategy_id": _to_str(it.get("strategyId") or it.get("strategy_id")), "account": _to_str(it.get("account")),
            "pipeline": _to_str(it.get("pipeline")), "pair_count": _i0(it.get("pairCount", it.get("pair_count"))),
            "submitted_at": sub_at, "turned_off": bool(it.get("turnedOff", it.get("turned_off", False))), "turned_off_at": off_at,
        })
    items.sort(key=lambda x: (x["turned_off"], x["submitted_at"]))
    gen_at = max(ts_cands) if ts_cands else _mtime_iso(p)
    active_cnt = sum(1 for x in items if not x["turned_off"])
    return {"total": len(items), "active_count": active_cnt, "turned_off_count": len(items) - active_cnt, "items": items}, {
        "generated_at": gen_at, "data_as_of": gen_at[:10], "file_name": p.name, "file_path": str(p),
    }


def _discover_shipped_loss(root: Path) -> tuple[list[Path], Any]:
    base = root / "aibp00704_shipped_daily"
    if not base.is_dir():
        return [], None
    runs: list[tuple[str, Path, Path | None]] = []
    for d in sorted(base.iterdir(), key=lambda x: x.name, reverse=True):
        if not d.is_dir() or not _DATE10_RE.match(d.name):
            continue
        ms = [sub / "shipped_run_manifest.json" for sub in d.iterdir() if sub.is_dir() and sub.name.startswith("run_") and (sub / "shipped_run_manifest.json").is_file()]
        if (d / "shipped_run_manifest.json").is_file():
            ms.append(d / "shipped_run_manifest.json")
        if not ms:
            continue
        best_m = max(ms, key=lambda mp: (mp.parent.name, mp.stat().st_mtime_ns))
        xcands = [p for folder in (best_m.parent / "dingtalk_handoff", best_m.parent) if folder.is_dir() for p in folder.glob("01_*.xlsx") if p.is_file() and not p.name.startswith("~$")]
        best_x = max(xcands, key=lambda p: (_extract_date8(p.name), -len(p.name), p.stat().st_mtime_ns)) if xcands else None
        runs.append((d.name, best_m, best_x))
        if len(runs) >= 14:
            break
    return ([p for _, mp, xp in runs for p in ([mp, xp] if xp else [mp])], runs) if runs else ([], None)


def _make_shipped_row_key(rdate: str, shop: str, sku: str) -> str:
    raw = f"shipped_reprice:{rdate}:{shop}:{sku}"
    if len(raw) <= 120:
        return raw
    h = f"{zlib.crc32(raw.encode('utf-8')) & 0xFFFFFFFF:08x}"
    return f"{raw[:111]}:{h}"


def _extract_recalc_not_loss(ec: Any, wm: Any) -> int:
    if isinstance(wm, dict):
        for k in ("recalcNotLossCount", "recalc_not_loss_count", "noRepriceNeededCount"):
            if wm.get(k) is not None:
                return _i0(wm.get(k))
    if isinstance(ec, dict):
        for k, v in ec.items():
            ks = str(k).strip().lower()
            if "不亏" in ks or "无需调价" in ks or ks in {"recalc_not_loss", "not_loss", "no_reprice_needed"}:
                return _i0(v)
    return 0


def _parse_shipped_excel(xp: Path | None, ship_date: str) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    owner_sum, items = [], {"failed": [], "auto_ok": [], "exempt": []}
    if xp is None or not xp.is_file():
        return owner_sum, items
    detail_specs = (
        ("failed", ("2_需人工改价明细",), ("通知对象(负责人)", "销售员", "店铺负责人"), ("问题类型",), ("具体原因",), ("怎么处理(大白话)", "处理建议")),
        ("auto_ok", ("3_已自动达标3%明细",), ("店铺负责人", "销售员"), ("执行方式",), ("结果说明",), ("策略编号",)),
        ("exempt", ("4_规则免涨留档",), ("店铺负责人", "销售员"), ("产品定位或品龄", "店龄口径"), ("免涨原因",), ()),
    )
    wb = openpyxl.load_workbook(xp, read_only=True, data_only=True)
    try:
        for r in _sheet_rows(wb, ("1_按负责人汇总",)):
            own_raw = _to_str(_get_col(r, "通知对象(负责人)", "负责人", contains=("负责人", "通知对象")))
            owner_sum.append({
                "group": _to_str(_get_col(r, "集团")), "supervisor_name": strip_bracket_suffix(_to_str(_get_col(r, "主管"))),
                "owner_raw": own_raw, "owner_name": strip_bracket_suffix(own_raw), "problem_type": _to_str(_get_col(r, "问题类型")),
                "sku_count": _i0(_get_col(r, "需人工改价商品数", contains=("商品数",))),
                "order_cnt": _i0(_get_col(r, "涉及昨日亏损发货单数", contains=("发货单数", "单数"))),
                "recalc_loss_cny": _ropt(_get_col(r, "昨日重算亏损合计_CNY", contains=("亏损合计", "重算亏损")), 2),
            })
        for kind, prefs, own_cols, ptype_cols, reason_cols, howto_cols in detail_specs:
            for r in _sheet_rows(wb, prefs):
                shop, sku = _to_str(_get_col(r, "店铺", "店铺名称")), _to_str(_get_col(r, "本地子SKU", "子SKU", "SKU"))
                own_raw, rdate = _to_str(_get_col(r, *own_cols)), _to_str(_get_col(r, "发货日期")) or ship_date
                items[kind].append({
                    "row_key": _make_shipped_row_key(rdate, shop, sku), "ship_date": rdate, "group": _to_str(_get_col(r, "集团")),
                    "supervisor_name": strip_bracket_suffix(_to_str(_get_col(r, "主管"))),
                    "owner_raw": own_raw, "owner_name": strip_bracket_suffix(own_raw), "salesperson_raw": _to_str(_get_col(r, "销售员")) or own_raw,
                    "shop_name": shop, "sku": sku, "fulfillment": _to_str(_get_col(r, "履约类型")),
                    "order_cnt": _i0(_get_col(r, "昨日发货单数", "发货单数")), "qty": _i0(_get_col(r, "昨日售卖件数", "售卖件数")),
                    "revenue_cny": _ropt(_get_col(r, "总收入_CNY", "总收入"), 2),
                    "orig_profit_cny": _ropt(_get_col(r, "原一次毛利_CNY", "原一次毛利"), 2),
                    "recalc_profit_cny": _ropt(_get_col(r, "重算一毛_CNY", "重算一毛"), 2),
                    "problem_type": _to_str(_get_col(r, *ptype_cols)), "reason_detail": _to_str(_get_col(r, *reason_cols)),
                    "howto": _to_str(_get_col(r, *howto_cols)) if howto_cols else "",
                })
    finally:
        wb.close()
    return owner_sum, items


def _parse_shipped_loss(_paths: list[Path], runs: list[tuple[str, Path, Path | None]]) -> tuple[dict[str, Any], dict[str, Any]]:
    by_date, date_options, latest_completed, latest_manifest = {}, [], "", runs[0][1]
    for dir_date, mp, xp in runs:
        raw = _read_json_any(mp)
        if not isinstance(raw, dict):
            continue
        ship_date = _to_str(raw.get("shipDate") or raw.get("ship_date")) or dir_date
        completed_at = _to_str(raw.get("completedAt") or raw.get("completed_at")) or _mtime_iso(mp)
        if not latest_completed:
            latest_completed, latest_manifest = completed_at, mp
        zt, wm, ec = raw.get("zhutingSummary") or raw.get("zhuting_summary") or {}, raw.get("workbookManifest") or raw.get("workbook_manifest") or {}, raw.get("evalCounts") or raw.get("eval_counts") or {}
        owner_sum, items = _parse_shipped_excel(xp, ship_date)
        date_options.append(ship_date)
        by_date[ship_date] = {
            "ship_date": ship_date, "completed_at": completed_at,
            "total_combinations": _i0(raw.get("totalCombinations", raw.get("total_combinations"))),
            "eval_counts": {str(k): _i0(v) for k, v in ec.items()} if isinstance(ec, dict) else {},
            "zhuting_summary": {
                **{sk: _i0(zt.get(ck, zt.get(sk))) for sk, ck in (("candidates", "candidates"), ("lt3pct", "lt3pct"), ("ge3pct_already_ok", "ge3pctAlreadyOk"), ("submitted_pairs", "submittedPairs"), ("rejected_markdown_tasks", "rejectedMarkdownTasks"), ("reused_from_unshipped", "reusedFromSameDayUnshipped"))},
                "outcomes": {str(k): _i0(v) for k, v in (zt.get("outcomes") or {}).items()} if isinstance(zt.get("outcomes"), dict) else {},
            },
            "workbook_summary": {
                **{sk: _i0(wm.get(ck, wm.get(sk))) for sk, ck in (("failed_manual_count", "failedManualCount"), ("succeeded_total_count", "succeededTotalCount"), ("auto_raised_count", "autoRaisedTo3PctCount"), ("already_ge3_count", "alreadyGe3PctSkipCount"), ("exempt_loss_count", "exemptLossCount"), ("dedup_unshipped_count", "dedupUnshippedDispatchedCount"))},
                "recalc_not_loss_count": _extract_recalc_not_loss(ec, wm),
            },
            "owner_summary": owner_sum, "items": items,
        }
    latest_date = date_options[0] if date_options else ""
    return {"date_options": date_options, "latest_date": latest_date, "by_date": by_date}, {
        "generated_at": latest_completed or _mtime_iso(latest_manifest), "data_as_of": latest_date or None,
        "file_name": latest_manifest.name, "file_path": str(latest_manifest),
    }


# --- 公共访问入口与刷新 ---

def get_daily_blank_snapshot(*, cfg: Settings | None = None, force: bool = False) -> dict[str, Any]:
    empty = lambda: {"run_date": "", "completed_at": "", "status": "missing", "weekly_reference_period": "", "ledger_active_keys": 0, "totals": {"planned_ids": 0, "verified_ids": 0, "mismatched_count": 0, "outside_changed_count": 0, "remaining_null_rows": 0, "ledger_sync_ids": 0}, "groups": [], "details_by_kind": {"backfill": [], "ledger_sync": [], "skipped": []}}
    return _load_source("daily_blank", _discover_daily_blank, _parse_daily_blank, empty, cfg=cfg, force=force)


def get_weekly_positioning_snapshot(*, cfg: Settings | None = None, force: bool = False) -> dict[str, Any]:
    disc = lambda r: ([p], None) if (p := _pick_latest_receipt(r / "v2_weekly_runtime" / "weekly_receipts", "pos_done_*.json")) else ([], None)
    empty = lambda: {"period": "", "completed_at": "", "groups": [], "r0_sheet": {"online_name": "", "alidocs_url": "", "row_count": 0, "dm_sent_count": 0}}
    return _load_source("weekly_positioning", disc, _parse_weekly_pos, empty, cfg=cfg, force=force)


def get_monday_reprice_snapshot(*, cfg: Settings | None = None, force: bool = False) -> dict[str, Any]:
    disc = lambda r: ([p], None) if (p := _pick_latest_receipt(r / "v2_weekly_runtime" / "weekly_receipts", "reprice_done_*.json")) else ([], None)
    empty = lambda: {"period": "", "completed_at": "", "status": "missing", "clearance_sku_rows": 0, "online_sheet_url": "", "batch_count": 0, "total_shops": 0, "total_t1_skus": 0, "tier_totals": {"1": 0, "2": 0, "3": 0, "4": 0, "5": 0}, "batches": []}
    return _load_source("monday_reprice", disc, _parse_monday_reprice, empty, cfg=cfg, force=force)


def get_big_goods_20d_snapshot(*, cfg: Settings | None = None, force: bool = False) -> dict[str, Any]:
    empty = lambda: {"status": "missing", "run_at": "", "note_text": "", "workbook_url": "", "window": {"active": False, "day_index": None, "total_days": 20, "start_date": "", "end_date": ""}, "diff": {"sku_row_count": 0, "zero_inv_count": 0, "gap_gt0_count": 0, "inv_total_before": None, "inv_total_after": None, "inv_total_delta": None, "inv_value_before": None, "inv_value_after": None, "inv_value_delta": None, "weighted_turnover_plm_before": None, "weighted_turnover_plm_after": None, "weighted_turnover_b01_before": None, "weighted_turnover_b01_after": None}, "history": []}
    snap = _load_source("big_goods_20d", _discover_big_goods_20d, _parse_big_goods_20d, empty, cfg=cfg, force=force)
    # 仅规范化已核验的旧版行动单，兼容历史回执及磁盘缓存。新工作簿沿用上游地址。
    url = snap["payload"].get("workbook_url") or ""
    entry = os.getenv("ACTION_LEGACY_ENTRY_ID", "SYN_ACTION_ENTRY")
    if url.startswith(f"https://alidocs.dingtalk.com/spreadsheetv2/{entry}/edit?"):
        qs = parse_qs(urlsplit(url).query)
        if qs.get("docKey") == [os.getenv("ACTION_LEGACY_DOC_ID", "SYN_ACTION_DOC")] and qs.get("dentryKey") == [entry]:
            link = "https://alidocs.dingtalk.com/i/nodes/" + os.getenv("ACTION_NODE_ID", "SYN_ACTION_NODE")
            return {**snap, "payload": {**snap["payload"], "workbook_url": link}}
    return snap


def get_strategy_registry_snapshot(*, cfg: Settings | None = None, force: bool = False) -> dict[str, Any]:
    disc = lambda r: ([p], None) if (p := r / "aibp00704_active_strategies_registry.json").is_file() else ([], None)
    empty = lambda: {"total": 0, "active_count": 0, "turned_off_count": 0, "items": []}
    return _load_source("strategy_registry", disc, _parse_strategy_registry, empty, cfg=cfg, force=force)


def get_shipped_loss_snapshot(*, cfg: Settings | None = None, force: bool = False) -> dict[str, Any]:
    empty = lambda: {"date_options": [], "latest_date": "", "by_date": {}}
    return _load_source("shipped_loss_daily", _discover_shipped_loss, _parse_shipped_loss, empty, cfg=cfg, force=force)


def select_shipped_date(snap: dict[str, Any], ship_date: str | None = None) -> dict[str, Any] | None:
    by_date = (snap.get("payload") or {}).get("by_date") or {}
    if not by_date:
        return None
    if ship_date and ship_date in by_date:
        return by_date[ship_date]
    return by_date.get((snap.get("payload") or {}).get("latest_date") or "") or next(iter(by_date.values()), None)


def refresh_automation_hub_snapshots(*, cfg: Settings | None = None) -> dict[str, str]:
    clear_hub_memory_cache()
    getters = {
        "daily_blank": get_daily_blank_snapshot, "weekly_positioning": get_weekly_positioning_snapshot,
        "monday_reprice": get_monday_reprice_snapshot, "big_goods_20d": get_big_goods_20d_snapshot,
        "strategy_registry": get_strategy_registry_snapshot, "shipped_loss_daily": get_shipped_loss_snapshot,
    }
    return {k: fn(cfg=cfg, force=True)["source_meta"]["status"] for k, fn in getters.items()}
