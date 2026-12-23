"""待办流转、延期审批共用同一把任务锁，完结时同步释放在途状态。"""
from sqlalchemy import and_, case, select, update
from sqlalchemy.orm import Session
from sqlalchemy.sql.selectable import ScalarSelect

from ..models import ExtensionRequest, LossOrderDetail, SkuPalletRecord, WorkItem
from .response_cache import CLOSED_WORK_ITEM_STATUSES


def _open_task_ids():
    return select(WorkItem.id).where(WorkItem.status.not_in(CLOSED_WORK_ITEM_STATUSES))


def active_dispatch_id(column):
    """读取时屏蔽历史悬挂引用，保留原始记录。"""
    return case((column.in_(_open_task_ids()), column), else_=None).label("dispatched_item_id")


def pending_extension_clause():
    """历史完结单即使仍存 pending 记录，也不进入审批、交接和待办统计。"""
    return and_(ExtensionRequest.status == "pending", ExtensionRequest.work_item_id.in_(_open_task_ids()))


def lock_work_item(db: Session, item_id: int | ScalarSelect[int]) -> WorkItem | None:
    # SQLite 不支持 FOR UPDATE，在读取状态之前取得写锁。已有写事务无需重复 BEGIN。
    if db.get_bind().dialect.name == "sqlite":
        conn = db.connection()
        if not conn.connection.driver_connection.in_transaction:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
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
