from __future__ import annotations

import calendar
import json
import logging
import random
import zlib
from collections import defaultdict
from datetime import date

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from .. import config as app_config
from ..models import (
    FinanceMonthlyMetric,
    OrderDailyMetric,
    ShipmentDailyMetric,
    SkuDailySaleMetric,
    SkuPalletRecord,
    SystemSetting,
)

logger = logging.getLogger(__name__)

SEED_BASE = 20261214
CHUNK_SIZE = 2000

SYNTH_CATEGORIES: tuple[str, ...] = (
    "家居收纳",
    "厨房用品",
    "手机配件",
    "美妆工具",
    "户外运动",
    "汽车用品",
    "宠物用品",
    "母婴用品",
)


def _stable_hash(text: str) -> int:
    return zlib.crc32(text.encode("utf-8")) & 0xFFFFFFFF


def _prev_year_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def _split_float_exact(total: float, weights: list[float], *, non_negative: bool = False) -> list[float]:
    """按权重拆分浮点总额，末项吃尾差，保证 sum(parts) == round(total, 2)。"""
    n = len(weights)
    target = round(float(total), 2)
    if n == 0:
        return []
    if n == 1:
        return [target]
    w_sum = sum(weights) or float(n)
    norms = [w / w_sum for w in weights]

    parts: list[float] = []
    running = 0.0
    for i in range(n - 1):
        val = round(target * norms[i], 2)
        if non_negative and target >= 0.0:
            val = max(0.0, min(val, round(target - running, 2)))
        parts.append(val)
        running = round(running + val, 2)
    last_val = round(target - running, 2)
    if non_negative and target >= 0.0 and last_val < 0.0:
        last_val = 0.0
    parts.append(last_val)
    return parts


def _split_int_exact(total: int, weights: list[float]) -> list[int]:
    """按权重拆分非负整数总量，末项吃尾差，保证 sum(parts) == total 且各项 >= 0。"""
    n = len(weights)
    target = max(0, int(total))
    if n == 0:
        return []
    if n == 1:
        return [target]
    w_sum = sum(weights) or float(n)
    norms = [w / w_sum for w in weights]

    parts: list[int] = []
    running = 0
    for i in range(n - 1):
        val = int(target * norms[i])
        val = max(0, min(val, target - running))
        parts.append(val)
        running += val
    parts.append(max(0, target - running))
    return parts


def _bulk_insert_chunks(db: Session, model, rows: list[dict]) -> int:
    if not rows:
        return 0
    for start in range(0, len(rows), CHUNK_SIZE):
        db.execute(insert(model), rows[start : start + CHUNK_SIZE])
    return len(rows)


def _load_aggregated_shipments(db: Session) -> list[dict]:
    """从 shipment_daily_metrics 读取并按 (biz_date, shop_name, inventory_bucket) 确定性聚合。"""
    q = (
        select(
            ShipmentDailyMetric.biz_date,
            ShipmentDailyMetric.shop_name,
            ShipmentDailyMetric.inventory_bucket,
            func.max(ShipmentDailyMetric.platform).label("platform"),
            func.max(ShipmentDailyMetric.country).label("country"),
            func.max(ShipmentDailyMetric.warehouse_type).label("warehouse_type"),
            func.max(ShipmentDailyMetric.goods_tier).label("goods_tier"),
            func.max(ShipmentDailyMetric.unit_name).label("unit_name"),
            func.max(ShipmentDailyMetric.supervisor_name).label("supervisor_name"),
            func.max(ShipmentDailyMetric.operator_name).label("operator_name"),
            func.coalesce(func.sum(ShipmentDailyMetric.order_cnt), 0).label("order_cnt"),
            func.coalesce(func.sum(ShipmentDailyMetric.shipped_qty), 0).label("shipped_qty"),
            func.coalesce(func.sum(ShipmentDailyMetric.revenue_cny), 0.0).label("revenue_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.platform_fee_cny), 0.0).label("platform_fee_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.ad_fee_cny), 0.0).label("ad_fee_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.refund_cny), 0.0).label("refund_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.gross_profit_cny), 0.0).label("gross_profit_cny"),
            func.coalesce(func.sum(ShipmentDailyMetric.deadstock_profit_cny), 0.0).label("deadstock_profit_cny"),
        )
        .where(ShipmentDailyMetric.scope_profile == "F01")
        .group_by(
            ShipmentDailyMetric.biz_date,
            ShipmentDailyMetric.shop_name,
            ShipmentDailyMetric.inventory_bucket,
        )
        .order_by(
            ShipmentDailyMetric.biz_date.asc(),
            ShipmentDailyMetric.shop_name.asc(),
            ShipmentDailyMetric.inventory_bucket.asc(),
        )
    )
    out: list[dict] = []
    for row in db.execute(q).all():
        out.append(
            {
                "biz_date": row.biz_date,
                "shop_name": row.shop_name,
                "inventory_bucket": row.inventory_bucket,
                "platform": row.platform or "Shopee",
                "country": row.country or "TH",
                "warehouse_type": row.warehouse_type or "海外仓",
                "goods_tier": row.goods_tier or "纯小货",
                "unit_name": row.unit_name or "",
                "supervisor_name": row.supervisor_name or "",
                "operator_name": row.operator_name or "",
                "order_cnt": int(row.order_cnt or 0),
                "shipped_qty": int(row.shipped_qty or 0),
                "revenue_cny": round(float(row.revenue_cny or 0.0), 2),
                "platform_fee_cny": round(float(row.platform_fee_cny or 0.0), 2),
                "ad_fee_cny": round(float(row.ad_fee_cny or 0.0), 2),
                "refund_cny": round(float(row.refund_cny or 0.0), 2),
                "gross_profit_cny": round(float(row.gross_profit_cny or 0.0), 2),
                "deadstock_profit_cny": round(float(row.deadstock_profit_cny or 0.0), 2),
            }
        )
    return out


def _build_order_daily_rows(ship_rows: list[dict], latest_date: str) -> list[dict]:
    rng = random.Random(SEED_BASE)
    batch: list[dict] = []

    for r in ship_rows:
        h = _stable_hash(r["shop_name"])
        is_latest = r["biz_date"] == latest_date
        swing_factor = 1.0
        if is_latest:
            if h % 11 == 0:
                swing_factor = 0.35
            elif h % 13 == 0:
                swing_factor = 1.9

        base_orders = r["order_cnt"]
        if base_orders <= 0:
            order_cnt = 0
            order_amount = 0.0
            revised_profit = 0.0
            loss_order_cnt = 0
            loss_amount = 0.0
        else:
            order_cnt = max(0, int(round(base_orders * rng.uniform(0.92, 1.10) * swing_factor)))
            if is_latest and h % 13 == 0 and order_cnt == 0:
                order_cnt = 1
            order_amount = round(r["revenue_cny"] * rng.uniform(0.97, 1.08) * swing_factor, 2)
            revised_profit = round(r["gross_profit_cny"] * rng.uniform(0.90, 1.10) * swing_factor, 2)

            is_high_loss = (h % 7 == 0)
            loss_rate = rng.uniform(0.085, 0.14) if is_high_loss else rng.uniform(0.02, 0.07)
            loss_order_cnt = min(order_cnt, int(round(order_cnt * loss_rate)))
            if is_high_loss and order_cnt > 0 and loss_order_cnt == 0:
                loss_order_cnt = 1
            loss_amt_rate = rng.uniform(0.009, 0.016) if is_high_loss else rng.uniform(0.002, 0.006)
            if loss_order_cnt > 0 and order_amount > 0:
                loss_amount = -round(abs(order_amount) * loss_amt_rate, 2)
            else:
                loss_amount = 0.0

        batch.append(
            {
                "biz_date": r["biz_date"],
                "platform": r["platform"],
                "country": r["country"],
                "warehouse_type": r["warehouse_type"],
                "goods_tier": r["goods_tier"],
                "inventory_bucket": r["inventory_bucket"],
                "unit_name": r["unit_name"],
                "supervisor_name": r["supervisor_name"],
                "operator_name": r["operator_name"],
                "shop_name": r["shop_name"],
                "order_cnt": order_cnt,
                "order_amount_cny": order_amount,
                "revised_profit_cny": revised_profit,
                "loss_order_cnt": loss_order_cnt,
                "loss_amount_cny": loss_amount,
                "data_origin": "synthetic",
            }
        )
    return batch


def _build_sku_daily_rows(db: Session, ship_rows: list[dict]) -> list[dict]:
    rng = random.Random(SEED_BASE + 1)

    # 读取每店已有货盘 SKU（只读，不修改）
    pallet_skus_by_shop: dict[str, list[str]] = defaultdict(list)
    seen_shop_sku: set[tuple[str, str]] = set()
    pallet_q = (
        select(SkuPalletRecord.shop_name, SkuPalletRecord.sku)
        .distinct()
        .order_by(SkuPalletRecord.shop_name.asc(), SkuPalletRecord.sku.asc())
    )
    for sname, sku in db.execute(pallet_q).all():
        if not sname or not sku:
            continue
        key = (sname, sku)
        if key not in seen_shop_sku:
            seen_shop_sku.add(key)
            pallet_skus_by_shop[sname].append(sku)

    # 为每个店铺构建固定 SKU 列表、合成品名/一级类目、固定拆分权重与高退款问题 SKU
    shop_names = sorted({r["shop_name"] for r in ship_rows})
    shop_sku_specs: dict[str, dict] = {}
    for sname in shop_names:
        sh = _stable_hash(sname)
        target_cnt = 3 + (sh % 4)  # 3 ~ 6 个 SKU
        skus = list(pallet_skus_by_shop.get(sname, [])[:target_cnt])
        pad_idx = 1
        existing_set = set(skus)
        while len(skus) < target_cnt:
            cand = f"SYN-{sh % 10000:04d}-{pad_idx:02d}"
            pad_idx += 1
            if cand not in existing_set:
                skus.append(cand)
                existing_set.add(cand)

        shop_rng = random.Random(SEED_BASE + (sh % 1_000_000))
        raw_weights = [round(shop_rng.uniform(0.6, 2.8) / (i + 1) ** 0.55, 4) for i in range(len(skus))]
        is_problem_shop = (sh % 6 == 0)
        if is_problem_shop and len(skus) >= 2:
            prob_share = shop_rng.uniform(0.40, 0.60)
            other_w = raw_weights[1:]
            other_sum = sum(other_w) or 1.0
            refund_weights = [prob_share] + [(1.0 - prob_share) * (w / other_sum) for w in other_w]
        else:
            refund_weights = [w * shop_rng.uniform(0.85, 1.15) for w in raw_weights]

        sku_meta: list[tuple[str, str, str]] = []
        for sku in skus:
            kh = _stable_hash(sku)
            cat = SYNTH_CATEGORIES[kh % len(SYNTH_CATEGORIES)]
            pname = f"{cat}·款{(kh % 29) + 1:02d}"
            sku_meta.append((sku, pname, cat))

        shop_sku_specs[sname] = {
            "sku_meta": sku_meta,
            "weights": raw_weights,
            "refund_weights": refund_weights,
        }

    batch: list[dict] = []
    for r in ship_rows:
        spec = shop_sku_specs[r["shop_name"]]
        sku_meta = spec["sku_meta"]
        base_w = spec["weights"]
        ref_w = spec["refund_weights"]

        # 轻微日度扰动，保持固定店内权重骨架同时总和严格守恒
        day_w = [w * rng.uniform(0.92, 1.08) for w in base_w]
        revs = _split_float_exact(r["revenue_cny"], day_w, non_negative=True)
        grosses = _split_float_exact(r["gross_profit_cny"], day_w, non_negative=False)
        deads = _split_float_exact(r["deadstock_profit_cny"], day_w, non_negative=False)
        refunds = _split_float_exact(r["refund_cny"], ref_w, non_negative=True)
        qtys = _split_int_exact(r["shipped_qty"], day_w)
        orders = _split_int_exact(r["order_cnt"], day_w)

        for idx, (sku, pname, cat) in enumerate(sku_meta):
            batch.append(
                {
                    "biz_date": r["biz_date"],
                    "platform": r["platform"],
                    "country": r["country"],
                    "warehouse_type": r["warehouse_type"],
                    "goods_tier": r["goods_tier"],
                    "inventory_bucket": r["inventory_bucket"],
                    "unit_name": r["unit_name"],
                    "supervisor_name": r["supervisor_name"],
                    "operator_name": r["operator_name"],
                    "shop_name": r["shop_name"],
                    "sku": sku,
                    "product_name": pname,
                    "category_l1": cat,
                    "shipped_qty": qtys[idx],
                    "order_cnt": orders[idx],
                    "revenue_cny": revs[idx],
                    "refund_cny": refunds[idx],
                    "gross_profit_cny": grosses[idx],
                    "deadstock_profit_cny": deads[idx],
                    "data_origin": "synthetic",
                }
            )
    return batch


def _build_finance_monthly_rows(ship_rows: list[dict], latest_date: str) -> list[dict]:
    rng = random.Random(SEED_BASE + 2)
    latest_dt = date.fromisoformat(latest_date)

    # 当月 MTD（is_partial=True）+ 前 3 个完整自然月（is_partial=False）
    y, m = latest_dt.year, latest_dt.month
    target_months: list[tuple[int, int, bool]] = [(y, m, True)]
    cy, cm = y, m
    for _ in range(3):
        cy, cm = _prev_year_month(cy, cm)
        target_months.append((cy, cm, False))

    by_shop_bucket: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in ship_rows:
        by_shop_bucket[(r["shop_name"], r["inventory_bucket"])].append(r)

    batch: list[dict] = []
    for (shop_name, inv_bucket) in sorted(by_shop_bucket.keys()):
        rows = by_shop_bucket[(shop_name, inv_bucket)]
        sample = rows[-1]
        total_days = max(1, len(rows))

        avg_rev = sum(r["revenue_cny"] for r in rows) / total_days
        avg_ref = sum(r["refund_cny"] for r in rows) / total_days
        avg_plat = sum(r["platform_fee_cny"] for r in rows) / total_days
        avg_ad = sum(r["ad_fee_cny"] for r in rows) / total_days
        avg_gross = sum(r["gross_profit_cny"] for r in rows) / total_days
        avg_dead = sum(r["deadstock_profit_cny"] for r in rows) / total_days
        avg_orders = sum(r["order_cnt"] for r in rows) / total_days

        rows_by_month: dict[str, list[dict]] = defaultdict(list)
        for r in rows:
            rows_by_month[r["biz_date"][:7]].append(r)

        for (ty, tm, is_partial) in target_months:
            month_str = f"{ty:04d}-{tm:02d}"
            m_rows = rows_by_month.get(month_str, [])
            actual_days = len(m_rows)

            if is_partial:
                # 当月 MTD：严格与 shipment_daily_metrics 当月实数逐分一致
                if actual_days == 0:
                    continue
                rev = round(sum(r["revenue_cny"] for r in m_rows), 2)
                ref = round(sum(r["refund_cny"] for r in m_rows), 2)
                raw_plat = round(sum(r["platform_fee_cny"] for r in m_rows), 2)
                prod_ad = round(sum(r["ad_fee_cny"] for r in m_rows), 2)
                gross = round(sum(r["gross_profit_cny"] for r in m_rows), 2)
                dead = round(sum(r["deadstock_profit_cny"] for r in m_rows), 2)
                orders = int(sum(r["order_cnt"] for r in m_rows))
                covered_days = actual_days
            else:
                days_in_month = calendar.monthrange(ty, tm)[1]
                missing_days = max(0, days_in_month - actual_days)
                factor = rng.uniform(0.85, 1.15)
                rev = round(sum(r["revenue_cny"] for r in m_rows) + avg_rev * missing_days * factor, 2)
                ref = round(sum(r["refund_cny"] for r in m_rows) + avg_ref * missing_days * factor, 2)
                raw_plat = round(sum(r["platform_fee_cny"] for r in m_rows) + avg_plat * missing_days * factor, 2)
                prod_ad = round(sum(r["ad_fee_cny"] for r in m_rows) + avg_ad * missing_days * factor, 2)
                gross = round(sum(r["gross_profit_cny"] for r in m_rows) + avg_gross * missing_days * factor, 2)
                dead = round(sum(r["deadstock_profit_cny"] for r in m_rows) + avg_dead * missing_days * factor, 2)
                orders = int(round(sum(r["order_cnt"] for r in m_rows) + avg_orders * missing_days * factor))
                covered_days = days_in_month

            mkt_ratio = rng.uniform(0.18, 0.30)
            marketing_fee = round(raw_plat * mkt_ratio, 2)
            platform_fee = round(raw_plat - marketing_fee, 2)

            batch.append(
                {
                    "month": month_str,
                    "platform": sample["platform"],
                    "country": sample["country"],
                    "warehouse_type": sample["warehouse_type"],
                    "goods_tier": sample["goods_tier"],
                    "inventory_bucket": inv_bucket,
                    "unit_name": sample["unit_name"],
                    "supervisor_name": sample["supervisor_name"],
                    "operator_name": sample["operator_name"],
                    "shop_name": shop_name,
                    "revenue_cny": rev,
                    "refund_cny": ref,
                    "platform_fee_cny": platform_fee,
                    "marketing_fee_cny": marketing_fee,
                    "product_ad_fee_cny": prod_ad,
                    "gross_profit_cny": gross,
                    "deadstock_profit_cny": dead,
                    "order_cnt": orders,
                    "covered_days": covered_days,
                    "is_partial": is_partial,
                    "data_origin": "synthetic",
                }
            )
    return batch


def _is_warehouse_mode(db: Session) -> bool:
    try:
        row = db.get(SystemSetting, "warehouse_sync_status")
        if not row or not row.value_json:
            return False
        payload = json.loads(row.value_json)
        return isinstance(payload, dict) and payload.get("mode") == "warehouse"
    except Exception as exc:
        db.rollback()
        logger.warning("cockpit_seed check warehouse_sync_status failed: %s", exc)
        return False


def ensure_cockpit_seed(db: Session, *, enabled: bool | None = None) -> dict:
    """M4 驾驶舱 3 张高仿真表无痛增量补种（逐表幂等、独立事务、绝不阻塞启动、绝不碰存量表）。"""
    result: dict = {
        "order_daily": 0,
        "sku_daily": 0,
        "finance_monthly": 0,
        "skipped": [],
    }
    if _is_warehouse_mode(db):
        result["skipped"] = ["order_daily", "sku_daily", "finance_monthly", "warehouse_mode"]
        return result

    backfill_on = app_config.settings.cockpit_synthetic_backfill if enabled is None else bool(enabled)
    if not backfill_on:
        result["skipped"] = ["order_daily", "sku_daily", "finance_monthly"]
        return result

    try:
        ship_cnt = db.scalar(
            select(func.count(ShipmentDailyMetric.id)).where(ShipmentDailyMetric.scope_profile == "F01")
        ) or 0
    except Exception as exc:
        db.rollback()
        logger.warning("cockpit_seed check shipment_daily_metrics failed: %s", exc)
        result["skipped"] = ["order_daily", "sku_daily", "finance_monthly"]
        return result
    if ship_cnt == 0:
        result["skipped"] = ["order_daily", "sku_daily", "finance_monthly"]
        return result

    table_specs = [
        ("order_daily", OrderDailyMetric),
        ("sku_daily", SkuDailySaleMetric),
        ("finance_monthly", FinanceMonthlyMetric),
    ]
    need_tables: list[str] = []
    for key, model in table_specs:
        try:
            cnt = db.scalar(select(func.count(model.id))) or 0
        except Exception as exc:
            db.rollback()
            logger.warning("cockpit_seed check %s failed: %s", key, exc)
            result["skipped"].append(key)
            continue
        if cnt > 0:
            result["skipped"].append(key)
        else:
            need_tables.append(key)

    if not need_tables:
        return result

    try:
        ship_rows = _load_aggregated_shipments(db)
    except Exception as exc:
        db.rollback()
        logger.warning("cockpit_seed load shipments failed: %s", exc)
        return result

    if not ship_rows:
        for key in need_tables:
            result["skipped"].append(key)
        return result

    latest_date = max(r["biz_date"] for r in ship_rows)

    if "order_daily" in need_tables:
        try:
            rows = _build_order_daily_rows(ship_rows, latest_date)
            inserted = _bulk_insert_chunks(db, OrderDailyMetric, rows)
            db.commit()
            result["order_daily"] = inserted
        except Exception as exc:
            db.rollback()
            logger.warning("cockpit_seed order_daily failed: %s", exc, exc_info=True)

    if "sku_daily" in need_tables:
        try:
            rows = _build_sku_daily_rows(db, ship_rows)
            inserted = _bulk_insert_chunks(db, SkuDailySaleMetric, rows)
            db.commit()
            result["sku_daily"] = inserted
        except Exception as exc:
            db.rollback()
            logger.warning("cockpit_seed sku_daily failed: %s", exc, exc_info=True)

    if "finance_monthly" in need_tables:
        try:
            rows = _build_finance_monthly_rows(ship_rows, latest_date)
            inserted = _bulk_insert_chunks(db, FinanceMonthlyMetric, rows)
            db.commit()
            result["finance_monthly"] = inserted
        except Exception as exc:
            db.rollback()
            logger.warning("cockpit_seed finance_monthly failed: %s", exc, exc_info=True)

    return result
