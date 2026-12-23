"""货盘分页和 CSV 使用同一份排序键。行来自 _SKU_LIGHT_COLS，计提值沿用计算结果。"""

# SQL 行字段名与计提元组 (金额、预估、剩余天数、海外在库、超储、保留天数、单价)。
_RECORD = {"sku": "sku", "stock_age_days": "stock_age_days", "listing_days": "listing_days",
           "daily_sales": "daily_sales", "sales_30d": "sales_30d_qty", "dos_days": "turnover_days",
           "margin_pct": "margin_rate", "goods_tier": "goods_tier", "shop_name": "shop_name"}
_PROVISION = {"prov_amount": 1, "pre_amount": 2, "pre_days_left": 3, "overseas_qty": 4,
              "overstock_qty": 5, "retain_days": 6, "unit_cost": 7}


def sku_order(field: str, direction: str) -> tuple[str, str]:
    if (field != "stock_value" and field not in _RECORD and field not in _PROVISION) or direction not in ("asc", "desc"):
        return "stock_value", "desc"
    return field, direction


def sort_skus(rows, field: str, direction: str) -> None:
    # 保留旧三档的次序，在原有条件完全相同时用 id 固定分页边界。
    sign = -1 if direction == "desc" else 1
    if field == "stock_value":
        rows.sort(key=lambda t: (sign * t[0][22], -t[0][13], t[0][0]))
    elif field == "prov_amount":
        rows.sort(key=lambda t: (sign * t[1], -t[0][22], t[0][4], t[0][0]))
    elif field == "pre_amount":
        rows.sort(key=lambda t: (sign * t[2], t[3] if t[3] is not None else 9999, -t[0][22], t[0][4], t[0][0]))
    else:
        attr = _RECORD.get(field)
        descending = direction == "desc"

        def key(t):
            value = getattr(t[0], attr) if attr else t[_PROVISION[field]]
            missing = value is None or value == ""
            return (not missing if descending else missing, None if missing else value, t[0][0])

        rows.sort(key=key, reverse=descending)
