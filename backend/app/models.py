from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.replace(microsecond=0).isoformat() + "Z"


# ============================================================================
# 1. 组织架构、独立账号会话与顶栏常用入口
# ============================================================================

class Department(Base):
    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dingtalk_dept_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    parent_dingtalk_dept_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    dept_path: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    manager_dingtalk_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    login_name: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="operator", index=True, nullable=False)
    # manager | supervisor | operator | admin | hr
    department_id: Mapped[int | None] = mapped_column(ForeignKey("departments.id"), nullable=True, index=True)
    supervisor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_hr: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    position_title: Mapped[str] = mapped_column(String(80), default="运营", nullable=False)
    dingtalk_userid: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True, index=True)
    employment_status: Mapped[str] = mapped_column(String(32), default="active", index=True, nullable=False)
    # active | handover | resigned | transferred_out
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    has_seen_guide: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)

    department: Mapped[Department | None] = relationship("Department")
    aliases: Mapped[list[UserAlias]] = relationship("UserAlias", back_populates="user", cascade="all, delete-orphan")


class UserAlias(Base):
    __tablename__ = "user_aliases"
    __table_args__ = (UniqueConstraint("alias", name="uq_user_alias_value"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    alias: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship("User", back_populates="aliases")


class SessionToken(Base):
    __tablename__ = "session_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    user: Mapped[User] = relationship("User")


class LoginAttempt(Base):
    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    login_name: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    ip: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)


class PortalLink(Base):
    """顶栏「常用入口」真实系统与权威钉钉表链接（严禁假测试域名）"""
    __tablename__ = "portal_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    category: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # company_system | internal_tool | online_sheet
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    badge: Mapped[str] = mapped_column(String(40), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_updated_note: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ============================================================================
# 2. 全量数仓映射层（对齐 Hermes 4 大全量日更母体）
# ============================================================================

class ShipmentDailyMetric(Base):
    """母体 1：对应 ERP 70 列发货与双毛利/六大费率日表（支持 4 平台 / 6 国 / 按主管自然切分）"""
    __tablename__ = "shipment_daily_metrics"
    __table_args__ = (
        Index("ix_ship_scope_date_tier", "scope_profile", "biz_date", "goods_tier", "inventory_bucket"),
        Index("ix_ship_shop_date", "shop_name", "biz_date"),
        Index("ix_ship_sup_plat_country", "supervisor_name", "platform", "country", "biz_date"),
        Index("ix_ship_scope_date_op", "scope_profile", "biz_date", "operator_name"),
        Index("ix_ship_date_wh_op", "biz_date", "warehouse_type", "operator_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_profile: Mapped[str] = mapped_column(String(16), default="F01", index=True, nullable=False)
    biz_date: Mapped[str] = mapped_column(String(12), index=True, nullable=False)  # YYYY-MM-DD
    week_label: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    # Shopee | TikTok | Lazada | Temu
    goods_tier: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # 大货(15+16部) | 深圳小货(17部) | 纯小货
    warehouse_type: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    # 海外仓 | 国内仓
    inventory_bucket: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    # 正常货盘 | 清仓淘汰盘（国内仓 100% 归正常货盘）
    age_bucket: Mapped[str] = mapped_column(String(16), default="old_60", index=True, nullable=False)
    # new_60 | old_60
    is_accrual: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    is_transition_dept: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    order_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    shipped_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    revenue_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    cost_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    platform_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    first_leg_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ad_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    marketing_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    refund_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shipping_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gross_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # 修正毛利
    deadstock_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # 死库前毛利
    online_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # 上线毛利


@event.listens_for(ShipmentDailyMetric, "init")
def _shipment_default_marketing_fee(_target, _args, kwargs) -> None:
    """兼容旧合成/测试夹具：仅当未显式传入 marketing_fee_cny 时回退为 ad_fee_cny。"""
    if "marketing_fee_cny" not in kwargs and "ad_fee_cny" in kwargs and kwargs["ad_fee_cny"] is not None:
        kwargs["marketing_fee_cny"] = kwargs["ad_fee_cny"]


class ShopListingMetric(Base):
    """母体 2：对应 ERP 店铺主档 + 08:25 Listing 四维统计 + 周刊登率 + 7 天店铺利用率 + VN3pf"""
    __tablename__ = "shop_listing_metrics"
    __table_args__ = (
        Index("ix_shoplist_sup_op", "supervisor_name", "operator_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(120), unique=True, index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="海外仓", nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    shop_status: Mapped[str] = mapped_column(String(24), default="开启", nullable=False)
    is_3pf: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_vn3pf: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    open_days: Mapped[int] = mapped_column(Integer, default=180, nullable=False)
    listing_quota: Mapped[int] = mapped_column(Integer, default=1000, nullable=False)
    total_listings: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    effective_listings: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    hot_listings: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_listings_90d: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    weekly_listing_target: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    weekly_listing_actual: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    utilization_7d_pct: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_zero_order_7d: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class SkuPalletRecord(Base):
    """母体 3：全量商品货盘（SKU × 国家，四维库存 + 单销 + 上架天数 vs 真实库龄 + 11 种 PLM 定位）"""
    __tablename__ = "sku_pallet_records"
    __table_args__ = (
        Index("ix_sku_country_pallet_tier", "country", "inventory_bucket", "goods_tier"),
        Index("ix_sku_operator_accrual", "operator_name", "is_accrual"),
        Index("ix_sku_sup_val", "supervisor_name", "stock_value_cny"),
        Index("ix_sku_op_val", "operator_name", "stock_value_cny"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    sku: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="海外仓", index=True, nullable=False)
    inventory_bucket: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    plm_position: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # 利润款 | 平销款 | 清仓款 | 淘汰款 | 引流款 | 稳定款 | 配件类 等
    rule_code: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), default="", index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    listing_days: Mapped[int] = mapped_column(Integer, default=90, index=True, nullable=False)  # 上架天数
    stock_age_days: Mapped[int] = mapped_column(Integer, default=75, index=True, nullable=False)  # 真实入库库龄
    is_broken_zero: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    daily_sales: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    sales_30d_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overseas_available_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    public_pool_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    overseas_in_transit_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    local_overseas_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unit_cost_cny: Mapped[float | None] = mapped_column(Float, nullable=True)
    stock_value_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    turnover_days: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    margin_rate: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_accrual: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    stock_alert: Mapped[str] = mapped_column(String(32), default="正常", index=True, nullable=False)
    special_tag: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    dispatched_item_id: Mapped[int | None] = mapped_column(ForeignKey("work_items.id", ondelete="SET NULL"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class ClearanceTargetProgress(Base):
    """母体 3：44 运营 / 6 主管月度清仓目标消耗（商品成本+头程）与计提压货进度"""
    __tablename__ = "clearance_target_progress"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    month_tag: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), default="纯小货", nullable=False)
    target_value_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    consumed_value_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    clearance_sales_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    accrual_sku_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    accrual_stock_value_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    zero_sales_accrual_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class JitiDailyTrend(Base):
    """母体 3：4,229 计提产品 15 日滚动库存去化趋势"""
    __tablename__ = "jiti_daily_trends"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    biz_date: Mapped[str] = mapped_column(String(12), unique=True, index=True, nullable=False)
    sku_count: Mapped[int] = mapped_column(Integer, default=4229, nullable=False)
    overseas_avail_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    public_pool_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stock_value_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    daily_consumed_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    zero_sales_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class ClearanceLedgerEntry(Base):
    """《淘汰清仓名单》11 列只读镜像（主写仍在钉钉原表，工作台仅查与跳库存）"""
    __tablename__ = "clearance_ledger_entries"
    __table_args__ = (
        Index("ix_ledger_sku_country_status", "sku", "country", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entry_date: Mapped[str] = mapped_column(String(16), nullable=False)
    sku: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    positioning: Mapped[str] = mapped_column(String(24), default="淘汰款", nullable=False)
    lock_platform: Mapped[str] = mapped_column(String(32), default="全平台(Shopee+TikTok)", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="启用", index=True, nullable=False)
    reason: Mapped[str] = mapped_column(String(64), default="业务确认淘汰", nullable=False)
    creator_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    unlock_date: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    unlock_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    unlock_note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    sync_status: Mapped[str] = mapped_column(String(32), default="synced", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class LossOrderDetail(Base):
    """母体 4：每日亏损订单监控（隔离正常品真亏损 / 清仓淘汰放血 / 60 天免涨）"""
    __tablename__ = "loss_order_details"
    __table_args__ = (
        Index("ix_loss_scope_date_op", "scope_profile", "biz_date", "operator_name"),
        Index("ix_loss_scope_date_sup", "scope_profile", "biz_date", "supervisor_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_profile: Mapped[str] = mapped_column(String(16), default="F01", index=True, nullable=False)
    biz_date: Mapped[str] = mapped_column(String(12), index=True, nullable=False)
    order_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="海外仓", index=True, nullable=False)
    inventory_bucket: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), default="", index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    sku: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    is_new_shop: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_new_product: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_accrual: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    exempt_label: Mapped[str] = mapped_column(String(64), default="建议提至3%", nullable=False)
    # 建议提至3% | 直发60天新店/新品免涨 | 海外仓清仓/淘汰免涨
    shipped_qty: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    revenue_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gross_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ad_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    shipping_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    refund_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    loss_driver: Mapped[str] = mapped_column(String(64), default="营销费率飙升", nullable=False)
    dispatched_item_id: Mapped[int | None] = mapped_column(ForeignKey("work_items.id", ondelete="SET NULL"), nullable=True)


# ============================================================================
# 3. 纯净数据流转闭环：整改待办、流转时间线、效果回验与延期审批
# ============================================================================

class WorkBatch(Base):
    __tablename__ = "work_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    module_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # dashboard_dispatch | adhoc | paste_split
    title: Mapped[str] = mapped_column(String(180), nullable=False)
    batch_date: Mapped[str] = mapped_column(String(20), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="executing", index=True, nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class WorkItem(Base):
    """统一整改待办单：承载发现异常 → 归人处置 → 主管验收 → 次日真数效果回验"""
    __tablename__ = "work_items"
    __table_args__ = (
        Index("ix_workitem_status_assignee", "status", "assignee_id"),
        Index("ix_workitem_status_sup", "status", "supervisor_id"),
        Index("ix_workitem_status_bkey", "status", "business_key"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("work_batches.id", ondelete="CASCADE"), index=True, nullable=False)
    item_type: Mapped[str] = mapped_column(String(40), default="report_followup", index=True, nullable=False)
    # report_followup | adhoc_task
    source_category: Mapped[str] = mapped_column(String(32), default="manual", index=True, nullable=False)
    # risk_alert | loss_order | shop_listing | clearance_lag | inventory_alert | manual
    business_key: Mapped[str] = mapped_column(String(140), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(24), default="", index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(32), default="", index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), default="", index=True, nullable=False)
    sku: Mapped[str] = mapped_column(String(80), default="", index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    original_assignee_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    supervisor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True, nullable=False)
    # pending | in_progress | submitted | verified | returned | failed_archived
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 效果回验字段（建单时冻结基线，次日/次周 Hermes 回流自动更新对比）
    baseline_metric_label: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    baseline_metric_value: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    current_metric_value: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    effect_status: Mapped[str] = mapped_column(String(24), default="pending_check", index=True, nullable=False)
    # pending_check | improved | unchanged | worsened
    effect_summary: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    metrics_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class WorkItemEvent(Base):
    """待办流转时间线：追加留痕，绝不覆盖历史说明"""
    __tablename__ = "work_item_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_item_id: Mapped[int] = mapped_column(ForeignKey("work_items.id", ondelete="CASCADE"), index=True, nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    # created | started | submitted | verified | returned | extension_requested | extension_approved | extension_rejected | effect_checked
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)


class ExtensionRequest(Base):
    __tablename__ = "extension_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    work_item_id: Mapped[int] = mapped_column(ForeignKey("work_items.id", ondelete="CASCADE"), index=True, nullable=False)
    applicant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    escalated_to_managers: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    new_deadline_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True, nullable=False)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    decision_note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# ============================================================================
# 4. 后台数据治理：Hermes 同步哨兵、ERP 认人异常、机器人提醒队列与审计
# ============================================================================

class UpstreamHealth(Base):
    __tablename__ = "upstream_health"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_key: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    source_code: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    category: Mapped[str] = mapped_column(String(24), default="warehouse", nullable=False)
    # warehouse | pipeline
    source_name: Mapped[str] = mapped_column(String(140), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ready", nullable=False)
    # ready | skipped_upstream | degraded
    critical_for_release: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    schedule_note: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    row_count_note: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    detail: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    last_sync_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)


class ErpShopAnomaly(Base):
    __tablename__ = "erp_shop_anomalies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    platform: Mapped[str] = mapped_column(String(32), default="Shopee", nullable=False)
    country: Mapped[str] = mapped_column(String(16), default="TH", nullable=False)
    erp_salesperson: Mapped[str] = mapped_column(String(80), nullable=False)
    anomaly_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    active_sku_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    temp_assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="open", index=True, nullable=False)
    note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class NotificationLog(Base):
    __tablename__ = "notification_logs"
    __table_args__ = (
        Index("ix_notif_status_chan_created", "status", "channel", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    recipient_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    recipient_name: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="sandbox_logged", index=True, nullable=False)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    error: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    actor_name: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    target_type: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    detail_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True, nullable=False)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    updated_by: Mapped[str] = mapped_column(String(80), default="system", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ============================================================================
# 5. M4 经营驾驶舱高仿真明细表（只追加新表，不改任何存量表列）
# ============================================================================

class OrderDailyMetric(Base):
    """M4 板块 1 & 板块 5 订单异动：O01 下单日粒度（日 × 店铺 × 货盘）"""
    __tablename__ = "order_daily_metrics"
    __table_args__ = (
        UniqueConstraint(
            "biz_date",
            "shop_name",
            "warehouse_type",
            "inventory_bucket",
            name="uq_order_daily_v2",
        ),
        Index("ix_order_daily_date_op", "biz_date", "operator_name"),
        Index("ix_order_daily_sup_date", "supervisor_name", "biz_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    biz_date: Mapped[str] = mapped_column(String(12), index=True, nullable=False)  # YYYY-MM-DD（下单日）
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="海外仓", index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), default="纯小货", index=True, nullable=False)
    inventory_bucket: Mapped[str] = mapped_column(String(24), default="正常货盘", index=True, nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), default="", index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    order_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    order_amount_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    revised_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    loss_order_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    loss_amount_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # <= 0
    data_origin: Mapped[str] = mapped_column(String(16), default="synthetic", index=True, nullable=False)


class SkuDailySaleMetric(Base):
    """M4 板块 3 产品/类目 + 板块 4 高退款子 SKU + 板块 5 PROD 热力：F01 发货日粒度（日 × 子 SKU × 店铺 × 货盘）"""
    __tablename__ = "sku_daily_sale_metrics"
    __table_args__ = (
        UniqueConstraint(
            "biz_date",
            "shop_name",
            "warehouse_type",
            "inventory_bucket",
            "sku",
            name="uq_sku_daily_v2",
        ),
        Index("ix_sku_daily_date_sku", "biz_date", "sku"),
        Index("ix_sku_daily_date_country", "biz_date", "country"),
        Index("ix_sku_daily_date_op", "biz_date", "operator_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    biz_date: Mapped[str] = mapped_column(String(12), index=True, nullable=False)  # YYYY-MM-DD（发货日）
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="海外仓", index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), default="纯小货", index=True, nullable=False)
    inventory_bucket: Mapped[str] = mapped_column(String(24), default="正常货盘", index=True, nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), default="", index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    sku: Mapped[str] = mapped_column(String(80), index=True, nullable=False)
    product_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    category_l1: Mapped[str] = mapped_column(String(48), default="", index=True, nullable=False)
    shipped_qty: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    order_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    revenue_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    refund_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gross_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    deadstock_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    data_origin: Mapped[str] = mapped_column(String(16), default="synthetic", index=True, nullable=False)


class FinanceMonthlyMetric(Base):
    """M4 板块 6 月度财报树形表：月度财报粒度（月 × 店铺 × 货盘）"""
    __tablename__ = "finance_monthly_metrics"
    __table_args__ = (
        UniqueConstraint(
            "month",
            "shop_name",
            "warehouse_type",
            "goods_tier",
            "inventory_bucket",
            name="uq_finance_monthly_v2",
        ),
        Index("ix_finance_monthly_month_op", "month", "operator_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    month: Mapped[str] = mapped_column(String(7), index=True, nullable=False)  # YYYY-MM
    platform: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    country: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    warehouse_type: Mapped[str] = mapped_column(String(24), default="海外仓", index=True, nullable=False)
    goods_tier: Mapped[str] = mapped_column(String(32), default="纯小货", index=True, nullable=False)
    inventory_bucket: Mapped[str] = mapped_column(String(24), default="正常货盘", index=True, nullable=False)
    unit_name: Mapped[str] = mapped_column(String(80), default="", index=True, nullable=False)
    supervisor_name: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(64), default="", index=True, nullable=False)
    shop_name: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    revenue_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    refund_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    platform_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)  # 已不含营销
    marketing_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    product_ad_fee_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    gross_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    deadstock_profit_cny: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    order_cnt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    covered_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_partial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    data_origin: Mapped[str] = mapped_column(String(16), default="synthetic", index=True, nullable=False)
