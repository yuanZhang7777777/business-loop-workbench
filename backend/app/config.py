from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent
DATA_DIR = BASE_DIR / "data"
SEED_REF_DIR = PROJECT_ROOT / "seed-reference"

# 三大实盘自动化产出的默认本地只读路径（严禁在其他任何模块中硬编码绝对路径）
DEFAULT_REPRICE_TRACKING_DIR = "backend/data/inputs/auto-product-positioning/output/reprice-effect-tracking"
DEFAULT_BIG_GOODS_EXEC_ROOT = "backend/data/inputs/auto-product-positioning/output"
DEFAULT_UNSHIPPED_DELIVERY_ROOT = "backend/data/inputs/自动调价/output"
DEFAULT_REAL_SNAPSHOT_CACHE_DIR = "backend/data/real_snapshots"

# M5 Hermes 真数仓同步默认路径（只允许出现在本文件）
DEFAULT_HERMES_PROJECTS_ROOT = "backend/data/inputs"
DEFAULT_HERMES_SYNC_BUNDLE_PATH = "backend/data/hermes_sync/latest_bundle.jsonl.gz"
DEFAULT_HERMES_SYNC_BACKUP_DIR = "backend/data/hermes_sync/backup"
DEFAULT_HERMES_RECONCILE_BENCHMARK_PATH = "backend/data/hermes_sync/reconcile_benchmarks.json"
DEFAULT_HERMES_TRANSITION_OWNERS = ""
DEFAULT_HERMES_SUMMARY_EXCLUDED_PLATFORMS = "temu"

# M7 Hermes 6 大自动化定时任务回执只读根目录（只允许出现在本文件）
DEFAULT_HERMES_AUTOMATION_ROOT = "backend/data/hermes_automation"

# M8 热插拔微应用插件「全量货盘极速趋势 (sku-country-panel-web)」只读默认路径（只允许出现在本文件）
DEFAULT_SKU_PANEL_WEB_ASSETS_DIR = "backend/data/inputs/sku-country-panel-web/web"
DEFAULT_SKU_PANEL_WEB_DATA_DIR = "backend/data/plugins/sku_panel/data"

# M10 自动化定时任务运行日志与钉钉外发器默认路径（只允许出现在本文件；凭据默认全空）
DEFAULT_WORKBENCH_LOGS_DIR = "backend/data/logs"


def _as_bool(val: str | None, default: bool) -> bool:
    if val is None or val == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(val: str | None, default: int) -> int:
    if val is None or val.strip() == "":
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


def _as_float(val: str | None, default: float) -> float:
    if val is None or val.strip() == "":
        return default
    try:
        return float(val.strip())
    except ValueError:
        return default


def _as_csv_tuple(val: str | None, default: str, *, lower: bool = False) -> tuple[str, ...]:
    raw = default if (val is None or val.strip() == "") else val
    items: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        items.append(cleaned.lower() if lower else cleaned)
    return tuple(items)


def _resolve_path(raw: str | None, default_str: str) -> Path:
    val = (raw or "").strip() or default_str
    p = Path(val)
    if not p.is_absolute() and not val.startswith(("/", "\\")):
        p = (PROJECT_ROOT / p).resolve()
    return p


def _default_db_url() -> str:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db_file = (DATA_DIR / "workbench.db").resolve()
    return f"sqlite:///{db_file.as_posix()}"


@dataclass(frozen=True)
class Settings:
    database_url: str
    db_schema: str | None
    host: str
    port: int
    dingtalk_dry_run: bool
    dev_quick_login: bool
    session_days: int
    release_cooldown_seconds: int
    batch_ttl_hours: int
    real_snapshot_enabled: bool
    reprice_tracking_dir: Path
    big_goods_exec_root: Path
    unshipped_delivery_root: Path
    real_snapshot_cache_dir: Path
    real_snapshot_recheck_seconds: int
    unshipped_keep_shifts: int
    cockpit_synthetic_backfill: bool = True
    hermes_projects_root: str = DEFAULT_HERMES_PROJECTS_ROOT
    hermes_sync_bundle_path: Path = Path(DEFAULT_HERMES_SYNC_BUNDLE_PATH)
    clearance_ledger_path: Path = DATA_DIR / "hermes_sync" / "clearance-ledger.json"
    dws_bin: str = ""
    hermes_sync_max_bundle_mb: int = 512
    hermes_sync_stale_hours: int = 30
    hermes_sync_backup_dir: Path = Path(DEFAULT_HERMES_SYNC_BACKUP_DIR)
    hermes_sync_backup_keep: int = 3
    hermes_reconcile_benchmark_path: Path = Path(DEFAULT_HERMES_RECONCILE_BENCHMARK_PATH)
    hermes_reconcile_tolerance_cny: float = 0.01
    hermes_reconcile_recent_days: int = 3
    hermes_f01_full_months: int = 4
    hermes_sku_daily_lookback_days: int = 35
    hermes_loss_detail_lookback_days: int = 30
    hermes_jiti_trend_days: int = 15
    hermes_transition_owners: tuple[str, ...] = (DEFAULT_HERMES_TRANSITION_OWNERS,)
    hermes_summary_excluded_platforms: tuple[str, ...] = (DEFAULT_HERMES_SUMMARY_EXCLUDED_PLATFORMS,)
    response_cache_max_entries: int = 256
    hermes_automation_root: Path = Path(DEFAULT_HERMES_AUTOMATION_ROOT)
    sku_panel_plugin_enabled: bool = True
    sku_panel_web_assets_dir: Path = Path(DEFAULT_SKU_PANEL_WEB_ASSETS_DIR)
    sku_panel_web_data_dir: Path = Path(DEFAULT_SKU_PANEL_WEB_DATA_DIR)
    sku_panel_stale_hours: int = 30
    sku_panel_slice_cache_max: int = 48
    hermes_logs_dir: Path | None = None
    workbench_logs_dir: Path = Path(DEFAULT_WORKBENCH_LOGS_DIR)
    dingtalk_app_key: str = ""
    dingtalk_app_secret: str = ""
    dingtalk_robot_code: str = ""
    dingtalk_group_id: str = ""
    dingtalk_test_allowlist: tuple[str, ...] = ()
    workbench_public_base_url: str = ""
    portal_urls_json: str = ""
    cookie_name: str = "wb_session"
    default_demo_password: str = ""


def load_settings() -> Settings:
    db_url = os.getenv("DATABASE_URL", "").strip() or _default_db_url()
    db_schema = os.getenv("DB_SCHEMA", "").strip() or None
    if db_url.startswith("sqlite"):
        db_schema = None
    hermes_root_raw = os.getenv("HERMES_PROJECTS_ROOT", "").strip() or DEFAULT_HERMES_PROJECTS_ROOT
    bundle_path = _resolve_path(os.getenv("HERMES_SYNC_BUNDLE_PATH"), DEFAULT_HERMES_SYNC_BUNDLE_PATH)
    quick_login = _as_bool(os.getenv("DEV_QUICK_LOGIN"), False)
    return Settings(
        database_url=db_url,
        db_schema=db_schema,
        host=os.getenv("HOST", "127.0.0.1"),
        port=_as_int(os.getenv("PORT"), 18092),
        dingtalk_dry_run=_as_bool(os.getenv("DINGTALK_DRY_RUN"), True),
        # 安全红线：快捷切身份开关默认关闭，仅本地开发启动脚本显式传入 DEV_QUICK_LOGIN=true 才开启
        dev_quick_login=quick_login,
        session_days=_as_int(os.getenv("SESSION_DAYS"), 30),
        release_cooldown_seconds=_as_int(os.getenv("RELEASE_COOLDOWN_SECONDS"), 180),
        batch_ttl_hours=_as_int(os.getenv("BATCH_TTL_HOURS"), 24),
        real_snapshot_enabled=_as_bool(os.getenv("REAL_SNAPSHOT_ENABLED"), True),
        reprice_tracking_dir=_resolve_path(os.getenv("REPRICE_TRACKING_DIR"), DEFAULT_REPRICE_TRACKING_DIR),
        big_goods_exec_root=_resolve_path(os.getenv("BIG_GOODS_EXEC_ROOT"), DEFAULT_BIG_GOODS_EXEC_ROOT),
        unshipped_delivery_root=_resolve_path(os.getenv("UNSHIPPED_DELIVERY_ROOT"), DEFAULT_UNSHIPPED_DELIVERY_ROOT),
        real_snapshot_cache_dir=_resolve_path(os.getenv("REAL_SNAPSHOT_CACHE_DIR"), DEFAULT_REAL_SNAPSHOT_CACHE_DIR),
        real_snapshot_recheck_seconds=_as_int(os.getenv("REAL_SNAPSHOT_RECHECK_SECONDS"), 300),
        unshipped_keep_shifts=_as_int(os.getenv("UNSHIPPED_KEEP_SHIFTS"), 14),
        cockpit_synthetic_backfill=_as_bool(os.getenv("COCKPIT_SYNTHETIC_BACKFILL"), True),
        hermes_projects_root=hermes_root_raw,
        hermes_sync_bundle_path=bundle_path,
        dws_bin=os.getenv("DWS_BIN", "").strip(),
        clearance_ledger_path=_resolve_path(
            os.getenv("CLEARANCE_LEDGER_PATH"),
            str(bundle_path.with_name("clearance-ledger.json")),
        ),
        hermes_sync_max_bundle_mb=max(1, _as_int(os.getenv("HERMES_SYNC_MAX_BUNDLE_MB"), 512)),
        hermes_sync_stale_hours=max(1, _as_int(os.getenv("HERMES_SYNC_STALE_HOURS"), 30)),
        hermes_sync_backup_dir=_resolve_path(os.getenv("HERMES_SYNC_BACKUP_DIR"), DEFAULT_HERMES_SYNC_BACKUP_DIR),
        hermes_sync_backup_keep=max(1, _as_int(os.getenv("HERMES_SYNC_BACKUP_KEEP"), 3)),
        hermes_reconcile_benchmark_path=_resolve_path(
            os.getenv("HERMES_RECONCILE_BENCHMARK_PATH"), DEFAULT_HERMES_RECONCILE_BENCHMARK_PATH
        ),
        hermes_reconcile_tolerance_cny=max(0.0, _as_float(os.getenv("HERMES_RECONCILE_TOLERANCE_CNY"), 0.01)),
        hermes_reconcile_recent_days=max(1, _as_int(os.getenv("HERMES_RECONCILE_RECENT_DAYS"), 3)),
        hermes_f01_full_months=max(1, _as_int(os.getenv("HERMES_F01_FULL_MONTHS"), 4)),
        hermes_sku_daily_lookback_days=max(7, _as_int(os.getenv("HERMES_SKU_DAILY_LOOKBACK_DAYS"), 35)),
        hermes_loss_detail_lookback_days=max(7, _as_int(os.getenv("HERMES_LOSS_DETAIL_LOOKBACK_DAYS"), 30)),
        hermes_jiti_trend_days=max(1, _as_int(os.getenv("HERMES_JITI_TREND_DAYS"), 15)),
        hermes_transition_owners=_as_csv_tuple(
            os.getenv("HERMES_TRANSITION_OWNERS"), DEFAULT_HERMES_TRANSITION_OWNERS
        ),
        hermes_summary_excluded_platforms=_as_csv_tuple(
            os.getenv("HERMES_SUMMARY_EXCLUDED_PLATFORMS"), DEFAULT_HERMES_SUMMARY_EXCLUDED_PLATFORMS, lower=True
        ),
        response_cache_max_entries=max(16, _as_int(os.getenv("RESPONSE_CACHE_MAX_ENTRIES"), 256)),
        hermes_automation_root=_resolve_path(
            os.getenv("HERMES_AUTOMATION_ROOT"), DEFAULT_HERMES_AUTOMATION_ROOT
        ),
        sku_panel_plugin_enabled=_as_bool(os.getenv("SKU_PANEL_PLUGIN_ENABLED"), True),
        sku_panel_web_assets_dir=_resolve_path(
            os.getenv("SKU_PANEL_WEB_ASSETS_DIR"), DEFAULT_SKU_PANEL_WEB_ASSETS_DIR
        ),
        sku_panel_web_data_dir=_resolve_path(
            os.getenv("SKU_PANEL_WEB_DATA_DIR"), DEFAULT_SKU_PANEL_WEB_DATA_DIR
        ),
        sku_panel_stale_hours=max(1, _as_int(os.getenv("SKU_PANEL_STALE_HOURS"), 30)),
        sku_panel_slice_cache_max=max(4, _as_int(os.getenv("SKU_PANEL_SLICE_CACHE_MAX"), 48)),
        hermes_logs_dir=(
            _resolve_path(os.getenv("HERMES_LOGS_DIR"), "")
            if os.getenv("HERMES_LOGS_DIR", "").strip()
            else None
        ),
        workbench_logs_dir=_resolve_path(os.getenv("WORKBENCH_LOGS_DIR"), DEFAULT_WORKBENCH_LOGS_DIR),
        dingtalk_app_key=os.getenv("DINGTALK_APP_KEY", "").strip(),
        dingtalk_app_secret=os.getenv("DINGTALK_APP_SECRET", "").strip(),
        dingtalk_robot_code=os.getenv("DINGTALK_ROBOT_CODE", "").strip(),
        dingtalk_group_id=os.getenv("DINGTALK_GROUP_ID", "").strip(),
        dingtalk_test_allowlist=_as_csv_tuple(os.getenv("DINGTALK_TEST_ALLOWLIST"), ""),
        portal_urls_json=os.getenv("WB_PORTAL_URLS_JSON", "").strip(),
        workbench_public_base_url=os.getenv("WORKBENCH_PUBLIC_BASE_URL", "").strip().rstrip("/"),
        default_demo_password=os.getenv("INITIAL_SEED_PASSWORD", "").strip() or ("Hz123456" if quick_login else ""),
    )


settings = load_settings()
