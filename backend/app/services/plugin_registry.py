"""M8 统一热插拔插件注册中心（§5.28）。

统一汇总：
  1. embedded_app（微应用视图插件）：sku_country_panel（全量货盘极速趋势）
  2. data_receipt（无头定时回执插件）：复用 A1–A6（hermes_automation_hub / automation_hub）

严格保证非系统管理员（user.role != 'admin'）零服务器文件路径泄漏，且任意单源缺失或禁用时均优雅降级返回 200。
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings, load_settings
from ..models import User
from ..time_utils import bj_now
from .real_data_ingestor import _sanitize_public_message
from .sku_panel_plugin import EMBED_URL, PLUGIN_ID, get_sku_panel_status

logger = logging.getLogger(__name__)

_PAGE_TO_HASH: dict[str, str] = {
    "pallet.panel_trend": "#/pallet/panel-trend",
    "pallet.repricing": "#/pallet/repricing",
    "loss.unshipped": "#/loss/unshipped",
    "loss.shipped": "#/loss/shipped",
}

_JOB_UPSTREAM_REPO: dict[str, str] = {
    "A1": "auto-product-positioning",
    "A2": "auto-product-positioning",
    "A3": "auto-product-positioning",
    "A4": "auto-product-positioning",
    "A5": "自动调价",
    "A6": "自动调价",
}

_JOB_SUPPORTS_DISPATCH: frozenset[str] = frozenset({"A4", "A5", "A6"})


def _build_sku_panel_headline(st: dict[str, Any]) -> str:
    status = st.get("status", "missing")
    if status == "disabled":
        return "插件已通过配置热拔出禁用"
    if status in {"missing", "error"}:
        return str(st.get("message") or "快照数据未就绪")

    visible_rows = int(st.get("visible_rows") or 0)
    total_rows = int(st.get("total_rows_unscoped") or 0)
    groups = list((st.get("groups") or {}).keys())
    grp_txt = "/".join(groups) if groups else "当前视角无匹配集团"
    fin_txt = "F01 五率就绪" if st.get("has_finance") else "经营四指标就绪"
    if visible_rows == total_rows:
        row_txt = f"覆盖 {total_rows:,} 行"
    else:
        row_txt = f"可见 {visible_rows:,}/{total_rows:,} 行"
    return f"{row_txt} · {grp_txt} · {fin_txt}"


def _build_sku_panel_entry(
    db: Session,
    user: User,
    *,
    include_diagnostics: bool,
    cfg: Settings,
) -> dict[str, Any]:
    st = get_sku_panel_status(db, user, include_paths=include_diagnostics, cfg=cfg)
    entry: dict[str, Any] = {
        "id": PLUGIN_ID,
        "code": "P1",
        "kind": "embedded_app",
        "name": "全量货盘极速趋势",
        "description": "集团一部+八部+魏凤霞 30天经营四指标与 F01 财务五率极速多条件筛选",
        "upstream_repo": "sku-country-panel-web",
        "mount_page": "pallet.panel_trend",
        "route_hash": _PAGE_TO_HASH["pallet.panel_trend"],
        "embed_url": EMBED_URL,
        "enabled": bool(st["enabled"]),
        "status": str(st["status"]),
        "latest_day": str(st.get("latest_day") or ""),
        "generated_at": st.get("generated_at"),
        "age_hours": st.get("age_hours"),
        "stale_after_hours": st.get("stale_after_hours"),
        "headline": _sanitize_public_message(_build_sku_panel_headline(st)),
        "supports_dispatch": True,
        "scope_mode": "server_scwp_slice",
        "visible_rows": int(st.get("visible_rows") or 0),
        "total_rows_unscoped": int(st.get("total_rows_unscoped") or 0),
        "has_finance": bool(st.get("has_finance")),
        "message": _sanitize_public_message(str(st.get("message") or "")),
    }
    if include_diagnostics and "diagnostics" in st:
        entry["diagnostics"] = st["diagnostics"]
    return entry


def _build_data_receipt_entries(
    user: User,
    *,
    include_diagnostics: bool,
    cfg: Settings,
) -> list[dict[str, Any]]:
    from ..routers.automation_hub import get_automation_cron_hub

    try:
        hub = get_automation_cron_hub(user=user)
    except Exception as exc:
        logger.warning("汇总 A1-A6 定时回执插件失败: %s", exc)
        return []

    entries: list[dict[str, Any]] = []
    enabled = bool(cfg.real_snapshot_enabled)
    for job in hub.get("jobs") or []:
        code = str(job.get("code") or "")
        target_page = str(job.get("target_page") or "")
        raw_status = str(job.get("status") or "missing")
        status = raw_status if enabled else "disabled"
        schedule = str(job.get("schedule") or "")
        headline = _sanitize_public_message(str(job.get("headline") or ""))
        msg = "" if status == "fresh" else ("实盘回执同步已禁用" if not enabled else headline)
        entry: dict[str, Any] = {
            "id": str(job.get("key") or code.lower()),
            "code": code,
            "kind": "data_receipt",
            "name": str(job.get("name") or ""),
            "description": f"{schedule} · Hermes 只读回执同步" if schedule else "Hermes 只读回执同步",
            "upstream_repo": _JOB_UPSTREAM_REPO.get(code, "hermes"),
            "mount_page": target_page,
            "route_hash": _PAGE_TO_HASH.get(target_page, "#/admin"),
            "embed_url": "",
            "enabled": enabled,
            "status": status,
            "latest_day": str(job.get("biz_date") or ""),
            "generated_at": job.get("last_run_at"),
            "age_hours": job.get("age_hours"),
            "stale_after_hours": job.get("stale_after_hours"),
            "headline": headline,
            "supports_dispatch": code in _JOB_SUPPORTS_DISPATCH,
            "scope_mode": "row_level_rbac",
            "schedule": schedule,
            "category": str(job.get("category") or ""),
            "file_name": str(job.get("file_name") or ""),
            "link_url": str(job.get("link_url") or ""),
            "metrics": job.get("metrics") or [],
            "message": _sanitize_public_message(msg),
        }
        if include_diagnostics and job.get("file_path"):
            entry["diagnostics"] = {"file_path": str(job["file_path"])}
        entries.append(entry)
    return entries


def get_plugin_registry(
    db: Session,
    user: User,
    *,
    include_diagnostics: bool = False,
    cfg: Settings | None = None,
) -> dict[str, Any]:
    """返回统一插件注册中心全景（embedded_app + data_receipt）与健康统计摘要。"""
    s = cfg or load_settings()
    allow_diag = bool(include_diagnostics and user.role == "admin")

    plugins: list[dict[str, Any]] = [
        _build_sku_panel_entry(db, user, include_diagnostics=allow_diag, cfg=s),
        *_build_data_receipt_entries(user, include_diagnostics=allow_diag, cfg=s),
    ]

    summary = {
        "total": len(plugins),
        "embedded_apps": sum(1 for p in plugins if p["kind"] == "embedded_app"),
        "data_receipts": sum(1 for p in plugins if p["kind"] == "data_receipt"),
        "enabled": sum(1 for p in plugins if p["enabled"]),
        "fresh": sum(1 for p in plugins if p["status"] == "fresh"),
        "degraded": sum(1 for p in plugins if p["status"] in {"stale", "missing", "error"}),
    }

    return {
        "generated_at": bj_now().replace(microsecond=0).isoformat(),
        "summary": summary,
        "plugins": plugins,
    }
