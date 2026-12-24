"""Tab ⑤ 已发货亏损订单归因（F01）服务端分页与版本化缓存查询服务。

将原 /api/dashboard/losses 的全表 ORM 扫描与全量序列化下沉为：
1. SQL GROUP BY 聚合三桶计数、主管亏损排行与亏损根因分布（零全表 ORM 实例化）；
2. SQL ORDER BY + LIMIT/OFFSET 仅提取当前页轻量列元组；
3. 接入 response_cache 版本化 LRU 缓存，命中时仅按当页 IDs 刷新实时 dispatched_item_id。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from itertools import groupby
from typing import Any

from fastapi import HTTPException
from sqlalchemy import BigInteger, case, cast, false, func, or_, select
from sqlalchemy.orm import Session

from ..models import LossOrderDetail, ShipmentDailyMetric
from ..query_filters import DashboardFilters, apply_loss_filters
from ..scope import DataScope
from ..time_utils import bj_today
from .task_closure import refresh_dispatch_links
from .response_cache import (
    filters_signature,
    get_data_version,
    response_cache,
    scope_signature,
)

EXEMPT_NORMAL_LOSS = "建议提至3%"
EXEMPT_CLEARANCE_LOSS = "海外仓清仓/淘汰免涨"

_LOSS_PAGE_COLS = (
    LossOrderDetail.id,
    LossOrderDetail.biz_date,
    LossOrderDetail.order_id,
    LossOrderDetail.country,
    LossOrderDetail.platform,
    LossOrderDetail.goods_tier,
    LossOrderDetail.warehouse_type,
    LossOrderDetail.inventory_bucket,
    LossOrderDetail.shop_name,
    LossOrderDetail.supervisor_name,
    LossOrderDetail.operator_name,
    LossOrderDetail.sku,
    LossOrderDetail.exempt_label,
    LossOrderDetail.shipped_qty,
    LossOrderDetail.revenue_cny,
    LossOrderDetail.gross_profit_cny,
    LossOrderDetail.ad_fee_cny,
    LossOrderDetail.shipping_fee_cny,
    LossOrderDetail.refund_cny,
    LossOrderDetail.loss_driver,
)


def _escape_like(keyword: str) -> str:
    return keyword.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def latest_f01_date(db: Session, scope_profile: str = "F01") -> str:
    """有发货但没有亏损的业务日应显示零，仅在发货表无数据时回退。"""
    for model in (ShipmentDailyMetric, LossOrderDetail):
        latest = db.scalar(select(func.max(model.biz_date)).where(model.scope_profile == scope_profile))
        if latest:
            return latest
    return ""


def visible_loss_lines(scope: DataScope, f: DashboardFilters, min_date: str, max_date: str):
    return apply_loss_filters(select(*_LOSS_PAGE_COLS), scope, f, min_date).where(
        LossOrderDetail.scope_profile == f.scope_profile,
        LossOrderDetail.biz_date <= max_date,
    )


def _apply_bucket_and_search(q, bucket_filter: str, kw: str, *, sqlite: bool):
    if bucket_filter == "normal_loss":
        q = q.where(LossOrderDetail.exempt_label == EXEMPT_NORMAL_LOSS)
    elif bucket_filter == "clearance_loss":
        q = q.where(LossOrderDetail.exempt_label == EXEMPT_CLEARANCE_LOSS)
    elif bucket_filter == "exempt_new":
        q = q.where(LossOrderDetail.exempt_label.notin_((EXEMPT_NORMAL_LOSS, EXEMPT_CLEARANCE_LOSS)))
    elif bucket_filter != "all":
        q = q.where(false())

    if kw:
        pat = f"%{_escape_like(kw)}%"
        lower = func.wb_lower if sqlite else func.lower
        columns = (LossOrderDetail.sku, LossOrderDetail.shop_name, LossOrderDetail.operator_name, LossOrderDetail.order_id)
        q = q.where(or_(*(lower(column).like(pat, escape="\\") for column in columns)))
    return q


def _profit_micros():
    # F01 保留到小数点后六位。按微元转整数后求和，汇总结束才舍入到分。
    return cast(func.round(LossOrderDetail.gross_profit_cny * 1_000_000), BigInteger)


def _order_loss_query(filtered, group=None, *, negative_only=False):
    """先在各自可见范围内按订单净额结算。同单跨组时不能直接累加各组亏损额。"""
    micros = _profit_micros()
    keys = (LossOrderDetail.order_id,) if group is None else (group, LossOrderDetail.order_id)
    orders = filtered.with_only_columns(*keys, func.sum(micros).label("net")).group_by(*keys).subquery()
    net = orders.c.net
    query = select(func.count(), func.sum(case((net < 0, -net), else_=0)))
    if negative_only:
        query = query.where(net < 0)
    if group is not None:
        key = orders.c[group.key]
        query = query.add_columns(key).group_by(key)
    return query


def _cny(micros) -> float:
    return float(Decimal(micros or 0).scaleb(-6).quantize(Decimal("0.01"), ROUND_HALF_UP))


def order_loss_totals(db: Session, filtered, *, negative_only: bool = False) -> tuple[int, float]:
    """返回可见订单数和净亏损额。复发检查只计净毛利为负的订单。"""
    count, micros = db.execute(_order_loss_query(filtered, negative_only=negative_only)).one()
    return count, _cny(micros)


def grouped_order_losses(db: Session, filtered, group) -> dict[str, tuple[int, float]]:
    return {key: (count, _cny(micros)) for count, micros, key in db.execute(_order_loss_query(filtered, group))}


def overview_order_losses(db: Session, filtered):
    """一次读出订单、主管、运营的净额。同一订单跨组时，按各层自己的净额取亏损。"""
    loss = LossOrderDetail
    keys = loss.order_id, loss.supervisor_name, loss.operator_name
    micros = _profit_micros()
    normal = case((loss.exempt_label == EXEMPT_NORMAL_LOSS, micros))
    query = filtered.with_only_columns(*keys, func.sum(micros), func.sum(normal)).group_by(*keys).order_by(*keys)
    total = normal_total = normal_count = 0
    supervisors, operators = defaultdict(int), defaultdict(int)
    for _, lines in groupby(db.connection().execute(query), key=lambda row: row[0]):
        net = 0
        by_sup, by_op = defaultdict(int), defaultdict(int)
        for _, sup, op, amount, normal_amount in lines:
            net += amount
            if normal_amount is not None:
                by_sup[sup] += normal_amount
                by_op[op] += normal_amount
        total += max(0, -net)
        if by_sup:
            normal_count += 1
            normal_total += max(0, -sum(by_sup.values()))
            for name, amount in by_sup.items():
                supervisors[name] += max(0, -amount)
            for name, amount in by_op.items():
                operators[name] += max(0, -amount)
    return (_cny(total), normal_count, _cny(normal_total),
            {k: _cny(v) for k, v in supervisors.items()}, {k: _cny(v) for k, v in operators.items()})


def _serialize_loss_tuple(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": row[0],
        "biz_date": row[1],
        "order_id": row[2],
        "country": row[3],
        "platform": row[4],
        "goods_tier": row[5],
        "warehouse_type": row[6],
        "inventory_bucket": row[7],
        "shop_name": row[8],
        "supervisor_name": row[9],
        "operator_name": row[10],
        "sku": row[11],
        "exempt_label": row[12],
        "shipped_qty": row[13],
        "revenue_cny": round(float(row[14] or 0.0), 2),
        "gross_profit_cny": round(float(row[15] or 0.0), 2),
        "ad_fee_cny": round(float(row[16] or 0.0), 2),
        "shipping_fee_cny": round(float(row[17] or 0.0), 2),
        "refund_cny": round(float(row[18] or 0.0), 2),
        "loss_driver": row[19],
    }


def get_dashboard_losses(
    db: Session,
    scope: DataScope,
    f: DashboardFilters,
    *,
    bucket_filter: str = "normal_loss",
    search: str = "",
    page: int = 1,
    page_size: int = 15,
    sort_by: str = "gross_profit_cny",
    sort_dir: str = "asc",
) -> dict[str, Any]:
    """查询已发货亏损订单三桶计数、主管排行、根因摘要与当前页明细（带版本化 LRU 缓存）。"""
    kw = search.strip().lower()
    allowed = {"biz_date", "order_id", "shop_name", "sku", "shipped_qty", "revenue_cny",
               "gross_profit_cny", "ad_fee_cny", "shipping_fee_cny", "refund_cny"}
    if sort_by not in allowed or sort_dir not in ("asc", "desc"):
        sort_by, sort_dir = "gross_profit_cny", "asc"
    safe_page = max(1, int(page))
    safe_page_size = max(5, min(100, int(page_size)))

    for _ in range(3):
        version = get_data_version(db)
        result = _read_loss_page(db, scope, f, version, bucket_filter, kw, safe_page, safe_page_size, sort_by, sort_dir)
        if version == get_data_version(db):
            return result
    raise HTTPException(503, "数据正在同步，请稍后刷新亏损明细")


def _read_loss_page(db, scope, f, data_version, bucket_filter, kw, safe_page, safe_page_size, sort_by, sort_dir):
    stats_key = (
        "dashboard.losses",
        data_version,
        scope_signature(scope),
        filters_signature(f, include_days=True),
        bucket_filter,
        kw,
    )
    stats, start, end = response_cache.get_or_compute(
        stats_key, lambda: _loss_statistics(db, scope, f, bucket_filter, kw)
    )

    def page_items():
        offset = (safe_page - 1) * safe_page_size
        if offset >= stats["total"]:
            return []
        filtered = _apply_bucket_and_search(
            visible_loss_lines(scope, f, start, end), bucket_filter, kw,
            sqlite=db.get_bind().dialect.name == "sqlite",
        )
        column = getattr(LossOrderDetail, sort_by)
        empty = column.is_(None)
        if sort_by in {"order_id", "sku", "shop_name", "biz_date"}:
            empty = or_(empty, column == "")
        page_q = filtered.order_by(
            empty.asc(),
            column.desc() if sort_dir == "desc" else column.asc(),
            LossOrderDetail.biz_date.asc(),
            LossOrderDetail.id.asc(),
        ).offset(offset).limit(safe_page_size)
        return [_serialize_loss_tuple(row) for row in db.execute(page_q).tuples()]

    page_key = (*stats_key, safe_page, safe_page_size, sort_by, sort_dir)
    items = response_cache.get_or_compute(page_key, page_items)
    refresh_dispatch_links(db, LossOrderDetail, scope, items, data_version)
    return {**stats, "page": safe_page, "page_size": safe_page_size, "items": items, "data_scope": scope.to_dict()}


def _loss_statistics(db: Session, scope: DataScope, f: DashboardFilters, bucket_filter: str, kw: str):
    latest_date = latest_f01_date(db, f.scope_profile)
    anchor_date = date.fromisoformat(latest_date) if latest_date else bj_today()
    min_date = (anchor_date - timedelta(days=max(0, f.days - 1))).strftime("%Y-%m-%d")

    # 1. 三桶计数（仅按时间窗 + 权限 + 全局筛选，不含 bucket_filter 与 search）
    bucket_counts = {
        "normal_loss": 0,
        "clearance_loss": 0,
        "exempt_new": 0,
        "all": 0,
    }
    base = visible_loss_lines(scope, f, min_date, anchor_date.isoformat())
    bucket_q = base.with_only_columns(
        LossOrderDetail.exempt_label, func.count(LossOrderDetail.id)
    ).group_by(LossOrderDetail.exempt_label)
    for label, cnt_raw in db.execute(bucket_q).all():
        cnt = int(cnt_raw or 0)
        bucket_counts["all"] += cnt
        if label == EXEMPT_NORMAL_LOSS:
            bucket_counts["normal_loss"] += cnt
        elif label == EXEMPT_CLEARANCE_LOSS:
            bucket_counts["clearance_loss"] += cnt
        else:
            bucket_counts["exempt_new"] += cnt

    # 2. 主管亏损排行 + 筛选后总单量 / 总亏损额
    filtered = _apply_bucket_and_search(
        base,
        bucket_filter,
        kw,
        sqlite=db.get_bind().dialect.name == "sqlite",
    )
    total_orders, total_loss = order_loss_totals(db, filtered)
    supervisors = grouped_order_losses(db, filtered, LossOrderDetail.supervisor_name)
    sup_ranking = [
        {"supervisor_name": name, "order_count": count, "loss_cny": amount}
        for name, (count, amount) in supervisors.items()
    ]
    sup_ranking.sort(key=lambda x: (-x["loss_cny"], x["supervisor_name"]))

    # 3. 亏损根因分布
    driver_q = filtered.with_only_columns(
        LossOrderDetail.loss_driver, func.count(LossOrderDetail.id)
    ).group_by(LossOrderDetail.loss_driver)
    top_drivers = sorted(
        [{"driver": drv or "", "count": int(cnt_raw or 0)} for drv, cnt_raw in db.execute(driver_q).all()],
        key=lambda x: (-x["count"], x["driver"]),
    )

    total_rows = sum(d["count"] for d in top_drivers)
    payload = {
        "bucket_filter": bucket_filter,
        "bucket_counts": bucket_counts,
        "total": total_rows,
        "summary": {
            "total_orders": total_orders,
            "total_loss_cny": total_loss,
            "top_drivers": top_drivers,
        },
        "supervisor_ranking": sup_ranking,
    }
    return payload, min_date, anchor_date.isoformat()
