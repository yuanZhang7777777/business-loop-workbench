"""M5 Stage 2 Hermes 真数仓包非破坏性原子入库、层 2 对账门禁、健康快照与 CLI。

入库与对账流程见 docs/ARCHITECTURE.md §4.4 与 §5：
- 进程内非阻塞锁防并发重复导入（占用抛 SyncBusyError -> API 409）
- SQLite 导入前自动热备份（sqlite3.Connection.backup）并保留最近 N 份
- 单事务仅替换 10 张经营分析表，绝不触碰账号 / 待办 / 流转 / 审批 / 常用入口 / 台账 / 通知 / 审计
- Commit 前执行层 2 对账门禁（库 vs 包 [+ 基准]），任一指标超容差整单 ROLLBACK 并保留旧数据
- CLI: python -m app.services.hermes_sync [--bundle <路径>] [--benchmarks <路径>] [--dry-run] [--allow-recon-fail]
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, insert, select
from sqlalchemy.orm import Session

from ..config import load_settings
from ..database import SessionLocal, init_db, optimize_sqlite_after_bulk_write
from ..models import (
    AuditEvent, ClearanceTargetProgress, ErpShopAnomaly, FinanceMonthlyMetric,
    JitiDailyTrend, LoginAttempt, LossOrderDetail, OrderDailyMetric, SessionToken, ShipmentDailyMetric,
    ShopListingMetric, SkuDailySaleMetric, SkuPalletRecord, SystemSetting,
    UpstreamHealth, utcnow,
)
from ..time_utils import BJ_TZ, bj_now
from .hermes_bundle_schema import (
    CORE_METRIC_KEYS, DEFAULT_CHUNK_SIZE, SCHEMA_VERSION, BundleValidationError,
    compare_core_metrics, compute_file_sha256, iter_bundle, load_benchmarks,
)
from .hermes_sync_mappers import (
    BUNDLE_TO_MODEL, OwnerResolverCache, SyncCollector,
    backfill_dispatched_item_ids, map_bundle_chunk, refresh_erp_shop_anomalies,
)
from .effect_recheck import recheck_pending_work_items
from .response_cache import bump_data_version
from .routine_todos import refresh_routine_todos
from .task_closure import begin_sqlite_write

WAREHOUSE_SYNC_SETTING_KEY = "warehouse_sync_status"

ANALYTICS_MODELS: tuple[Any, ...] = (
    ShipmentDailyMetric, OrderDailyMetric, SkuDailySaleMetric, FinanceMonthlyMetric,
    LossOrderDetail, SkuPalletRecord, ClearanceTargetProgress, JitiDailyTrend,
    ShopListingMetric, UpstreamHealth,
)

_SYNC_LOCK = threading.Lock()
_SHA_MEMO_LOCK = threading.Lock()
_SHA_MEMO: dict[tuple[str, int, int], str] = {}
_PATH_SANITIZE_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\s,;:'\"()]+|/(?:home|opt|var|tmp|etc|usr|srv|mnt)/[^\s,;:'\"()]+)")


class SyncBusyError(RuntimeError):
    """已有数仓包导入任务正在执行。"""


class BundleNotFoundError(FileNotFoundError):
    """数仓包文件不存在或不是常规文件。"""


class BundleTooLargeError(ValueError):
    """数仓包体积超出上限。"""


class ReconciliationFailedError(ValueError):
    """层 2 财务对账未通过（已整单回滚）。"""

    def __init__(self, message: str, reconciliation: dict[str, Any]) -> None:
        super().__init__(message)
        self.reconciliation = reconciliation


def _sanitize_message(raw: str, bundle_path: Path | None = None) -> str:
    text = str(raw or "").strip()
    if bundle_path is not None:
        for needle in (str(bundle_path), str(bundle_path.parent), bundle_path.as_posix()):
            if needle:
                text = text.replace(needle, bundle_path.name)
    text = _PATH_SANITIZE_RE.sub("<path>", text)
    return text[:240]


def _cached_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), int(st.st_size), int(st.st_mtime_ns))
    with _SHA_MEMO_LOCK:
        cached = _SHA_MEMO.get(key)
    if cached is not None:
        return cached
    digest = compute_file_sha256(path)
    with _SHA_MEMO_LOCK:
        if len(_SHA_MEMO) > 32:
            _SHA_MEMO.clear()
        _SHA_MEMO[key] = digest
    return digest


def _backup_sqlite_db(db: Session, backup_dir: Path, keep: int) -> str | None:
    bind = db.get_bind()
    url = getattr(bind, "url", None)
    if url is None or not str(url.drivername).startswith("sqlite"):
        return None
    db_file_str = getattr(url, "database", None)
    if not db_file_str or db_file_str == ":memory:":
        return None
    src_path = Path(db_file_str)
    if not src_path.is_file():
        return None

    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = bj_now().strftime("%Y%m%d-%H%M%S")
    dst_path = backup_dir / f"workbench-{ts}.db"
    suffix = 1
    while dst_path.exists():
        dst_path = backup_dir / f"workbench-{ts}-{suffix}.db"
        suffix += 1

    src_conn = sqlite3.connect(str(src_path))
    dst_conn = sqlite3.connect(str(dst_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    # 只保留最近 keep 份备份
    keep_n = max(1, int(keep))
    existing = sorted(
        backup_dir.glob("workbench-*.db"),
        key=lambda p: (p.stat().st_mtime_ns, p.name),
        reverse=True,
    )
    for stale in existing[keep_n:]:
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass
    return dst_path.name


def _run_layer2_reconciliation(
    db: Session,
    *,
    snapshot_days: dict[str, Any],
    benchmarks: dict[str, dict[str, float]],
    ship_dates: set[str],
    excluded_platforms: tuple[str, ...],
    recent_days: int,
    tol: float,
) -> dict[str, Any]:
    """Commit 前按官方汇总口径（is_transition_dept=False AND platform∉excluded）复核库 vs 包 [+ 基准]。"""
    sorted_ship = sorted(ship_dates, reverse=True)
    target_set: set[str] = set(sorted_ship[: max(1, int(recent_days))])

    if benchmarks:
        min_ship = sorted_ship[-1] if sorted_ship else ""
        max_ship = sorted_ship[0] if sorted_ship else ""
        for b_date in benchmarks:
            if b_date in snapshot_days or (min_ship and max_ship and min_ship <= b_date <= max_ship):
                target_set.add(b_date)

    target_dates = sorted(target_set, reverse=True)
    checked_at = bj_now().replace(microsecond=0).isoformat()
    if not ship_dates or not snapshot_days or not target_dates:
        return {
            "status": "fail",
            "tolerance_cny": tol,
            "checked_at": checked_at,
            "days": [],
            "reason": "数仓包缺少发货明细或每日对账快照，拒收以防止清空经营分析表",
        }

    excluded_lower = tuple(p.strip().lower() for p in excluded_platforms if p and p.strip())
    q = (
        select(
            ShipmentDailyMetric.biz_date,
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.refund_cny), 0.0).label("refund_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.cost_cny), 0.0).label("cost_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.platform_fee_cny), 0.0).label("platform_fee_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.marketing_fee_cny), 0.0).label("marketing_fee_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.ad_fee_cny), 0.0).label("product_ad_fee_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.first_leg_fee_cny), 0.0).label("first_leg_fee_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("deadstock_profit_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.gross_profit_cny), 0.0).label("gross_profit_cny"),
        )
        .where(
            ShipmentDailyMetric.scope_profile == "F01",
            ShipmentDailyMetric.is_transition_dept.is_(False),
            ShipmentDailyMetric.biz_date.in_(target_dates),
        )
    )
    if excluded_lower:
        q = q.where(func.lower(ShipmentDailyMetric.platform).notin_(excluded_lower))
    q = q.group_by(ShipmentDailyMetric.biz_date)

    db_by_date: dict[str, dict[str, float]] = {}
    for row in db.execute(q).all():
        db_by_date[str(row.biz_date)] = {k: float(getattr(row, k) or 0.0) for k in CORE_METRIC_KEYS}

    days_out: list[dict[str, Any]] = []
    all_pass = True
    for biz_date in target_dates:
        db_vals = db_by_date.get(biz_date, {k: 0.0 for k in CORE_METRIC_KEYS})
        raw_snap = snapshot_days.get(biz_date)
        bundle_vals = dict(raw_snap) if isinstance(raw_snap, dict) else {k: 0.0 for k in CORE_METRIC_KEYS}
        bench_vals = benchmarks.get(biz_date)
        day_cmp = compare_core_metrics(
            actual=db_vals,
            expected=bench_vals,
            tol=tol,
            bundle_values=bundle_vals,
        )
        if day_cmp["status"] != "pass":
            all_pass = False
        days_out.append({"biz_date": biz_date, **day_cmp})

    return {
        "status": "pass" if all_pass else "fail",
        "tolerance_cny": tol,
        "checked_at": checked_at,
        "days": days_out,
    }


def _load_status_setting(db: Session, *, for_update: bool = False) -> dict[str, Any]:
    row = db.get(SystemSetting, WAREHOUSE_SYNC_SETTING_KEY, populate_existing=for_update, with_for_update=for_update)
    if not row or not row.value_json:
        return {}
    try:
        data = json.loads(row.value_json)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def warehouse_imported_at(db: Session) -> str | None:
    """只返回已入库批次的时间，不公开内部设置、包名和文件路径。"""
    status = _load_status_setting(db)
    ts = status.get("synced_at")
    if status.get("mode") != "warehouse" or not isinstance(ts, str):
        return None
    try:
        value = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return value.isoformat() if value.tzinfo is not None else None


def _save_status_setting(db: Session, payload: dict[str, Any], updated_by: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False)
    row = db.get(SystemSetting, WAREHOUSE_SYNC_SETTING_KEY)
    if row is None:
        db.add(
            SystemSetting(
                key=WAREHOUSE_SYNC_SETTING_KEY,
                value_json=encoded,
                updated_by=updated_by[:80],
            )
        )
    else:
        row.value_json = encoded
        row.updated_by = updated_by[:80]
        row.updated_at = utcnow()


def _write_sync_audit(
    db: Session,
    *,
    actor_id: int | None,
    actor_name: str,
    action: str,
    file_name: str,
    detail: dict[str, Any],
) -> None:
    db.add(
        AuditEvent(
            actor_id=actor_id,
            actor_name=actor_name[:80],
            action=action,
            target_type="warehouse_sync",
            target_id=file_name[:64],
            detail_json=json.dumps(detail, ensure_ascii=False),
        )
    )


def _record_rejected_sync(
    db: Session, *, actor_id: int | None, actor_name: str, file_name: str, sha256: str,
    dry_run: bool, table_counts: dict[str, int], reconciliation_status: str, duration_ms: int, reason: str,
) -> None:
    """在独立新事务中记录被拒原因与审计，严格保留上一次成功同步状态与旧数据。"""
    try:
        # 缺包、超限可能沿用调用方的 SQLite 读快照。先结束旧事务，再持写锁读取最新批次。
        if db.get_bind().dialect.name == "sqlite" and db.in_transaction():
            db.rollback()
        begin_sqlite_write(db)
        existing = _load_status_setting(db, for_update=True)
        existing["last_error"] = reason[:240]
        _save_status_setting(db, existing, updated_by=actor_name)
        _write_sync_audit(
            db, actor_id=actor_id, actor_name=actor_name,
            action="warehouse_bundle_import_rejected", file_name=file_name,
            detail={
                "file_name": file_name, "sha256": sha256, "dry_run": dry_run,
                "table_counts": table_counts, "reconciliation_status": reconciliation_status,
                "duration_ms": duration_ms, "reason": reason[:240],
            },
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logging.getLogger(__name__).warning("记录数仓拒收状态及审计失败：%s", type(exc).__name__)


def _build_import_result(
    *, dry_run: bool, synced_at: str | None, extracted_at: str, data_as_of: str | None,
    duration_ms: int, table_counts: dict[str, int], coverage: dict[str, Any],
    reconciliation: dict[str, Any], owner_match: dict[str, int],
) -> dict[str, Any]:
    return {
        "ok": True, "dry_run": dry_run, "mode": "warehouse", "synced_at": synced_at,
        "extracted_at": extracted_at, "data_as_of": data_as_of, "duration_ms": duration_ms,
        "table_counts": table_counts, "coverage": coverage,
        "reconciliation": reconciliation, "owner_match": owner_match,
    }


def _prune_auth_history(db: Session) -> dict[str, int]:
    now = utcnow()
    sessions = db.execute(delete(SessionToken).where(SessionToken.expires_at < now - timedelta(days=7)))
    attempts = db.execute(delete(LoginAttempt).where(LoginAttempt.at < now - timedelta(days=30)))
    db.commit()
    return {"pruned_sessions": sessions.rowcount, "pruned_login_attempts": attempts.rowcount}


def import_bundle(
    db: Session,
    bundle_path: Path | str,
    *,
    actor_name: str = "system:hermes_sync_cli",
    actor_id: int | None = None,
    dry_run: bool = False,
    benchmark_path: Path | str | None = None,
    allow_recon_fail: bool = False,
    allow_empty_core: bool = False,
) -> dict[str, Any]:
    """执行 Stage 2 数仓包校验、备份、单事务 10 表替换与层 2 对账门禁（§4.5.6）。"""
    if not _SYNC_LOCK.acquire(blocking=False):
        raise SyncBusyError("已有数仓包导入任务正在进行，请稍后重试")

    t0 = time.perf_counter()
    cfg = load_settings()
    path = Path(bundle_path)
    sha256 = ""
    collector = SyncCollector()

    try:
        if not path.exists() or not path.is_file():
            reason = f"数仓包不存在：{path.name}"
            if not dry_run:
                _record_rejected_sync(
                    db, actor_id=actor_id, actor_name=actor_name, file_name=path.name,
                    sha256="", dry_run=dry_run, table_counts={},
                    reconciliation_status="not_found", duration_ms=int((time.perf_counter() - t0) * 1000),
                    reason=reason,
                )
            raise BundleNotFoundError(reason)
        if not path.name.lower().endswith(".jsonl.gz"):
            raise BundleValidationError("数仓包文件名必须以 .jsonl.gz 结尾")

        size_bytes = path.stat().st_size
        max_bytes = cfg.hermes_sync_max_bundle_mb * 1024 * 1024
        if size_bytes > max_bytes:
            reason = f"数仓包大小超出上限（{cfg.hermes_sync_max_bundle_mb} MB）"
            if not dry_run:
                _record_rejected_sync(
                    db, actor_id=actor_id, actor_name=actor_name, file_name=path.name,
                    sha256="", dry_run=dry_run, table_counts={},
                    reconciliation_status="too_large", duration_ms=int((time.perf_counter() - t0) * 1000),
                    reason=reason,
                )
            raise BundleTooLargeError(reason)

        sha256 = _cached_sha256(path)
        bench_file = Path(benchmark_path) if benchmark_path is not None else cfg.hermes_reconcile_benchmark_path
        benchmarks = load_benchmarks(bench_file)

        if not dry_run:
            _backup_sqlite_db(db, cfg.hermes_sync_backup_dir, cfg.hermes_sync_backup_keep)

        now_utc = utcnow()
        header_obj: dict[str, Any] = {}
        footer_obj: dict[str, Any] = {}
        owner_cache = OwnerResolverCache.from_db(db)

        try:
            # 单事务：仅清空 10 张经营分析表
            for model_cls in ANALYTICS_MODELS:
                db.execute(delete(model_cls))

            for kind, payload in iter_bundle(path):
                if kind == "header":
                    header_obj = payload
                elif kind == "rows":
                    table_name, cols, raw_rows = payload
                    if not raw_rows:
                        continue
                    model_cls = BUNDLE_TO_MODEL[table_name]
                    mapped = map_bundle_chunk(table_name, cols, raw_rows, owner_cache, collector, now_utc)
                    for start in range(0, len(mapped), DEFAULT_CHUNK_SIZE):
                        db.execute(insert(model_cls), mapped[start : start + DEFAULT_CHUNK_SIZE])
                elif kind == "footer":
                    footer_obj = payload

            open_anomalies = refresh_erp_shop_anomalies(db, collector, now_utc)
            backfill_dispatched_item_ids(db)
            db.flush()

            manifest = header_obj.get("manifest") if isinstance(header_obj.get("manifest"), dict) else {}
            excl_raw = manifest.get("excluded_platforms")
            if isinstance(excl_raw, list) and excl_raw:
                excluded_platforms = tuple(str(x).strip().lower() for x in excl_raw if str(x).strip())
            else:
                excluded_platforms = cfg.hermes_summary_excluded_platforms

            recon_snap = footer_obj.get("reconciliation_snapshot")
            snapshot_days = recon_snap.get("days", {}) if isinstance(recon_snap, dict) else {}

            reconciliation = _run_layer2_reconciliation(
                db,
                snapshot_days=snapshot_days,
                benchmarks=benchmarks,
                ship_dates=collector.shipment_dates,
                excluded_platforms=excluded_platforms,
                recent_days=cfg.hermes_reconcile_recent_days,
                tol=cfg.hermes_reconcile_tolerance_cny,
            )
            duration_ms = int((time.perf_counter() - t0) * 1000)

            # 硬保护：三大核心经营表（发货 / 下单 / 货盘）任一为空时拒收并回滚，防止上游漏产出清空全站数据
            empty_core_tables = [
                t for t in ("shipment_daily_metrics", "order_daily_metrics", "sku_pallet_records")
                if int(collector.table_counts.get(t, 0)) <= 0
            ]
            if empty_core_tables and not allow_empty_core:
                reconciliation["status"] = "fail"
                reconciliation["reason"] = f"关键核心表为空（{', '.join(empty_core_tables)}），拒收并整单回滚"
            elif int(collector.table_counts.get("shipment_daily_metrics", 0)) <= 0:
                reconciliation["status"] = "fail"
                reconciliation["reason"] = "发货表为 0 行，拒收并整单回滚"

            if reconciliation["status"] != "pass" and not allow_recon_fail:
                if reconciliation.get("reason"):
                    reason = str(reconciliation["reason"])
                else:
                    first_bad = next((d for d in reconciliation["days"] if d["status"] != "pass"), {})
                    reason = (
                        f"财务对账未通过：{first_bad.get('biz_date', '未知日期')} "
                        f"最大误差 ¥{first_bad.get('max_abs_diff_cny', 0.0):.2f} "
                        f"超过容差 ¥{cfg.hermes_reconcile_tolerance_cny:.2f}，已整单回滚"
                    )
                db.rollback()
                if not dry_run:
                    _record_rejected_sync(
                        db, actor_id=actor_id, actor_name=actor_name, file_name=path.name,
                        sha256=sha256, dry_run=dry_run, table_counts=dict(collector.table_counts),
                        reconciliation_status="fail", duration_ms=duration_ms, reason=reason,
                    )
                raise ReconciliationFailedError(reason, reconciliation=reconciliation)

            extracted_at = str(header_obj.get("extracted_at") or "")
            schema_version = str(header_obj.get("schema_version") or SCHEMA_VERSION)
            coverage = collector.build_coverage(manifest, extracted_at)
            data_as_of = (
                coverage.get("shipment", {}).get("end")
                or coverage.get("order", {}).get("end")
                or (extracted_at[:10] if len(extracted_at) >= 10 else None)
            )
            owner_match = owner_cache.owner_match_summary(open_anomalies=open_anomalies)
            synced_at_iso = bj_now().replace(microsecond=0).isoformat()
            counts_copy = dict(collector.table_counts)

            if dry_run:
                db.rollback()
                return _build_import_result(
                    dry_run=True, synced_at=None, extracted_at=extracted_at, data_as_of=data_as_of,
                    duration_ms=duration_ms, table_counts=counts_copy, coverage=coverage,
                    reconciliation=reconciliation, owner_match=owner_match,
                )

            dept_owner_map = manifest.get("dept_owner_map") if isinstance(manifest.get("dept_owner_map"), dict) else {}
            transition_owners = (
                manifest.get("transition_owners")
                if isinstance(manifest.get("transition_owners"), list)
                else list(cfg.hermes_transition_owners)
            )
            core_owners = sorted({str(v) for v in dept_owner_map.values() if v and str(v) not in set(transition_owners)})

            status_payload = {
                "import_id": uuid4().hex,  # 与十表同事务提交，同秒重导相同文件也能区分。
                "mode": "warehouse", "schema_version": schema_version, "synced_at": synced_at_iso,
                "extracted_at": extracted_at, "data_as_of": data_as_of, "coverage": coverage,
                "table_counts": counts_copy, "owner_match": owner_match, "reconciliation": reconciliation,
                "bundle_file_name": path.name, "bundle_size_bytes": size_bytes, "bundle_sha256": sha256,
                "dept_owner_map": dept_owner_map, "core_owners": core_owners,
                "transition_owners": transition_owners, "excluded_platforms": list(excluded_platforms),
                "last_error": "",
            }
            _save_status_setting(db, status_payload, updated_by=actor_name)
            _write_sync_audit(
                db, actor_id=actor_id, actor_name=actor_name,
                action="warehouse_bundle_import", file_name=path.name,
                detail={
                    "file_name": path.name, "sha256": sha256, "dry_run": False,
                    "table_counts": counts_copy, "reconciliation_status": reconciliation["status"],
                    "duration_ms": duration_ms,
                },
            )
            db.commit()
            bump_data_version()
            refresh_routine_todos(db, force=True)
            effect_recheck: dict[str, Any] = {}
            try:
                effect_recheck = recheck_pending_work_items(db)
                if effect_recheck.get("updated"):
                    db.commit()
            except Exception as exc:
                db.rollback()
                logging.getLogger(__name__).warning("effect_recheck failed: %s", exc)
            maintenance = {}
            try:
                maintenance = _prune_auth_history(db)
            except Exception as exc:
                db.rollback()
                logging.getLogger(__name__).warning("auth history cleanup skipped: %s", type(exc).__name__)
            try:
                optimize_sqlite_after_bulk_write(db.get_bind())
            except Exception as exc:
                logging.getLogger(__name__).warning("post-import sqlite optimize skipped: %s", exc)
            result = _build_import_result(
                dry_run=False, synced_at=synced_at_iso, extracted_at=extracted_at, data_as_of=data_as_of,
                duration_ms=duration_ms, table_counts=counts_copy, coverage=coverage,
                reconciliation=reconciliation, owner_match=owner_match,
            )
            result["effect_recheck"] = effect_recheck
            result["maintenance"] = maintenance
            return result

        except (ReconciliationFailedError, BundleNotFoundError, BundleTooLargeError):
            raise
        except BundleValidationError as exc:
            db.rollback()
            duration_ms = int((time.perf_counter() - t0) * 1000)
            safe_msg = _sanitize_message(f"数仓包校验失败：{exc}", path)
            if not dry_run:
                _record_rejected_sync(
                    db, actor_id=actor_id, actor_name=actor_name, file_name=path.name, sha256=sha256,
                    dry_run=dry_run, table_counts=dict(collector.table_counts),
                    reconciliation_status="skipped", duration_ms=duration_ms, reason=safe_msg,
                )
            raise BundleValidationError(safe_msg) from exc
        except Exception as exc:
            db.rollback()
            duration_ms = int((time.perf_counter() - t0) * 1000)
            safe_msg = _sanitize_message(f"数仓包导入异常（{type(exc).__name__}）", path)
            if not dry_run:
                _record_rejected_sync(
                    db, actor_id=actor_id, actor_name=actor_name, file_name=path.name, sha256=sha256,
                    dry_run=dry_run, table_counts=dict(collector.table_counts),
                    reconciliation_status="error", duration_ms=duration_ms, reason=safe_msg,
                )
            raise
    finally:
        _SYNC_LOCK.release()


def _compute_age_hours(ts_str: str | None) -> float | None:
    if not ts_str:
        return None
    try:
        s = ts_str.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BJ_TZ)
        now_utc = datetime.now(timezone.utc)
        delta_h = (now_utc - dt.astimezone(timezone.utc)).total_seconds() / 3600.0
        return round(max(0.0, delta_h), 1)
    except ValueError:
        return None


def get_warehouse_sync_health(db: Session, *, is_sys_admin: bool) -> dict[str, Any]:
    """构建 §5.21 sync-health.warehouse_sync 完整载荷（非系统管理员 file_path 恒为 None）。"""
    cfg = load_settings()
    bundle_path = cfg.hermes_sync_bundle_path
    exists = bundle_path.is_file()
    size_bytes = int(bundle_path.stat().st_size) if exists else 0
    stored = _load_status_setting(db)

    bundle_sha = ""
    if exists:
        try:
            bundle_sha = _cached_sha256(bundle_path)
        except OSError:
            bundle_sha = str(stored.get("bundle_sha256") or "")
    elif stored.get("bundle_sha256"):
        bundle_sha = str(stored.get("bundle_sha256") or "")

    bundle_info = {
        "file_name": bundle_path.name,
        "file_path": str(bundle_path) if is_sys_admin else None,
        "exists": exists,
        "size_bytes": size_bytes,
        "sha256": bundle_sha,
    }
    can_import = bool(is_sys_admin and exists)
    last_error = str(stored.get("last_error") or "")

    if stored.get("mode") != "warehouse":
        return {
            "mode": "synthetic",
            "status": "error" if last_error else "missing",
            "schema_version": str(stored.get("schema_version") or SCHEMA_VERSION),
            "synced_at": None,
            "extracted_at": None,
            "data_as_of": None,
            "age_hours": None,
            "stale_after_hours": cfg.hermes_sync_stale_hours,
            "coverage": {},
            "table_counts": {},
            "owner_match": {},
            "reconciliation": {
                "status": "unknown",
                "tolerance_cny": cfg.hermes_reconcile_tolerance_cny,
                "checked_at": None,
                "days": [],
            },
            "bundle": bundle_info,
            "can_import": can_import,
            "last_error": last_error,
        }

    synced_at = stored.get("synced_at")
    age_hours = _compute_age_hours(synced_at)
    if last_error:
        status = "error"
    elif age_hours is None:
        status = "missing"
    elif age_hours <= cfg.hermes_sync_stale_hours:
        status = "fresh"
    else:
        status = "stale"

    owner_match = dict(stored.get("owner_match") or {})
    if owner_match:
        live_open = db.scalar(
            select(func.count(ErpShopAnomaly.id)).where(ErpShopAnomaly.status == "open")
        ) or 0
        owner_match["open_anomalies"] = int(live_open)

    reconciliation = stored.get("reconciliation") or {
        "status": "unknown",
        "tolerance_cny": cfg.hermes_reconcile_tolerance_cny,
        "checked_at": None,
        "days": [],
    }

    return {
        "mode": "warehouse",
        "status": status,
        "schema_version": str(stored.get("schema_version") or SCHEMA_VERSION),
        "synced_at": synced_at,
        "extracted_at": stored.get("extracted_at"),
        "data_as_of": stored.get("data_as_of"),
        "age_hours": age_hours,
        "stale_after_hours": cfg.hermes_sync_stale_hours,
        "coverage": dict(stored.get("coverage") or {}),
        "table_counts": dict(stored.get("table_counts") or {}),
        "owner_match": owner_match,
        "reconciliation": reconciliation,
        "bundle": bundle_info,
        "can_import": can_import,
        "last_error": last_error,
    }


def main(argv: list[str] | None = None) -> int:
    cfg = load_settings()
    parser = argparse.ArgumentParser(description="M5 Stage 2: 导入 Hermes 真数仓包到工作台数据库")
    parser.add_argument("--bundle", default=str(cfg.hermes_sync_bundle_path), help="数仓包 .jsonl.gz 路径")
    parser.add_argument("--benchmarks", default=None, help="权威对账基准 JSON 路径（默认取配置）")
    parser.add_argument("--dry-run", action="store_true", help="试跑校验与对账并回滚，不写入数据库")
    parser.add_argument("--allow-recon-fail", action="store_true", help="仅本地排障：允许对账超差仍提交")
    parser.add_argument("--allow-empty-core", action="store_true", help="仅本地排障：允许核心表为 0 行仍提交")
    args = parser.parse_args(argv)

    init_db()
    with SessionLocal() as db:
        try:
            res = import_bundle(
                db,
                args.bundle,
                actor_name="system:hermes_sync_cli",
                actor_id=None,
                dry_run=bool(args.dry_run),
                benchmark_path=args.benchmarks,
                allow_recon_fail=bool(args.allow_recon_fail),
                allow_empty_core=bool(args.allow_empty_core),
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        except ReconciliationFailedError as exc:
            print(
                json.dumps(
                    {"ok": False, "error": str(exc), "reconciliation": exc.reconciliation},
                    ensure_ascii=False,
                    indent=2,
                ),
                file=sys.stderr,
            )
            return 1
        except Exception as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
