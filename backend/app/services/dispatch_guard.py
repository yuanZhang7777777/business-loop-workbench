"""派单前在事务中复核页面记录。同步重建后数字主键可能指向另一对象。"""
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..erp_matcher import resolve_erp_owner
from ..models import LossOrderDetail, SkuPalletRecord, WorkItem
from ..scope import DataScope
from .response_cache import CLOSED_WORK_ITEM_STATUSES


def is_panel_source(ref_key, data_page, source_tab) -> bool:
    return str(ref_key or "").strip().startswith("sku_panel:") or any(
        str(page or "").strip() == "pallet.panel_trend" for page in (data_page, source_tab)
    )


def panel_owner(db: Session, scope: DataScope, target) -> str | None:
    # 旧客户端未提供销售员，不能把改派后的责任人冻结成原销售员。
    if "seller" not in (target.extra or {}):
        return None
    seller = target.extra["seller"]
    if not isinstance(seller, str) or not seller.strip():
        return ""
    match = resolve_erp_owner(db, seller)
    if not match.user or match.match_rule == "prefix_match":
        return ""
    if scope.user_ids is not None and match.user.id not in scope.user_ids:
        raise HTTPException(403, "货盘原销售员超出权限范围")
    return match.user.display_name


def dispatch_record(db: Session, scope: DataScope, target, assignee):
    sku_id, loss_id = target.sku_record_id, target.loss_order_id
    if sku_id is None and loss_id is None:
        return None
    conflict = HTTPException(409, "记录已更新、超出权限或已被派单，请刷新看板后重试")
    if sku_id is not None and loss_id is not None:
        raise conflict
    model = SkuPalletRecord if sku_id is not None else LossOrderDetail
    query = select(model).where(model.id == (sku_id if sku_id is not None else loss_id),
                                model.sku == target.sku, model.country == target.country,
                                model.shop_name == target.shop_name)
    if scope.display_names is not None:
        query = query.where(model.operator_name.in_(scope.display_names))
    if target.platform:
        query = query.where(model.platform == target.platform)
    extra = target.extra or {}
    owner = extra.get("record_owner", assignee.display_name)
    if not isinstance(owner, str) or not owner.strip():
        raise conflict
    if owner != assignee.display_name and (extra.get("record_reassigned") is not True or scope.level not in {"team", "all"}):
        raise conflict
    query = query.where(model.operator_name == owner)
    if loss_id is not None:
        if target.source_category != "loss_order" or not target.highlight_key:
            raise conflict
        query = query.where(model.order_id == target.highlight_key, model.scope_profile == "F01")
        if isinstance(extra.get("biz_date"), str):
            query = query.where(model.biz_date == extra["biz_date"])
    elif target.source_category not in {"inventory_alert", "pallet_accrual"}:
        raise conflict
    row = db.scalar(query.with_for_update().execution_options(populate_existing=True))
    if row is None:
        raise conflict
    return row


def link_dispatch_record(db: Session, row, item_id: int):
    if row is None:
        return
    if row.dispatched_item_id is not None:
        linked = db.get(WorkItem, row.dispatched_item_id)
        if linked and linked.status not in CLOSED_WORK_ITEM_STATUSES:
            raise HTTPException(409, "该记录已关联在途待办，请刷新看板后重试")
    if isinstance(row, SkuPalletRecord):
        # 派单不改变货盘快照业务日。
        db.execute(update(SkuPalletRecord).where(SkuPalletRecord.id == row.id)
                   .values(dispatched_item_id=item_id, updated_at=SkuPalletRecord.updated_at))
    else:
        row.dispatched_item_id = item_id
        db.flush()
