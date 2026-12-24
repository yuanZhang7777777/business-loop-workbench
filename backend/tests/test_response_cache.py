"""M5 P2-04 response_cache 单元与端点集成测试（LRU 淘汰 / 并发安全 / 版本失效 / 实时回查 dispatched_item_id）。"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import sessionmaker

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from hermes_sync_fixtures import seed_protected_org_and_workflow


@pytest.fixture(scope="module", autouse=True)
def _guard_cache_test_env(tmp_path_factory):
    guard_dir = tmp_path_factory.mktemp("wb_m5_cache_guard")
    default_db = guard_dir / "guard.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{default_db.as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def test_lru_eviction_deepcopy_and_thread_safety():
    from app.services.response_cache import ResponseCache

    cache = ResponseCache(max_entries=3)
    cache.set("k1", {"items": [1, 2]})
    cache.set("k2", {"items": [3]})
    cache.set("k3", {"items": [4]})

    # 访问 k1 使其成为最新使用；插入 k4 应淘汰最久未用的 k2
    v1 = cache.get("k1")
    assert v1 == {"items": [1, 2]}
    v1["items"].append(999)  # 原地修改返回值不得污染缓存内部对象
    assert cache.get("k1") == {"items": [1, 2]}

    cache.set("k4", {"items": [5]})
    assert cache.get("k2") is None
    assert cache.get("k1") is not None
    assert cache.get("k3") is not None
    assert cache.get("k4") is not None

    # 多线程并发读写不抛异常且容量守恒
    def _worker(tid: int) -> None:
        for i in range(40):
            key = f"t{tid % 4}:{i % 5}"
            cache.set(key, {"tid": tid, "i": i})
            _ = cache.get(key)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_worker, t) for t in range(8)]
        for f in futs:
            f.result()
    assert cache.stats()["size"] <= 3


def test_clear_during_computation_and_deepcopy_do_not_block_other_keys():
    from threading import Event
    from app.services.response_cache import ResponseCache

    cache = ResponseCache()
    started, release = Event(), Event()

    def slow():
        started.set()
        assert release.wait(timeout=10)
        return "old"

    class SlowCopy:
        def __deepcopy__(self, memo):
            slow()
            return self

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(cache.get_or_compute, "key", slow)
        assert started.wait(timeout=5)
        try:
            cache.clear()
            assert pool.submit(cache.get_or_compute, "key", lambda: "new").result(timeout=5) == "new"
        finally:
            release.set()
        assert first.result(timeout=5) == "old"
        assert cache.get("key") == "new"

        cache.set("copy", SlowCopy())
        started.clear()
        release.clear()
        copying = pool.submit(cache.get, "copy")
        assert started.wait(timeout=5)
        try:
            assert pool.submit(cache.get, "key").result(timeout=5) == "new"
        finally:
            release.set()
        copying.result(timeout=5)


def test_scope_signature_and_data_version_invalidation(tmp_path: Path):
    from app.database import build_engine, init_db
    from app.models import SystemSetting, WorkItem, utcnow
    from app.scope import DataScope
    from app.services.response_cache import (
        invalidate_all,
        invalidate_tasks,
        get_task_version,
        get_data_version,
        scope_signature,
    )

    s_all = DataScope("all", "管理层", "全量", None, None, 10, 9)
    s_team1 = DataScope("team", "主管", "甲", {1, 2}, {"运营甲", "主管甲"}, 2, 1)
    s_team1_reordered = DataScope("team", "主管", "甲", {2, 1}, {"主管甲", "运营甲"}, 2, 1)
    s_team2 = DataScope("team", "主管", "乙", {3}, {"运营乙"}, 1, 0)
    assert scope_signature(s_team1) == scope_signature(s_team1_reordered)
    assert scope_signature(s_all) != scope_signature(s_team1)
    assert scope_signature(s_team1) != scope_signature(s_team2)
    assert scope_signature(s_team1) != scope_signature(
        DataScope("team", "主管", "甲", {1, 3}, {"主管甲", "运营甲"}, 2, 1)
    )

    eng = build_engine(f"sqlite:///{(tmp_path / 'ver.db').as_posix()}")
    init_db(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with Sess() as db:
        ids = seed_protected_org_and_workflow(db)
        v0 = get_data_version(db)

        # 1) 全量清理递增经营版本
        invalidate_all()
        v1 = get_data_version(db)
        assert v1 != v0

        # 2) 更新 warehouse_sync_status.synced_at 触发版本变更
        db.add(
            SystemSetting(
                key="warehouse_sync_status",
                value_json='{"mode":"warehouse","synced_at":"2026-12-15T11:00:00+08:00"}',
                updated_by="test",
            )
        )
        db.commit()
        v2 = get_data_version(db)
        assert v2 != v1

        # 3) 待办状态流转只推进待办版本
        task_version = get_task_version()
        wi = db.get(WorkItem, ids["wi_sku_id"])
        assert wi is not None
        wi.status = "verified"
        wi.updated_at = utcnow()
        db.commit()
        invalidate_tasks()
        v3 = get_data_version(db)
        assert get_task_version() > task_version
        assert v3 == v2

        # 独立导入进程在同一秒内覆盖数仓，不依赖进程内失效通知。
        with Sess() as writer:
            setting = writer.get(SystemSetting, "warehouse_sync_status")
            setting.updated_at += timedelta(microseconds=1)
            writer.commit()
        assert get_data_version(db) != v3

    eng.dispose()


def test_pallet_health_and_skus_cache_hit_with_live_dispatched_refresh(tmp_path: Path):
    """集成验证：pallet/health 与 dashboard/skus 命中缓存 + 缓存命中后仍实时回查 dispatched_item_id + 角色隔离。"""
    from app.database import build_engine, get_db, init_db
    from app.models import SkuPalletRecord
    from app.routers import auth, dashboard, pallet
    from app.services.response_cache import bump_data_version, response_cache

    eng = build_engine(f"sqlite:///{(tmp_path / 'api_cache.db').as_posix()}")
    init_db(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with Sess() as db:
        ids = seed_protected_org_and_workflow(db)
        # 放一条 50 天准计提 SKU（预估计提 > 0，会进入 pre_warning_top 与 /dashboard/skus）
        pre_sku = SkuPalletRecord(
            country="TH", platform="Shopee", shop_name="SYN-OLD-SHOP", sku="SYN-CACHE-PRE",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘",
            plm_position="平销款", unit_name="合成业务一组", supervisor_name="主管甲",
            operator_name="运营甲", listing_days=50, stock_age_days=45, daily_sales=0.1,
            overseas_available_qty=20, public_pool_qty=0, overseas_in_transit_qty=0,
            local_overseas_qty=0, unit_cost_cny=10.0, stock_value_cny=200.0,
        )
        db.add(pre_sku)
        db.commit()
        pre_sku_id = pre_sku.id

    app = FastAPI()
    for rtr in (auth.router, dashboard.router, pallet.router):
        app.include_router(rtr)

    def _override_db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    bump_data_version()

    with TestClient(app) as client:
        r_login = client.post("/api/auth/login", json={"login_name": "经理乙", "password": "SynthPass123"})
        assert r_login.status_code == 200

        # 1) /api/pallet/health 首次 miss，二次 hit
        hits_0 = response_cache.stats()["hits"]
        h1 = client.get("/api/pallet/health").json()
        h2 = client.get("/api/pallet/health").json()
        assert response_cache.stats()["hits"] == hits_0 + 1
        assert h1 == h2
        pre_item_1 = next(x for x in h2["pre_warning_top"] if x["sku"] == "SYN-CACHE-PRE")
        assert pre_item_1["dispatched_item_id"] is None

        # 2) /api/dashboard/skus 首次 miss，二次 hit
        hits_1 = response_cache.stats()["hits"]
        s1 = client.get("/api/dashboard/skus?page=1&page_size=20").json()
        s2 = client.get("/api/dashboard/skus?page=1&page_size=20").json()
        assert response_cache.stats()["hits"] == hits_1 + 1
        assert s1 == s2

        # 3) 直接更新 SkuPalletRecord.dispatched_item_id（不触发 work_items 变更、缓存仍命中）
        #    验证两个接口在缓存命中后仍实时回查最新 dispatched_item_id！
        with Sess() as db:
            db.execute(
                update(SkuPalletRecord)
                .where(SkuPalletRecord.id == pre_sku_id)
                .values(dispatched_item_id=ids["wi_sku_id"])
            )
            db.commit()

        hits_before = response_cache.stats()["hits"]
        h3 = client.get("/api/pallet/health").json()
        s3 = client.get("/api/dashboard/skus?page=1&page_size=20").json()
        assert response_cache.stats()["hits"] == hits_before + 2
        assert next(x for x in h3["pre_warning_top"] if x["sku"] == "SYN-CACHE-PRE")["dispatched_item_id"] == ids["wi_sku_id"]
        assert next(x for x in s3["items"] if x["sku"] == "SYN-CACHE-PRE")["dispatched_item_id"] == ids["wi_sku_id"]

        # 4) 切到不同角色（运营甲）不会命中经理缓存
        client.post("/api/auth/login", json={"login_name": "运营甲", "password": "SynthPass123"})
        misses_before = response_cache.stats()["misses"]
        h_op = client.get("/api/pallet/health").json()
        assert response_cache.stats()["misses"] == misses_before + 1
        assert h_op["teams"] == []

    eng.dispose()
