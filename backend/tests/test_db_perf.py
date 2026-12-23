"""数据库并发 PRAGMA、复合索引增量迁移、WAL 截断优化与 HTTP GZip / 静态缓存回归测试（纯合成数据，零 PII）。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text


EXPECTED_COMPOSITE_INDEXES: dict[str, set[str]] = {
    "shipment_daily_metrics": {"ix_ship_scope_date_op", "ix_ship_date_wh_op"},
    "loss_order_details": {"ix_loss_scope_date_op", "ix_loss_scope_date_sup"},
    "sku_pallet_records": {"ix_sku_sup_val", "ix_sku_op_val"},
    "work_items": {
        "ix_workitem_status_assignee",
        "ix_workitem_status_sup",
        "ix_workitem_status_bkey",
    },
    "notification_logs": {"ix_notif_status_chan_created"},
}


@pytest.fixture(scope="module", autouse=True)
def _guard_env(tmp_path_factory):
    """在导入 app.* 前锁定隔离临时库与测试环境变量，绝不污染其它测试或实盘库。"""
    guard_db = tmp_path_factory.mktemp("wb_db_perf_guard") / "guard.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{guard_db.as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def test_sqlite_pragmas_and_composite_indexes_on_fresh_and_legacy_db(tmp_path: Path) -> None:
    from app.database import build_engine, init_db, optimize_sqlite_after_bulk_write

    db_file = tmp_path / "perf_check.db"
    eng = build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        init_db(eng)

        with eng.connect() as conn:
            assert str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower() == "wal"
            assert int(conn.execute(text("PRAGMA busy_timeout")).scalar()) == 15000
            assert int(conn.execute(text("PRAGMA cache_size")).scalar()) == -65536
            assert int(conn.execute(text("PRAGMA temp_store")).scalar()) == 2
            assert int(conn.execute(text("PRAGMA wal_autocheckpoint")).scalar()) == 2000

        insp = inspect(eng)
        for tbl, expected in EXPECTED_COMPOSITE_INDEXES.items():
            names = {str(ix.get("name") or "") for ix in insp.get_indexes(tbl)}
            assert expected.issubset(names), f"{tbl} missing indexes: {expected - names}"

        # 模拟旧库缺少全部 10 条复合索引，验证 init_db 增量补建幂等
        with eng.begin() as conn:
            for expected in EXPECTED_COMPOSITE_INDEXES.values():
                for idx_name in expected:
                    conn.execute(text(f"DROP INDEX IF EXISTS {idx_name}"))

        insp_before = inspect(eng)
        for tbl, expected in EXPECTED_COMPOSITE_INDEXES.items():
            names = {str(ix.get("name") or "") for ix in insp_before.get_indexes(tbl)}
            assert not (expected & names)

        init_db(eng)

        insp_after = inspect(eng)
        for tbl, expected in EXPECTED_COMPOSITE_INDEXES.items():
            names = {str(ix.get("name") or "") for ix in insp_after.get_indexes(tbl)}
            assert expected.issubset(names), f"{tbl} failed upgrade indexes: {expected - names}"

        # 验证批量写入后的 ANALYZE + WAL TRUNCATE 优化可执行且无异常
        optimize_sqlite_after_bulk_write(eng)
    finally:
        eng.dispose()


def test_gzip_middleware_and_guide_cache_headers() -> None:
    from app.main import app

    client = TestClient(app)

    # /guide 强制 no-cache 且支持 GZip 压缩（guide.html > 1KB）
    resp_guide = client.get("/guide", headers={"Accept-Encoding": "gzip"})
    assert resp_guide.status_code == 200
    assert resp_guide.headers.get("cache-control") == "no-cache"
    assert resp_guide.headers.get("content-encoding") == "gzip"

    # 小体积健康检查（< 1KB）无需压缩，快速直返
    resp_health = client.get("/api/health", headers={"Accept-Encoding": "gzip"})
    assert resp_health.status_code == 200
    assert resp_health.json()["status"] == "ok"
    assert resp_health.headers.get("content-encoding") is None


def test_dashboard_losses_server_pagination_cache_and_scope(tmp_path: Path) -> None:
    """验证 /api/dashboard/losses SQL 聚合、服务端分页、LIKE 转义、三层权限与缓存实时刷新。"""
    from sqlalchemy.orm import sessionmaker

    from app.database import build_engine, init_db
    from app.models import LossOrderDetail, WorkBatch, WorkItem
    from app.query_filters import DashboardFilters
    from app.scope import DataScope
    from app.services.dashboard_losses import get_dashboard_losses
    from app.services.response_cache import bump_data_version, response_cache

    db_file = tmp_path / "losses_paginated.db"
    eng = build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        init_db(eng)
        SessionMaker = sessionmaker(bind=eng, autoflush=False, autocommit=False, future=True)
        with SessionMaker() as db:
            rows = []
            # 12 笔正常品真亏损（跨 2 位主管、2 位运营）+ 2 笔清仓免涨 + 1 笔 60 天免涨
            for idx in range(12):
                is_a = idx < 8
                rows.append(
                    LossOrderDetail(
                        scope_profile="F01",
                        biz_date="2026-12-16" if idx % 2 == 0 else "2026-12-17",
                        order_id=f"SYN-ORD-{idx:03d}",
                        country="TH",
                        platform="Shopee",
                        goods_tier="纯小货",
                        warehouse_type="海外仓",
                        inventory_bucket="正常货盘",
                        unit_name="合成一部",
                        shop_name=f"SYN-SHOP-{'A' if is_a else 'B'}",
                        supervisor_name="合成主管甲" if is_a else "合成主管乙",
                        operator_name="合成运营甲" if is_a else "合成运营乙",
                        sku=f"SYN-SKU-{idx:03d}" if idx != 3 else "SYN-SKU-100%_ESC",
                        exempt_label="建议提至3%",
                        shipped_qty=1,
                        revenue_cny=100.0,
                        gross_profit_cny=float(-(120 - idx * 5)),
                        ad_fee_cny=12.0,
                        shipping_fee_cny=8.0,
                        refund_cny=0.0,
                        loss_driver="营销费率飙升" if idx < 9 else "物流超重",
                    )
                )
            for idx in range(2):
                rows.append(
                    LossOrderDetail(
                        scope_profile="F01",
                        biz_date="2026-12-17",
                        order_id=f"SYN-CLR-{idx:02d}",
                        country="PH",
                        platform="TikTok",
                        goods_tier="纯小货",
                        warehouse_type="海外仓",
                        inventory_bucket="清仓淘汰盘",
                        unit_name="合成一部",
                        shop_name="SYN-SHOP-A",
                        supervisor_name="合成主管甲",
                        operator_name="合成运营甲",
                        sku=f"SYN-CLR-SKU-{idx}",
                        exempt_label="海外仓清仓/淘汰免涨",
                        shipped_qty=1,
                        revenue_cny=50.0,
                        gross_profit_cny=-30.0,
                        loss_driver="清仓促销",
                    )
                )
            rows.append(
                LossOrderDetail(
                    scope_profile="F01",
                    biz_date="2026-12-17",
                    order_id="SYN-NEW-01",
                    country="TH",
                    platform="Shopee",
                    goods_tier="纯小货",
                    warehouse_type="直发仓",
                    inventory_bucket="正常货盘",
                    unit_name="合成一部",
                    shop_name="SYN-SHOP-B",
                    supervisor_name="合成主管乙",
                    operator_name="合成运营乙",
                    sku="SYN-NEW-SKU-1",
                    exempt_label="直发60天新店/新品免涨",
                    shipped_qty=1,
                    revenue_cny=40.0,
                    gross_profit_cny=-10.0,
                    loss_driver="新品破零",
                )
            )
            db.add_all(rows)
            wb = WorkBatch(
                module_type="dashboard_dispatch",
                title="合成批次",
                batch_date="2026-12-17",
            )
            db.add(wb)
            db.flush()
            wi = WorkItem(
                batch_id=wb.id,
                source_category="loss_order",
                business_key="syn:loss:test",
                title="合成亏损整改单",
            )
            db.add(wi)
            db.commit()
            wi_id = wi.id

            mgr_scope = DataScope(
                level="all",
                tier_label="全事业部",
                label="全事业部",
                user_ids=None,
                display_names=None,
                visible_user_count=51,
                subordinate_count=50,
            )
            op_scope = DataScope(
                level="self",
                tier_label="仅本人",
                label="仅本人（合成运营乙）",
                user_ids={2},
                display_names={"合成运营乙"},
                visible_user_count=1,
                subordinate_count=0,
            )
            flt = DashboardFilters(days=7)
            bump_data_version()

            # 1. 第 1 页（page_size=5）：三桶计数覆盖全量 15 单，summary 覆盖筛选后 12 单，items 仅 5 单
            p1 = get_dashboard_losses(db, mgr_scope, flt, bucket_filter="normal_loss", page=1, page_size=5)
            assert p1["total"] == 12
            assert p1["page"] == 1
            assert p1["page_size"] == 5
            assert p1["bucket_counts"] == {"normal_loss": 12, "clearance_loss": 2, "exempt_new": 1, "all": 15}
            assert p1["summary"]["total_orders"] == 12
            assert p1["summary"]["total_loss_cny"] == 1110.0
            assert p1["summary"]["top_drivers"][0] == {"driver": "营销费率飙升", "count": 9}
            assert [s["supervisor_name"] for s in p1["supervisor_ranking"]] == ["合成主管甲", "合成主管乙"]
            assert len(p1["items"]) == 5
            assert [it["gross_profit_cny"] for it in p1["items"]] == [-120.0, -115.0, -110.0, -105.0, -100.0]

            # 2. 第 3 页仅剩 2 单；第 4 页越界安全返回空列表但保留聚合摘要
            p3 = get_dashboard_losses(db, mgr_scope, flt, bucket_filter="normal_loss", page=3, page_size=5)
            assert len(p3["items"]) == 2
            assert [it["gross_profit_cny"] for it in p3["items"]] == [-70.0, -65.0]
            p4 = get_dashboard_losses(db, mgr_scope, flt, bucket_filter="normal_loss", page=4, page_size=5)
            assert p4["items"] == []
            assert p4["total"] == 12

            # 3. 关键字搜索支持 % / _ 字面量转义，不误匹配其他 SKU
            esc = get_dashboard_losses(db, mgr_scope, flt, bucket_filter="normal_loss", search="100%_esc", page=1, page_size=15)
            assert esc["total"] == 1
            assert esc["items"][0]["sku"] == "SYN-SKU-100%_ESC"

            # 4. 权限裁剪：运营乙仅可见自己的 4 笔正常亏损 + 1 笔 60 天免涨
            op_res = get_dashboard_losses(db, op_scope, flt, bucket_filter="normal_loss", page=1, page_size=15)
            assert op_res["bucket_counts"] == {"normal_loss": 4, "clearance_loss": 0, "exempt_new": 1, "all": 5}
            assert op_res["total"] == 4
            assert all(it["operator_name"] == "合成运营乙" for it in op_res["items"])

            # 5. 缓存命中且 dispatched_item_id 实时刷新
            hits_before = response_cache.stats()["hits"]
            first_id = p1["items"][0]["id"]
            target_row = db.get(LossOrderDetail, first_id)
            assert target_row is not None
            target_row.dispatched_item_id = wi_id
            db.commit()
            p1_cached = get_dashboard_losses(db, mgr_scope, flt, bucket_filter="normal_loss", page=1, page_size=5)
            assert response_cache.stats()["hits"] > hits_before
            assert p1_cached["items"][0]["dispatched_item_id"] == wi_id
    finally:
        eng.dispose()
