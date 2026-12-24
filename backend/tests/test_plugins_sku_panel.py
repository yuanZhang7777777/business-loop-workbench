"""M8 热插拔插件注册中心与 SCWP 服务端三层真权限裁剪网关全合成单测（零真实 PII）。"""
from __future__ import annotations

import array
import gzip
import hashlib
import json
import os
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.services.scwp_slicer import CAT_DICT_FIELDS, CAT_FIELDS_U16, CAT_FIELDS_U8, pack_scwp, parse_scwp


def _le(tc: str, vals: list[Any]) -> bytes:
    arr = array.array(tc, vals)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def _write_with_gz(path: Path, payload: bytes) -> tuple[int, int]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    gz = gzip.compress(payload, compresslevel=6, mtime=0)
    Path(str(path) + ".gz").write_bytes(gz)
    return len(payload), len(gz)


def _build_synthetic_panel(assets_dir: Path, data_dir: Path, generated_at: str) -> dict[str, Any]:
    """构造 100% 合成 SCWP v2 快照（6 行 × 9 天，含一部/八部同 SKU 隔离 + 负利润 + 稀疏 CSR）。"""
    assets_dir.mkdir(parents=True, exist_ok=True)
    (assets_dir / "index.html").write_text("<!doctype html><html><body>SYN-PANEL</body></html>", encoding="utf-8")
    (assets_dir / "styles.css").write_text("body{margin:0}", encoding="utf-8")
    for js_name in ("app.js", "binary-loader.js", "filter-engine.js", "chart-svg.js", "xlsx-writer.js"):
        (assets_dir / js_name).write_text(f"// {js_name}\n", encoding="utf-8")
    (assets_dir.parent / "secret.txt").write_text("TOP_SECRET_DO_NOT_LEAK", encoding="utf-8")

    days = [f"2026-12-{d:02d}" for d in range(15, 6, -1)]
    core_days, ext_days = 7, 2
    rows = [
        dict(sku="SYN-SKU-001", mainSku="SYN-M01", title="合成品A", country="泰国", dept="合成一部", loc="利润款",
             supervisor="主管甲", seller="运营甲(Shopee)", goodsType="小货", productStatus="正常", salesStatus="在售",
             warehouse="TH仓", developer="开发甲", groupName="一组", bizGroup="集团一部",
             active30d=1, latestSales=5.0, latestInv=100, latestVal=5000.0, sales7d=35.0,
             sparse={0: (600.0, 72.0, 48.0, 90.0, 240.0, 150.0), 2: (400.0, 48.0, 32.0, 60.0, 160.0, 100.0)}),
        dict(sku="SYN-SKU-001", mainSku="SYN-M01", title="合成品A八部", country="泰国", dept="合成一部", loc="清仓款",
             supervisor="主管甲", seller="YYA-ALIAS(TikTok)", goodsType="小货", productStatus="正常", salesStatus="在售",
             warehouse="TH仓", developer="开发甲", groupName="一组", bizGroup="集团八部",
             active30d=1, latestSales=2.0, latestInv=40, latestVal=2400.0, sales7d=14.0,
             sparse={0: (300.0, -40.0, -50.0, 70.0, 150.0, 30.0), 1: (200.0, -30.0, -40.0, 50.0, 100.0, 20.0)}),
        dict(sku="SYN-SKU-002", mainSku="SYN-M02", title="合成品B", country="菲律宾", dept="合成一部", loc="平销款",
             supervisor="主管甲", seller="主管甲", goodsType="大货", productStatus="正常", salesStatus="在售",
             warehouse="PH仓", developer="开发甲", groupName="一组", bizGroup="集团一部",
             active30d=1, latestSales=1.0, latestInv=0, latestVal=0.0, sales7d=7.0, sparse={}),
        dict(sku="SYN-SKU-003", mainSku="SYN-M03", title="合成品C", country="马来西亚", dept="合成二部", loc="利润款",
             supervisor="主管乙", seller="运营乙(Shopee)", goodsType="小货", productStatus="正常", salesStatus="在售",
             warehouse="MY仓", developer="开发乙", groupName="二组", bizGroup="集团一部",
             active30d=1, latestSales=4.0, latestInv=80, latestVal=3200.0, sales7d=28.0,
             sparse={0: (500.0, 100.0, 60.0, 50.0, 200.0, 150.0), 3: (300.0, 60.0, 40.0, 30.0, 120.0, 90.0)}),
        dict(sku="SYN-SKU-004", mainSku="SYN-M04", title="合成品D", country="越南", dept="合成一部", loc="淘汰款",
             supervisor="主管甲", seller="外部销售丁", goodsType="大货", productStatus="停售", salesStatus="清仓",
             warehouse="VN仓", developer="开发甲", groupName="一组", bizGroup="集团八部",
             active30d=1, latestSales=0.0, latestInv=25, latestVal=1000.0, sales7d=0.0,
             sparse={1: (200.0, -20.0, -30.0, 40.0, 100.0, 20.0)}),
        dict(sku="SYN-SKU-005", mainSku="SYN-M05", title="合成品E", country="泰国", dept="外部部", loc="平销款",
             supervisor="外部主管戊", seller="外部销售戊", goodsType="小货", productStatus="正常", salesStatus="在售",
             warehouse="TH仓", developer="外部开发", groupName="外组", bizGroup="集团一部",
             active30d=1, latestSales=3.0, latestInv=60, latestVal=1800.0, sales7d=21.0,
             sparse={0: (600.0, 60.0, 40.0, 60.0, 240.0, 150.0)}),
    ]
    n = len(rows)
    dicts: dict[str, list[str]] = {}
    dmaps: dict[str, dict[str, int]] = {}
    for f in CAT_DICT_FIELDS:
        vals = ["泰国", "菲律宾", "马来西亚", "越南"] if f == "country" else (
            ["", "集团一部", "集团八部"] if f == "bizGroup" else [""] + sorted({r[f] for r in rows if r[f]})
        )
        dicts[f], dmaps[f] = vals, {v: i for i, v in enumerate(vals)}

    core_secs: list[tuple[str, str, bytes, int]] = [
        (k, "utf8", "\n".join(r[k] for r in rows).encode("utf-8"), n) for k in ("sku", "mainSku", "title")
    ]
    core_secs += [(f, "u8", _le("B", [dmaps[f][r[f]] for r in rows]), n) for f in CAT_FIELDS_U8]
    core_secs += [(f, "u16", _le("H", [dmaps[f][r[f]] for r in rows]), n) for f in CAT_FIELDS_U16]
    core_secs += [
        ("firstInDay", "i16", _le("h", [9000 + i for i in range(n)]), n),
        ("lastInDay", "i16", _le("h", [9400 + i for i in range(n)]), n),
        ("active30d", "u8", _le("B", [r["active30d"] for r in rows]), n),
        ("latestSales", "f32", _le("f", [r["latestSales"] for r in rows]), n),
        ("latestInv", "i32", _le("i", [r["latestInv"] for r in rows]), n),
        ("latestVal", "f32", _le("f", [r["latestVal"] for r in rows]), n),
        ("latestTurnover", "f32", _le("f", [20.0] * n), n),
        ("sales7d", "f32", _le("f", [r["sales7d"] for r in rows]), n),
        ("sales14d", "f32", _le("f", [r["sales7d"] * 2 for r in rows]), n),
        ("sales30d", "f32", _le("f", [r["sales7d"] * 4 for r in rows]), n),
        ("turnover7d", "f32", _le("f", [20.0] * n), n),
        ("unitCost", "f32", _le("f", [50.0] * n), n), ("cost", "f32", _le("f", [40.0] * n), n),
        ("freight", "f32", _le("f", [10.0] * n), n),
        ("centerInv", "i32", _le("i", [r["latestInv"] for r in rows]), n), ("poolInv", "i32", _le("i", [0] * n), n),
        ("inTransit", "i32", _le("i", [5] * n), n), ("localInv", "i32", _le("i", [0] * n), n),
        ("usableInv", "i32", _le("i", [r["latestInv"] for r in rows]), n),
        ("age", "f32", _le("f", [45.0] * n), n), ("listings", "i32", _le("i", [3] * n), n),
        ("dailySales", "f32", _le("f", [float(r["latestSales"] + di) for di in range(core_days) for r in rows]), core_days * n),
        ("dailyInv", "i32", _le("i", [int(r["latestInv"] + di) for di in range(core_days) for r in rows]), core_days * n),
        ("dailyVal", "f32", _le("f", [float(r["latestVal"] + di * 10) for di in range(core_days) for r in rows]), core_days * n),
    ]
    core_bin = pack_scwp("core", n, core_days, core_secs, {"dayStart": 0})
    core_hash = hashlib.sha256(core_bin).hexdigest()[:12]
    core_name = f"core.{core_hash}.bin"
    core_sz, core_gz_sz = _write_with_gz(data_dir / core_name, core_bin)

    trend_bin = pack_scwp(
        "trend", n, ext_days,
        [
            ("dailySales", "f32", _le("f", [float(r["latestSales"] + 100 + di) for di in range(ext_days) for r in rows]), ext_days * n),
            ("dailyInv", "i32", _le("i", [int(r["latestInv"] + 100 + di) for di in range(ext_days) for r in rows]), ext_days * n),
            ("dailyVal", "f32", _le("f", [float(r["latestVal"] + 1000 + di) for di in range(ext_days) for r in rows]), ext_days * n),
        ],
        {"dayStart": core_days},
    )
    trend_hash = hashlib.sha256(trend_bin).hexdigest()[:12]
    trend_name = f"trend.{trend_hash}.bin"
    trend_sz, trend_gz_sz = _write_with_gz(data_dir / trend_name, trend_bin)

    f30, f7, fl = [[0.0] * n for _ in range(6)], [[0.0] * n for _ in range(6)], [[0.0] * n for _ in range(6)]
    day_ptr, sp_row, sp_cols = [0], [], [[] for _ in range(6)]
    for di in range(len(days)):
        for ri, r in enumerate(rows):
            if vals := r["sparse"].get(di):
                sp_row.append(ri)
                for k in range(6):
                    sp_cols[k].append(vals[k])
                    f30[k][ri] += vals[k]
                    if di < 7:
                        f7[k][ri] += vals[k]
                    if di == 0:
                        fl[k][ri] = vals[k]
        day_ptr.append(len(sp_row))

    nnz = len(sp_row)
    fin_names = ("Rev", "PreDead", "Online", "Mkt", "Cost", "Gross1")
    fin_secs: list[tuple[str, str, bytes, int]] = (
        [(f"fin30d{nm}", "f32", _le("f", f30[k]), n) for k, nm in enumerate(fin_names)]
        + [(f"fin7d{nm}", "f32", _le("f", f7[k]), n) for k, nm in enumerate(fin_names)]
        + [(f"finLatest{nm}", "f32", _le("f", fl[k]), n) for k, nm in enumerate(fin_names)]
        + [("dayPtr", "i32", _le("i", day_ptr), len(day_ptr)), ("spRowIdx", "i32", _le("i", sp_row), nnz)]
        + [(f"sp{nm}", "f32", _le("f", sp_cols[k]), nnz) for k, nm in enumerate(fin_names)]
    )
    fin_bin = pack_scwp("finance", n, len(days), fin_secs, {"dayStart": 0, "financeSchemaVersion": 1, "sparseEntries": nnz})
    fin_hash = hashlib.sha256(fin_bin).hexdigest()[:12]
    fin_name = f"finance.{fin_hash}.bin"
    fin_sz, fin_gz_sz = _write_with_gz(data_dir / fin_name, fin_bin)

    s_rev = sum(f30[0])
    meta = {
        "schemaVersion": 2, "financeSchemaVersion": 1, "generatedAt": generated_at,
        "latestDay": days[0], "days": days, "coreDays": core_days,
        "rowCount": n, "activeRowCount": n, "inStockRowCount": sum(1 for r in rows if r["latestInv"] > 0),
        "uniqueSkuCount": len({r["sku"] for r in rows}),
        "groups": {
            "集团一部": {"rowCount": 4, "activeRowCount": 4, "inStockRowCount": 3, "latestPlmDay": days[0], "latestB01Day": days[0], "latestF01Day": days[0]},
            "集团八部": {"rowCount": 2, "activeRowCount": 2, "inStockRowCount": 2, "latestPlmDay": days[0], "latestB01Day": days[0], "latestF01Day": days[0]},
        },
        "files": {
            "core": f"data/{core_name}", "trend": f"data/{trend_name}", "finance": f"data/{fin_name}",
            "coreHash": core_hash, "trendHash": trend_hash, "financeHash": fin_hash,
            "coreBytes": core_sz, "coreGzipBytes": core_gz_sz, "trendBytes": trend_sz, "trendGzipBytes": trend_gz_sz,
            "financeBytes": fin_sz, "financeGzipBytes": fin_gz_sz, "financeNonZeroEntries": nnz,
        },
        "summary": {
            "totalInv": sum(r["latestInv"] for r in rows if r["latestInv"] > 0),
            "totalVal": round(sum(r["latestVal"] for r in rows if r["latestInv"] > 0), 2),
            "totalSalesLatest": round(sum(r["latestSales"] for r in rows), 2),
            "totalSales7d": round(sum(r["sales7d"] for r in rows), 2),
            "fin30dRev": round(s_rev, 2),
            "fin30dPreDeadMargin": round(sum(f30[1]) / s_rev, 6), "fin30dOnlineMargin": round(sum(f30[2]) / s_rev, 6),
            "fin30dMktRate": round(sum(f30[3]) / s_rev, 6), "fin30dCostRate": round(sum(f30[4]) / s_rev, 6),
            "fin30dGross1Margin": round(sum(f30[5]) / s_rev, 6),
        },
        "dicts": dicts,
        "dayNotes": [{"day": d, "sourceTag": "P01", "sourceNote": "", "g8SourceTag": "P04", "b01Ok": True, "b01G8Ok": True, "f01G1Ok": True, "f01G8Ok": True} for d in days],
    }
    meta_bytes = json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _write_with_gz(data_dir / "meta.json", meta_bytes)
    return {"meta": meta, "meta_bytes": meta_bytes, "core_bin": core_bin, "core_hash": core_hash}


@pytest.fixture()
def plugin_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "plugin_test.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")

    from app.database import build_engine, get_db, init_db
    from app.models import Department, User, UserAlias
    from app.routers import auth, dashboard, plugins, tasks
    from app.security import hash_password
    from app.services.hermes_automation_hub import clear_hub_memory_cache
    from app.services.real_data_ingestor import clear_memory_cache
    from app.services.sku_panel_plugin import clear_sku_panel_cache
    from app.time_utils import bj_now

    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(eng)
    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    pwd = hash_password("SynthPass123")
    with Sess() as db:
        d_root = Department(dingtalk_dept_id=8000, name="合成事业部", depth=0, dept_path="合成事业部")
        db.add(d_root)
        db.flush()
        d1 = Department(dingtalk_dept_id=8001, parent_dingtalk_dept_id=8000, name="合成一部", depth=1, dept_path="合成事业部-合成一部")
        d2 = Department(dingtalk_dept_id=8002, parent_dingtalk_dept_id=8000, name="合成二部", depth=1, dept_path="合成事业部-合成二部")
        db.add_all([d1, d2])
        db.flush()
        admin_u = User(login_name="管理员甲", display_name="管理员甲", role="admin", department_id=d_root.id, is_admin=True, password_hash=pwd)
        mgr_u = User(login_name="经理甲", display_name="经理甲", role="manager", department_id=d_root.id, is_admin=False, password_hash=pwd)
        sup_a = User(login_name="主管甲", display_name="主管甲", role="supervisor", department_id=d1.id, password_hash=pwd)
        sup_b = User(login_name="主管乙", display_name="主管乙", role="supervisor", department_id=d2.id, password_hash=pwd)
        db.add_all([admin_u, mgr_u, sup_a, sup_b])
        db.flush()
        op_a = User(login_name="运营甲", display_name="运营甲", role="operator", department_id=d1.id, supervisor_id=sup_a.id, password_hash=pwd)
        op_b = User(login_name="运营乙", display_name="运营乙", role="operator", department_id=d2.id, supervisor_id=sup_b.id, password_hash=pwd)
        op_c = User(login_name="运营丙", display_name="运营丙", role="operator", department_id=d2.id, supervisor_id=sup_b.id, password_hash=pwd)
        db.add_all([op_a, op_b, op_c])
        db.flush()
        db.add(UserAlias(user_id=op_a.id, alias="YYA-ALIAS", is_active=True))
        db.commit()

    assets_dir, data_dir = tmp_path / "panel_assets", tmp_path / "panel_data"
    gen_str = (bj_now() - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
    built = _build_synthetic_panel(assets_dir, data_dir, gen_str)

    for k, v in (
        ("SKU_PANEL_PLUGIN_ENABLED", "true"), ("SKU_PANEL_WEB_ASSETS_DIR", str(assets_dir)),
        ("SKU_PANEL_WEB_DATA_DIR", str(data_dir)), ("SKU_PANEL_STALE_HOURS", "30"),
        ("SKU_PANEL_SLICE_CACHE_MAX", "4"), ("HERMES_PROJECTS_ROOT", str(tmp_path / "no_hermes_proj")),
        ("HERMES_AUTOMATION_ROOT", str(tmp_path / "no_auto")), ("REAL_SNAPSHOT_CACHE_DIR", str(tmp_path / "snap_cache")),
        ("UNSHIPPED_DELIVERY_ROOT", str(tmp_path / "no_s3")),
    ):
        monkeypatch.setenv(k, v)
    clear_sku_panel_cache()
    clear_hub_memory_cache()
    clear_memory_cache()

    app = FastAPI()
    for rtr in (auth.router, plugins.router, dashboard.router, tasks.router):
        app.include_router(rtr)

    def _override_db():
        s = Sess()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        yield {"client": client, "tmp_path": tmp_path, "Sess": Sess, "built": built}
    clear_sku_panel_cache(); clear_hub_memory_cache(); clear_memory_cache(); eng.dispose()


def _login(client: TestClient, login_name: str) -> None:
    r = client.post("/api/auth/login", json={"login_name": login_name, "password": "SynthPass123"})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("mode", ["same", "distinct", "failure", "parse_failure"])
def test_concurrent_scope_builds(plugin_env, monkeypatch, mode):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Lock
    from time import sleep

    from app.config import load_settings
    from app.scope import DataScope
    from app.services import sku_panel_plugin as panel

    cfg = load_settings()
    sessions = plugin_env["Sess"]
    start, lock = Barrier(10), Lock()
    running = peak = slices = parses = 0
    original_slice, original_parse = panel.slice_scwp_dataset, panel.parse_scwp

    def parse(raw):
        nonlocal parses
        with lock:
            parses += 1
        sleep(0.05)
        if mode == "parse_failure":
            raise ValueError("synthetic parse")
        return original_parse(raw)

    def build(*args):
        nonlocal running, peak, slices
        with lock:
            slices += 1
            running += 1
            peak = max(peak, running)
        try:
            sleep(0.05)
            if mode == "failure":
                raise ValueError("synthetic slice")
            return original_slice(*args)
        finally:
            with lock:
                running -= 1

    def run(i, wait=True):
        names = {"运营甲" if i % 2 == 0 else "运营乙", f"SYN-{i}"}
        scope = DataScope("self", "合成", "合成", set(), names, 1, 0)
        with sessions() as db:
            if wait:
                start.wait(timeout=10)
            base = panel._load_base_meta(cfg.sku_panel_web_data_dir)
            return panel._get_or_build_scoped_bundle(db, scope, base, cfg)

    monkeypatch.setattr(panel, "parse_scwp", parse)
    monkeypatch.setattr(panel, "slice_scwp_dataset", build)
    with ThreadPoolExecutor(max_workers=10) as pool:
        jobs = [pool.submit(run, i if mode == "distinct" else 0) for i in range(10)]
        for i, job in enumerate(jobs):
            if mode in ("failure", "parse_failure"):
                with pytest.raises(ValueError, match="synthetic"):
                    job.result(timeout=10)
            else:
                result = job.result(timeout=10)
                sku = "SYN-SKU-003" if mode == "distinct" and i % 2 else "SYN-SKU-001"
                assert parse_scwp(result.core_raw)["sections"]["sku"] == [sku]
    print(mode, "parses", parses, "slices", slices, "peak", peak)
    assert parses == (1 if mode == "parse_failure" else 3)  # core / trend / finance 各一次
    assert slices == {"same": 1, "failure": 1, "parse_failure": 0, "distinct": 10}[mode]
    assert peak <= 2
    if mode in ("failure", "parse_failure"):
        assert panel.get_sku_panel_cache_stats()["slice_entries"] == 0
        monkeypatch.setattr(panel, "parse_scwp", original_parse)
        monkeypatch.setattr(panel, "slice_scwp_dataset", original_slice)
        assert run(0, wait=False).row_count == 1
        assert panel._BUILD_SLOTS.acquire(blocking=False)
        try:
            assert panel._BUILD_SLOTS.acquire(blocking=False)
            panel._BUILD_SLOTS.release()
        finally:
            panel._BUILD_SLOTS.release()


def test_unauthenticated_and_manager_admin_views(plugin_env):
    client, tmp_path, built = plugin_env["client"], plugin_env["tmp_path"], plugin_env["built"]

    # 1) 未登录拦截 401
    for url in ("/api/plugins/sku-panel/app/index.html", "/api/plugins/sku-panel/app/data/meta.json", "/api/plugins/registry", "/api/plugins/sku-panel/status"):
        assert client.get(url).status_code == 401

    # 2) 经理全量零拷贝透传 + 静态响应头 + 零路径泄漏
    _login(client, "经理甲")
    r_html = client.get("/api/plugins/sku-panel/app/index.html")
    assert r_html.status_code == 200 and "text/html" in r_html.headers["content-type"]
    assert r_html.headers.get("cache-control") == "no-cache"
    assert r_html.headers.get("content-security-policy") == "frame-ancestors 'self'"
    assert "x-frame-options" not in r_html.headers

    r_st = client.get("/api/plugins/sku-panel/status")
    assert r_st.status_code == 200 and str(tmp_path) not in r_st.text
    st = r_st.json()
    assert st["status"] == "fresh" and st["visible_rows"] == 6 and st["total_rows_unscoped"] == 6 and "diagnostics" not in st

    r_reg = client.get("/api/plugins/registry")
    assert r_reg.status_code == 200 and str(tmp_path) not in r_reg.text
    reg = r_reg.json()
    assert reg["summary"]["total"] == 7 and reg["summary"]["embedded_apps"] == 1 and reg["summary"]["data_receipts"] == 6
    assert reg["plugins"][0]["id"] == "sku_country_panel" and "diagnostics" not in reg["plugins"][0]

    r_meta = client.get("/api/plugins/sku-panel/app/data/meta.json", headers={"Accept-Encoding": "identity"})
    assert r_meta.status_code == 200 and r_meta.content == built["meta_bytes"]
    assert r_meta.headers.get("cache-control") == "private, no-cache" and "Cookie" in r_meta.headers.get("vary", "")

    r_core = client.get(f"/api/plugins/sku-panel/app/data/core.{built['core_hash']}.bin", headers={"Accept-Encoding": "gzip"})
    assert r_core.status_code == 200 and r_core.headers.get("content-encoding") == "gzip"
    assert r_core.headers.get("cache-control") == "private, max-age=300" and r_core.content == built["core_bin"]

    # 管理员在 registry / status 可见诊断字段
    _login(client, "管理员甲")
    assert "diagnostics" in client.get("/api/plugins/registry").json()["plugins"][0]
    assert "diagnostics" in client.get("/api/plugins/sku-panel/status").json()


def test_supervisor_and_operator_byte_level_scwp_isolation(plugin_env):
    client, built = plugin_env["client"], plugin_env["built"]

    # 3) 主管甲：仅团队行（Row 0/1/2/4，含一部+八部同SKU隔离、别名、负利润与主管归属行）
    _login(client, "主管甲")
    meta_sup = client.get("/api/plugins/sku-panel/app/data/meta.json").json()
    assert meta_sup["rowCount"] == 4 and meta_sup["uniqueSkuCount"] == 3
    assert all(meta_sup["dicts"][f][0] == "" for f in CAT_DICT_FIELDS)
    assert all("运营乙" not in s and "外部销售戊" not in s for s in meta_sup["dicts"]["seller"])
    assert all("主管乙" not in s and "外部主管戊" not in s for s in meta_sup["dicts"]["supervisor"])
    assert meta_sup["groups"]["集团一部"]["rowCount"] == 2 and meta_sup["groups"]["集团一部"]["totalInv"] == 100
    assert meta_sup["groups"]["集团一部"]["latestPlmDay"] == "2026-12-15"
    assert meta_sup["groups"]["集团八部"]["rowCount"] == 2 and meta_sup["groups"]["集团八部"]["totalInv"] == 65

    sm = meta_sup["summary"]
    assert sm["fin30dRev"] == pytest.approx(1700.0)
    assert sm["fin30dPreDeadMargin"] == pytest.approx(round(30.0 / 1700.0, 6))
    assert sm["fin30dOnlineMargin"] == pytest.approx(round(-40.0 / 1700.0, 6))
    assert sm["fin30dMktRate"] == pytest.approx(round(310.0 / 1700.0, 6))
    assert sm["fin30dCostRate"] == pytest.approx(round(750.0 / 1700.0, 6))
    assert sm["fin30dGross1Margin"] == pytest.approx(round(320.0 / 1700.0, 6))

    assert client.get(f"/api/plugins/sku-panel/app/data/core.{built['core_hash']}.bin").status_code == 404
    core_resp = client.get(f"/api/plugins/sku-panel/app/{meta_sup['files']['core']}")
    trend_resp = client.get(f"/api/plugins/sku-panel/app/{meta_sup['files']['trend']}")
    fin_resp = client.get(f"/api/plugins/sku-panel/app/{meta_sup['files']['finance']}")
    assert core_resp.status_code == 200 and trend_resp.status_code == 200 and fin_resp.status_code == 200
    assert b"SYN-SKU-003" not in core_resp.content and b"SYN-SKU-005" not in core_resp.content

    c_parsed, t_parsed, f_parsed = parse_scwp(core_resp.content), parse_scwp(trend_resp.content), parse_scwp(fin_resp.content)
    assert c_parsed["sections"]["sku"] == ["SYN-SKU-001", "SYN-SKU-001", "SYN-SKU-002", "SYN-SKU-004"]
    assert t_parsed["header"]["rowCount"] == 4 and list(t_parsed["sections"]["dailyInv"])[:4] == [200, 140, 100, 125]
    assert f_parsed["header"]["sparseEntries"] == 5
    assert list(f_parsed["sections"]["dayPtr"]) == [0, 2, 4, 5, 5, 5, 5, 5, 5, 5]
    assert list(f_parsed["sections"]["spRowIdx"]) == [0, 1, 1, 3, 0]
    assert [round(x, 1) for x in f_parsed["sections"]["spRev"]] == [600.0, 300.0, 200.0, 200.0, 400.0]
    assert [round(x, 1) for x in f_parsed["sections"]["spPreDead"]] == [72.0, -40.0, -30.0, -20.0, 48.0]

    # 4) 运营甲只见本人与别名行（绝不因 supervisor="主管甲" 看到 Row 2/4）
    _login(client, "运营甲")
    m_opa = client.get("/api/plugins/sku-panel/app/data/meta.json").json()
    assert m_opa["rowCount"] == 2 and m_opa["uniqueSkuCount"] == 1
    assert parse_scwp(client.get(f"/api/plugins/sku-panel/app/{m_opa['files']['core']}").content)["sections"]["sku"] == ["SYN-SKU-001", "SYN-SKU-001"]

    # 运营乙只见本人 Row 3（SYN-SKU-003）
    _login(client, "运营乙")
    m_opb = client.get("/api/plugins/sku-panel/app/data/meta.json").json()
    assert m_opb["rowCount"] == 1 and m_opb["dicts"]["seller"] == ["", "运营乙(Shopee)"]
    c_opb = client.get(f"/api/plugins/sku-panel/app/{m_opb['files']['core']}").content
    assert b"SYN-SKU-001" not in c_opb and parse_scwp(c_opb)["sections"]["sku"] == ["SYN-SKU-003"]

    # 0 行运营丙：合法空 SCWP core/trend/finance
    _login(client, "运营丙")
    st_c = client.get("/api/plugins/sku-panel/status").json()
    assert st_c["visible_rows"] == 0 and st_c["groups"] == {} and st_c["summary"]["fin30dPreDeadMargin"] is None
    m_opc = client.get("/api/plugins/sku-panel/app/data/meta.json").json()
    assert m_opc["rowCount"] == 0 and all(m_opc["dicts"][f] == [""] for f in CAT_DICT_FIELDS)
    for key in ("core", "trend", "finance"):
        resp = client.get(f"/api/plugins/sku-panel/app/{m_opc['files'][key]}")
        assert resp.status_code == 200
        p = parse_scwp(resp.content)
        assert p["header"]["rowCount"] == 0
        if key == "finance":
            assert p["header"]["sparseEntries"] == 0 and list(p["sections"]["dayPtr"]) == [0] * 10


def test_traversal_degradation_refresh_dispatch_and_u32(plugin_env, monkeypatch: pytest.MonkeyPatch):
    client, tmp_path, Sess = plugin_env["client"], plugin_env["tmp_path"], plugin_env["Sess"]
    from app.models import AuditEvent
    from app.services.sku_panel_plugin import clear_sku_panel_cache, get_sku_panel_cache_stats

    # u32 roundtrip 自检
    u32_bin = pack_scwp("test", 2, 1, [("ids", "u32", _le("I", [100001, 4000000001]), 2)])
    assert list(parse_scwp(u32_bin)["sections"]["ids"]) == [100001, 4000000001]

    # 5) 路径穿越与非法静态名全被拒 404
    _login(client, "经理甲")
    for bad in ("../secret.txt", "%2e%2e/secret.txt", "unknown.js", "data/../../x", "data/%2e%2e/%2e%2e/x", "data/other.json"):
        assert client.get(f"/api/plugins/sku-panel/app/{bad}").status_code == 404

    # 7) POST /refresh 权限校验 + 清缓存 + 审计留痕
    _login(client, "运营乙")
    assert client.get("/api/plugins/sku-panel/status").status_code == 200
    assert get_sku_panel_cache_stats()["slice_entries"] >= 1
    assert client.post("/api/plugins/sku-panel/refresh").status_code == 403
    _login(client, "主管甲")
    assert client.post("/api/plugins/sku-panel/refresh").status_code == 403

    _login(client, "经理甲")
    r_ref = client.post("/api/plugins/sku-panel/refresh")
    assert r_ref.status_code == 200 and r_ref.json()["ok"] is True and r_ref.json()["cleared_cache_entries"] >= 1
    assert get_sku_panel_cache_stats()["slice_entries"] == 0
    with Sess() as db:
        aud = db.scalar(select(AuditEvent).where(AuditEvent.action == "plugin_sku_panel_refresh"))
        assert aud is not None and aud.target_id == "sku_country_panel"

    # 8) 派单 data_page="pallet.panel_trend" -> floating-summary 精准回跳
    ref_key = "sku_panel:2026-12-15:集团一部:SYN-SKU-001:泰国"
    r_disp = client.post(
        "/api/dashboard/dispatch",
        json={"source_tab": "pallet.panel_trend", "deadline_days": 2, "targets": [{
            "assignee_name": "运营甲", "title": "跟进 SYN-SKU-001 泰国清仓趋势",
            "source_category": "pallet_accrual", "sku": "SYN-SKU-001", "country": "泰国",
            "ref_key": ref_key, "data_page": "pallet.panel_trend", "highlight_key": ref_key,
        }]},
    )
    assert r_disp.status_code == 200 and r_disp.json()["created_count"] == 1
    item_id = r_disp.json()["item_ids"][0]
    matched = [it for it in client.get("/api/tasks/floating-summary").json()["open_tasks"] if it["id"] == item_id]
    assert len(matched) == 1
    dl = matched[0]["data_link"]
    assert dl["page"] == "pallet.panel_trend" and dl["tab"] == "skus"
    assert dl["search"] == "SYN-SKU-001" and dl["country"] == "泰国" and dl["label"] == "定位极速货盘趋势"

    # 6) 禁用与数据目录缺失优雅降级（零 500）
    monkeypatch.setenv("SKU_PANEL_PLUGIN_ENABLED", "false")
    clear_sku_panel_cache()
    assert client.get("/api/plugins/sku-panel/status").json()["status"] == "disabled"
    reg_dis = client.get("/api/plugins/registry").json()
    assert reg_dis["plugins"][0]["status"] == "disabled" and reg_dis["plugins"][0]["enabled"] is False
    assert client.get("/api/plugins/sku-panel/app/index.html").status_code == 503
    assert client.get("/api/plugins/sku-panel/app/data/meta.json").status_code == 503

    monkeypatch.setenv("SKU_PANEL_PLUGIN_ENABLED", "true")
    monkeypatch.setenv("SKU_PANEL_WEB_DATA_DIR", str(tmp_path / "missing_data_dir"))
    clear_sku_panel_cache()
    st_mis = client.get("/api/plugins/sku-panel/status")
    assert st_mis.status_code == 200 and st_mis.json()["status"] == "missing" and str(tmp_path) not in st_mis.text
    assert client.get("/api/plugins/registry").json()["plugins"][0]["status"] == "missing"


def test_optional_json_remaps_and_rebuilds_scoped_diagnosis(plugin_env):
    client, root = plugin_env["client"], plugin_env["tmp_path"]
    prefix = "/api/plugins/sku-panel/app/"
    _login(client, "主管甲")
    legacy = client.get(prefix + "data/meta.json").json()
    assert "online" not in legacy["files"] and "diagnosis" not in legacy["files"]
    assert client.get(prefix + "data/online.abc.json").status_code == 404
    (root / "panel_assets" / "ai-diagnosis.js").write_text("/* synthetic */")
    assert client.get(prefix + "ai-diagnosis.js").status_code == 200

    meta = plugin_env["built"]["meta"]
    data = root / "panel_data"
    for kind in ("online", "diagnosis"):
        name = f"{kind}.abc.json"
        meta["files"].update({kind: "data/" + name, kind + "Hash": "abc"})
        payload = {"schemaVersion": 1, "latestDay": meta["latestDay"], "rowCount": 6,
                   "rows": {str(i): {"score": i, "sev": "warn", "action": f"act{i}", "tags": [f"tag{i}"]}
                            for i in range(6)}}
        if kind == "diagnosis":
            payload.update(summary={"totalRows": 6}, narrative={"summary": "global-only"})
        _write_with_gz(data / name, json.dumps(payload).encode())
    _write_with_gz(data / "meta.json", json.dumps(meta).encode())

    for role, indices in (("经理甲", list(range(6))), ("主管甲", [0, 1, 2, 4]), ("运营乙", [3]), ("运营丙", [])):
        _login(client, role)
        files = client.get(prefix + "data/meta.json").json()["files"]
        for kind in ("online", "diagnosis"):
            res = client.get(prefix + files[kind])
            assert res.status_code == 200 and res.headers["content-type"].startswith("application/json")
            body = res.json()
            assert body["rowCount"] == len(indices)
            assert {k: v["score"] for k, v in body["rows"].items()} == {str(j): v for j, v in enumerate(indices)}
            if role == "经理甲":
                assert res.content == (data / f"{kind}.abc.json").read_bytes()
                continue
            assert client.get(prefix + meta["files"][kind]).status_code == 404
            if kind == "diagnosis":
                assert "global-only" not in res.text
                assert body["summary"]["totalRows"] == body["summary"]["warnCount"] == len(indices)
                assert {x["tag"] for x in body["summary"]["topTags"]} == {f"tag{i}" for i in indices}
                assert body["summary"]["topActions"] == [f"act{i}" for i in indices[:3]]


def test_sparse_optional_json_uses_core_row_count_and_visible_values(plugin_env):
    from app.models import User, UserAlias

    client, root = plugin_env["client"], plugin_env["tmp_path"]
    with plugin_env["Sess"]() as db:
        op = db.scalar(select(User).where(User.login_name == "运营甲"))
        db.add(UserAlias(user_id=op.id, alias="外部销售丁"))
        db.commit()
    data = root / "panel_data"
    meta = plugin_env["built"]["meta"]
    meta["onlineCoveredGroups"] = ["group1", "group8"]
    base = {"schemaVersion": 1, "latestDay": meta["latestDay"], "rowCount": 6}
    dates = {"group1": meta["latestDay"], "group8": meta["latestDay"]}
    online = dict(base, sourceDates=dates, matchedRows=2,
                  rows={str(i): {"cnt": 1, "shops": 1, "items": [{"id": f"listing-{i}"}]} for i in [3, 4]})
    diagnosis = dict(base, mode="rule_engine", generatedAt=meta["generatedAt"],
                     rows={str(i): {"sev": "critical", "score": 95, "tags": ["risk"],
                                    "headline": "合成风险", "action": f"action-{i}"} for i in [3, 4]},
                     summary={"totalRows": 6, "criticalCount": 2, "healthyCount": 4, "atRiskValueCny": 4200,
                              "topTags": [{"tag": "risk", "label": "合成风险", "count": 2, "valueCny": 4200}]},
                     narrative={"highlights": ["global-only"]})
    for kind, doc in (("online", online), ("diagnosis", diagnosis)):
        name = f"{kind}.sparse.json"
        meta["files"].update({kind: "data/" + name, kind + "Hash": "sparse"})
        _write_with_gz(data / name, json.dumps(doc).encode())
    _write_with_gz(data / "meta.json", json.dumps(meta).encode())
    prefix = "/api/plugins/sku-panel/app/"
    for role, size, hit in (("经理甲", 6, None), ("主管甲", 4, "3"), ("运营甲", 3, "2"), ("运营丙", 0, None)):
        _login(client, role)
        scoped = client.get(prefix + "data/meta.json").json()
        assert scoped["onlineCoveredGroups"] == meta["onlineCoveredGroups"]
        listing, report = [client.get(prefix + scoped["files"][k]).json() for k in ("online", "diagnosis")]
        assert listing["rowCount"] == report["rowCount"] == scoped["rowCount"] == size
        assert listing["sourceDates"] == dates and listing["latestDay"] == report["latestDay"] == meta["latestDay"]
        if role == "经理甲":
            assert listing == online and report == diagnosis
            continue
        assert listing["matchedRows"] == int(bool(hit))
        assert listing["rows"] == ({hit: online["rows"]["4"]} if hit else {})
        assert report["rows"] == ({hit: diagnosis["rows"]["4"]} if hit else {})
        assert report["summary"] == {
            "totalRows": size, "criticalCount": int(bool(hit)), "warnCount": 0, "infoCount": 0,
            "healthyCount": size - int(bool(hit)), "atRiskValueCny": 1000 if hit else 0,
            "topTags": [{"tag": "risk", "label": "合成风险", "count": 1, "valueCny": 1000}] if hit else [],
            "topActions": ["action-4"] if hit else [],
        }
        assert report["narrative"] == {
            "title": f"{meta['latestDay']} 货盘每日 AI 诊断摘要",
            "highlights": ["合成风险 1 行，涉及 ¥1,000.00"] if hit else ["当前可见范围未触发风险规则"],
            "priorityFocus": "action-4" if hit else "继续跟踪库存与销量变化",
        }


def test_scoped_diagnosis_rounds_each_row_before_summing_and_preserves_tag_priority():
    from app.services.sku_panel_plugin import _scoped_json

    doc = {"latestDay": "2026-12-15", "summary": {"topTags": [
        {"tag": "a", "label": "优先"}, {"tag": "b", "label": "次要"}]},
        "rows": {"0": {"tags": ["b"], "sev": "info", "action": "建议一"},
                 "2": {"tags": ["a", "b"], "sev": "warn", "action": "建议二"}}}
    result = json.loads(_scoped_json("diagnosis", doc, [0, 2], [1.005, 999, 0.005]))
    summary = result["summary"]
    assert summary["atRiskValueCny"] == 1.02
    assert summary["warnCount"] == summary["infoCount"] == 1
    assert summary["topTags"] == [{"tag": "a", "label": "优先", "count": 1, "valueCny": 0.01},
                                  {"tag": "b", "label": "次要", "count": 2, "valueCny": 1.02}]


def test_scoped_diagnosis_prioritizes_critical_tag_over_repeated_warnings():
    from app.services.sku_panel_plugin import _scoped_json

    warning = {"tags": ["stockout_soon"], "sev": "warn", "action": "补货"}
    critical = {"tags": ["no_online_high_stock"], "sev": "critical", "action": "补刊登"}
    doc = {"latestDay": "2026-12-21", "summary": {}, "rows": {"0": warning, "1": warning, "3": critical}}
    result = json.loads(_scoped_json("diagnosis", doc, [0, 1, 2, 3], [9000, 8000, 0, 1000]))
    summary = result["summary"]
    assert summary["healthyCount"] == 1
    assert [t["tag"] for t in summary["topTags"]] == ["no_online_high_stock", "stockout_soon"]
    assert summary["topActions"] == ["立即核查下架原因并补刊登", "确认在途补货时间，必要时控制销售节奏"]
    assert result["narrative"]["priorityFocus"] == summary["topActions"][0]


def test_scoped_diagnosis_prioritizes_restricted_no_online_over_deadstock_and_bleed():
    from app.services.sku_panel_plugin import _scoped_json

    restricted = {
        "tags": ["no_online_restricted", "deadstock_risk", "margin_bleed", "high_ad_ratio"],
        "sev": "critical",
        "action": "暂停上架，转合规核查并评估线下处置",
    }
    doc = {"latestDay": "2026-12-22", "summary": {}, "rows": {"0": restricted}}
    result = json.loads(_scoped_json("diagnosis", doc, [0], [3200]))
    summary = result["summary"]
    assert summary["topTags"][0]["tag"] == "no_online_restricted"
    assert summary["topActions"][0] == "暂停上架，转合规核查并评估线下处置"
    assert result["narrative"]["priorityFocus"] == "暂停上架，转合规核查并评估线下处置"
