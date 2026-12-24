"""本机隔离基准。在 backend 下运行 python tests/benchmark_dashboard.py。"""
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Lock
from time import perf_counter
from unittest.mock import patch

from fastapi import Request
from sqlalchemy import event


def benchmark(root):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.update(DATABASE_URL=f"sqlite:///{root / 'guard.db'}", DINGTALK_DRY_RUN="true",
                      REAL_SNAPSHOT_ENABLED="false", REAL_SNAPSHOT_CACHE_DIR=str(root / "cache"),
                      HERMES_AUTOMATION_ROOT=str(root / "automation"))
    from test_effect_recheck import _make_db, _seed_ctx, _add_item
    from test_query_performance import _populate
    from app.models import SessionToken, utcnow
    from app.query_filters import DashboardFilters
    from app.routers import dashboard, tasks
    from app.security import get_session_user, hash_secret
    from app.services.response_cache import response_cache

    engine, sessions = _make_db(root / "bench.db")
    with sessions() as db:
        ctx = _seed_ctx(db)
        _populate(db, ctx, shops=90)
        item = _add_item(db, ctx, item_type="adhoc_task", supervisor_id=ctx["op"].id, shop_name="SYN-0")
        for role in ("mgr", "sup", "op"):
            db.add(SessionToken(user_id=ctx[role].id, token_hash=hash_secret(role),
                                expires_at=utcnow() + timedelta(days=1)))
        db.commit()
    counts, lock = Counter(), Lock()

    def record(key):
        with lock:
            counts[key] += 1

    @event.listens_for(engine, "handle_error")
    def sql_error(context):
        if "locked" in str(context.original_exception).lower():
            record("locked")

    @event.listens_for(engine, "before_cursor_execute")
    def count_updates(conn, cursor, sql, params, context, many):
        if sql.startswith("UPDATE session_tokens"):
            record("seen")

    def instrument(fn, key):
        def run(*args, **kwargs):
            record(key)
            return fn(*args, **kwargs)
        return run

    def request(i, barrier=None, write=None):
        role = "op" if write else ("mgr", "sup", "op")[i % 3]
        req = Request({"type": "http", "headers": [(b"authorization", b"Bearer " + role.encode())]})
        if barrier:
            barrier.wait(timeout=15)
        start = perf_counter()
        with sessions() as db:
            user = get_session_user(req, db)
            if write:
                assert write(item.id, user=user, db=db)["ok"]
            elif i % 2:
                assert dashboard.dashboard_shops(DashboardFilters(), "all", "", user, db)["total"]
            else:
                assert dashboard.dashboard_overview(DashboardFilters(), user, db)["kpis"]["order_cnt"]
        return (perf_counter() - start) * 1000

    # 直接执行鉴权和路由，独立 Session，排除网络、ASGI 调度和响应编码。
    with patch.object(dashboard, "overview_order_losses", instrument(dashboard.overview_order_losses, "overview")), \
            patch.object(dashboard, "_build_shop_summary", instrument(dashboard._build_shop_summary, "shops")):
        print("workers mode requests p95_ms errors locked overview shops token_updates")
        for n in (10, 20, 50):
            with ThreadPoolExecutor(max_workers=n) as pool:
                for mode in ("hot", "mixed"):
                    response_cache.clear()
                    for i in range(6):
                        request(i)
                    counts.clear()
                    timings = []
                    for batch in range(6):
                        write = (tasks.quick_done, tasks.undo)[batch % 2] if mode == "mixed" else None
                        barrier = Barrier(n)
                        jobs = [pool.submit(request, i, barrier, write if i == 0 else None) for i in range(n)]
                        for job in jobs:
                            try:
                                timings.append(job.result(timeout=60))
                            except Exception as exc:
                                print(type(exc).__name__, str(exc)[:150])
                                record("errors")
                    p95 = sorted(timings)[ceil(0.95 * len(timings)) - 1]
                    print(n, mode, n * 6, round(p95, 1), *(counts[k] for k in
                          ("errors", "locked", "overview", "shops", "seen")), flush=True)
                    assert not counts["errors"] and not counts["locked"]
    engine.dispose()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="wb-dashboard-") as tmp:
        benchmark(Path(tmp))
