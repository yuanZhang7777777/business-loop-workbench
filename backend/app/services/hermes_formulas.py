"""M5 Hermes 真数仓纯函数公式与维度归一化（Stage 1 抽取与对账唯一出处）。

公式实现约定见 docs/ARCHITECTURE.md §4.4：
- 零外部依赖（纯标准库，严禁 import models / database / fastapi / sqlalchemy）
- 兼容 Python >= 3.10，可直接随 Stage 1 打包到 Hermes /tmp 只读执行
- 金额计算保持全浮点精度，绝不在单行/公式级别 round 到 2 位
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Sequence

# ============================================================================
# F01 141 列发货全量表头名映射（按表头名精确映射 + 回退，禁止按列序号取值）
# 2026-12-15 Hermes 只读核实 V1 / V3
# ============================================================================

F01_COLUMN_CANDIDATES: dict[str, tuple[str, ...]] = {
    # 维度 / 标识列
    "order_id": ("订单号", "订单编号"),
    "order_time": ("订单时间", "下单时间"),
    "ship_time": ("发货时间",),
    "shipped_qty": ("商品数量", "数量", "件数", "发货件数"),
    "dept_name": ("部门", "部门名称"),
    "salesperson_raw": ("销售员", "店铺负责人"),
    "shop_name": ("店铺", "店铺名称"),
    "country": ("国家", "站点"),
    "platform": ("所属平台", "平台", "平台名称"),
    "warehouse_type": ("仓库类型", "履约类型", "数据源"),
    "dev_dept": ("开发部门",),
    "sku": ("商品编号", "子SKU", "子sku", "SKU"),
    "product_name": ("商品名称", "品名"),
    "category_l1": ("一级目录", "一级类目"),
    # 财务收入 / 费用 / 毛利列
    "revenue": ("总收入",),
    "shop_ad_rebate": ("店铺广告返点",),
    "refund": ("退款",),  # V1 核实：退款2 直接取 F01「退款」列
    "listing_fee": ("刊登费",),
    "brush_fee": ("炒分费",),
    "vps_fee": ("VPS及平台专用",),
    "cost": ("商品成本",),
    "platform_fee": ("平台费用",),
    "payment_fee": ("收款费用",),
    "product_ad_fee": ("产品广告费",),
    "shop_ad_fee": ("店铺广告费",),
    # V3 核实：实盘为「纠偏营销费 / 联盟营销费」，旧版回退「营销费用 / 计算营销费」
    "correction_marketing_fee": ("纠偏营销费", "营销费用"),
    "config_marketing_fee": ("联盟营销费", "计算营销费", "配置营销费"),
    "vat_fee": ("VAT税", "vat税"),
    "fund_fee": ("资金费用",),
    "shipping_fee": ("修正运费",),
    "first_leg_fee": ("头程运费",),
    "qc_fee": ("sku加权Qc费", "SKU加权QC费", "sku加权QC费"),
    "unload_fee": ("sku加权卸载费", "SKU加权卸载费"),
    "putaway_fee": ("sku加权上架费", "SKU加权上架费"),
    "batch_pack_fee": ("批次包材费",),
    "storage_fee": ("仓储费",),
    "pack_fee": ("包材费用",),
    "overseas_outbound_fee": ("海外仓出库费",),
    "gross_profit": ("修正毛利",),
}

# 死库前毛利扣减项（22 项，严格对齐 aggregate_send_data.py 原式）
_DEADSTOCK_DEDUCT_FIELDS: tuple[str, ...] = (
    "refund",
    "listing_fee",
    "brush_fee",
    "vps_fee",
    "cost",
    "platform_fee",
    "payment_fee",
    "product_ad_fee",
    "shop_ad_fee",
    "correction_marketing_fee",
    "config_marketing_fee",
    "vat_fee",
    "fund_fee",
    "shipping_fee",
    "first_leg_fee",
    "qc_fee",
    "unload_fee",
    "putaway_fee",
    "batch_pack_fee",
    "storage_fee",
    "pack_fee",
    "overseas_outbound_fee",
)

# 上线毛利扣减项（9 项，严格对齐 owner_summary_wide.py 原式）
_ONLINE_DEDUCT_FIELDS: tuple[str, ...] = (
    "cost",
    "platform_fee",
    "shipping_fee",
    "first_leg_fee",
    "qc_fee",
    "unload_fee",
    "putaway_fee",
    "batch_pack_fee",
    "overseas_outbound_fee",
)

_COUNTRY_MAP: dict[str, str] = {
    "菲律宾": "PH",
    "PH": "PH",
    "PHL": "PH",
    "泰国": "TH",
    "TH": "TH",
    "THA": "TH",
    "马来西亚": "MY",
    "马来": "MY",
    "MY": "MY",
    "MYS": "MY",
    "越南": "VN",
    "VN": "VN",
    "VNM": "VN",
    "巴西": "BR",
    "BR": "BR",
    "BRA": "BR",
    "印度尼西亚": "ID",
    "印尼": "ID",
    "ID": "ID",
    "IDN": "ID",
    "新加坡": "SG",
    "SG": "SG",
    "SGP": "SG",
}

_COUNTRY_ZH_HINTS: tuple[tuple[str, str], ...] = (
    ("菲律宾", "PH"),
    ("泰国", "TH"),
    ("马来西亚", "MY"),
    ("马来", "MY"),
    ("越南", "VN"),
    ("巴西", "BR"),
    ("印度尼西亚", "ID"),
    ("印尼", "ID"),
    ("新加坡", "SG"),
)

_SHOP_COUNTRY_RE = re.compile(
    r"(?:^|[^A-Za-z]|\d)(PH|TH|MY|VN|BR|ID|SG)(?=$|[^A-Za-z]|3[Pp][Ff])",
    re.IGNORECASE,
)
_TIER_BIG_RE = re.compile(r"(?:^|\D)(?:15|16)(?:\D|$)|十五|十六")
_TIER_SZ_RE = re.compile(r"(?:^|\D)17(?:\D|$)|十七")
_SP_BRACKET_RE = re.compile(r"[\(（\[【][^\)）\]】]*[\)）\]】]")
_SP_TRAILING_OPEN_RE = re.compile(r"[\(（\[【][^\s]*$")
_ISO_DATE_RE = re.compile(r"(\d{4})[-/\.](\d{1,2})[-/\.](\d{1,2})")
_DATE8_RE = re.compile(r"^(20\d{2})(\d{2})(\d{2})$")
_EXCEL_EPOCH = date(1899, 12, 30)
_CLEARANCE_POSITIONS = frozenset({"清仓款", "淘汰款"})


# ============================================================================
# 安全类型转换与日期解析
# ============================================================================


def safe_float(val: Any) -> float:
    """安全转为 float；空值 / bool / 非法文本 / NaN / Inf 一律返回 0.0。"""
    if val is None or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        f = float(val)
        return 0.0 if (math.isnan(f) or math.isinf(f)) else f
    if isinstance(val, str):
        s = val.strip().replace(",", "").replace("¥", "").replace("￥", "")
        if not s or s.lower() in {"-", "--", "null", "none", "nan", "n/a", "na"}:
            return 0.0
        try:
            f = float(s)
            return 0.0 if (math.isnan(f) or math.isinf(f)) else f
        except ValueError:
            return 0.0
    return 0.0


def safe_int(val: Any) -> int:
    """安全转为 int；空值 / 非法文本返回 0。"""
    return int(round(safe_float(val)))


def safe_str(val: Any) -> str:
    """安全转为去首尾空白的字符串；整数型浮点（如 12345.0）去掉 .0。"""
    if val is None:
        return ""
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        if val.is_integer():
            return str(int(val))
        return str(val)
    return str(val).strip()


def parse_date_any(val: Any) -> str | None:
    """兼容 20261214.0 / 2026-12-14 / 2026/12/14 / datetime / Excel serial date → YYYY-MM-DD。"""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return None
        iv = int(val)
        # 8 位整数日期（如 20261214 / 20261214.0）
        if 19900101 <= iv <= 20991231:
            s8 = str(iv)
            try:
                dt = date(int(s8[:4]), int(s8[4:6]), int(s8[6:8]))
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                return None
        # Excel 序列日期（约 1954-2077 年）
        if 20000 <= iv <= 65000:
            try:
                return (_EXCEL_EPOCH + timedelta(days=iv)).strftime("%Y-%m-%d")
            except OverflowError:
                return None
        return None

    s = str(val).strip()
    if not s or s.lower() in {"-", "--", "null", "none", "nan", "nat"}:
        return None

    # 形如 "20261214.0" 或 "20261214"
    clean_num = s[:-2] if s.endswith(".0") else s
    m8 = _DATE8_RE.match(clean_num)
    if m8:
        try:
            dt = date(int(m8.group(1)), int(m8.group(2)), int(m8.group(3)))
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return None

    # 形如 "2026-12-14..." / "2026/12/14..." / "2026.12.14"
    m_iso = _ISO_DATE_RE.search(s)
    if m_iso:
        try:
            dt = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            return None

    # 纯数字字符串形式的 Excel 序列日
    try:
        num = float(s)
        if 20000 <= num <= 65000:
            return (_EXCEL_EPOCH + timedelta(days=int(num))).strftime("%Y-%m-%d")
    except ValueError:
        pass
    return None


# ============================================================================
# 表头映射工具
# ============================================================================


def resolve_header_map(
    headers: Sequence[Any],
    candidates_map: Mapping[str, Sequence[str]],
) -> tuple[dict[str, int], list[str]]:
    """按候选表头名（精确优先，次级大小写不敏感）解析列索引，返回 (col_map, missing_keys)。"""
    exact_idx: dict[str, int] = {}
    lower_idx: dict[str, int] = {}
    for idx, raw_h in enumerate(headers):
        h = safe_str(raw_h)
        if not h:
            continue
        exact_idx.setdefault(h, idx)
        lower_idx.setdefault(h.lower(), idx)

    col_map: dict[str, int] = {}
    missing: list[str] = []
    for key, cand_names in candidates_map.items():
        found: int | None = None
        for cname in cand_names:
            if cname in exact_idx:
                found = exact_idx[cname]
                break
        if found is None:
            for cname in cand_names:
                low = cname.lower()
                if low in lower_idx:
                    found = lower_idx[low]
                    break
        if found is not None:
            col_map[key] = found
        else:
            missing.append(key)
    return col_map, missing


def resolve_f01_header_map(headers: Sequence[Any]) -> tuple[dict[str, int], list[str]]:
    """解析 F01 141 列发货全量表头映射（含 纠偏营销费/营销费用、联盟营销费/计算营销费 回退）。"""
    return resolve_header_map(headers, F01_COLUMN_CANDIDATES)


def _row_metric_float(row: Mapping[str, Any], field: str) -> float:
    """兼容规范化字段名与中文原始表头名（含回退）读取浮点值。"""
    if field in row and row[field] is not None and row[field] != "":
        return safe_float(row[field])
    for cname in F01_COLUMN_CANDIDATES.get(field, ()):
        if cname in row and row[cname] is not None and row[cname] != "":
            return safe_float(row[cname])
    # 大小写不敏感回退（如 SKU加权QC费 / vat税）
    lower_row: dict[str, Any] | None = None
    for cname in F01_COLUMN_CANDIDATES.get(field, ()):
        clow = cname.lower()
        if lower_row is None:
            lower_row = {str(k).strip().lower(): v for k, v in row.items()}
        if clow in lower_row and lower_row[clow] is not None and lower_row[clow] != "":
            return safe_float(lower_row[clow])
    return 0.0


# ============================================================================
# F01 四大唯一公式（§4.5.4）
# ============================================================================


def calc_deadstock_profit(row: Mapping[str, Any]) -> float:
    """死库前毛利（aggregate_send_data.py 原式）。"""
    pos = _row_metric_float(row, "revenue") + _row_metric_float(row, "shop_ad_rebate")
    neg = sum(_row_metric_float(row, f) for f in _DEADSTOCK_DEDUCT_FIELDS)
    return pos - neg


def calc_online_profit(row: Mapping[str, Any]) -> float:
    """上线毛利（owner_summary_wide.py 原式）。"""
    rev = _row_metric_float(row, "revenue")
    neg = sum(_row_metric_float(row, f) for f in _ONLINE_DEDUCT_FIELDS)
    return rev - neg


def calc_marketing_fee(row: Mapping[str, Any]) -> float:
    """总营销费（owner_summary_wide.py 原式：产品广告费 + 店铺广告费 - 店铺广告返点 + 联盟/计算/配置营销费，不含纠偏营销费）。"""
    return (
        _row_metric_float(row, "product_ad_fee")
        + _row_metric_float(row, "shop_ad_fee")
        - _row_metric_float(row, "shop_ad_rebate")
        + _row_metric_float(row, "config_marketing_fee")
    )


def calc_gross_profit(row: Mapping[str, Any]) -> float:
    """修正毛利（直接取 F01「修正毛利」列）。"""
    return _row_metric_float(row, "gross_profit")


def calc_platform_fee(row: Mapping[str, Any]) -> float:
    """平台费用（直接取 F01「平台费用」列，已不含营销）。"""
    return _row_metric_float(row, "platform_fee")


def calc_product_ad_fee(row: Mapping[str, Any]) -> float:
    """产品广告费（直接取 F01「产品广告费」列）。"""
    return _row_metric_float(row, "product_ad_fee")


def calc_refund(row: Mapping[str, Any]) -> float:
    """退款2（V1 核实：直接取 F01「退款」列）。"""
    return _row_metric_float(row, "refund")


def compute_f01_row_metrics(
    row_values: Sequence[Any],
    col_map: Mapping[str, int],
) -> dict[str, float]:
    """基于已解析列索引直接计算单行 F01 全量财务指标（零逐行 dict 分配，适合百万行流式读取）。"""
    n = len(row_values)

    def _f(key: str) -> float:
        idx = col_map.get(key)
        if idx is None or idx >= n:
            return 0.0
        return safe_float(row_values[idx])

    revenue = _f("revenue")
    shop_ad_rebate = _f("shop_ad_rebate")
    refund = _f("refund")
    listing_fee = _f("listing_fee")
    brush_fee = _f("brush_fee")
    vps_fee = _f("vps_fee")
    cost = _f("cost")
    platform_fee = _f("platform_fee")
    payment_fee = _f("payment_fee")
    product_ad_fee = _f("product_ad_fee")
    shop_ad_fee = _f("shop_ad_fee")
    correction_marketing_fee = _f("correction_marketing_fee")
    config_marketing_fee = _f("config_marketing_fee")
    vat_fee = _f("vat_fee")
    fund_fee = _f("fund_fee")
    shipping_fee = _f("shipping_fee")
    first_leg_fee = _f("first_leg_fee")
    qc_fee = _f("qc_fee")
    unload_fee = _f("unload_fee")
    putaway_fee = _f("putaway_fee")
    batch_pack_fee = _f("batch_pack_fee")
    storage_fee = _f("storage_fee")
    pack_fee = _f("pack_fee")
    overseas_outbound_fee = _f("overseas_outbound_fee")
    gross_profit = _f("gross_profit")

    deadstock_profit = (revenue + shop_ad_rebate) - (
        refund
        + listing_fee
        + brush_fee
        + vps_fee
        + cost
        + platform_fee
        + payment_fee
        + product_ad_fee
        + shop_ad_fee
        + correction_marketing_fee
        + config_marketing_fee
        + vat_fee
        + fund_fee
        + shipping_fee
        + first_leg_fee
        + qc_fee
        + unload_fee
        + putaway_fee
        + batch_pack_fee
        + storage_fee
        + pack_fee
        + overseas_outbound_fee
    )
    online_profit = revenue - (
        cost
        + platform_fee
        + shipping_fee
        + first_leg_fee
        + qc_fee
        + unload_fee
        + putaway_fee
        + batch_pack_fee
        + overseas_outbound_fee
    )
    marketing_fee = product_ad_fee + shop_ad_fee - shop_ad_rebate + config_marketing_fee

    return {
        "revenue_cny": revenue,
        "cost_cny": cost,
        "platform_fee_cny": platform_fee,
        "first_leg_fee_cny": first_leg_fee,
        "shipping_fee_cny": shipping_fee,
        "product_ad_fee_cny": product_ad_fee,
        "marketing_fee_cny": marketing_fee,
        "refund_cny": refund,
        "gross_profit_cny": gross_profit,
        "deadstock_profit_cny": deadstock_profit,
        "online_profit_cny": online_profit,
    }


# ============================================================================
# 维度归一化与业务分类（§4.5.3）
# ============================================================================


def _match_platform_text(text: str) -> str:
    low = text.strip().lower()
    if not low:
        return ""
    if "shopee" in low or "虾皮" in low:
        return "Shopee"
    if "tiktok" in low or "tik tok" in low or low == "tk" or "(tk)" in low or "（tk）" in low:
        return "TikTok"
    if "lazada" in low or "来赞达" in low:
        return "Lazada"
    if "temu" in low:
        return "Temu"
    return ""


def normalize_platform(
    raw: Any,
    fallback_text: str = "",
    unknown_tracker: dict[str, int] | None = None,
) -> str:
    """平台归一化为 Shopee / TikTok / Lazada / Temu；无法识别时原样保留并记录 unknown_tracker。"""
    s = safe_str(raw)
    if s:
        hit = _match_platform_text(s)
        if hit:
            return hit
        if unknown_tracker is not None:
            unknown_tracker[s] = unknown_tracker.get(s, 0) + 1
        return s
    if fallback_text:
        return _match_platform_text(fallback_text)
    return ""


def infer_platform_from_salesperson(salesperson_raw: str) -> str:
    """从销售员后缀（如 张三(Shopee) / 李四(Tiktok)）推断平台。"""
    return _match_platform_text(safe_str(salesperson_raw))


def normalize_salesperson_key(raw: Any) -> str:
    """去掉尾部/括注 (Shopee)/(TikTok)/（...）等括号平台后缀与多余空白，供 Stage 1 跨源关联销售员。"""
    s = safe_str(raw)
    if not s:
        return ""
    s = _SP_BRACKET_RE.sub("", s).strip()
    s = _SP_TRAILING_OPEN_RE.sub("", s).strip()
    return re.sub(r"\s+", " ", s).strip()


def normalize_country(
    raw: Any,
    shop_name: str = "",
    unknown_tracker: dict[str, int] | None = None,
) -> str:
    """国家归一化为二字码（PH/TH/MY/VN/BR/ID/SG），支持已是二字码直通与店铺后缀回退。"""
    s = safe_str(raw)
    if s:
        up = s.upper()
        if s in _COUNTRY_MAP:
            return _COUNTRY_MAP[s]
        if up in _COUNTRY_MAP:
            return _COUNTRY_MAP[up]
        for zh, code in _COUNTRY_ZH_HINTS:
            if zh in s:
                return code
        if len(up) == 2 and up.isascii() and up.isalpha():
            return up

    # 店铺名后缀回退（如 Shopee-13004PH-3PF、TK-TH-xxx、VN3pf）
    shop = safe_str(shop_name)
    if shop:
        m = _SHOP_COUNTRY_RE.search(shop)
        if m:
            return m.group(1).upper()
        for zh, code in _COUNTRY_ZH_HINTS:
            if zh in shop:
                return code

    if s:
        if unknown_tracker is not None:
            unknown_tracker[s] = unknown_tracker.get(s, 0) + 1
        return s
    return ""


def classify_goods_tier(dev_dept: Any) -> str:
    """严格按「开发部门」分大小货（绝不使用 ERP「大小货」假列）。"""
    s = safe_str(dev_dept)
    if not s:
        return "纯小货"
    if _TIER_BIG_RE.search(s):
        return "大货(15+16部)"
    if _TIER_SZ_RE.search(s):
        return "深圳小货(17部)"
    return "纯小货"


def normalize_warehouse_type(raw: Any) -> str:
    """仓库类型归一为 国内仓 / 海外仓（O01 直发 → 国内仓）。"""
    s = safe_str(raw)
    low = s.lower()
    if "海外" in s or "overseas" in low or "hwc" in low:
        return "海外仓"
    if "国内" in s or "直发" in s or "跨境" in s or "domestic" in low or "direct" in low:
        return "国内仓"
    return "国内仓"


def classify_inventory_bucket(warehouse_type: str, plm_position: str | None) -> str:
    """国内仓一律正常货盘；海外仓依 PLM 定位 清仓款 / 淘汰款 → 清仓淘汰盘。"""
    if warehouse_type != "海外仓":
        return "正常货盘"
    pos = safe_str(plm_position)
    if pos in _CLEARANCE_POSITIONS:
        return "清仓淘汰盘"
    return "正常货盘"


def classify_age_bucket(listing_days: int | float | None) -> str:
    """P04 listing_days <= 60 → new_60，否则或缺失 → old_60。"""
    if listing_days is None:
        return "old_60"
    try:
        days = float(listing_days)
    except (TypeError, ValueError):
        return "old_60"
    if math.isnan(days) or math.isinf(days):
        return "old_60"
    return "new_60" if days <= 60 else "old_60"


def classify_exempt_label(
    warehouse_type: str,
    inventory_bucket: str,
    is_new_shop: bool,
    is_new_product: bool,
) -> str:
    """自动调价 12/7 免涨口径：海外仓清仓/淘汰免涨 | 直发60天新店/新品免涨 | 建议提至3%。"""
    if warehouse_type == "海外仓" and inventory_bucket == "清仓淘汰盘":
        return "海外仓清仓/淘汰免涨"
    if warehouse_type == "国内仓" and (is_new_shop or is_new_product):
        return "直发60天新店/新品免涨"
    return "建议提至3%"


def classify_loss_driver(
    revenue_cny: float,
    marketing_fee_cny: float,
    cost_cny: float,
    first_leg_fee_cny: float,
    refund_cny: float,
    platform_fee_cny: float,
) -> str:
    """按费用项占收入比最高者判定亏损主因（§4.5.3）。"""
    items = (
        ("营销费率飙升", max(0.0, float(marketing_fee_cny or 0.0))),
        ("商品成本偏高", max(0.0, float(cost_cny or 0.0))),
        ("头程运费上浮", max(0.0, float(first_leg_fee_cny or 0.0))),
        ("退款率异常", max(0.0, float(refund_cny or 0.0))),
        ("平台费率偏高", max(0.0, float(platform_fee_cny or 0.0))),
    )
    rev = float(revenue_cny or 0.0)
    best_label = items[0][0]
    best_score = -1.0
    for label, amount in items:
        score = (amount / rev) if rev > 1e-9 else amount
        if score > best_score:
            best_score = score
            best_label = label
    return best_label
