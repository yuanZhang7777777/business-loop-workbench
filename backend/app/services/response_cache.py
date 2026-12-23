"""M5 P2-04 进程内版本化响应缓存（线程安全 LRU，无后台线程、无定时任务）。

缓存约定见 docs/ARCHITECTURE.md §4.4：
- 容量默认取 settings.response_cache_max_entries（256）
- 缓存键由 (端点, data_version, scope_signature, 筛选元组, 分页/排序参数) 组成
- data_version = (进程内 epoch, 库标识, warehouse_sync_status.synced_at, count(work_items), open_count, max(work_items.updated_at))
- 导入成功、待办派发或状态变更后自动失效，不残留脏缓存
"""
from __future__ import annotations

import copy
import json
import threading
import zlib
from collections import OrderedDict
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import SystemSetting, WorkItem
from ..query_filters import DashboardFilters
from ..scope import DataScope

CLOSED_WORK_ITEM_STATUSES: tuple[str, ...] = ("verified", "failed_archived")

_EPOCH_LOCK = threading.Lock()
_DATA_EPOCH = 0


def get_epoch() -> int:
    with _EPOCH_LOCK:
        return _DATA_EPOCH


class ResponseCache:
    """线程安全进程内 LRU 响应缓存（存取均深拷贝，防止调用方原地回填污染缓存项）。"""

    def __init__(self, max_entries: int | None = None) -> None:
        cap = settings.response_cache_max_entries if max_entries is None else int(max_entries)
        self._max_entries = max(1, cap)
        self._store: OrderedDict[Any, Any] = OrderedDict()
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def get(self, key: Any) -> Any | None:
        with self._lock:
            if key not in self._store:
                self._misses += 1
                return None
            self._store.move_to_end(key)
            self._hits += 1
            return copy.deepcopy(self._store[key])

    def set(self, key: Any, value: Any) -> None:
        cloned = copy.deepcopy(value)
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = cloned
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "size": len(self._store),
                "max_entries": self._max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "epoch": get_epoch(),
            }


response_cache = ResponseCache()


def bump_data_version() -> int:
    """显式递增进程内数据版本号并清空响应缓存（如数仓包导入提交后）。"""
    global _DATA_EPOCH
    with _EPOCH_LOCK:
        _DATA_EPOCH += 1
        new_epoch = _DATA_EPOCH
    response_cache.clear()
    return new_epoch


def scope_signature(scope: DataScope) -> str:
    """稳定编码 DataScope（scope.level + sorted(display_names) 的 CRC32，跨进程确定性）。"""
    if scope.display_names is None:
        return f"{scope.level}:ALL"
    names = sorted(scope.display_names)
    digest = zlib.crc32("\x1f".join(names).encode("utf-8")) & 0xFFFFFFFF
    return f"{scope.level}:{len(names)}:{digest:08x}"


def filters_signature(f: DashboardFilters, *, include_days: bool = True) -> tuple[Any, ...]:
    """将 DashboardFilters 编码为稳定可哈希元组。"""
    base = (
        f.scope_profile,
        f.supervisor,
        f.department,
        f.pallet,
        f.goods_tier,
        f.warehouse_type,
        f.platform,
        f.country,
        f.age_bucket,
        bool(f.accrual_only),
    )
    if include_days:
        return (int(f.days),) + base
    return base


def get_data_version(db: Session) -> tuple[Any, ...]:
    """读取当前数据版本签名：epoch + 库标识 + warehouse_sync_status.synced_at + work_items 水位。"""
    bind = db.get_bind()
    bind_key = str(getattr(bind, "url", "")) if bind is not None else ""

    synced_at_token = ""
    try:
        row = db.get(SystemSetting, "warehouse_sync_status")
        if row and row.value_json:
            payload = json.loads(row.value_json)
            if isinstance(payload, dict):
                synced_at_token = str(payload.get("synced_at") or "")
            if not synced_at_token and row.updated_at is not None:
                synced_at_token = row.updated_at.isoformat()
    except Exception:
        synced_at_token = ""

    wi_cnt, wi_open_cnt, wi_max_upd = db.execute(
        select(
            func.count(WorkItem.id),
            func.coalesce(
                func.sum(case((WorkItem.status.notin_(CLOSED_WORK_ITEM_STATUSES), 1), else_=0)),
                0,
            ),
            func.max(WorkItem.updated_at),
        )
    ).one()

    return (
        get_epoch(),
        bind_key,
        synced_at_token,
        int(wi_cnt or 0),
        int(wi_open_cnt or 0),
        wi_max_upd.isoformat() if wi_max_upd is not None else "",
    )
