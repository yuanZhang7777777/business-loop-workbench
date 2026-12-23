"""同端口托管前端构建产物，不依赖数据库或登录服务。"""
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles


class _ImmutableAssetsStaticFiles(StaticFiles):
    """Vite 构建产出的 content-hash 静态资产允许浏览器长缓存（immutable）。"""

    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        return resp


def mount_spa(app: FastAPI, dist: Path, *, dev_quick_login: bool, cookie_name: str) -> None:
    index = dist / "index.html"
    if not index.is_file():
        return
    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", _ImmutableAssetsStaticFiles(directory=str(assets)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str, request: Request):
        if full_path.startswith("api/") or ".." in full_path.replace("\\", "/").split("/"):
            raise HTTPException(status_code=404, detail="Not Found")
        try:
            candidate = (dist / full_path).resolve()
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(status_code=404, detail="Not Found")
        if candidate != index and candidate.is_relative_to(dist) and candidate.is_file():
            return FileResponse(candidate)

        # Cookie 只决定是否尝试恢复会话，身份仍由 /api/auth/me 判断。
        mode = "session" if request.cookies.get(cookie_name) else "login"
        if dev_quick_login:
            mode = "dev"
        page = index.read_text(encoding="utf-8").replace('data-entry="auto"', f'data-entry="{mode}"', 1)
        return HTMLResponse(page, headers={"Cache-Control": "private, no-store", "Vary": "Cookie"})
