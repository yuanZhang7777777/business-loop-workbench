"""用乱序的合成记录验证先排序后分页、缓存隔离与权限裁剪。"""
import csv
import io
import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # 避免收集阶段提前绑定全局数据库和认证配置。
    with pytest.MonkeyPatch.context() as env:
        env.setenv("DEV_QUICK_LOGIN", "true")
        from app.database import build_engine, get_db, init_db
    from app.models import LossOrderDetail, SkuPalletRecord, User
    from app.routers import automation, automation_hub, dashboard
    from app.security import get_current_user
    from app.services.response_cache import response_cache

    path = tmp_path_factory.mktemp("sorting") / "sort.db"
    engine = build_engine(f"sqlite:///{path.as_posix()}")
    init_db(engine)
    api = FastAPI()
    for module in (automation, automation_hub, dashboard):
        api.include_router(module.router)

    def session():
        with Session(engine) as db:
            yield db

    api.dependency_overrides[get_db] = session
    api.dependency_overrides[get_current_user] = lambda: User(id=1, display_name="测试经理", role="manager")
    with Session(engine) as db:
        for i in (5, 2, 7, 4, 8, 3, 1, 0, 9, 6):
            common = dict(country="TH", platform="Test", shop_name=f"S{i}", sku=f"TEST-{i}",
                          goods_tier="纯小货", inventory_bucket="正常货盘",
                          supervisor_name="测试主管", operator_name=f"测试运营{i % 2}")
            db.add(SkuPalletRecord(**common, plm_position="利润款", stock_value_cny=i,
                                   daily_sales=10-i, sales_30d_qty=30-i, overseas_available_qty=i))
            db.add(LossOrderDetail(**common, biz_date="2026-12-01", order_id=f"T{i}",
                                   gross_profit_cny=-i-1, revenue_cny=i))
        db.commit()
    response_cache.clear()
    with TestClient(api) as c:
        yield c
    response_cache.clear()
    engine.dispose()


@pytest.fixture
def snapshots(monkeypatch):
    from app.routers import automation, automation_hub, dashboard

    rows = [dict(id=i, sku=f"TEST-{i}", country="TH", entry_date="2026-12-01", status="启用",
                 creator_name="", reason="", order_id=f"T{i}", shop_name=f"S{i}", daily_sales=i)
            for i in (9, 5, 1, 8, 6, 4, 7, 2, 3, 0)]
    ledger = sorted(rows, key=lambda row: row["id"], reverse=True)
    monkeypatch.setattr(dashboard, "ledger_source", lambda: ("ready", None, ledger, "synthetic"))
    meta = dict(key="big_goods_exec", label="test", status="missing", stale_after_hours=24)
    snapshot = dict(source_meta=meta, payload=dict(
        exception_rows=[dict(r, status="failed") for r in rows],
        shifts=[dict(void_orders=rows)], details_by_kind={"backfill": rows},
        by_date={"test": {"items": {"failed": rows}}},
    ))
    for name in ("get_big_goods_exec_snapshot", "get_unshipped_snapshot"):
        monkeypatch.setattr(automation, name, lambda: snapshot)
    for name in ("get_daily_blank_snapshot", "get_shipped_loss_snapshot"):
        monkeypatch.setattr(automation_hub, name, lambda: snapshot)
    for name in ("get_weekly_positioning_snapshot", "get_monday_reprice_snapshot", "get_big_goods_20d_snapshot"):
        monkeypatch.setattr(automation_hub, name, lambda: dict(source_meta=meta, payload={}))
    return snapshot["payload"]


@pytest.mark.parametrize("route,field", [
    ("dashboard/skus", "sku"), ("dashboard/losses", "revenue_cny"), ("dashboard/clearance", "sku"),
    ("pallet/repricing-tracking/exceptions", "sku"),
    ("pallet/repricing-tracking/exceptions?group_by=row", "sku"),
    ("pallet/positioning-updates", "daily_sales"),
    ("losses/shipped-automation/items", "sku"), ("losses/unshipped-automation/orders", "order_id"),
])
def test_pages(client, snapshots, route, field):
    route, _, group = route.partition("?")
    prefix = "ledger_" if route.endswith("clearance") else ""
    key = "sort" if route.endswith("skus") else prefix + "sort_by"

    def collect(params):
        values = []
        for page in (1, 2):
            query = {**params, prefix + "page": page, "page_size": 5}
            if group:
                query["group_by"] = group.split("=")[1]
            resp = client.get("/api/" + route, params=query)
            assert resp.status_code == 200
            data = resp.json()
            if prefix:
                data = data["ledger"]
            if "daily_blank" in data:
                data = data["daily_blank"]["details"]
            values.extend(r[field] for r in data["items"])
        return values

    default = collect({})
    assert len(set(default)) == len(default) == 10
    assert collect({key: "__class__"}) == default
    assert collect({key: field, prefix + "sort_dir": "bad"}) == default
    for direction in ("asc", "desc", "asc"):
        assert collect({key: field, prefix + "sort_dir": direction}) == sorted(default, reverse=direction == "desc")


def test_export_matches_list(client):
    for direction in ("asc", "desc"):
        params = {"sort": "sales_30d", "sort_dir": direction}
        data = client.get("/api/dashboard/skus", params=params).json()
        csv_data = client.get("/api/dashboard/skus/export", params=params).content.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(csv_data)))
        assert [int(row["30天单销"]) for row in rows] == sorted(range(21, 31), reverse=direction == "desc")
        assert [row["子SKU"] for row in rows] == [r["sku"] for r in data["items"]]


@pytest.mark.parametrize("role", ["operator", "supervisor"])
def test_sorted_scope(client, snapshots, role, monkeypatch):
    from app.models import User
    from app.security import get_current_user

    overrides = client.app.dependency_overrides
    monkeypatch.setitem(overrides, get_current_user, lambda: User(id=3, display_name="测试运营1", role=role))
    expected = [f"TEST-{i}" for i in (9, 7, 5, 3, 1)]
    for route, key in (("skus", "sort"), ("losses", "sort_by"), ("clearance", "ledger_sort_by")):
        params = {key: "sku", "ledger_sort_dir" if route == "clearance" else "sort_dir": "desc"}
        data = client.get("/api/dashboard/" + route, params=params).json()
        assert [r["sku"] for r in data.get("ledger", data)["items"]] == expected
    raw = client.get("/api/dashboard/skus/export", params={"sort": "sku", "sort_dir": "desc"})
    assert [r["子SKU"] for r in csv.DictReader(io.StringIO(raw.content.decode("utf-8-sig")))] == expected


def test_nullable_snapshot_sort():
    from app.services.table_sort import sort_snapshot

    for direction in ("asc", "desc"):
        rows = [{"value": v} for v in (None, 0, 12, "", -1)]
        sort_snapshot(rows, "value", direction, {"value"}, numeric_fields={"value"})
        assert [r["value"] for r in rows] == sorted([0, 12, -1], reverse=direction == "desc") + [None, ""]


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_mixed_snapshot_numbers(client, snapshots, direction):
    values = [2, "10", "invalid", None, 0, "NaN", "inf", "-inf"]
    expected = ([0, 2, "10"] if direction == "asc" else ["10", 2, 0]) + values[2:4] + values[5:]
    shift = snapshots["shifts"][0]
    shift["ops_rows"] = [{"sku": f"T{i}", "transfer_qty": v} for i, v in enumerate(values)]
    query = {"kind": "ops", "sort_by": "transfer_qty", "sort_dir": direction, "page_size": 4}
    result = []
    for page in (1, 2):
        response = client.get("/api/losses/unshipped-automation/orders", params={**query, "page": page})
        assert response.status_code == 200
        result.extend(r["transfer_qty"] for r in response.json()["items"])
    assert result == expected


@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_mixed_snapshot_identifiers(client, snapshots, direction):
    shift = snapshots["shifts"][0]
    shift["erp_rows"] = [{"order_id": v} for v in ("010", 2, None, 0, "")]
    response = client.get("/api/losses/unshipped-automation/orders", params={
        "kind": "erp", "sort_by": "order_id", "sort_dir": direction,
    })
    assert response.status_code == 200
    expected = [0, "010", 2] if direction == "asc" else [2, "010", 0]
    assert [r["order_id"] for r in response.json()["items"]] == expected + [None, ""]


@pytest.mark.parametrize("kind,source,field", [
    ("erp", "erp_rows", "order_id"), ("ops", "ops_rows", "sku"), ("zhuting", "zhuting_rows", "sku"),
    ("void", "void_orders", "order_id"), ("exception", "exception_orders", "order_id"),
])
def test_mixed_search(client, snapshots, kind, source, field):
    snapshots["shifts"][0][source] = [dict(order_id=v, sku=v) for v in ("010", 2, None, 0, "")]
    for search, expected in (("2", [2]), ("0", [0, "010"]), ("none", [])):
        response = client.get("/api/losses/unshipped-automation/orders", params={
            "kind": kind, "search": search, "sort_by": field, "sort_dir": "asc",
        })
        assert response.status_code == 200
        assert [r[field] for r in response.json()["items"]] == expected


@pytest.mark.parametrize("route,field,params", [
    ("pallet/repricing-tracking/exceptions", "target_price", {"group_by": "row"}),
    ("pallet/repricing-tracking/exceptions", "target_price", {"group_by": "sku"}),
    ("pallet/positioning-updates", "daily_sales", {}),
    ("losses/shipped-automation/items", "recalc_profit_cny", {}),
    ("losses/unshipped-automation/orders", "gross_profit_cny", {}),
])
def test_nonfinite_page_values(client, snapshots, route, field, params):
    rows = snapshots["exception_rows"] if field == "target_price" else snapshots["shifts"][0]["void_orders"]
    values = [float("nan"), 2, float("inf"), 0, float("-inf")] * 2
    for row, value in zip(rows, values):
        row[field] = value
    for page, expected in ((1, [0, 0, 2, 2, None]), (2, [None] * 5)):
        response = client.get("/api/" + route, params={
            **params, "page": page, "page_size": 5, "sort_by": field, "sort_dir": "asc",
        })
        assert response.status_code == 200
        data = response.json()
        if "daily_blank" in data:
            data = data["daily_blank"]["details"]
        assert [r[field] for r in data["items"]] == expected
    for row, value in zip(rows, values):
        assert math.isnan(row[field]) if math.isnan(value) else row[field] == value


def test_shipped_default_order_handles_mixed_profit(client, snapshots):
    rows = snapshots["by_date"]["test"]["items"]["failed"]
    for row, value in zip(rows, [2, "10", "bad", None, 0]):
        row["recalc_profit_cny"] = value
    response = client.get("/api/losses/shipped-automation/items", params={
        "sort_by": "recalc_profit_cny", "sort_dir": "desc",
    })
    assert response.status_code == 200
    values = [r["recalc_profit_cny"] for r in response.json()["items"]]
    assert values[:3] == ["10", 2, 0]
    assert all(value in (None, "bad") for value in values[3:])


@pytest.mark.parametrize("field", ["order_cnt", "qty"])
def test_shipped_invalid_count_sorted_last(client, snapshots, field):
    rows = snapshots["by_date"]["test"]["items"]["failed"]
    for row, value in zip(rows, [2, "10", "bad", None, 0] * 2):
        row[field] = value
    for direction in ("asc", "desc"):
        response = client.get("/api/losses/shipped-automation/items", params={
            "sort_by": field, "sort_dir": direction,
        })
        assert response.status_code == 200
        values = [r[field] for r in response.json()["items"]]
        assert values == sorted([0, 2, 10] * 2, reverse=direction == "desc") + [None] * 4
