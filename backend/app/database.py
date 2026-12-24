from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import MetaData, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker, with_loader_criteria
from functools import lru_cache

from .config import settings

metadata = MetaData(schema=settings.db_schema)


class Base(DeclarativeBase):
    metadata = metadata


def build_engine(database_url: str | None = None):
    url = database_url or settings.database_url
    connect_args = {"check_same_thread": False, "timeout": 15.0} if url.startswith("sqlite") else {}
    eng = create_engine(url, connect_args=connect_args, future=True)

    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            # SQLite 内置 lower 仅折叠 ASCII，F01 店名搜索需要与 Python 输入侧一致。
            dbapi_connection.create_function(
                "wb_lower", 1, lambda value: value.lower() if value is not None else None, deterministic=True
            )
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA busy_timeout=15000")
            cursor.execute("PRAGMA cache_size=-65536")
            cursor.execute("PRAGMA mmap_size=536870912")
            cursor.execute("PRAGMA temp_store=MEMORY")
            cursor.execute("PRAGMA wal_autocheckpoint=2000")
            cursor.close()

    return eng


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _has_uq_v2(uqs: list[dict], expected_name: str, expected_cols: tuple[str, ...]) -> bool:
    for uq in uqs:
        name = uq.get("name")
        cols = tuple(uq.get("column_names") or ())
        if name == expected_name and cols == expected_cols:
            return True
        if name is None and cols == expected_cols:
            return True
    return False


def init_db(target_engine=None) -> None:
    from . import models  # noqa: F401

    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)

    schema = None if eng.dialect.name == "sqlite" else settings.db_schema
    insp = inspect(eng)
    upgrades = [
        ("users", "has_seen_guide", "BOOLEAN NOT NULL DEFAULT 0"),
        ("shipment_daily_metrics", "platform_fee_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("shipment_daily_metrics", "first_leg_fee_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("shipment_daily_metrics", "marketing_fee_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("shipment_daily_metrics", "refund_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("shipment_daily_metrics", "deadstock_profit_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("shipment_daily_metrics", "online_profit_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("sku_pallet_records", "unit_name", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ("sku_pallet_records", "stock_age_days", "INTEGER NOT NULL DEFAULT 75"),
        ("sku_pallet_records", "sales_30d_qty", "INTEGER NOT NULL DEFAULT 0"),
        ("sku_pallet_records", "unit_cost_cny", "FLOAT"),
        ("loss_order_details", "unit_name", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ("loss_order_details", "refund_cny", "FLOAT NOT NULL DEFAULT 0.0"),
        ("work_items", "source_category", "VARCHAR(32) NOT NULL DEFAULT 'manual'"),
        ("work_items", "baseline_metric_label", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("work_items", "baseline_metric_value", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("work_items", "current_metric_value", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("work_items", "effect_status", "VARCHAR(24) NOT NULL DEFAULT 'pending_check'"),
        ("work_items", "effect_summary", "VARCHAR(160) NOT NULL DEFAULT ''"),
        ("work_items", "resolved_at", "DATETIME"),
    ]
    cockpit_uq_specs = [
        (
            models.OrderDailyMetric,
            "uq_order_daily_v2",
            ("biz_date", "shop_name", "warehouse_type", "inventory_bucket"),
        ),
        (
            models.SkuDailySaleMetric,
            "uq_sku_daily_v2",
            ("biz_date", "shop_name", "warehouse_type", "inventory_bucket", "sku"),
        ),
        (
            models.FinanceMonthlyMetric,
            "uq_finance_monthly_v2",
            ("month", "shop_name", "warehouse_type", "goods_tier", "inventory_bucket"),
        ),
    ]
    composite_index_specs: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        ("shipment_daily_metrics", "ix_ship_scope_date_op", ("scope_profile", "biz_date", "operator_name")),
        ("shipment_daily_metrics", "ix_ship_scope_op_platform_sup",
         ("scope_profile", "operator_name", "platform", "supervisor_name", "unit_name")),
        ("shipment_daily_metrics", "ix_ship_date_wh_op", ("biz_date", "warehouse_type", "operator_name")),
        ("loss_order_details", "ix_loss_scope_date_op", ("scope_profile", "biz_date", "operator_name")),
        ("loss_order_details", "ix_loss_scope_date_sup", ("scope_profile", "biz_date", "supervisor_name")),
        ("loss_order_details", "ix_loss_dispatched", ("dispatched_item_id",)),
        ("sku_pallet_records", "ix_sku_dispatched", ("dispatched_item_id",)),
        ("sku_pallet_records", "ix_sku_sup_val", ("supervisor_name", "stock_value_cny")),
        ("sku_pallet_records", "ix_sku_op_val", ("operator_name", "stock_value_cny")),
        ("work_items", "ix_workitem_status_assignee", ("status", "assignee_id")),
        ("work_items", "ix_workitem_status_sup", ("status", "supervisor_id")),
        ("work_items", "ix_workitem_status_bkey", ("status", "business_key")),
        ("notification_logs", "ix_notif_status_chan_created", ("status", "channel", "created_at")),
    )
    created_any_index = False
    with eng.begin() as conn:
        tables = set(insp.get_table_names(schema=schema))
        col_cache: dict[str, set[str]] = {}
        for tbl, col, col_def in upgrades:
            if tbl in tables:
                existing = col_cache.get(tbl)
                if existing is None:
                    existing = {c["name"] for c in insp.get_columns(tbl, schema=schema)}
                    col_cache[tbl] = existing
                if col not in existing:
                    qualified = f"{schema}.{tbl}" if schema else tbl
                    conn.execute(text(f"ALTER TABLE {qualified} ADD COLUMN {col} {col_def}"))
                    existing.add(col)
                    if tbl == "shipment_daily_metrics" and col == "marketing_fee_cny":
                        conn.execute(
                            text(f"UPDATE {qualified} SET marketing_fee_cny = ad_fee_cny")
                        )

        for model_cls, expected_uq_name, expected_cols in cockpit_uq_specs:
            tbl_name = model_cls.__tablename__
            if tbl_name not in tables:
                continue
            uqs = insp.get_unique_constraints(tbl_name, schema=schema)
            if not _has_uq_v2(uqs, expected_uq_name, expected_cols):
                model_cls.__table__.drop(bind=conn, checkfirst=True)
                model_cls.__table__.create(bind=conn, checkfirst=True)

        idx_cache: dict[str, set[str]] = {}
        for tbl, idx_name, cols in composite_index_specs:
            if tbl not in tables:
                continue
            existing_idx = idx_cache.get(tbl)
            if existing_idx is None:
                existing_idx = {str(i.get("name") or "") for i in insp.get_indexes(tbl, schema=schema)}
                idx_cache[tbl] = existing_idx
            if idx_name not in existing_idx:
                qualified_tbl = f"{schema}.{tbl}" if schema else tbl
                cols_sql = ", ".join(cols)
                predicate = " WHERE dispatched_item_id IS NOT NULL" if cols == ("dispatched_item_id",) else ""
                conn.execute(text(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {qualified_tbl} ({cols_sql}){predicate}"))
                existing_idx.add(idx_name)
                created_any_index = True

        if created_any_index and eng.dialect.name == "sqlite":
            conn.execute(text("ANALYZE"))


def optimize_sqlite_after_bulk_write(target_engine=None) -> None:
    """大批量数仓导入后刷新 SQLite 统计信息并截断 WAL，控制磁盘膨胀并保持查询计划最优。"""
    eng = target_engine or engine
    if eng.dialect.name != "sqlite":
        return
    with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("ANALYZE"))
        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))


@lru_cache(maxsize=2)
def _hide_demo_tasks(dev_login: bool):
    """只屏蔽初始化脚本保留的批次及键，不影响人工派单、回滚或底层审计。"""
    from sqlalchemy import select
    from .models import ExtensionRequest, SystemSetting, WorkBatch, WorkItem

    batch = WorkBatch.__table__.c
    item = WorkItem.__table__.c
    seeds = select(batch.id).where(
        batch.module_type == "dashboard_dispatch",
        batch.title == batch.batch_date + " 全量经营看板异常流转批次",
    )
    if dev_login:
        # 本地仅在已接入数仓后隔离，否则保留脱敏演示环境。
        setting = SystemSetting.__table__.c
        seeds = seeds.where(select(setting.key).where(
            setting.key == "warehouse_sync_status", setting.value_json.contains('"warehouse"')
        ).exists())
    demo_ids = select(item.id).where(item.batch_id.in_(seeds), item.business_key.like("flow:%")).correlate(None)
    return (
        with_loader_criteria(WorkItem, WorkItem.id.not_in(demo_ids), include_aliases=True),
        with_loader_criteria(ExtensionRequest, ExtensionRequest.work_item_id.not_in(demo_ids), include_aliases=True),
    )


@event.listens_for(Session, "do_orm_execute")
def _isolate_seed_batch(state):
    # 同时覆盖接口、按 ID 加锁、定时回验和提醒使用的独立 Session。
    if state.is_select and state.is_orm_statement and not state.is_column_load:
        state.statement = state.statement.options(*_hide_demo_tasks(settings.dev_quick_login))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
