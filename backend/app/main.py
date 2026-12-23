from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse

from .config import PROJECT_ROOT, settings
from .database import SessionLocal, init_db
from .routers import (
    admin,
    admin_ops,
    auth,
    automation,
    automation_hub,
    cockpit,
    dashboard,
    notifications_admin,
    pallet,
    plugins,
    tasks,
)
from .seed_loader import seed_if_empty
from .spa import mount_spa
from .services.cockpit_seed import ensure_cockpit_seed

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with SessionLocal() as db:
        seed_if_empty(db)
        try:
            if settings.dev_quick_login:
                ensure_cockpit_seed(db)
        except Exception as exc:
            db.rollback()
            logger.warning("ensure_cockpit_seed failed on startup (non-fatal): %s", exc)
    yield


app = FastAPI(
    title="经营闭环工作台",
    version="1.0.0",
    description="集团全量经营数据看板与整改流转闭环工作台 v1.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.dev_quick_login else None,
    redoc_url="/redoc" if settings.dev_quick_login else None,
    openapi_url="/openapi.json" if settings.dev_quick_login else None,
)

app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:5174",
        "http://localhost:5174",
        "http://127.0.0.1:18092",
        "http://localhost:18092",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(cockpit.router)
app.include_router(pallet.router)
app.include_router(automation.router)
app.include_router(automation_hub.router)
app.include_router(tasks.router)
app.include_router(admin.router)
app.include_router(admin_ops.router)
app.include_router(notifications_admin.router)
app.include_router(plugins.router)


@app.get("/api/health")
def api_health():
    return {"status": "ok", "version": "1.0.0"}


# 若存在前端生产构建目录（单端口部署模式），自动托管静态资源（强制防目录穿越校验）
_DIST_DIR: Path = (PROJECT_ROOT / "frontend" / "dist").resolve()
_PUBLIC_GUIDE: Path = (PROJECT_ROOT / "frontend" / "public" / "guide.html").resolve()


@app.get("/guide")
@app.get("/brief")
def serve_manager_guide():
    for candidate in (_DIST_DIR / "guide.html", _PUBLIC_GUIDE):
        if candidate.is_file():
            return FileResponse(
                str(candidate),
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-cache"},
            )
    return {"detail": "Guide Not Found"}


mount_spa(app, _DIST_DIR, dev_quick_login=settings.dev_quick_login, cookie_name=settings.cookie_name)
