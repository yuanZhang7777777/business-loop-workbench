"""同一进程中合并同键的并发计算，不持有结果缓存。"""
from concurrent.futures import Future
from threading import Lock
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class SingleFlight:
    def __init__(self):
        self._lock = Lock()
        self._pending: dict[Any, Future] = {}

    def run(self, key: Any, compute: Callable[[], T]) -> T:
        with self._lock:
            future = self._pending.get(key)
            leader = future is None
            if leader:
                future = self._pending[key] = Future()
        if not leader:
            return future.result()
        try:
            value = compute()
            future.set_result(value)
            return value
        except BaseException as exc:
            future.set_exception(exc)
            raise
        finally:
            with self._lock:
                del self._pending[key]
