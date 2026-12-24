"""待办流转、延期审批共用同一把任务锁，完结时同步释放在途状态。"""
from sqlalchemy import and_, case, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import ScalarSelect

from ..models import ExtensionRequest, LossOrderDetail, SkuPalletRecord, WorkItem
from ..scope import DataScope
from .response_cache import CLOSED_WORK_ITEM_STATUSES, get_data_version, get_task_version, scope_signature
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


def record_identity(row) -> list:
    identity = [row.__tablename__, row.id, row.sku, row.country, row.shop_name, row.platform,
                row.operator_name, row.supervisor_name, row.warehouse_type, row.goods_tier, row.inventory_bucket]
    if isinstance(row, LossOrderDetail):
        return [*identity, row.order_id, row.biz_date, row.scope_profile]
    return [*identity, row.updated_at.isoformat()]


def capture_task_links(db: Session, item_id: int, original=None) -> dict:
    """在持有任务锁时冻结本次闭环将释放的关联，避免撤销时误恢复历史记录。"""
    def linked(model):
        query = select(model).where(model.dispatched_item_id == item_id).with_for_update()
        identities = (record_identity(row) for row in db.scalars(query.execution_options(populate_existing=True)))
        return [identity for identity in identities if original is None or original == identity]

    return {
        "sku_records": linked(SkuPalletRecord), "loss_records": linked(LossOrderDetail),
        "warehouse_revision": str(get_data_version(db)[2]),
        "extension_ids": list(db.scalars(select(ExtensionRequest.id).where(
            ExtensionRequest.work_item_id == item_id, ExtensionRequest.status == "pending").with_for_update())),
    }


def restore_task_links(db: Session, item_id: int, marker: dict) -> None:
    same_revision = marker.get("warehouse_revision") == str(get_data_version(db)[2])
    for key, model in (("sku_records", SkuPalletRecord), ("loss_records", LossOrderDetail)):
        records = {identity[1]: identity for identity in marker.get(key, [])} if same_revision else {}
        ids = list(records)
        for start in range(0, len(ids), 900):
            query = select(model).where(
                model.id.in_(ids[start:start + 900]), model.dispatched_item_id.is_(None)
            ).with_for_update().execution_options(populate_existing=True)
            valid = [r.id for r in db.scalars(query) if record_identity(r) == records[r.id]]
            if not valid:
                continue
            stmt = update(model).where(model.id.in_(valid), model.dispatched_item_id.is_(None)).values(dispatched_item_id=item_id)
            if model is SkuPalletRecord:
                stmt = stmt.values(updated_at=SkuPalletRecord.updated_at)
            db.execute(stmt)
    if marker.get("extension_ids"):
        db.execute(update(ExtensionRequest).where(
            ExtensionRequest.id.in_(marker["extension_ids"]), ExtensionRequest.work_item_id == item_id,
            ExtensionRequest.status == "expired", ExtensionRequest.decided_at.is_(None),
            ExtensionRequest.decided_by.is_(None),
        ).values(status="pending"))
