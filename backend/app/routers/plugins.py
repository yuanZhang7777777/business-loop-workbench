"""M8 热插拔插件网关与注册中心路由（§5.28–§5.30）。

提供：
  - GET  /api/plugins/registry                     统一插件注册中心（embedded_app + data_receipt）
  - GET  /api/plugins/sku-panel/status             当前用户视角插件状态、新鲜度与裁剪行数
  - POST /api/plugins/sku-panel/refresh            管理层/管理员强制清空缓存并重扫快照（写审计）
  - GET  /api/plugins/sku-panel/app/{asset_path}   同源鉴权代理：白名单静态资产 + SCWP 三层真权限裁剪数据分片
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import load_settings
from ..database import get_db
from ..models import User
from ..security import get_current_user, require_manager_or_admin
from ..services.plugin_registry import get_plugin_registry
from ..services.sku_panel_plugin import (
    ALLOWED_ASSETS,
    DATA_BIN_PATH_RE,
    clear_sku_panel_cache,
    get_sku_panel_status,
    serve_sku_panel_asset,
    serve_sku_panel_data,
)

router = APIRouter(prefix="/api/plugins", tags=["plugins"])


@router.get("/registry")
def get_plugins_registry(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """统一插件注册中心（§5.28）：汇总 embedded_app 与 A1–A6 data_receipt，非管理员零路径泄漏。"""
    return get_plugin_registry(db, user, include_diagnostics=(user.role == "admin"))


@router.get("/sku-panel/status")
def get_sku_panel_plugin_status(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前登录人视角下「全量货盘极速趋势」插件状态、新鲜度与服务端裁剪行数（§5.29）。"""
    return get_sku_panel_status(db, user, include_paths=(user.role == "admin"))


@router.post("/sku-panel/refresh")
def refresh_sku_panel_plugin(
    user: User = Depends(require_manager_or_admin),
    db: Session = Depends(get_db),
):
    """清空 SCWP 裁剪缓存与元信息缓存并重新扫描磁盘快照，写审计 plugin_sku_panel_refresh（§5.29）。"""
    cleared = clear_sku_panel_cache()
    st = get_sku_panel_status(db, user, include_paths=(user.role == "admin"))
    write_audit(
        db,
        user,
        "plugin_sku_panel_refresh",
        "plugin",
        "sku_country_panel",
        {
            "status": st["status"],
            "latest_day": st["latest_day"],
            "total_rows_unscoped": st["total_rows_unscoped"],
            "cleared_cache_entries": cleared,
        },
    )
    db.commit()
    return {
        **st,
        "ok": True,
        "cleared_cache_entries": cleared,
    }


@router.get("/sku-panel/app/{asset_path:path}")
def serve_sku_panel_app(
    asset_path: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """同源鉴权代理：严格静态白名单 + 服务端 SCWP 三层真权限裁剪（§5.30）。"""
    cfg = load_settings()
    if not cfg.sku_panel_plugin_enabled:
        raise HTTPException(
            status_code=503,
            detail="全量货盘极速趋势插件已通过配置禁用，请联系管理员启用后访问",
        )

    if (
        not asset_path
        or asset_path.startswith("/")
        or ".." in asset_path
        or "\\" in asset_path
        or "\x00" in asset_path
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    if asset_path in ALLOWED_ASSETS:
        content, media_type = serve_sku_panel_asset(asset_path, cfg=cfg)
        return Response(
            content=content,
            media_type=media_type,
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": "frame-ancestors 'self'",
                "X-Content-Type-Options": "nosniff",
            },
        )

    if asset_path == "data/meta.json" or DATA_BIN_PATH_RE.match(asset_path):
        accept_encoding = (request.headers.get("accept-encoding") or "").lower()
        accept_gzip = "gzip" in accept_encoding
        payload, media_type, is_gzip, cache_control = serve_sku_panel_data(
            db,
            user,
            asset_path,
            accept_gzip=accept_gzip,
            cfg=cfg,
        )
        headers = {
            "Cache-Control": cache_control,
            "Vary": "Accept-Encoding, Cookie",
            "X-Content-Type-Options": "nosniff",
        }
        if is_gzip:
            headers["Content-Encoding"] = "gzip"
        return Response(content=payload, media_type=media_type, headers=headers)

    raise HTTPException(status_code=404, detail="Not Found")
