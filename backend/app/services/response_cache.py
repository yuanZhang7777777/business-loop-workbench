"""线程安全 LRU。经营聚合按数仓版本缓存，待办状态在权限范围内实时回填。"""
from __future__ import annotations

import copy
import threading
from collections import OrderedDict
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import SystemSetting
from ..query_filters import DashboardFilters
from ..scope import DataScope
from .singleflight import SingleFlight

CLOSED_WORK_ITEM_STATUSES: tuple[str, ...] = ("verified", "failed_archived")

_EPOCH_LOCK = threading.Lock()
_DATA_EPOCH = 0
_TASK_EPOCH = 0


def get_task_version() -> int:
    with _EPOCH_LOCK:
        return _TASK_EPOCH


get_epoch = get_task_version


class ResponseCache:
    """线程安全进程内 LRU 响应缓存（存取均深拷贝，防止调用方原地回填污染缓存项）。"""

    def __init__(self, max_entries: int | None = None) -> None:
        cap = settings.response_cache_max_entries if max_entries is None else int(max_entries)
        self._max_entries = max(1, cap)
        self._store: OrderedDict[Any, Any] = OrderedDict()
        self._lock = threading.Lock()
        self._flights = SingleFlight()
        self._generation = 0
        self._hits = 0
        self._misses = 0

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def get(self, key: Any) -> Any | None:
        return copy.deepcopy(self._lookup(key))

    def _lookup(self, key: Any) -> Any | None:
        with self._lock:
            if key not in self._store:
                self._misses += 1
                return None
            self._store.move_to_end(key)
            self._hits += 1
            return self._store[key]

    def get_or_compute(self, key: Any, compute: Callable[[], Any]) -> Any:
        with self._lock:
            generation = self._generation

        def load():
            cached = self._lookup(key)
            if cached is not None:
                return cached
            value = compute()
            cloned = copy.deepcopy(value)
            self._put(key, cloned, generation)
            return cloned

        # 等待者各自回填副本，计算与拷贝期间都不占用 LRU 锁。
        return copy.deepcopy(self._flights.run((generation, key), load))

    def set(self, key: Any, value: Any) -> None:
        self._put(key, copy.deepcopy(value))

    def _put(self, key: Any, cloned: Any, generation: int | None = None) -> None:
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = cloned
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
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


def invalidate_tasks() -> int:
    global _TASK_EPOCH
    with _EPOCH_LOCK:
        _TASK_EPOCH += 1
        return _TASK_EPOCH


# 旧入口由待办流转、自动滚存与导入共用。导入本身还会原子更新 warehouse_sync_status。
bump_data_version = invalidate_tasks


def invalidate_all() -> int:
    """全量导入或组织调整后，同时失效经营与待办数据。"""
    global _DATA_EPOCH, _TASK_EPOCH
    with _EPOCH_LOCK:
        _DATA_EPOCH += 1
        _TASK_EPOCH += 1
        new_epoch = _DATA_EPOCH
    response_cache.clear()
    return new_epoch


def scope_signature(scope: DataScope) -> tuple[Any, ...]:
    return (scope.level, scope.label, scope.tier_label, scope.visible_user_count, scope.subordinate_count,
            None if scope.user_ids is None else frozenset(scope.user_ids),
            None if scope.display_names is None else frozenset(scope.display_names))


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
    """导入事务写入微秒级更新时间，独立进程导入和同秒重复导入也能识别。"""
    with _EPOCH_LOCK:
        epoch = _DATA_EPOCH
    revision = db.scalar(select(SystemSetting.updated_at).where(SystemSetting.key == "warehouse_sync_status"))
    return epoch, db.get_bind(), revision
