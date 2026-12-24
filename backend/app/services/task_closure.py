"""待办流转、延期审批共用同一把任务锁，完结时同步释放在途状态。"""
import json

from sqlalchemy import and_, case, func, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import ScalarSelect

from ..models import ExtensionRequest, LossOrderDetail, SkuPalletRecord, SystemSetting, WorkItem
from ..scope import DataScope
from .dispatch_guard import is_panel_source
from .effect_evidence import task_metrics
from .response_cache import CLOSED_WORK_ITEM_STATUSES, get_task_version, scope_signature
from .singleflight import SingleFlight

_DISPATCH_READS = SingleFlight()


def _open_task_ids():
    return select(WorkItem.id).where(WorkItem.status.not_in(CLOSED_WORK_ITEM_STATUSES))


def active_dispatch_id(column):
    """读取时屏蔽历史悬挂引用，保留原始记录。"""
    return case((column.in_(_open_task_ids()), column), else_=None).label("dispatched_item_id")


def refresh_dispatch_links(db: Session, model, scope: DataScope, items: list[dict], data_version: tuple) -> None:
    """只对已裁剪的当页行回填在途引用，冷请求与并发等待者也读取最新值。"""
    if not items:
        return
    ids = tuple(item["id"] for item in items)
    key = (data_version, get_task_version(), model, scope_signature(scope), ids)

    def fetch():
        query = select(model.id, active_dispatch_id(model.dispatched_item_id)).where(model.id.in_(ids))
        if scope.display_names is not None:
            query = query.where(model.operator_name.in_(scope.display_names))
        return dict(db.execute(query).all())

    # 不持久缓存。同版本的并发读可合并，提交后的新请求不会等待或复用旧在途查询。
    live = _DISPATCH_READS.run(key, fetch)
    for item in items:
        item["dispatched_item_id"] = live.get(item["id"])


def pending_extension_clause():
    """历史完结单即使仍存 pending 记录，也不进入审批、交接和待办统计。"""
    return and_(ExtensionRequest.status == "pending", ExtensionRequest.work_item_id.in_(_open_task_ids()))


def begin_sqlite_write(db: Session) -> None:
    # SQLite 不支持 FOR UPDATE，在读取状态之前取得写锁。已有写事务无需重复 BEGIN。
    if db.get_bind().dialect.name == "sqlite":
        conn = db.connection()
        if not conn.connection.driver_connection.in_transaction:
            conn.exec_driver_sql("BEGIN IMMEDIATE")


def lock_work_item(db: Session, item_id: int | ScalarSelect[int]) -> WorkItem | None:
    begin_sqlite_write(db)
    return db.scalar(
        select(WorkItem).where(WorkItem.id == item_id).with_for_update().execution_options(populate_existing=True)
    )


def release_closed_task(db: Session, item_id: int) -> None:
    """同事务仅失效未决申请、解绑仍指向本单的引用，不改变业务数据的新鲜度。"""
    db.execute(
        update(ExtensionRequest)
        .where(ExtensionRequest.work_item_id == item_id, ExtensionRequest.status == "pending")
        .values(status="expired")
    )
    db.execute(
        update(SkuPalletRecord)
        .where(SkuPalletRecord.dispatched_item_id == item_id)
        .values(dispatched_item_id=None, updated_at=SkuPalletRecord.updated_at)
    )
    db.execute(
        update(LossOrderDetail).where(LossOrderDetail.dispatched_item_id == item_id).values(dispatched_item_id=None)
    )


_RECORD_FIELDS = ("sku", "country", "shop_name", "platform", "operator_name", "supervisor_name",
                  "warehouse_type", "goods_tier", "inventory_bucket")
_LOSS_FIELDS = (*_RECORD_FIELDS, "order_id", "biz_date", "scope_profile")


def record_identity(row) -> list:
    fields = _LOSS_FIELDS if isinstance(row, LossOrderDetail) else _RECORD_FIELDS
    identity = [row.__tablename__, row.id, *(getattr(row, field) for field in fields)]
    return identity if isinstance(row, LossOrderDetail) else [*identity, row.updated_at.isoformat()]


def dispatch_candidate(wi: WorkItem, original=None):
    """换批回填和旧单撤销共用业务键。跨批次主键和货盘更新时间不能作为业务键。"""
    if not wi.sku or not wi.country or not wi.original_assignee_name:
        return None
    loss = wi.source_category == "loss_order"
    if not loss and wi.source_category not in ("pallet_accrual", "inventory_alert", "clearance_lag"):
        return None
    model = LossOrderDetail if loss else SkuPalletRecord
    metrics = task_metrics(wi) if original is None else {"_record_identity": original}
    if "_record_identity" in metrics:
        original = metrics["_record_identity"]
        fields = _LOSS_FIELDS if loss else _RECORD_FIELDS
        if (not isinstance(original, list) or len(original) != len(fields) + (2 if loss else 3)
                or original[0] != model.__tablename__ or original[2:5] != [wi.sku, wi.country, wi.shop_name]):
            return None
        keys = dict(zip(fields, original[2:]))
    else:
        # 旧版明细派单以 highlight_key 保存订单号。无订单号或改派前归属不明时不推断。
        ref = metrics.get("ref_key") or wi.business_key.removeprefix("snap:")
        if is_panel_source(ref, metrics.get("data_page"), metrics.get("source_tab")):
            return None
        extra = metrics.get("extra", {})
        if not isinstance(extra, dict) or extra.get("record_owner", wi.original_assignee_name) != wi.original_assignee_name:
            return None
        keys = dict(sku=wi.sku, country=wi.country, shop_name=wi.shop_name, operator_name=wi.original_assignee_name)
        if wi.platform:
            keys["platform"] = wi.platform
        if loss:
            order = metrics.get("highlight_key") or metrics.get("order_id") or extra.get("order_id")
            if not wi.shop_name or not isinstance(order, str) or not order.strip():
                return None
            keys.update(order_id=order, scope_profile="F01")
            if "biz_date" in metrics or "biz_date" in extra:
                keys["biz_date"] = metrics.get("biz_date", extra.get("biz_date"))
        elif metrics.get("highlight_key", wi.sku) != wi.sku:
            return None
        if any(m.get(k, value) != value for m in (metrics, extra) for k, value in keys.items()):
            return None
    if not all(isinstance(value, str) for value in keys.values()):
        return None
    # 先在全量候选里判唯一，再判断是否空闲；不能靠已关联状态消除歧义。
    unique_id = (select(func.min(model.id)).filter_by(**keys).group_by(model.sku)
                 .having(func.count() == 1).scalar_subquery())
    return model, unique_id


def _warehouse_revision(db: Session) -> list | None:
    raw = db.scalar(select(SystemSetting.value_json).where(SystemSetting.key == "warehouse_sync_status"))
    if raw is None:
        return []
    try:
        status = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(status, dict):
        return None
    if set(status) == {"last_error"}:
        return []  # 首次导入即拒收，仍是原本地批次。
    if status.get("mode") != "warehouse" or not status.get("synced_at"):
        return None
    return [status.get("import_id"), status["synced_at"], status.get("bundle_sha256")]


def capture_task_links(db: Session, item_id: int, original=None) -> dict:
    """在持有任务锁时冻结本次闭环将释放的关联，避免撤销时误恢复历史记录。"""
    candidate = dispatch_candidate(db.get(WorkItem, item_id), original)
    identity = None
    if candidate:
        model, unique_id = candidate
        query = select(model).where(model.id == unique_id, model.dispatched_item_id == item_id).with_for_update()
        row = db.scalar(query.execution_options(populate_existing=True))
        if row is not None:
            # 回填后的同一业务明细可能已换主键。勾选至撤销之间则要求整行身份与批次均未变。
            identity = record_identity(row)
    return {
        "record": identity,
        "warehouse_revision": _warehouse_revision(db) if identity else None,
        "extension_ids": list(db.scalars(select(ExtensionRequest.id).where(
            ExtensionRequest.work_item_id == item_id, ExtensionRequest.status == "pending").with_for_update())),
    }


def restore_task_links(db: Session, item_id: int, marker: dict) -> None:
    identity, revision = marker.get("record"), marker.get("warehouse_revision")
    if identity and revision is not None and (candidate := dispatch_candidate(db.get(WorkItem, item_id))):
        model, unique_id = candidate
        query = select(model).where(model.id == unique_id, model.dispatched_item_id.is_(None)).with_for_update()
        row = db.scalar(query.execution_options(populate_existing=True))
        # 先锁明细再读版本，避免查版本和取行之间发生成功换批。
        if row is not None and record_identity(row) == identity and _warehouse_revision(db) == revision:
            stmt = update(model).where(model.id == row.id, model.dispatched_item_id.is_(None)).values(dispatched_item_id=item_id)
            if model is SkuPalletRecord:
                stmt = stmt.values(updated_at=SkuPalletRecord.updated_at)
            db.execute(stmt)
    if marker.get("extension_ids"):
        db.execute(update(ExtensionRequest).where(
            ExtensionRequest.id.in_(marker["extension_ids"]), ExtensionRequest.work_item_id == item_id,
            ExtensionRequest.status == "expired", ExtensionRequest.decided_at.is_(None),
            ExtensionRequest.decided_by.is_(None),
        ).values(status="pending"))
