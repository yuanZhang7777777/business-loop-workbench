"""M5 Hermes 数仓包共享契约（纯标准库，Stage 1 抽取与 Stage 2 入库/对账共用）。

契约与流程见 docs/ARCHITECTURE.md §4.4：
- 零外部依赖（不 import sqlalchemy / fastapi / openpyxl / pandas）
- 兼容 Python >= 3.10，可直接随 Stage 1 发送到 Hermes /tmp 只读执行
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Iterator, Mapping, Sequence

SCHEMA_VERSION = "hermes_bundle.v1"
EXTRACTOR_VERSION = "m5.1"
DEFAULT_CHUNK_SIZE = 5000

# ============================================================================
# 10 张表精确列清单（顺序即契约，Stage 1 与 Stage 2 严格逐列对齐）
# ============================================================================

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "shipment_daily": (
        "biz_date",
        "shop_name",
        "platform",
        "country",
        "warehouse_type",
        "goods_tier",
        "inventory_bucket",
        "age_bucket",
        "is_accrual",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "order_cnt",
        "shipped_qty",
        "revenue_cny",
        "cost_cny",
        "platform_fee_cny",
        "first_leg_fee_cny",
        "shipping_fee_cny",
        "product_ad_fee_cny",
        "marketing_fee_cny",
        "refund_cny",
        "gross_profit_cny",
        "deadstock_profit_cny",
        "online_profit_cny",
    ),
    "sku_daily": (
        "biz_date",
        "shop_name",
        "platform",
        "country",
        "warehouse_type",
        "goods_tier",
        "inventory_bucket",
        "sku",
        "product_name",
        "category_l1",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "shipped_qty",
        "order_cnt",
        "revenue_cny",
        "refund_cny",
        "gross_profit_cny",
        "deadstock_profit_cny",
    ),
    "finance_monthly": (
        "month",
        "shop_name",
        "platform",
        "country",
        "warehouse_type",
        "goods_tier",
        "inventory_bucket",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "revenue_cny",
        "refund_cny",
        "platform_fee_cny",
        "marketing_fee_cny",
        "product_ad_fee_cny",
        "gross_profit_cny",
        "deadstock_profit_cny",
        "order_cnt",
        "covered_days",
        "is_partial",
    ),
    "loss_orders": (
        "biz_date",
        "order_id",
        "shop_name",
        "platform",
        "country",
        "warehouse_type",
        "goods_tier",
        "inventory_bucket",
        "sku",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "is_new_shop",
        "is_new_product",
        "is_accrual",
        "exempt_label",
        "shipped_qty",
        "revenue_cny",
        "gross_profit_cny",
        "ad_fee_cny",
        "shipping_fee_cny",
        "refund_cny",
        "loss_driver",
    ),
    "order_daily": (
        "biz_date",
        "shop_name",
        "platform",
        "country",
        "warehouse_type",
        "goods_tier",
        "inventory_bucket",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "order_cnt",
        "order_amount_cny",
        "revised_profit_cny",
        "loss_order_cnt",
        "loss_amount_cny",
    ),
    "sku_pallet": (
        "country",
        "platform",
        "shop_name",
        "sku",
        "goods_tier",
        "warehouse_type",
        "inventory_bucket",
        "plm_position",
        "rule_code",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "listing_days",
        "stock_age_days",
        "is_broken_zero",
        "daily_sales",
        "sales_30d_qty",
        "overseas_available_qty",
        "public_pool_qty",
        "overseas_in_transit_qty",
        "local_overseas_qty",
        "domestic_real_qty",
        "unit_cost_cny",
        "turnover_days",
        "margin_rate",
        "is_accrual",
        "stock_alert",
        "special_tag",
    ),
    "clearance_targets": (
        "month_tag",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "goods_tier",
        "target_value_cny",
        "consumed_value_cny",
        "clearance_sales_cny",
        "accrual_sku_count",
        "accrual_stock_value_cny",
        "zero_sales_accrual_count",
    ),
    "jiti_trends": (
        "biz_date",
        "sku_count",
        "overseas_avail_qty",
        "public_pool_qty",
        "stock_value_cny",
        "daily_consumed_cny",
        "zero_sales_count",
    ),
    "shop_listing": (
        "shop_name",
        "country",
        "platform",
        "goods_tier",
        "warehouse_type",
        "dept_name",
        "biz_owner",
        "salesperson_raw",
        "is_transition_dept",
        "shop_status",
        "is_3pf",
        "is_vn3pf",
        "open_days",
        "listing_quota",
        "total_listings",
        "effective_listings",
        "hot_listings",
        "new_listings_90d",
        "weekly_listing_target",
        "weekly_listing_actual",
        "utilization_7d_pct",
        "is_zero_order_7d",
    ),
    "upstream_batches": (
        "source_key",
        "source_code",
        "category",
        "source_name",
        "status",
        "critical_for_release",
        "schedule_note",
        "row_count_note",
        "detail",
        "last_sync_at",
    ),
}

TABLE_NAMES: tuple[str, ...] = tuple(TABLE_COLUMNS.keys())

# bundle 表名 -> 工作台数据库表名映射
BUNDLE_TO_DB_TABLE: dict[str, str] = {
    "shipment_daily": "shipment_daily_metrics",
    "order_daily": "order_daily_metrics",
    "sku_daily": "sku_daily_sale_metrics",
    "finance_monthly": "finance_monthly_metrics",
    "loss_orders": "loss_order_details",
    "sku_pallet": "sku_pallet_records",
    "clearance_targets": "clearance_target_progress",
    "jiti_trends": "jiti_daily_trends",
    "shop_listing": "shop_listing_metrics",
    "upstream_batches": "upstream_health",
}

# ============================================================================
# 9 项核心对账指标（固定顺序，层 1 与层 2 唯一共用定义）
# ============================================================================

CORE_METRICS: tuple[tuple[str, str], ...] = (
    ("revenue_cny", "总收入"),
    ("refund_cny", "退款2"),
    ("cost_cny", "商品成本"),
    ("platform_fee_cny", "平台费用"),
    ("marketing_fee_cny", "总营销费"),
    ("product_ad_fee_cny", "产品广告费"),
    ("first_leg_fee_cny", "头程运费"),
    ("deadstock_profit_cny", "死库前毛利"),
    ("gross_profit_cny", "修正毛利"),
)

CORE_METRIC_KEYS: tuple[str, ...] = tuple(k for k, _ in CORE_METRICS)
CORE_METRIC_LABELS: dict[str, str] = dict(CORE_METRICS)


class BundleValidationError(ValueError):
    """数仓包结构、版本、列定义或完整性校验失败。"""


# ============================================================================
# 校验与流式 JSONL.GZ 读写
# ============================================================================


def validate_header(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict) or obj.get("kind") != "header":
        raise BundleValidationError("数仓包首行必须为 header 记录")
    version = obj.get("schema_version")
    if version != SCHEMA_VERSION:
        raise BundleValidationError(
            f"数仓包 schema_version 不匹配：期望 {SCHEMA_VERSION}，实际 {version!r}"
        )
    if not isinstance(obj.get("extracted_at"), str) or not obj["extracted_at"].strip():
        raise BundleValidationError("header 缺少有效的 extracted_at 时间戳")
    if not isinstance(obj.get("manifest"), dict):
        raise BundleValidationError("header 缺少 manifest 对象")
    return obj


def validate_columns(table: Any, columns: Any) -> tuple[str, ...]:
    if not isinstance(table, str) or table not in TABLE_COLUMNS:
        raise BundleValidationError(f"未知的数仓包表名：{table!r}")
    expected = TABLE_COLUMNS[table]
    if not isinstance(columns, (list, tuple)) or tuple(columns) != expected:
        raise BundleValidationError(
            f"表 {table} 列清单与契约不符（期望 {len(expected)} 列，实际 {len(columns) if isinstance(columns, (list, tuple)) else 'invalid'} 列）"
        )
    return expected


def validate_footer(obj: Any, actual_counts: Mapping[str, int]) -> dict[str, Any]:
    if not isinstance(obj, dict) or obj.get("kind") != "footer":
        raise BundleValidationError("数仓包缺少 footer 记录（可能传输截断）")
    declared = obj.get("row_counts")
    if not isinstance(declared, dict):
        raise BundleValidationError("footer 缺少 row_counts 对象")
    for table, expected_cnt in declared.items():
        if table not in TABLE_COLUMNS:
            raise BundleValidationError(f"footer 声明了未知表名：{table!r}")
        if not isinstance(expected_cnt, int) or expected_cnt < 0:
            raise BundleValidationError(f"footer 表 {table} 行数非法：{expected_cnt!r}")
        actual_cnt = int(actual_counts.get(table, 0))
        if actual_cnt != expected_cnt:
            raise BundleValidationError(
                f"表 {table} 行数与 footer 不符：声明 {expected_cnt}，实际 {actual_cnt}"
            )
    for table, actual_cnt in actual_counts.items():
        if actual_cnt > 0 and table not in declared:
            raise BundleValidationError(f"表 {table} 有 {actual_cnt} 行但未在 footer.row_counts 中声明")
    recon = obj.get("reconciliation_snapshot")
    if recon is not None and not isinstance(recon, dict):
        raise BundleValidationError("footer.reconciliation_snapshot 必须为对象")
    return obj


def _json_dumps_line(payload: Mapping[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _row_to_list(row: Any, columns: Sequence[str]) -> list[Any]:
    if isinstance(row, Mapping):
        return [row.get(col) for col in columns]
    if isinstance(row, (list, tuple)):
        if len(row) != len(columns):
            raise BundleValidationError(
                f"行宽度与列数不符：期望 {len(columns)}，实际 {len(row)}"
            )
        return list(row)
    raise BundleValidationError(f"不支持的行类型：{type(row).__name__}")


def write_bundle(
    dest: Path | str | BinaryIO,
    header: Mapping[str, Any],
    tables: Mapping[str, Iterable[Any]] | Iterable[tuple[str, Iterable[Any]]],
    reconciliation_snapshot: Mapping[str, Any] | None = None,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    compresslevel: int = 6,
) -> dict[str, int]:
    """将 header + 各表分块行 + footer 流式写入 gzip JSONL，返回实际 row_counts。"""
    hdr = dict(header)
    hdr.setdefault("kind", "header")
    hdr.setdefault("schema_version", SCHEMA_VERSION)
    hdr.setdefault("extractor_version", EXTRACTOR_VERSION)
    validate_header(hdr)

    chunk_limit = max(1, int(chunk_size))
    table_items = list(tables.items()) if isinstance(tables, Mapping) else list(tables)
    row_counts: dict[str, int] = {t: 0 for t in TABLE_NAMES}

    def _emit(gz: gzip.GzipFile) -> None:
        gz.write(_json_dumps_line(hdr))
        for table, row_iter in table_items:
            cols = validate_columns(table, TABLE_COLUMNS.get(table))
            gz.write(_json_dumps_line({"kind": "columns", "table": table, "columns": list(cols)}))
            buf: list[list[Any]] = []
            for row in row_iter:
                buf.append(_row_to_list(row, cols))
                if len(buf) >= chunk_limit:
                    gz.write(_json_dumps_line({"kind": "rows", "table": table, "rows": buf}))
                    row_counts[table] += len(buf)
                    buf = []
            if buf:
                gz.write(_json_dumps_line({"kind": "rows", "table": table, "rows": buf}))
                row_counts[table] += len(buf)

        footer: dict[str, Any] = {
            "kind": "footer",
            "row_counts": row_counts,
            "reconciliation_snapshot": dict(reconciliation_snapshot or {}),
        }
        validate_footer(footer, row_counts)
        gz.write(_json_dumps_line(footer))

    if isinstance(dest, (str, Path)):
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(target, "wb", compresslevel=compresslevel) as gz:
            _emit(gz)
    else:
        with gzip.GzipFile(fileobj=dest, mode="wb", compresslevel=compresslevel) as gz:
            _emit(gz)

    return row_counts


def iter_bundle(source: Path | str | BinaryIO) -> Iterator[tuple[str, Any]]:
    """流式读取并严格校验 .jsonl.gz 数仓包。

    产出事件序列：
    - ("header", dict)
    - ("columns", (table_name, tuple_of_columns))
    - ("rows", (table_name, tuple_of_columns, list_of_row_lists))
    - ("footer", dict)
    """
    def _stream(raw_fp: BinaryIO) -> Iterator[tuple[str, Any]]:
        seen_header = False
        seen_footer = False
        declared_columns: dict[str, tuple[str, ...]] = {}
        actual_counts: dict[str, int] = {t: 0 for t in TABLE_NAMES}

        try:
            with gzip.GzipFile(fileobj=raw_fp, mode="rb") as gz:
                text_stream = io.TextIOWrapper(gz, encoding="utf-8")
                for lineno, raw_line in enumerate(text_stream, 1):
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise BundleValidationError(f"第 {lineno} 行 JSON 解析失败：{exc.msg}") from exc
                    if not isinstance(obj, dict):
                        raise BundleValidationError(f"第 {lineno} 行不是 JSON 对象")
                    kind = obj.get("kind")

                    if not seen_header:
                        hdr = validate_header(obj)
                        seen_header = True
                        yield ("header", hdr)
                        continue

                    if seen_footer:
                        raise BundleValidationError("footer 之后不应再出现额外记录")

                    if kind == "columns":
                        table = obj.get("table")
                        cols = validate_columns(table, obj.get("columns"))
                        declared_columns[table] = cols
                        yield ("columns", (table, cols))
                    elif kind == "rows":
                        table = obj.get("table")
                        if table not in declared_columns:
                            raise BundleValidationError(f"表 {table!r} 在声明 columns 之前出现 rows")
                        cols = declared_columns[table]
                        rows = obj.get("rows")
                        if not isinstance(rows, list):
                            raise BundleValidationError(f"表 {table} rows 字段必须为列表")
                        col_len = len(cols)
                        for r in rows:
                            if not isinstance(r, list) or len(r) != col_len:
                                raise BundleValidationError(
                                    f"表 {table} 存在列宽不匹配的行（期望 {col_len} 列）"
                                )
                        actual_counts[table] = actual_counts.get(table, 0) + len(rows)
                        yield ("rows", (table, cols, rows))
                    elif kind == "footer":
                        ftr = validate_footer(obj, actual_counts)
                        seen_footer = True
                        yield ("footer", ftr)
                    else:
                        raise BundleValidationError(f"第 {lineno} 行存在未知记录类型：{kind!r}")
        except (EOFError, OSError, gzip.BadGzipFile) as exc:
            raise BundleValidationError(f"数仓包压缩流损坏或截断：{type(exc).__name__}") from exc

        if not seen_header:
            raise BundleValidationError("数仓包为空，缺少 header")
        if not seen_footer:
            raise BundleValidationError("数仓包缺少 footer（文件不完整或截断）")

    if isinstance(source, (str, Path)):
        with open(source, "rb") as fp:
            yield from _stream(fp)
    else:
        yield from _stream(source)


def compute_file_sha256(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ============================================================================
# 9 项核心对账纯函数（层 1 包 vs 基准、层 2 库 vs 包唯一共用实现）
# ============================================================================


def _to_float_zero(val: Any) -> float:
    if val is None or isinstance(val, bool):
        return 0.0
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def _read_metric_value(row: Any, key: str) -> float:
    if isinstance(row, Mapping):
        if key in row and row[key] is not None:
            return _to_float_zero(row[key])
        if key == "product_ad_fee_cny" and "ad_fee_cny" in row:
            return _to_float_zero(row["ad_fee_cny"])
        return 0.0
    val = getattr(row, key, None)
    if val is None and key == "product_ad_fee_cny":
        val = getattr(row, "ad_fee_cny", None)
    return _to_float_zero(val)


def sum_core_metrics(rows: Iterable[Any]) -> dict[str, float]:
    """高精度累加 9 项核心指标（不逐行 round，仅最终比对时保留两位小数）。"""
    totals: dict[str, float] = {k: 0.0 for k in CORE_METRIC_KEYS}
    for row in rows:
        for k in CORE_METRIC_KEYS:
            totals[k] += _read_metric_value(row, k)
    return {k: round(v, 6) for k, v in totals.items()}


def compare_core_metrics(
    actual: Mapping[str, Any],
    expected: Mapping[str, Any] | None = None,
    tol: float = 0.01,
    *,
    bundle_values: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """比对 9 项核心指标并生成 §5.21 同构的单日对账结果。

    用法：
    - 层 1（包 vs 基准）：actual=bundle_day, expected=benchmark_day, bundle_values=bundle_day（db_cny=None）
    - 层 2（库 vs 包 [+ 基准]）：actual=db_day, expected=benchmark_day（可为 None）, bundle_values=bundle_day
    """
    tolerance = max(0.0, float(tol))
    has_benchmark = expected is not None and len(expected) > 0
    is_layer2 = bundle_values is not None and bundle_values is not actual

    metrics_out: list[dict[str, Any]] = []
    max_abs_diff = 0.0
    all_pass = True

    for key, label in CORE_METRICS:
        bench_v = round(_to_float_zero(expected.get(key)), 2) if has_benchmark and expected is not None else None
        if is_layer2:
            bundle_v = round(_to_float_zero(bundle_values.get(key)), 2) if bundle_values is not None else None
            db_v = round(_to_float_zero(actual.get(key)), 2)
        else:
            bundle_v = round(_to_float_zero(actual.get(key)), 2)
            db_v = None

        present = [v for v in (bench_v, bundle_v, db_v) if v is not None]
        if len(present) >= 2:
            diff = round(max(present) - min(present), 2)
        else:
            diff = 0.0

        passed = diff <= tolerance + 1e-9
        if not passed:
            all_pass = False
        if diff > max_abs_diff:
            max_abs_diff = diff

        metrics_out.append(
            {
                "key": key,
                "label": label,
                "benchmark_cny": bench_v,
                "bundle_cny": bundle_v,
                "db_cny": db_v,
                "diff_cny": diff,
                "pass": passed,
            }
        )

    return {
        "status": "pass" if all_pass else "fail",
        "has_benchmark": has_benchmark,
        "max_abs_diff_cny": round(max_abs_diff, 2),
        "metrics": metrics_out,
    }


def load_benchmarks(path: Path | str | None) -> dict[str, dict[str, float]]:
    """加载权威对账基准 JSON；文件不存在时返回空字典。"""
    if path is None:
        return {}
    p = Path(path)
    if not p.is_file():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise BundleValidationError("对账基准文件根节点必须为对象")
    days_obj = raw.get("days") if isinstance(raw.get("days"), dict) else raw
    out: dict[str, dict[str, float]] = {}
    for biz_date, metrics in days_obj.items():
        if not isinstance(biz_date, str) or not isinstance(metrics, dict):
            continue
        if len(biz_date) == 10 and biz_date[4] == "-" and biz_date[7] == "-":
            out[biz_date] = {k: round(_to_float_zero(metrics.get(k)), 2) for k in CORE_METRIC_KEYS}
    return out
