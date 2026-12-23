"""快照搜索、稳定排序和分页输出均保留原始缓存记录。"""
from math import isfinite


def join_search_text(row, keys) -> str:
    return " ".join("" if (value := row.get(key)) is None else str(value) for key in keys).lower()


def sanitize_json_rows(rows) -> list[dict]:
    return [
        {k: None if isinstance(v, float) and not isfinite(v) else v for k, v in row.items()}
        for row in rows
    ]


def snapshot_number(value) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def snapshot_count(value) -> int | None:
    if isinstance(value, int):
        return value
    number = snapshot_number(value)
    return int(number) if number is not None else None


def sort_snapshot(rows, field: str, direction: str, allowed, *, numeric_fields=()) -> None:
    if field not in allowed or direction not in ("asc", "desc"):
        return
    descending = direction == "desc"
    numeric = field in numeric_fields

    def key(row):
        value = row.get(field)
        if numeric:
            value = snapshot_number(value)
        elif value is not None:
            value = str(value).strip() or None
        return (value is not None if descending else value is None, value)

    rows.sort(key=key, reverse=descending)
