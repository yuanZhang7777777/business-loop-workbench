"""M10 自动化定时任务运行日志只读查看与历史运行回执聚合（§5.32）。

安全边界：
1. 仅支持静态白名单任务键（JOB_LOG_SPECS），严禁接收客户端任意文件路径；
2. 路径解析完全依赖 config.load_settings()，绝不硬编码任何磁盘绝对路径；
3. 日志尾部最多读取末尾 256 KiB 并截断至 [10, 300] 行，防止大日志占内存；
4. 所有行强制执行凭据脱敏；非系统管理员响应绝不返回 file_path，且遮蔽绝对路径前缀。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT, Settings, load_settings
from .real_data_ingestor import (
    _compute_age_hours,
    _date8_to_iso,
    _extract_date8,
    _mtime_iso,
    _parse_bj_datetime,
    _sanitize_public_message,
    _to_int,
    _to_str,
)

logger = logging.getLogger(__name__)

MAX_TAIL_BYTES = 256 * 1024
MIN_TAIL_LINES = 10
MAX_TAIL_LINES = 300
DEFAULT_TAIL_LINES = 120
MAX_RUN_HISTORY = 10

_DATE10_RE = re.compile(r"^(20\d{2}-\d{2}-\d{2})$")
_DATE10_SEARCH_RE = re.compile(r"(20\d{2}-\d{2}-\d{2})")

# 凭据强脱敏正则（对所有角色生效，含 admin）
_DSN_SECRET_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(?:postgres(?:ql)?|mysql|mariadb|redis|rediss|mongodb|amqp|amqps|mssql)"
    r"(?:\+[A-Za-z0-9._-]+)?://[^\s\"<>]+",
)
_HTTP_AUTH_URL_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9_])(https?://)([^\s\"<>/@]+:[^\s\"<>/@]+@)",
)
_BEARER_RE = re.compile(
    r"(?i)\b(Bearer\s+)[^\s,;\"'\]})]+",
)
_AUTH_HEADER_QUOTED_RE = re.compile(
    r"(?i)(['\"]?(?:authorization|x-acs-dingtalk-access-token|x-api-key|api-key)['\"]?\s*[:=]\s*)(['\"])(?!<REDACTED>)(.*?)\2",
)
_AUTH_HEADER_UNQUOTED_RE = re.compile(
    r"(?i)(['\"]?(?:authorization|x-acs-dingtalk-access-token|x-api-key|api-key)['\"]?\s*[:=]\s*)(?!['\"]|<REDACTED>)(?:(?:Bearer|Basic|Token|Digest|ApiKey)\s+)?([^\r\n,;\]})'\"]+)",
)
_KV_SECRET_KEYS = (
    r"(?:dingtalk_app_secret|dingtalk_app_key|app_?secret|client_?secret|"
    r"access_?token|refresh_?token|id_?token|auth_?token|session_?token|api_?key|api_?secret|"
    r"pg_?password|db_?password|password|passwd|pwd|secret_?key|private_?key|secret|token)"
)
_KV_SECRET_QUOTED_RE = re.compile(
    rf"(?i)(['\"]?{_KV_SECRET_KEYS}\b['\"]?\s*[:=]\s*)(['\"])(?!<REDACTED>)(.*?)\2",
)
_KV_SECRET_UNQUOTED_RE = re.compile(
    rf"(?i)(['\"]?{_KV_SECRET_KEYS}\b['\"]?\s*[:=]\s*)(?!['\"]|<REDACTED>)([^'\"\s,;\]}})&]+)",
)

# 非管理员路径前缀脱敏正则（先精确替换已知根目录，再用通用正则兜底，不硬编码特定机器路径）
_WIN_ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/](?:[^'\"\r\n,;）)\]:<>*?|]+[\\/])+",
)
_POSIX_ABS_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_:/])/(?:[A-Za-z0-9._-]+/)+(?:[A-Za-z0-9._-]+/?)?",
)
_POSIX_ROOT_TWO_SEG_RE = re.compile(
    r"(?<![A-Za-z0-9_:/])/(?:home|opt|var|tmp|etc|srv|usr|mnt|data|Users|root|app|workspace|projects|backup|run)/[^\s'\"`，,；;）)\]\r\n]*",
)


@dataclass(frozen=True)
class JobLogSpec:
    job_key: str
    code: str
    label: str
    log: str
    source: str  # "hermes_logs" | "workbench_logs"
    stale_after_hours: int = 30
    alt_log: str = ""


JOB_LOG_SPECS: dict[str, JobLogSpec] = {
    "daily_blank_backfill": JobLogSpec(
        job_key="daily_blank_backfill",
        code="A1",
        label="产品定位 · 每日补空与台账同步",
        log="v2_daily_blank_backfill_cron.log",
        source="hermes_logs",
        stale_after_hours=30,
    ),
    "weekly_positioning": JobLogSpec(
        job_key="weekly_positioning",
        code="A2",
        label="产品定位 · 每周五全公司 V2 定位修改",
        log="v2_weekly_scheduler_cron.log",
        source="hermes_logs",
        stale_after_hours=192,
    ),
    "monday_reprice": JobLogSpec(
        job_key="monday_reprice",
        code="A3",
        label="每周一 Shopee 5 档拉单清仓 & T1 提价",
        log="v2_weekly_scheduler_cron.log",
        alt_log="reprice_effect_tracking_cron.log",
        source="hermes_logs",
        stale_after_hours=192,
    ),
    "big_goods_20d_sync": JobLogSpec(
        job_key="big_goods_20d_sync",
        code="A4",
        label="大货清仓 · 20 天行动单日更与去化追踪",
        log="big_goods_20d_sheet_sync_cron.log",
        source="hermes_logs",
        stale_after_hours=30,
    ),
    "unshipped_twice_daily": JobLogSpec(
        job_key="unshipped_twice_daily",
        code="A5",
        label="未发货亏损与缺货两班自动化",
        log="aibp00704_unshipped_cron.log",
        source="hermes_logs",
        stale_after_hours=14,
    ),
    "shipped_loss_daily": JobLogSpec(
        job_key="shipped_loss_daily",
        code="A6",
        label="已发货亏损订单自动调价日更",
        log="aibp00704_shipped_cron.log",
        source="hermes_logs",
        stale_after_hours=30,
    ),
    "sku_panel": JobLogSpec(
        job_key="sku_panel",
        code="P1",
        label="全量货盘极速趋势（SCWP 快照）",
        log="sku_country_panel_web_cron.log",
        source="hermes_logs",
        stale_after_hours=30,
    ),
    "workbench_sync": JobLogSpec(
        job_key="workbench_sync",
        code="S0",
        label="工作台每日数仓抽数与对账同步",
        log="daily_sync.log",
        source="workbench_logs",
        stale_after_hours=30,
    ),
    "dingtalk_dispatch": JobLogSpec(
        job_key="dingtalk_dispatch",
        code="D0",
        label="工作台钉钉提醒外发器",
        log="dingtalk_dispatch.log",
        source="workbench_logs",
        stale_after_hours=30,
    ),
}


def _build_known_roots(cfg: Settings | None) -> tuple[str, ...]:
    """收集已知本机/服务器根目录（按长度降序）供非管理员精确脱敏。"""
    s = cfg or load_settings()
    candidates: list[str] = [
        str(PROJECT_ROOT),
        str(s.hermes_projects_root),
        str(s.hermes_automation_root),
        str(s.workbench_logs_dir),
        str(s.sku_panel_web_data_dir),
        str(s.sku_panel_web_assets_dir),
    ]
    if s.hermes_logs_dir is not None:
        candidates.append(str(s.hermes_logs_dir))
    forms: set[str] = set()
    for raw in candidates:
        clean = (raw or "").strip().rstrip("/\\")
        if len(clean) < 3:
            continue
        forms.add(clean)
        forms.add(clean.replace("\\", "/"))
        forms.add(clean.replace("/", "\\"))
    return tuple(sorted(forms, key=len, reverse=True))


def _redact_posix_match(m: re.Match[str]) -> str:
    raw = m.group(0)
    if raw.startswith(("/api/", "/v1.0/")):
        return raw
    parts = [p for p in raw.split("/") if p]
    if len(parts) >= 3 and "." in parts[-1] and not raw.endswith("/"):
        return f"<path>/{parts[-1]}"
    return "<path>"


def sanitize_log_line(
    line: str,
    *,
    redact_paths: bool = False,
    known_roots: tuple[str, ...] = (),
) -> str:
    """对单行日志执行凭据脱敏；非管理员模式下同时屏蔽服务器绝对目录前缀（B2/M4）。"""
    s = line
    s = _DSN_SECRET_RE.sub("<REDACTED>", s)
    s = _HTTP_AUTH_URL_RE.sub(r"\1<REDACTED>@", s)
    s = _AUTH_HEADER_QUOTED_RE.sub(r"\1\2<REDACTED>\2", s)
    s = _AUTH_HEADER_UNQUOTED_RE.sub(r"\1<REDACTED>", s)
    s = _BEARER_RE.sub(r"\1<REDACTED>", s)
    s = _KV_SECRET_QUOTED_RE.sub(r"\1\2<REDACTED>\2", s)
    s = _KV_SECRET_UNQUOTED_RE.sub(r"\1<REDACTED>", s)
    if redact_paths:
        for root in known_roots:
            if root in s:
                s = s.replace(root, "<path>")
        s = _WIN_ABS_PATH_RE.sub("<path>/", s)
        s = _POSIX_ROOT_TWO_SEG_RE.sub(_redact_posix_match, s)
        s = _POSIX_ABS_PATH_RE.sub(_redact_posix_match, s)
    return s


def _resolve_log_dir(spec: JobLogSpec, cfg: Settings) -> Path:
    if spec.source == "workbench_logs":
        return cfg.workbench_logs_dir
    if cfg.hermes_logs_dir is not None:
        return cfg.hermes_logs_dir
    return Path(cfg.hermes_projects_root) / "logs"


def _resolve_auto_root(cfg: Settings) -> Path:
    if cfg.hermes_automation_root.is_dir():
        return cfg.hermes_automation_root
    fb = Path(cfg.hermes_projects_root) / "output"
    return fb if fb.is_dir() else cfg.hermes_automation_root


def _resolve_sku_panel_data_dir(cfg: Settings) -> Path:
    if (cfg.sku_panel_web_data_dir / "meta.json").is_file():
        return cfg.sku_panel_web_data_dir
    fb = Path(cfg.hermes_projects_root) / "sku_country_panel_web" / "public" / "data"
    return fb if (fb / "meta.json").is_file() else cfg.sku_panel_web_data_dir


def _safe_child_file(base_dir: Path, filename: str) -> Path:
    if not filename or "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
        raise ValueError("非法的日志文件名")
    base_resolved = base_dir.resolve()
    cand = (base_resolved / filename).resolve()
    if not cand.is_relative_to(base_resolved):
        raise ValueError("日志路径越界")
    return cand


def _select_log_path(spec: JobLogSpec, cfg: Settings) -> tuple[Path, str]:
    log_dir = _resolve_log_dir(spec, cfg)
    primary = _safe_child_file(log_dir, spec.log)
    if primary.is_file():
        return primary, spec.log
    if spec.alt_log:
        alt = _safe_child_file(log_dir, spec.alt_log)
        if alt.is_file():
            return alt, spec.alt_log
    return primary, spec.log


def _read_tail_lines(path: Path, tail_lines: int) -> tuple[list[str], int, bool]:
    """最多只读文件末尾 256 KiB 并截取最后 tail_lines 行。"""
    st = path.stat()
    file_size = int(st.st_size)
    if file_size <= 0:
        return [], 0, False

    truncated_by_bytes = file_size > MAX_TAIL_BYTES
    with path.open("rb") as fh:
        if truncated_by_bytes:
            fh.seek(file_size - MAX_TAIL_BYTES)
            raw_bytes = fh.read(MAX_TAIL_BYTES)
        else:
            raw_bytes = fh.read()

    if truncated_by_bytes:
        # N2: 优先跳到首个换行后；若窗口内无有效换行，丢弃开头至多 3 个残缺 UTF-8 续字节
        nl_pos = raw_bytes.find(b"\n")
        if nl_pos >= 0 and nl_pos + 1 < len(raw_bytes):
            raw_bytes = raw_bytes[nl_pos + 1 :]
        else:
            drop = 0
            while drop < 3 and drop < len(raw_bytes) and 0x80 <= raw_bytes[drop] <= 0xBF:
                drop += 1
            if drop:
                raw_bytes = raw_bytes[drop:]

    text = raw_bytes.decode("utf-8", errors="replace")

    all_lines = text.splitlines()
    truncated_by_lines = len(all_lines) > tail_lines
    selected = all_lines[-tail_lines:] if truncated_by_lines else all_lines
    return selected, file_size, (truncated_by_bytes or truncated_by_lines)


def _read_json_dict(path: Path) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8-sig")
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            idx = text.find("{")
            if idx < 0:
                return None
            obj, _ = json.JSONDecoder().raw_decode(text[idx:])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _i0(val: Any, default: int = 0) -> int:
    v = _to_int(val)
    return default if v is None else v


def _sort_key_history(item: dict[str, Any]) -> tuple[float, str, str]:
    dt = _parse_bj_datetime(item.get("ran_at"))
    ts = dt.timestamp() if dt is not None else 0.0
    return (ts, str(item.get("biz_date") or ""), str(item.get("run_id") or ""))


def _history_daily_blank(auto_root: Path) -> list[dict[str, Any]]:
    runs_dir = auto_root / "v2_daily_blank_runtime" / "runs"
    if not runs_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for sp in runs_dir.glob("*_apply/summary.json"):
        if not sp.is_file():
            continue
        raw = _read_json_dict(sp)
        if raw is None:
            continue
        run_id = sp.parent.name
        ran_at = _to_str(raw.get("completed_at")) or _mtime_iso(sp)
        biz_date = _to_str(raw.get("run_date")) or _date8_to_iso(_extract_date8(run_id)) or ran_at[:10]
        status = _to_str(raw.get("status")) or "completed"
        ex = raw.get("execution") or {}
        tot_p = tot_v = tot_mis = 0
        if isinstance(ex, dict):
            for bucket in ex.values():
                if isinstance(bucket, dict):
                    for grp_val in bucket.values():
                        if isinstance(grp_val, dict):
                            tot_p += _i0(grp_val.get("planned_ids"))
                            tot_v += _i0(grp_val.get("verified_ids"))
                            tot_mis += _i0(grp_val.get("mismatched_count"))
        rem = raw.get("remaining_null_audit") or {}
        tot_null = (
            sum(_i0(v.get("total_remaining_null_rows")) for v in rem.values() if isinstance(v, dict))
            if isinstance(rem, dict)
            else 0
        )
        out.append({
            "run_id": run_id,
            "biz_date": biz_date,
            "ran_at": ran_at,
            "status": status,
            "summary": f"核验补空 {tot_v}/{tot_p} · 误差 {tot_mis} · 剩余空值 {tot_null}",
        })
    return out


def _history_weekly_positioning(auto_root: Path) -> list[dict[str, Any]]:
    rdir = auto_root / "v2_weekly_runtime" / "weekly_receipts"
    if not rdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in rdir.glob("pos_done_*.json"):
        if not p.is_file() or p.name.startswith("~$"):
            continue
        raw = _read_json_dict(p)
        if raw is None:
            continue
        period = _to_str(raw.get("period")) or _extract_date8(p.name)
        ran_at = _to_str(raw.get("completed_at")) or _mtime_iso(p)
        biz_date = _date8_to_iso(period) or ran_at[:10]
        ex = raw.get("execution") or {}
        exp = ver = mis = 0
        if isinstance(ex, dict):
            for grp in ex.values():
                if isinstance(grp, dict):
                    exp += _i0(grp.get("expected_orig_ids"))
                    ver += _i0(grp.get("verified_orig_ids"))
                    mis += _i0(grp.get("mismatched_count"))
        out.append({
            "run_id": p.stem,
            "biz_date": biz_date,
            "ran_at": ran_at,
            "status": _to_str(raw.get("status")) or "completed",
            "summary": f"周期 {period or biz_date} · 核验 {ver}/{exp} · {mis} 误差",
        })
    return out


def _history_monday_reprice(auto_root: Path) -> list[dict[str, Any]]:
    rdir = auto_root / "v2_weekly_runtime" / "weekly_receipts"
    if not rdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in rdir.glob("reprice_done_*.json"):
        if not p.is_file() or p.name.startswith("~$"):
            continue
        raw = _read_json_dict(p)
        if raw is None:
            continue
        period = _to_str(raw.get("period")) or _extract_date8(p.name)
        ran_at = _to_str(raw.get("completed_at")) or _mtime_iso(p)
        biz_date = _date8_to_iso(period) or ran_at[:10]
        batches = raw.get("submitted_batches") if isinstance(raw.get("submitted_batches"), list) else []
        shops = sum(_i0(b.get("clean_shop_count")) for b in batches if isinstance(b, dict))
        clearance_rows = _i0(raw.get("clearance_sku_rows"))
        out.append({
            "run_id": p.stem,
            "biz_date": biz_date,
            "ran_at": ran_at,
            "status": _to_str(raw.get("status")) or "completed",
            "summary": f"{len(batches)} 站点批次 · {shops} 店 · 清仓 {clearance_rows} 行",
        })
    return out


def _history_big_goods_20d(auto_root: Path) -> list[dict[str, Any]]:
    rdir = auto_root / "shopee_reprice_big_goods" / "sheet_20d_sync" / "receipts"
    if not rdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in rdir.glob("sync_receipt_*.json"):
        if not p.is_file() or p.name.startswith("~$"):
            continue
        raw = _read_json_dict(p)
        if raw is None:
            continue
        ran_at = _to_str(raw.get("run_at")) or _mtime_iso(p)
        biz_date = _date8_to_iso(_extract_date8(p.name)) or ran_at[:10]
        w = raw.get("window") if isinstance(raw.get("window"), dict) else {}
        ds = raw.get("diff_summary") or raw.get("diff") or {}
        if not isinstance(ds, dict):
            ds = {}
        day_idx = _to_int(w.get("day_index"))
        total_days = _i0(w.get("total_days"), 20)
        sku_rows = _i0(ds.get("sku_row_count"))
        zero_cnt = _i0(ds.get("zero_inv_count"))
        day_txt = f"第 {day_idx}/{total_days} 天" if day_idx is not None else "日更"
        out.append({
            "run_id": p.stem,
            "biz_date": biz_date,
            "ran_at": ran_at,
            "status": _to_str(raw.get("status")) or "applied",
            "summary": f"{day_txt} · {sku_rows} 行 · 已清零 {zero_cnt}",
        })
    return out


def _walk_manifests(root: Path, filename: str, max_depth: int = 3) -> list[Path]:
    found: list[Path] = []
    if not root.is_dir():
        return found

    def _walk(cur: Path, depth: int) -> None:
        cand = cur / filename
        if cand.is_file():
            found.append(cand)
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


def _history_unshipped(cfg: Settings, auto_root: Path) -> list[dict[str, Any]]:
    manifests = _walk_manifests(cfg.unshipped_delivery_root, "shift_run_manifest.json", max_depth=3)
    if not manifests:
        fb = auto_root / "aibp00704_unshipped_daily"
        if fb.is_dir():
            manifests = _walk_manifests(fb, "shift_run_manifest.json", max_depth=3)
    out: list[dict[str, Any]] = []
    for mf in manifests:
        raw = _read_json_dict(mf)
        if raw is None:
            continue
        ran_at = (
            _to_str(raw.get("completedAt") or raw.get("completed_at") or raw.get("generatedAt") or raw.get("generated_at"))
            or _mtime_iso(mf)
        )
        run_day = _to_str(raw.get("runDay") or raw.get("run_day"))
        if not run_day:
            m = _DATE10_SEARCH_RE.search(mf.parent.name) or _DATE10_SEARCH_RE.search(mf.parent.parent.name)
            run_day = m.group(1) if m else ran_at[:10]
        shift = _to_str(raw.get("shift")) or mf.parent.name
        run_id = f"{run_day}_{shift}" if run_day and shift and not shift.startswith(run_day) else mf.parent.name
        status = _to_str(raw.get("status")) or ("completed" if raw.get("apply", True) else "dry_run")
        total_orders = _i0(raw.get("totalOrders", raw.get("total_orders")))
        handoff = raw.get("handoffManifest") if isinstance(raw.get("handoffManifest"), dict) else {}
        void_cnt = _i0(handoff.get("voidCandidateCount"))
        exc_cnt = _i0(handoff.get("exceptionOrderCount"))
        out.append({
            "run_id": run_id,
            "biz_date": run_day,
            "ran_at": ran_at,
            "status": status,
            "summary": f"{shift} · 总单 {total_orders} · 重亏 {void_cnt} · 异常 {exc_cnt}",
        })
    return out


def _history_shipped_loss(auto_root: Path) -> list[dict[str, Any]]:
    base = auto_root / "aibp00704_shipped_daily"
    if not base.is_dir():
        return []
    manifests: list[Path] = []
    for mp in base.glob("*/*/shipped_run_manifest.json"):
        if mp.is_file():
            manifests.append(mp)
    for mp in base.glob("*/shipped_run_manifest.json"):
        if mp.is_file():
            manifests.append(mp)
    out: list[dict[str, Any]] = []
    for mp in manifests:
        raw = _read_json_dict(mp)
        if raw is None:
            continue
        parent_name = mp.parent.name
        grand_name = mp.parent.parent.name
        if _DATE10_RE.match(grand_name):
            run_id = f"{grand_name}/{parent_name}"
            fallback_date = grand_name
        else:
            run_id = parent_name
            fallback_date = parent_name if _DATE10_RE.match(parent_name) else ""
        ran_at = _to_str(raw.get("completedAt") or raw.get("completed_at")) or _mtime_iso(mp)
        biz_date = _to_str(raw.get("shipDate") or raw.get("ship_date")) or fallback_date or ran_at[:10]
        wm = raw.get("workbookManifest") or raw.get("workbook_manifest") or {}
        if not isinstance(wm, dict):
            wm = {}
        combos = _i0(raw.get("totalCombinations", raw.get("total_combinations")))
        succ = _i0(wm.get("succeededTotalCount", wm.get("succeeded_total_count")))
        failed = _i0(wm.get("failedManualCount", wm.get("failed_manual_count")))
        out.append({
            "run_id": run_id,
            "biz_date": biz_date,
            "ran_at": ran_at,
            "status": _to_str(raw.get("status")) or "completed",
            "summary": f"组合 {combos} · 自动达标 {succ} · 需人工 {failed}",
        })
    return out


def _history_sku_panel(cfg: Settings) -> list[dict[str, Any]]:
    data_dir = _resolve_sku_panel_data_dir(cfg)
    mp = data_dir / "meta.json"
    if not mp.is_file():
        return []
    raw = _read_json_dict(mp)
    if raw is None:
        return []
    ran_at = (
        _to_str(raw.get("generatedAt") or raw.get("generated_at") or raw.get("builtAt") or raw.get("built_at"))
        or _mtime_iso(mp)
    )
    biz_date = (
        _to_str(raw.get("dataDate") or raw.get("asOfDate") or raw.get("latestDate") or raw.get("bizDate"))
        or ran_at[:10]
    )
    files_obj = raw.get("files") if isinstance(raw.get("files"), dict) else {}
    core_hash = _to_str(files_obj.get("coreHash") or raw.get("version"))
    run_id = f"scwp_{core_hash[:12]}" if core_hash else "scwp_meta"
    stats = raw.get("stats") if isinstance(raw.get("stats"), dict) else {}
    row_cnt = _to_int(raw.get("rowCount") or raw.get("totalRows") or stats.get("rowCount"))
    summary = f"SCWP 快照 · {row_cnt} 行" if row_cnt is not None else "SCWP 快照已就绪"
    return [{
        "run_id": run_id,
        "biz_date": biz_date,
        "ran_at": ran_at,
        "status": "completed",
        "summary": summary,
    }]


def collect_run_history(job_key: str, *, cfg: Settings | None = None) -> list[dict[str, Any]]:
    """聚合指定任务最近最多 10 次历史运行回执（单文件损坏非致命跳过）。"""
    s = cfg or load_settings()
    auto_root = _resolve_auto_root(s)
    items: list[dict[str, Any]] = []
    try:
        if job_key == "daily_blank_backfill":
            items = _history_daily_blank(auto_root)
        elif job_key == "weekly_positioning":
            items = _history_weekly_positioning(auto_root)
        elif job_key == "monday_reprice":
            items = _history_monday_reprice(auto_root)
        elif job_key == "big_goods_20d_sync":
            items = _history_big_goods_20d(auto_root)
        elif job_key == "unshipped_twice_daily":
            items = _history_unshipped(s, auto_root)
        elif job_key == "shipped_loss_daily":
            items = _history_shipped_loss(auto_root)
        elif job_key == "sku_panel":
            items = _history_sku_panel(s)
    except Exception as exc:
        logger.warning("聚合任务 %s 历史运行回执失败: %s", job_key, exc)
        return []
    items.sort(key=_sort_key_history, reverse=True)
    return items[:MAX_RUN_HISTORY]


def get_job_logs(
    job_key: str,
    *,
    tail_lines: int = DEFAULT_TAIL_LINES,
    include_path: bool = False,
    cfg: Settings | None = None,
) -> dict[str, Any]:
    """读取白名单定时任务的日志尾部（强脱敏）并附带历史运行回执。"""
    spec = JOB_LOG_SPECS.get(job_key)
    if spec is None:
        raise KeyError(f"Unknown job_key: {job_key}")

    s = cfg or load_settings()
    clamped_lines = max(MIN_TAIL_LINES, min(MAX_TAIL_LINES, int(tail_lines)))
    known_roots = () if include_path else _build_known_roots(s)
    run_history = collect_run_history(job_key, cfg=s)
    if not include_path and run_history:
        run_history = [
            {
                **item,
                "run_id": sanitize_log_line(str(item.get("run_id") or ""), redact_paths=True, known_roots=known_roots),
                "status": sanitize_log_line(str(item.get("status") or ""), redact_paths=True, known_roots=known_roots),
                "summary": sanitize_log_line(str(item.get("summary") or ""), redact_paths=True, known_roots=known_roots),
            }
            for item in run_history
        ]

    log_path, log_file_name = _select_log_path(spec, s)
    stale_limit = s.sku_panel_stale_hours if spec.job_key == "sku_panel" else spec.stale_after_hours

    if not log_path.is_file():
        resp: dict[str, Any] = {
            "job_key": spec.job_key,
            "code": spec.code,
            "label": spec.label,
            "status": "missing",
            "log_file_name": log_file_name,
            "updated_at": None,
            "file_size_bytes": 0,
            "line_count": 0,
            "truncated": False,
            "lines": [],
            "run_history": run_history,
            "message": "日志文件暂未生成或不可达",
        }
        if include_path:
            resp["file_path"] = str(log_path)
        return resp

    try:
        raw_lines, file_size, truncated = _read_tail_lines(log_path, clamped_lines)
        updated_at = _mtime_iso(log_path)
    except OSError as exc:
        logger.warning("读取任务日志失败 %s: %s", spec.job_key, exc)
        err_resp: dict[str, Any] = {
            "job_key": spec.job_key,
            "code": spec.code,
            "label": spec.label,
            "status": "error",
            "log_file_name": log_file_name,
            "updated_at": None,
            "file_size_bytes": 0,
            "line_count": 0,
            "truncated": False,
            "lines": [],
            "run_history": run_history,
            "message": _sanitize_public_message(f"日志文件读取失败（{type(exc).__name__}）"),
        }
        if include_path:
            err_resp["file_path"] = str(log_path)
        return err_resp

    sanitized_lines = [
        sanitize_log_line(ln, redact_paths=not include_path, known_roots=known_roots)
        for ln in raw_lines
    ]
    age_hours = _compute_age_hours(updated_at)
    if age_hours is not None and age_hours > stale_limit:
        status = "stale"
        message = f"日志已超过 {stale_limit} 小时未更新（最近更新于 {age_hours:.1f} 小时前）"
    else:
        status = "fresh"
        message = ""

    result: dict[str, Any] = {
        "job_key": spec.job_key,
        "code": spec.code,
        "label": spec.label,
        "status": status,
        "log_file_name": log_file_name,
        "updated_at": updated_at,
        "file_size_bytes": file_size,
        "line_count": len(sanitized_lines),
        "truncated": truncated,
        "lines": sanitized_lines,
        "run_history": run_history,
        "message": message if include_path else _sanitize_public_message(message),
    }
    if include_path:
        result["file_path"] = str(log_path)
    return result
