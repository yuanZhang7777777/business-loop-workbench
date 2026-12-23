from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import LossOrderDetail, ShipmentDailyMetric, ShopListingMetric, SkuPalletRecord, UpstreamHealth, iso_utc
from .scope import DataScope
from .time_utils import bj_today


@dataclass
class DashboardFilters:
    days: int = 7
    scope_profile: str = "F01"
    supervisor: str = "all"
    department: str = "all"
    pallet: str = "all"  # all | normal | clearance
    goods_tier: str = "all"
    warehouse_type: str = "all"
    platform: str = "all"
    country: str = "all"
    age_bucket: str = "all"  # all | new_60 | old_60
    accrual_only: bool = False

    def is_filtered(self) -> bool:
        return any(
            [
                self.supervisor != "all",
                self.department != "all",
                self.pallet != "all",
                self.goods_tier != "all",
                self.warehouse_type != "all",
                self.platform != "all",
                self.country != "all",
                self.age_bucket != "all",
                self.accrual_only,
            ]
        )

    def summary_label(self) -> str:
        day_txt = "昨日" if self.days == 1 else f"近{self.days}天"
        parts = [day_txt]
        if self.supervisor != "all":
            parts.append(f"主管：{self.supervisor}")
        if self.department != "all":
            parts.append(self.department)
        if self.pallet == "normal":
            parts.append("正常货盘")
        elif self.pallet == "clearance":
            parts.append("清仓淘汰盘")
        if self.goods_tier != "all":
            parts.append(self.goods_tier)
        if self.warehouse_type != "all":
            parts.append(self.warehouse_type)
        if self.platform != "all":
            parts.append(self.platform)
        if self.country != "all":
            parts.append(self.country)
        if self.age_bucket == "new_60":
            parts.append("60天内新品")
        elif self.age_bucket == "old_60":
            parts.append("60天以上老品")
        if self.accrual_only:
            parts.append("仅计提款")
        return " · ".join(parts)


def pct(num: float, den: float) -> float:
    if not den:
        return 0.0
    return round(num / den * 100.0, 2)


def apply_ship_filters(q, scope: DataScope, f: DashboardFilters, min_date: str):
    q = q.where(ShipmentDailyMetric.scope_profile == f.scope_profile, ShipmentDailyMetric.biz_date >= min_date)
    if scope.display_names is not None:
        q = q.where(ShipmentDailyMetric.operator_name.in_(scope.display_names))
    if f.supervisor != "all":
        q = q.where(ShipmentDailyMetric.supervisor_name == f.supervisor)
    if f.department != "all":
        q = q.where(ShipmentDailyMetric.unit_name == f.department)
    if f.pallet == "normal":
        q = q.where(ShipmentDailyMetric.inventory_bucket == "正常货盘")
    elif f.pallet == "clearance":
        q = q.where(ShipmentDailyMetric.inventory_bucket == "清仓淘汰盘")
    if f.goods_tier != "all":
        q = q.where(ShipmentDailyMetric.goods_tier == f.goods_tier)
    if f.warehouse_type != "all":
        q = q.where(ShipmentDailyMetric.warehouse_type == f.warehouse_type)
    if f.platform != "all":
        q = q.where(ShipmentDailyMetric.platform == f.platform)
    if f.country != "all":
        q = q.where(ShipmentDailyMetric.country == f.country)
    if f.age_bucket != "all":
        q = q.where(ShipmentDailyMetric.age_bucket == f.age_bucket)
    if f.accrual_only:
        q = q.where(ShipmentDailyMetric.is_accrual.is_(True))
    return q


def apply_shop_listing_filters(q, scope: DataScope, f: DashboardFilters):
    if scope.display_names is not None:
        q = q.where(ShopListingMetric.operator_name.in_(scope.display_names))
    if f.supervisor != "all":
        q = q.where(ShopListingMetric.supervisor_name == f.supervisor)
    if f.department != "all":
        q = q.where(ShopListingMetric.unit_name == f.department)
    if f.goods_tier != "all":
        q = q.where(ShopListingMetric.goods_tier == f.goods_tier)
    if f.warehouse_type != "all":
        q = q.where(ShopListingMetric.warehouse_type == f.warehouse_type)
    if f.platform != "all":
        q = q.where(ShopListingMetric.platform == f.platform)
    if f.country != "all":
        q = q.where(ShopListingMetric.country == f.country)
    return q


def apply_sku_filters(q, scope: DataScope, f: DashboardFilters):
    if scope.display_names is not None:
        q = q.where(SkuPalletRecord.operator_name.in_(scope.display_names))
    if f.supervisor != "all":
        q = q.where(SkuPalletRecord.supervisor_name == f.supervisor)
    if f.department != "all":
        q = q.where(SkuPalletRecord.unit_name == f.department)
    if f.pallet == "normal":
        q = q.where(SkuPalletRecord.inventory_bucket == "正常货盘")
    elif f.pallet == "clearance":
        q = q.where(SkuPalletRecord.inventory_bucket == "清仓淘汰盘")
    if f.goods_tier != "all":
        q = q.where(SkuPalletRecord.goods_tier == f.goods_tier)
    if f.warehouse_type != "all":
        q = q.where(SkuPalletRecord.warehouse_type == f.warehouse_type)
    if f.platform != "all":
        q = q.where(SkuPalletRecord.platform == f.platform)
    if f.country != "all":
        q = q.where(SkuPalletRecord.country == f.country)
    if f.age_bucket == "new_60":
        q = q.where(SkuPalletRecord.listing_days <= 60)
    elif f.age_bucket == "old_60":
        q = q.where(SkuPalletRecord.listing_days > 60)
    if f.accrual_only:
        q = q.where(SkuPalletRecord.is_accrual.is_(True))
    return q


def apply_loss_filters(q, scope: DataScope, f: DashboardFilters, min_date: str):
    q = q.where(LossOrderDetail.biz_date >= min_date)
    if scope.display_names is not None:
        q = q.where(LossOrderDetail.operator_name.in_(scope.display_names))
    if f.supervisor != "all":
        q = q.where(LossOrderDetail.supervisor_name == f.supervisor)
    if f.department != "all":
        q = q.where(LossOrderDetail.unit_name == f.department)
    if f.pallet == "normal":
        q = q.where(LossOrderDetail.inventory_bucket == "正常货盘")
    elif f.pallet == "clearance":
        q = q.where(LossOrderDetail.inventory_bucket == "清仓淘汰盘")
    if f.goods_tier != "all":
        q = q.where(LossOrderDetail.goods_tier == f.goods_tier)
    if f.warehouse_type != "all":
        q = q.where(LossOrderDetail.warehouse_type == f.warehouse_type)
    if f.platform != "all":
        q = q.where(LossOrderDetail.platform == f.platform)
    if f.country != "all":
        q = q.where(LossOrderDetail.country == f.country)
    if f.age_bucket == "new_60":
        q = q.where(LossOrderDetail.is_new_product.is_(True))
    elif f.age_bucket == "old_60":
        q = q.where(LossOrderDetail.is_new_product.is_(False))
    if f.accrual_only:
        q = q.where(LossOrderDetail.is_accrual.is_(True))
    return q


def revenue_30d_min_date(latest_date: str) -> str:
    """按最新业务日回溯固定 30 个自然日（含最新日共 30 天），不受页面 days 筛选影响。"""
    try:
        latest_dt = date.fromisoformat(latest_date)
        return (latest_dt - timedelta(days=29)).strftime("%Y-%m-%d")
    except Exception:
        return (bj_today() - timedelta(days=30)).strftime("%Y-%m-%d")


def query_revenue_30d(
    db: Session,
    scope: DataScope,
    f: DashboardFilters,
    latest_date: str,
) -> tuple[float, dict[str, float], dict[str, float]]:
    """按当前权限与筛选条件查询固定近 30 天发货总营收，并按主管 / 运营拆分。"""
    min_date = revenue_30d_min_date(latest_date)
    q = apply_ship_filters(
        select(
            ShipmentDailyMetric.supervisor_name,
            ShipmentDailyMetric.operator_name,
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0),
        ),
        scope,
        f,
        min_date,
    ).where(ShipmentDailyMetric.biz_date <= latest_date).group_by(
        ShipmentDailyMetric.supervisor_name,
        ShipmentDailyMetric.operator_name,
    )

    total_rev = 0.0
    by_supervisor: dict[str, float] = {}
    by_operator: dict[str, float] = {}
    for sup_name, op_name, rev_sum in db.execute(q).all():
        val = float(rev_sum or 0.0)
        if val <= 0.0:
            continue
        sup_key = (sup_name or "").strip() or "未归属主管"
        op_key = (op_name or "").strip() or "未归属运营"
        total_rev += val
        by_supervisor[sup_key] = by_supervisor.get(sup_key, 0.0) + val
        by_operator[op_key] = by_operator.get(op_key, 0.0) + val

    return total_rev, by_supervisor, by_operator


def build_data_freshness(db: Session, latest_date: str) -> dict:
    """构建统一数仓新鲜度摘要（不暴露底层表名或文件路径）。"""
    from .services.hermes_sync import warehouse_imported_at

    health_rows = list(db.scalars(select(UpstreamHealth).where(UpstreamHealth.category == "warehouse")))
    critical_issues = [h for h in health_rows if h.critical_for_release and h.status != "ready"]
    sync_times = [h.last_sync_at for h in health_rows if h.last_sync_at]
    return {
        "ready": bool(health_rows) and not critical_issues,
        "issue_count": len(critical_issues),
        "noncritical_issue_count": sum(not h.critical_for_release and h.status != "ready" for h in health_rows),
        "warehouse_imported_at": warehouse_imported_at(db),
        "latest_sync_at": iso_utc(max(sync_times) if sync_times else None),
        "latest_date": latest_date,
    }
