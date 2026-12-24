"""将 S2、S3、A6 当前人工处理清单按源业务日、责任人、类别聚合。"""
import json
import logging
import threading
from collections import Counter
from time import monotonic
from weakref import WeakKeyDictionary

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import load_settings
from ..erp_matcher import resolve_erp_owner
from ..models import User, WorkBatch, WorkItem, WorkItemEvent, utcnow
from ..time_utils import bj_today
from .effect_evidence import task_metrics
from .hermes_automation_hub import get_shipped_loss_snapshot, select_shipped_date
from .real_data_ingestor import _parse_bj_datetime, get_big_goods_exec_snapshot, get_unshipped_snapshot, select_unshipped_shift
from .response_cache import CLOSED_WORK_ITEM_STATUSES, bump_data_version
from .task_closure import begin_sqlite_write, release_closed_task

_CARDS = {
    "reprice_failed": ("今日调价失败需人工处理", "条", "pallet.repricing", "open"),
    "unshipped_loss": ("今日未发货异常需跟进", "项", "loss.unshipped", "pending"),
    "loss_order": ("今日已发货亏损需人工改价", "条", "loss.shipped", "failed"),
}
_last_check = WeakKeyDictionary()
_lock = threading.Lock()


def _sources():
    # 缺表或缺明细不能证明归零；S1 只有汇总，调价异常页使用 S2 明细。
    snap = get_big_goods_exec_snapshot()
    execution = snap.get("payload") or {}
    details = execution.get("exception_rows")
    counts = execution.get("status_counts") or {}
    expected = counts.get("failed") or counts.get("not_entered") or (execution.get("row_counts") or {}).get("exception_rows")
    if isinstance(details, list) and (details or not expected):
        rows = [r for r in details
                if r.get("status") in ("failed", "not_entered") and not r.get("closed")]
        yield "reprice_failed", snap, execution, rows, {}

    snap = get_unshipped_snapshot()
    shift = select_unshipped_shift(snap) or {}
    stats = next((r.get("stats") for r in shift.get("routes") or [] if r.get("key") == "manual_handoff"), None) or {}
    counts = shift.get("row_counts") or {}
    groups = {"exception_owners": "exception_orders", "void_shops": "void_orders"}
    if all(isinstance(shift.get(group), list) and
           (shift[group] or not (stats.get(group) or stats.get(orders) or counts.get(group) or counts.get(orders)))
           for group, orders in groups.items()):
        rows = [r for group in groups for r in shift[group] if (r.get("pending_orders") or 0) > 0]
        yield "unshipped_loss", snap, shift, rows, {"run_day": shift.get("run_day"), "shift": shift.get("shift_key")}

    snap = get_shipped_loss_snapshot()
    latest = select_shipped_date(snap) or {}
    rows = (latest.get("items") or {}).get("failed")
    expected = (latest.get("workbook_summary") or {}).get("failed_manual_count")
    if isinstance(rows, list) and (rows or not expected):
        yield "loss_order", snap, latest, rows, {}


def _version(snap, data):
    meta = snap.get("source_meta") or {}
    if meta.get("status") not in ("fresh", "stale"):
        return None
    generated = _parse_bj_datetime(data.get("completed_at") or data.get("generated_at") or meta.get("generated_at"))
    raw_day = (data.get("run_day") or data.get("ship_date") or data.get("batch_date") or data.get("data_as_of")
               or (snap.get("payload") or {}).get("latest_date") or meta.get("data_as_of"))
    day = _parse_bj_datetime(str(raw_day)) if raw_day else generated
    if day is None:
        return None
    return [day.date().isoformat(), generated.isoformat() if generated else ""]


def _aggregate(db, active, rows, extra, resolved):
    anchors = {}
    counts = Counter()
    unmatched = False
    for row in rows:
        owner = active.get(row.get("owner_user_id"))
        name = row.get("owner_name") or row.get("operator_name")
        if not row.get("owner_user_id"):
            for candidate in (row.get("owner_raw") or row.get("operator_raw"), row.get("salesperson_raw") or name):
                if not candidate:
                    continue
                if candidate not in resolved:
                    resolved[candidate] = resolve_erp_owner(db, candidate).user
                owner = resolved[candidate]
                if owner:
                    break
        if not owner:
            # 明确指向离职账号的行不影响其他在职责任人的清零判断。
            unmatched |= not bool(row.get("owner_user_id"))
            continue
        key = owner.id
        counts[key] += 1
        anchors.setdefault(key, {
            "highlight_key": row.get("sku_row_key") or row.get("row_key") or "",
            "search": name or owner.display_name, "extra": extra,
        })
    return counts, anchors, unmatched


def _archive(db, wi):
    wi.status = "failed_archived"
    wi.resolved_at = utcnow()
    wi.note = "最新快照异常已清零自动完结"
    release_closed_task(db, wi.id)
    db.add(WorkItemEvent(work_item_id=wi.id, action="failed_archived", actor_name="系统", note=wi.note))


def sync_daily_routine_todos(db: Session) -> int:
    active = None
    resolved, sources = {}, {}
    for category, snap, data, rows, extra in _sources():
        version = _version(snap, data)
        if version:
            if active is None:
                active = {u.id: u for u in db.execute(select(
                    User.id, User.display_name, User.supervisor_id
                ).where(User.employment_status == "active"))}
            sources[category] = (version, *_aggregate(db, active, rows, extra, resolved))
    if not sources:
        return 0

    # business_key 无唯一索引。空快照也要与并发建单串行，归档与用户勾选共用任务行锁。
    if db.get_bind().dialect.name == "sqlite":
        begin_sqlite_write(db)
    else:
        db.scalar(select(User.id).order_by(User.id).limit(1).with_for_update())
    batches = {b.batch_date: b for b in db.scalars(select(WorkBatch).where(
        WorkBatch.module_type == "daily_routine").execution_options(populate_existing=True))}
    # 各业务日批次保存已接收的源时间，清零后也能拒绝历史回放。
    versions = {}
    for batch in batches.values():
        for category, version in json.loads(batch.summary_json).get("source_versions", {}).items():
            versions[category] = max(versions.get(category, []), version)
    # 升级前的批次没有 source_versions，仍按既有卡片上的业务日期拒绝倒退。
    if any("source_versions" not in b.summary_json for b in batches.values()):
        for category, key in db.execute(select(WorkItem.source_category, WorkItem.business_key).where(
            WorkItem.item_type == "daily_routine", WorkItem.business_key.startswith("auto_routine:")
        )):
            versions[category] = max(versions.get(category, []), [key.split(":")[1], ""])
    changed = 0
    for category, (version, counts, anchors, unmatched) in sources.items():
        day = version[0]
        previous = versions.get(category, [])
        if version < previous:
            continue
        prefix = f"auto_routine:{day}:{category}:"
        existing = {w.business_key: w for w in db.scalars(select(WorkItem).where(
            WorkItem.item_type == "daily_routine", WorkItem.source_category == category,
            WorkItem.status.notin_(CLOSED_WORK_ITEM_STATUSES) | WorkItem.business_key.startswith(prefix)
        ).order_by(WorkItem.id).with_for_update().execution_options(populate_existing=True))}
        batch = batches.get(day)
        if not batch:
            batch = WorkBatch(module_type="daily_routine", title=f"{day} 每日自动待办", batch_date=day)
            db.add(batch)
            db.flush()
            batches[day] = batch
        if version != previous or "source_versions" not in batch.summary_json:
            summary = json.loads(batch.summary_json)
            summary.setdefault("source_versions", {})[category] = version
            batch.summary_json = json.dumps(summary, ensure_ascii=False)
        for wi in existing.values():
            if wi.status in CLOSED_WORK_ITEM_STATUSES or wi.assignee_id in counts or unmatched:
                continue
            if (task_metrics(wi).get("routine_date") or "") <= day:
                _archive(db, wi)
                changed += 1
        for uid, count in counts.items():
            key = f"{prefix}u{uid}"
            wi = existing.get(key)
            reopened = False
            if wi and wi.status in CLOSED_WORK_ITEM_STATUSES:
                if wi.status != "failed_archived" or version <= previous or wi.note != "最新快照异常已清零自动完结":
                    continue
                # 同一业务日后续班次再次出现异常时复用原卡，人工勾选的已办卡保持关闭。
                wi.status, wi.resolved_at, wi.note = "pending", None, ""
                db.add(WorkItemEvent(work_item_id=wi.id, action="pending", actor_name="系统", note="最新快照再次出现异常"))
                reopened = True
            owner = active[uid]
            if not wi:
                wi = WorkItem(batch_id=batch.id, item_type="daily_routine", source_category=category,
                              business_key=key, assignee_id=uid, supervisor_id=owner.supervisor_id,
                              original_assignee_name=owner.display_name)
                db.add(wi)
            title, unit, page, scene = _CARDS[category]
            metrics = task_metrics(wi)
            updated = {**metrics, "auto_routine": True, "routine_date": day, "item_count": count,
                       "data_page": page, "scene": scene, **anchors[uid]}
            if reopened or updated != metrics:
                wi.title = f"{title}（{count} {unit}）"
                wi.metrics_json = json.dumps(updated, ensure_ascii=False)
                changed += 1
    db.commit()
    if changed:
        bump_data_version()
    return changed


def _stamp():
    root = load_settings().real_snapshot_cache_dir
    paths = [root / "big_goods_exec.json", root / "unshipped", root / "automation_hub" / "shipped_loss_daily.json"]
    return bj_today(), tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in paths)


def refresh_routine_todos(db: Session, *, force=False):
    try:
        with _lock:
            engine = db.get_bind()
            stamp, until = _last_check.get(engine, (None, 0))
            if not force and monotonic() < until and stamp == _stamp():
                return
            sync_daily_routine_todos(db)
            _last_check[engine] = (_stamp(), monotonic() + 600)
    except Exception:
        db.rollback()
        logging.getLogger(__name__).exception("每日待办同步失败")
