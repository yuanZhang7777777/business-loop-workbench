"""钉钉台账只读快照。文档节点与工作簿 ID 不通用，按当前货盘权限筛选后分页。"""
import json
import logging
import os
from datetime import date, datetime, timezone, timedelta
from functools import lru_cache
from pathlib import Path

from .. import config
from .table_sort import sort_snapshot

logger = logging.getLogger(__name__)
DOCUMENT_URL = "https://alidocs.dingtalk.com/i/nodes/" + os.getenv("CLEARANCE_NODE_ID", "SYN_CLEARANCE_NODE")
SHEET_ID = os.getenv("CLEARANCE_SHEET_ID", "SYN_CLEARANCE_SHEET")
COLUMNS = ("录入时间", "子SKU", "国家", "产品定位", "锁定平台", "状态", "淘汰原因", "创建人",
           "解禁时间", "解禁人", "解禁原因/备注")
PAGE_SIZE = 8
LEDGER_FIELDS = {"entry_date", "sku", "country", "positioning", "lock_platform", "status", "creator_name"}


def build_snapshot(rows, captured_at: datetime) -> dict:
    if len(rows) < 3 or tuple(rows[1]) != COLUMNS or any(len(r) != 11 for r in rows):
        raise ValueError("淘汰清仓台账表头或列数不匹配")
    if captured_at.tzinfo is None:
        raise ValueError("缺少快照时区")
    # 不持久化说明行与当前页面不用的解禁人、解禁时间和备注。
    rows = [[""]*11, list(COLUMNS), [""]*11] + [list(row[:8]) + [""]*3 for row in rows[3:]]
    return {"source": DOCUMENT_URL, "sheet": SHEET_ID, "captured_at": captured_at.isoformat(),
            "row_count": len(rows), "rows": rows}


@lru_cache(maxsize=1)
def _read(path: Path, mtime: int, size: int):
    if not 0 < size <= 32 * 1024 * 1024:
        raise ValueError("台账快照大小异常")
    snap = json.loads(path.read_text(encoding="utf-8"))
    ts = datetime.fromisoformat(snap["captured_at"])
    rows = snap["rows"]
    if snap != build_snapshot(rows, ts):
        raise ValueError("台账来源或行数不匹配")
    result = []
    for num, raw in enumerate(rows[3:], 4):
        day, sku, country, position, platform, status, reason, creator, *_ = (v.strip() for v in raw)
        if not sku:
            continue
        if not country or status not in ("启用", "停用"):
            raise ValueError("台账国家或状态异常")
        if day:
            day = date(*map(int, day.replace("/", "-").split("-"))).isoformat()
        result.append(dict(id=num, entry_date=day, sku=sku, country=country, positioning=position,
                           lock_platform="TikTok" if platform.lower() == "tiktok" else platform,
                           status=status, reason=reason, creator_name=creator))
    result.sort(key=lambda r: (r["entry_date"], r["id"]), reverse=True)
    return ts, result


def ledger_source():
    path = config.settings.clearance_ledger_path
    try:
        st = path.stat()
        stamp, rows = _read(path, st.st_mtime_ns, st.st_size)
        age = datetime.now(timezone.utc) - stamp
        if age < -timedelta(minutes=5):
            raise ValueError("时间异常")
        state = "stale" if age > timedelta(hours=30) else "ready"
        return state, stamp.isoformat(), rows, (str(path), st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return "missing", None, [], None
    except (OSError, KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
        logger.warning("清仓台账快照校验失败 %s", type(exc).__name__)
        return "invalid", None, [], None


def ledger_page(rows, state, stamp, status, search, page, sort_by="entry_date", sort_dir="desc"):
    kw = search.strip().casefold()
    matches = [r for r in rows if (status == "all" or r["status"] == status)
               and (not kw or any(kw in r[k].casefold() for k in ("sku", "creator_name", "reason")))]
    sort_snapshot(matches, sort_by, sort_dir, LEDGER_FIELDS)
    enabled = sum(r["status"] == "启用" for r in rows)
    page = min(max(page, 1), max(1, (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE))
    return dict(read_only_mirror=True, dingtalk_sheet_url=DOCUMENT_URL, state=state, captured_at=stamp,
                active_count=enabled, disabled_count=len(rows)-enabled, total=len(rows), matched=len(matches),
                page=page, page_size=PAGE_SIZE, items=matches[(page-1)*PAGE_SIZE:page*PAGE_SIZE])
