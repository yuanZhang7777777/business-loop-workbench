"""M8 热插拔微应用插件服务：全量货盘极速趋势 (sku-country-panel-web)。

运行时通过 load_settings() 读取路径与开关（零硬编码路径），提供静态资源白名单代理、
基于 resolve_data_scope(db, user) 的服务端三层 SCWP 真权限裁剪、有界 LRU 缓存与非管理员零路径脱敏。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, load_settings
from ..models import User, UserAlias
from ..scope import DataScope, resolve_data_scope
from .real_data_ingestor import _compute_age_hours, _sanitize_public_message
from .scwp_slicer import ScopedScwpBundle, parse_scwp, slice_scwp_dataset
from .singleflight import SingleFlight

logger = logging.getLogger(__name__)

PLUGIN_ID = "sku_country_panel"
EMBED_URL = "/api/plugins/sku-panel/app/index.html"

ALLOWED_ASSETS: dict[str, str] = {
    "index.html": "text/html; charset=utf-8",
    "styles.css": "text/css; charset=utf-8",
    "ai-diagnosis.js": "application/javascript; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "binary-loader.js": "application/javascript; charset=utf-8",
    "filter-engine.js": "application/javascript; charset=utf-8",
    "chart-svg.js": "application/javascript; charset=utf-8",
    "xlsx-writer.js": "application/javascript; charset=utf-8",
}

_FILE_PATTERN = r"(?:(?:core|trend|finance)\.[A-Za-z0-9_-]+\.bin|(?:online|diagnosis)\.[A-Za-z0-9_-]+\.json)\Z"
DATA_BIN_PATH_RE = re.compile("^data/" + _FILE_PATTERN)
_SAFE_BIN_NAME_RE = re.compile("^" + _FILE_PATTERN)
_TRAILING_BRACKET_RE = re.compile(r"[（(][^）)]*[）)]$")


@dataclass(frozen=True)
class _BaseMetaSnapshot:
    data_dir: Path; meta_path: Path; mtime_ns: int; size: int
    core_hash: str; trend_hash: str; finance_hash: str
    core_name: str; trend_name: str; finance_name: str
    meta: dict[str, Any]
    generation: int

    @property
    def version(self):
        return (str(self.data_dir.resolve()), self.mtime_ns, self.size,
                self.core_hash, self.trend_hash, self.finance_hash, self.generation)


@dataclass(frozen=True)
class _ParsedBaseData:
    core_hash: str; core_parsed: dict[str, Any]
    trend_parsed: dict[str, Any] | None; fin_parsed: dict[str, Any] | None
    seller_norm_by_code: tuple[str, ...]; sup_norm_by_code: tuple[str, ...]


_CACHE_LOCK = threading.Lock()
_FLIGHTS = SingleFlight()
_BUILD_SLOTS = threading.BoundedSemaphore(2)
_GENERATION = 0
_META_CACHE: dict[str, _BaseMetaSnapshot] = {}
_PARSED_CACHE: OrderedDict[tuple, _ParsedBaseData] = OrderedDict()
_SLICE_CACHE: OrderedDict[tuple, ScopedScwpBundle] = OrderedDict()
_MAX_PARSED_CACHE = 2


def clean_person_name(raw: str) -> str:
    """统一清洗人名末尾括号后缀，例如 '运营甲(Shopee)' -> '运营甲'。"""
    s = (raw or "").strip()
    while s:
        nxt = _TRAILING_BRACKET_RE.sub("", s).strip()
        if nxt == s:
            break
        s = nxt
    return s


def clear_sku_panel_cache() -> int:
    """清空元信息缓存、已解析基线二进制与 SCWP 裁剪 LRU 缓存，返回清空的裁剪条目数。"""
    global _GENERATION
    with _CACHE_LOCK:
        _GENERATION += 1
        cleared = len(_SLICE_CACHE)
        _META_CACHE.clear()
        _PARSED_CACHE.clear()
        _SLICE_CACHE.clear()
        return cleared


def get_sku_panel_cache_stats() -> dict[str, int]:
    with _CACHE_LOCK:
        return {
            "meta_entries": len(_META_CACHE),
            "parsed_entries": len(_PARSED_CACHE),
            "slice_entries": len(_SLICE_CACHE),
        }


def _resolve_assets_dir(cfg: Settings) -> Path:
    if (cfg.sku_panel_web_assets_dir / "index.html").is_file():
        return cfg.sku_panel_web_assets_dir
    fb = Path(cfg.hermes_projects_root) / "sku_country_panel_web" / "web"
    return fb if (fb / "index.html").is_file() else cfg.sku_panel_web_assets_dir


def _resolve_data_dir(cfg: Settings) -> Path:
    if (cfg.sku_panel_web_data_dir / "meta.json").is_file():
        return cfg.sku_panel_web_data_dir
    fb = Path(cfg.hermes_projects_root) / "sku_country_panel_web" / "public" / "data"
    if (fb / "meta.json").is_file():
        return fb
    if cfg.sku_panel_web_data_dir.is_dir():
        return cfg.sku_panel_web_data_dir
    return fb if fb.is_dir() else cfg.sku_panel_web_data_dir


def _safe_disk_file(base_dir: Path, filename: str) -> Path | None:
    if not filename or "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
        return None
    try:
        root_resolved = base_dir.resolve()
        candidate = (root_resolved / filename).resolve()
    except OSError:
        return None
    return candidate if candidate.is_relative_to(root_resolved) else None


def _extract_bin_name(files_obj: dict[str, Any], kind: str) -> tuple[str, str]:
    rel = str(files_obj.get(kind) or "").strip()
    h = str(files_obj.get(f"{kind}Hash") or "").strip()
    if not rel:
        return "", ""
    name = Path(rel).name
    if not _SAFE_BIN_NAME_RE.match(name) or not name.startswith(kind + "."):
        raise ValueError(f"Invalid {kind} binary filename in meta.json")
    if not h:
        parts = name.split(".")
        h = parts[1] if len(parts) == 3 else ""
    return name, h


def _read_disk_bytes(raw_path: Path, *, accept_gzip: bool) -> tuple[bytes, bool]:
    gz_path = Path(str(raw_path) + ".gz")
    if accept_gzip and gz_path.is_file():
        return gz_path.read_bytes(), True
    if raw_path.is_file():
        return raw_path.read_bytes(), False
    if gz_path.is_file():
        return gzip.decompress(gz_path.read_bytes()), False
    raise FileNotFoundError(raw_path.name)


def _read_raw_binary(data_dir: Path, filename: str) -> bytes:
    path = _safe_disk_file(data_dir, filename)
    if path is None:
        raise FileNotFoundError(filename)
    return _read_disk_bytes(path, accept_gzip=False)[0]


def _load_base_meta(data_dir: Path) -> _BaseMetaSnapshot | None:
    meta_path = data_dir / "meta.json"
    if not meta_path.is_file():
        return None
    st = meta_path.stat()
    dir_key = str(data_dir.resolve())
    with _CACHE_LOCK:
        generation = _GENERATION
    return _FLIGHTS.run(("meta", dir_key, st.st_mtime_ns, st.st_size, generation),
                        lambda: _read_base_meta(data_dir, meta_path, st, dir_key, generation))


def _read_base_meta(data_dir, meta_path, st, dir_key, generation):
    with _CACHE_LOCK:
        cached = _META_CACHE.get(dir_key)
        if cached is not None and cached.mtime_ns == st.st_mtime_ns and cached.size == st.st_size:
            return cached

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if not isinstance(meta, dict) or not isinstance(meta.get("files"), dict):
        raise ValueError("meta.json 缺少有效的 files 结构")

    files_obj = meta["files"]
    core_name, core_hash = _extract_bin_name(files_obj, "core")
    trend_name, trend_hash = _extract_bin_name(files_obj, "trend")
    finance_name, finance_hash = _extract_bin_name(files_obj, "finance")
    for kind in ("online", "diagnosis"):
        _extract_bin_name(files_obj, kind)
    if not core_name or not core_hash:
        raise ValueError("meta.json 缺少 core 二进制声明")

    snap = _BaseMetaSnapshot(
        data_dir=data_dir, meta_path=meta_path, mtime_ns=st.st_mtime_ns, size=st.st_size,
        core_hash=core_hash, trend_hash=trend_hash, finance_hash=finance_hash,
        core_name=core_name, trend_name=trend_name, finance_name=finance_name, meta=meta, generation=generation,
    )
    with _CACHE_LOCK:
        if generation != _GENERATION:
            return snap
        prev = _META_CACHE.get(dir_key)
        _META_CACHE[dir_key] = snap
        if prev is not None:
            for k in [k for k in _PARSED_CACHE if k[0] == dir_key]:
                _PARSED_CACHE.pop(k, None)
            for k in [k for k in _SLICE_CACHE if k[0] == dir_key]:
                _SLICE_CACHE.pop(k, None)
    return snap


def _load_parsed_base(base: _BaseMetaSnapshot) -> _ParsedBaseData:
    cache_key = base.version
    return _FLIGHTS.run(("parsed", cache_key), lambda: _parse_base(base, cache_key))


def _parse_base(base: _BaseMetaSnapshot, cache_key: tuple) -> _ParsedBaseData:
    with _CACHE_LOCK:
        cached = _PARSED_CACHE.get(cache_key)
        if cached is not None:
            _PARSED_CACHE.move_to_end(cache_key)
            return cached

    core_parsed = parse_scwp(_read_raw_binary(base.data_dir, base.core_name))
    trend_parsed = parse_scwp(_read_raw_binary(base.data_dir, base.trend_name)) if base.trend_name else None
    fin_parsed = parse_scwp(_read_raw_binary(base.data_dir, base.finance_name)) if base.finance_name else None
    dicts = base.meta.get("dicts") or {}
    parsed = _ParsedBaseData(
        core_hash=base.core_hash, core_parsed=core_parsed, trend_parsed=trend_parsed, fin_parsed=fin_parsed,
        seller_norm_by_code=tuple(clean_person_name(s).lower() for s in (dicts.get("seller") or [])),
        sup_norm_by_code=tuple(clean_person_name(s).lower() for s in (dicts.get("supervisor") or [])),
    )
    with _CACHE_LOCK:
        if _META_CACHE.get(cache_key[0]) is not base:
            return parsed
        _PARSED_CACHE[cache_key] = parsed
        _PARSED_CACHE.move_to_end(cache_key)
        while len(_PARSED_CACHE) > _MAX_PARSED_CACHE:
            _PARSED_CACHE.popitem(last=False)
    return parsed


def _collect_allowed_names(db: Session, scope: DataScope) -> set[str]:
    names: set[str] = set()
    for dn in scope.display_names or ():
        if cleaned := clean_person_name(dn):
            names.add(cleaned.lower())
    if scope.user_ids:
        stmt = select(UserAlias.alias).where(UserAlias.is_active.is_(True), UserAlias.user_id.in_(scope.user_ids))
        for alias in db.scalars(stmt):
            raw = (alias or "").strip()
            if raw:
                names.add(raw.lower())
                if cleaned := clean_person_name(raw):
                    names.add(cleaned.lower())
    return names


def _compute_keep_indices(parsed: _ParsedBaseData, scope_level: str, allowed_names: set[str]) -> list[int]:
    if not allowed_names:
        return []
    sections = parsed.core_parsed["sections"]
    row_count = int(parsed.core_parsed["header"]["rowCount"])
    seller_col = sections["seller"]
    seller_hit = [bool(n and n in allowed_names) for n in parsed.seller_norm_by_code]
    s_len = len(seller_hit)

    if scope_level == "team":
        sup_col = sections["supervisor"]
        sup_hit = [bool(n and n in allowed_names) for n in parsed.sup_norm_by_code]
        u_len = len(sup_hit)
        return [
            i for i in range(row_count)
            if (seller_col[i] < s_len and seller_hit[seller_col[i]])
            or (sup_col[i] < u_len and sup_hit[sup_col[i]])
        ]
    # scope_level == "self": strictly match seller ONLY, never match supervisor
    return [i for i in range(row_count) if seller_col[i] < s_len and seller_hit[seller_col[i]]]


# 与上游诊断规则 v3 保持一致。多标签行的 action 只能代表其中一个标签。
_DIAGNOSIS_RULES = {
    "no_online_high_stock": (95, "有库存无在线链接", "立即核查下架原因并补刊登"),
    "no_online_restricted": (92, "受限品无在线链接", "暂停上架，转合规核查并评估线下处置"),
    "deadstock_risk": (90, "高库龄滞销死库风险", "评估死库计提风险，安排促销或清仓"),
    "margin_bleed": (85, "持续负毛利失血", "复核定价与履约费用，评估提价止损"),
    "stockout_soon": (70, "热卖快断货", "确认在途补货时间，必要时控制销售节奏"),
    "sales_drop": (65, "销量明显滑坡", "排查主图、价格和活动变化"),
    "high_ad_ratio": (60, "营销费率过高", "排查低效广告计划，调整预算"),
}


def _scoped_json(kind: str, source: dict, keep: list[int], latest_values) -> bytes:
    original = source["rows"]
    rows = {str(new): original[str(old)] for new, old in enumerate(keep) if str(old) in original}
    fields = ("schemaVersion", "latestDay", "sourceDates") if kind == "online" else (
        "schemaVersion", "latestDay", "mode", "generatedAt"
    )
    result = {k: source[k] for k in fields if k in source}
    result.update(rowCount=len(keep), rows=rows)
    if kind == "online":
        result["matchedRows"] = len(rows)
    else:
        severity = Counter(row["sev"] for row in rows.values())
        counts, amounts = Counter(), Counter()
        rules = _DIAGNOSIS_RULES.copy()
        labels = {x["tag"]: x["label"] for x in source["summary"].get("topTags", [])}
        priority = {tag: i for i, tag in enumerate(labels)}
        risk = 0
        for idx, row in rows.items():
            value = latest_values[keep[int(idx)]]
            cents = int((Decimal(str(max(0, value))) * 100).to_integral_value(rounding=ROUND_HALF_UP))
            risk += cents
            for tag in row["tags"]:
                counts[tag] += 1
                amounts[tag] += cents
                if tag not in rules:
                    # 新标签只取可见行的建议，沿用上游标签顺序。
                    rank = priority.get(tag, len(priority) + len(counts))
                    rules[tag] = (-rank, labels.get(tag, tag), row.get("action"))
        ranked = sorted(counts, key=lambda tag: (-rules[tag][0], -amounts[tag]))
        top = [{"tag": tag, "label": rules[tag][1], "count": counts[tag], "valueCny": amounts[tag] / 100}
               for tag in ranked]
        actions = list(dict.fromkeys(rules[tag][2] for tag in ranked if rules[tag][2]))[:3]
        result["summary"] = {
            "totalRows": len(keep), "healthyCount": len(keep) - len(rows),
            **{f"{key}Count": severity[key] for key in ("critical", "warn", "info")},
            "atRiskValueCny": risk / 100, "topTags": top, "topActions": actions,
        }
        result["narrative"] = {
            "title": f"{source['latestDay']} 货盘每日 AI 诊断摘要",
            "highlights": [f"{x['label']} {x['count']:,} 行，涉及 ¥{x['valueCny']:,.2f}" for x in top[:3]]
                          or ["当前可见范围未触发风险规则"],
            "priorityFocus": actions[0] if actions else "继续跟踪库存与销量变化",
        }
    return json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()


def _attach_json(base: _BaseMetaSnapshot, bundle: ScopedScwpBundle, keep: list[int], parsed: _ParsedBaseData) -> ScopedScwpBundle:
    parts = {}
    files = bundle.meta["files"]
    for kind in ("online", "diagnosis"):
        name, _ = _extract_bin_name(base.meta["files"], kind)
        if not name:
            continue
        source = json.loads(_read_raw_binary(base.data_dir, name))
        if source["rowCount"] != parsed.core_parsed["header"]["rowCount"] or source["latestDay"] != base.meta["latestDay"]:
            raise ValueError("附加分片与货盘行索引不匹配")
        raw = _scoped_json(kind, source, keep, parsed.core_parsed["sections"]["latestVal"])
        digest = hashlib.sha256(raw).hexdigest()[:12]
        files[kind], files[kind + "Hash"] = f"data/{kind}.{digest}.json", digest
        parts[kind] = (raw, gzip.compress(raw, compresslevel=6, mtime=0))
    if not parts:
        return bundle
    meta = json.dumps(bundle.meta, ensure_ascii=False, separators=(",", ":")).encode()
    return replace(bundle, meta_raw=meta, meta_gz=gzip.compress(meta, mtime=0), json_parts=parts)


def _get_or_build_scoped_bundle(
    db: Session, scope: DataScope, base: _BaseMetaSnapshot, cfg: Settings
) -> ScopedScwpBundle:
    allowed_names = _collect_allowed_names(db, scope)
    cache_key = (*base.version, scope.level, frozenset(scope.user_ids or ()), frozenset(allowed_names))
    max_entries = max(1, cfg.sku_panel_slice_cache_max)
    return _FLIGHTS.run(("slice", cache_key),
                        lambda: _build_bundle(base, scope.level, allowed_names, cache_key, max_entries))


def _build_bundle(base: _BaseMetaSnapshot, level: str, allowed_names: set[str],
                  cache_key: tuple, max_entries: int) -> ScopedScwpBundle:
    with _CACHE_LOCK:
        cached = _SLICE_CACHE.get(cache_key)
        if cached is not None:
            _SLICE_CACHE.move_to_end(cache_key)
            return cached

    # 仅不同权限的冷构建占用名额，同键等待者和热读不排队。
    with _BUILD_SLOTS:
        parsed = _load_parsed_base(base)
        keep_indices = _compute_keep_indices(parsed, level, allowed_names)
        bundle = slice_scwp_dataset(base.meta, parsed.core_parsed, parsed.trend_parsed, parsed.fin_parsed, keep_indices)
        bundle = _attach_json(base, bundle, keep_indices, parsed)
    with _CACHE_LOCK:
        if _META_CACHE.get(cache_key[0]) is not base:
            return bundle
        _SLICE_CACHE[cache_key] = bundle
        _SLICE_CACHE.move_to_end(cache_key)
        while len(_SLICE_CACHE) > max_entries:
            _SLICE_CACHE.popitem(last=False)
    return bundle


def _build_diagnostics(assets_dir: Path, data_dir: Path, cfg: Settings) -> dict[str, Any]:
    stats = get_sku_panel_cache_stats()
    return {
        "assets_dir": str(assets_dir), "data_dir": str(data_dir), "meta_file": str(data_dir / "meta.json"),
        "slice_cache_entries": stats["slice_entries"], "slice_cache_max": cfg.sku_panel_slice_cache_max,
    }


def _degraded_status(
    enabled: bool, status: str, message: str, scope: DataScope, cfg: Settings,
    include_paths: bool, assets_dir: Path, data_dir: Path,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "plugin_id": PLUGIN_ID, "enabled": enabled, "status": status,
        "message": _sanitize_public_message(message), "embed_url": EMBED_URL,
        "latest_day": "", "generated_at": None, "age_hours": None,
        "stale_after_hours": cfg.sku_panel_stale_hours, "has_finance": False,
        "schema_version": 0, "finance_schema_version": 0,
        "total_rows_unscoped": 0, "visible_rows": 0, "scope_mode": "server_scwp_slice",
        "data_scope": scope.to_dict(), "groups": {}, "summary": {},
    }
    if include_paths:
        payload["diagnostics"] = _build_diagnostics(assets_dir, data_dir, cfg)
    return payload


def get_sku_panel_status(
    db: Session, user: User, *, include_paths: bool = False, cfg: Settings | None = None
) -> dict[str, Any]:
    """返回当前登录人视角下「全量货盘极速趋势」插件状态、新鲜度与裁剪后行数（零 500 优雅降级）。"""
    s = cfg or load_settings()
    scope = resolve_data_scope(db, user)
    assets_dir, data_dir = _resolve_assets_dir(s), _resolve_data_dir(s)
    degrade = lambda en, st, msg: _degraded_status(en, st, msg, scope, s, include_paths, assets_dir, data_dir)

    if not s.sku_panel_plugin_enabled:
        return degrade(False, "disabled", "全量货盘极速趋势插件已禁用")
    if not (assets_dir / "index.html").is_file():
        return degrade(True, "missing", "插件前端静态资源目录未就绪（缺少 index.html）")
    try:
        base = _load_base_meta(data_dir)
    except Exception as exc:
        logger.warning("读取 sku-panel meta.json 失败: %s", exc)
        return degrade(True, "error", f"货盘快照元数据解析异常（{type(exc).__name__}）")
    if base is None:
        return degrade(True, "missing", "尚未发现全量货盘二进制快照（meta.json 缺失）")

    core_path = _safe_disk_file(base.data_dir, base.core_name)
    core_gz = Path(str(core_path) + ".gz") if core_path else None
    if core_path is None or (not core_path.is_file() and (core_gz is None or not core_gz.is_file())):
        return degrade(True, "missing", "货盘核心二进制分片文件缺失")

    base_meta = base.meta
    total_unscoped = int(base_meta.get("rowCount") or 0)
    if scope.level == "all":
        visible_meta, visible_rows = base_meta, total_unscoped
    else:
        try:
            scoped = _get_or_build_scoped_bundle(db, scope, base, s)
            visible_meta, visible_rows = scoped.meta, scoped.row_count
        except Exception as exc:
            logger.warning("裁剪 sku-panel SCWP 失败: %s", exc)
            return degrade(True, "error", f"货盘快照权限裁剪异常（{type(exc).__name__}）")

    generated_at = base_meta.get("generatedAt")
    age_hours = _compute_age_hours(str(generated_at) if generated_at else None)
    status, msg = "fresh", ""
    if age_hours is not None and age_hours > s.sku_panel_stale_hours:
        status = "stale"
        msg = f"货盘快照已过期（{age_hours:.1f} 小时前生成，阈值 {s.sku_panel_stale_hours} 小时）"

    payload: dict[str, Any] = {
        "plugin_id": PLUGIN_ID, "enabled": True, "status": status,
        "message": _sanitize_public_message(msg), "embed_url": EMBED_URL,
        "latest_day": str(base_meta.get("latestDay") or ""), "generated_at": generated_at,
        "age_hours": age_hours, "stale_after_hours": s.sku_panel_stale_hours,
        "has_finance": bool((base_meta.get("files") or {}).get("finance")),
        "schema_version": int(base_meta.get("schemaVersion") or 0),
        "finance_schema_version": int(base_meta.get("financeSchemaVersion") or 0),
        "total_rows_unscoped": total_unscoped, "visible_rows": visible_rows,
        "scope_mode": "server_scwp_slice", "data_scope": scope.to_dict(),
        "groups": visible_meta.get("groups") or {}, "summary": visible_meta.get("summary") or {},
    }
    if include_paths:
        payload["diagnostics"] = _build_diagnostics(assets_dir, data_dir, s)
    return payload


def serve_sku_panel_asset(asset_name: str, *, cfg: Settings | None = None) -> tuple[bytes, str]:
    """严格白名单返回静态前端资源（index.html / styles.css / 5 个 JS 模块）。"""
    s = cfg or load_settings()
    media_type = ALLOWED_ASSETS.get(asset_name)
    if media_type is None:
        raise HTTPException(status_code=404, detail="Not Found")
    target = _safe_disk_file(_resolve_assets_dir(s), asset_name)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail="插件静态资源不存在")
    return target.read_bytes(), media_type


def serve_sku_panel_data(
    db: Session, user: User, asset_path: str, *, accept_gzip: bool = False, cfg: Settings | None = None
) -> tuple[bytes, str, bool, str]:
    """三层真权限分发 data/meta.json 与 data/{core|trend|finance}.<hash>.bin。"""
    s = cfg or load_settings()
    try:
        base = _load_base_meta(_resolve_data_dir(s))
    except Exception as exc:
        logger.warning("读取 sku-panel meta.json 失败: %s", exc)
        raise HTTPException(status_code=503, detail="货盘快照元数据解析异常") from exc
    if base is None:
        raise HTTPException(status_code=404, detail="货盘快照数据尚未就绪")

    scope = resolve_data_scope(db, user)
    is_meta = asset_path == "data/meta.json"
    bin_match = None if is_meta else DATA_BIN_PATH_RE.match(asset_path)
    if not is_meta and bin_match is None:
        raise HTTPException(status_code=404, detail="Not Found")

    if scope.level == "all":
        if is_meta:
            try:
                raw, is_gz = _read_disk_bytes(base.meta_path, accept_gzip=accept_gzip)
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail="meta.json 缺失") from exc
            return raw, "application/json; charset=utf-8", is_gz, "private, no-cache"

        kind, req_hash = asset_path[5:].split(".")[:2]
        expected_name, expected_hash = _extract_bin_name(base.meta["files"], kind)
        target = _safe_disk_file(base.data_dir, expected_name) if (expected_name and req_hash == expected_hash) else None
        if target is None:
            raise HTTPException(status_code=404, detail="请求的货盘数据分片不存在或已更新")
        try:
            raw, is_gz = _read_disk_bytes(target, accept_gzip=accept_gzip)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="货盘数据分片缺失") from exc
        if asset_path.endswith(".json"):
            return raw, "application/json; charset=utf-8", is_gz, "private, no-store"
        return raw, "application/octet-stream", is_gz, "private, max-age=300"

    try:
        scoped = _get_or_build_scoped_bundle(db, scope, base, s)
    except Exception as exc:
        logger.warning("构建裁剪 SCWP 失败: %s", exc)
        raise HTTPException(status_code=503, detail="货盘快照权限裁剪失败") from exc

    if is_meta:
        return (scoped.meta_gz if accept_gzip else scoped.meta_raw), "application/json; charset=utf-8", accept_gzip, "private, no-cache"

    kind, req_hash = asset_path[5:].split(".")[:2]
    if asset_path.endswith(".json"):
        if scoped.meta["files"].get(kind) != asset_path:
            raise HTTPException(status_code=404, detail="请求的数据分片不存在或已更新")
        raw, gz = scoped.json_parts[kind]
        return (gz if accept_gzip else raw), "application/json; charset=utf-8", accept_gzip, "private, no-store"
    expected_hash, raw_bytes, gz_bytes = {
        "core": (scoped.core_hash, scoped.core_raw, scoped.core_gz),
        "trend": (scoped.trend_hash, scoped.trend_raw, scoped.trend_gz),
        "finance": (scoped.finance_hash, scoped.finance_raw, scoped.finance_gz),
    }[kind]
    if not expected_hash or req_hash != expected_hash:
        raise HTTPException(status_code=404, detail="请求的货盘数据分片不存在或已更新")
    return (gz_bytes if accept_gzip else raw_bytes), "application/octet-stream", accept_gzip, "private, max-age=300"
