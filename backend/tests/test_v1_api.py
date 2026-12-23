from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("wb_v1_full") / "test_workbench.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{Path(db_path).as_posix()}"
    os.environ["DINGTALK_DRY_RUN"] = "true"
    os.environ["DEV_QUICK_LOGIN"] = "true"

    from app import main

    with TestClient(main.app) as c:
        yield c


def _switch_to_role(client: TestClient, role: str) -> dict:
    r = client.get("/api/auth/dev-users")
    assert r.status_code == 200
    users = r.json()["users"]
    target = None
    if role == "supervisor":
        sups = [u for u in users if u["role"] == "supervisor"]
        sups.sort(key=lambda x: -x["direct_report_count"])
        target = sups[0]
    else:
        for u in users:
            if u["role"] == role:
                target = u
                break
    assert target is not None, f"未找到角色 {role}"
    sw = client.post("/api/auth/dev-switch", json={"user_id": target["id"]})
    assert sw.status_code == 200
    return sw.json()["user"]


def test_health_portal_and_path_traversal_guard(client: TestClient):
    assert client.get("/api/health").json()["version"] == "1.0.0"
    trav = client.get("/..%2F..%2FAGENTS.md")
    assert "协作红线" not in trav.text

    mgr = _switch_to_role(client, "manager")
    assert mgr["can_access_admin"] is True
    assert mgr["data_scope"]["level"] == "all"

    from app.database import SessionLocal
    from app.models import PortalLink
    from sqlalchemy import select

    assert client.get("/api/portal/links").json()["items"] == []
    from app.portal_catalog import install_company_links
    names = ["衡哲ERP", "销售系统", "运营管理系统", "数仓 - 衡哲数据可视化", "子SKU查询", "WebMail - 邮件系统 | Winmail Server"]
    urls = {name: f"https://app-{i}.test:8080/#/index" for i, name in enumerate(names)}
    with SessionLocal.begin() as db:
        assert install_company_links(db, urls) == 6
        assert install_company_links(db, urls) == 0
        assert len(list(db.scalars(select(PortalLink)))) == 6
    links = client.get("/api/portal/links").json()["items"]
    assert [lk["name"] for lk in links] == names
    assert [lk["url"] for lk in links] == list(urls.values())
    assert [lk["name"] for lk in client.get("/api/admin/portal/links").json()["items"]] == names
    for lk in links:
        assert ".local" not in lk["url"]
        assert "localhost" not in lk["url"]
    for role in ("supervisor", "operator"):
        _switch_to_role(client, role)
        assert client.get("/api/portal/links").json()["items"] == links
        assert client.get("/api/admin/portal/links").status_code == 403
    _switch_to_role(client, "manager")


def test_company_bookmark_import_respects_edits_and_rejects_partial_input(client: TestClient):
    from app.database import SessionLocal
    from app.portal_catalog import install_company_links, COMPANY_BOOKMARKS
    from app.models import PortalLink
    from fastapi import HTTPException
    from sqlalchemy import select

    urls = {name: f"https://app-{i}.test:8080/#/index" for i, (name, _) in enumerate(COMPANY_BOOKMARKS)}
    with SessionLocal() as db:
        install_company_links(db, urls)
        first = db.scalar(select(PortalLink).where(PortalLink.name == "衡哲ERP"))
        first.is_active = False
        first.sort_order = 81
        db.flush()
        assert install_company_links(db, urls) == 0
        assert not first.is_active and first.sort_order == 81
        for bad in ["http://localhost/", "https://foo:bar@company.test/", "http://[broken", "https://a.test:abc"]:
            with pytest.raises(HTTPException):
                install_company_links(db, {**urls, "销售系统": bad})
        for spec in [{}, {**urls, "销售系统": urls["衡哲ERP"]},
                     {**urls, "销售系统": "https://site.test/?login=private"},
                     {**urls, "销售系统": "https://other.test/"}]:
            with pytest.raises(ValueError):
                install_company_links(db, spec)
        assert len(db.new) == 0
        db.rollback()


def test_full_scope_dashboard_five_themes_and_three_tier_scope(client: TestClient):
    _switch_to_role(client, "manager")
    ov = client.get("/api/dashboard/overview?days=7").json()
    assert ov["data_scope"]["level"] == "all"
    assert ov["kpis"]["revenue_cny"] > 0
    assert len(ov["kpis"]["platform_mix"]) >= 3
    assert len(ov["kpis"]["rate_health"]) == 5
    assert ov["kpis"]["clearance_time_progress_pct"] > 0
    assert ov["kpis"]["weekly_listing_rate_pct"] > 0
    assert len(ov["risk_radar"]["risks"]) >= 1
    assert len(ov["supervisor_summary"]) >= 1
    assert len(ov["filter_options"]["supervisors"]) >= 1

    # 按主管自然下钻
    first_sup = ov["filter_options"]["supervisors"][0]
    sup_ov = client.get(f"/api/dashboard/overview?days=7&supervisor={first_sup}").json()
    assert sup_ov["kpis"]["revenue_cny"] <= ov["kpis"]["revenue_cny"]

    # 店铺经营与刊登动销宽表
    shops = client.get("/api/dashboard/shops?days=7").json()
    assert shops["total"] > 0
    assert "weekly_listing_rate_pct" in shops["items"][0]
    assert "utilization_7d_pct" in shops["items"][0]
    assert "all" in shops["scene_counts"]

    # 全量商品货盘（严格区分上架天数 vs 真实库龄）
    skus = client.get("/api/dashboard/skus?page=1&page_size=20").json()
    assert skus["total"] > 0
    assert "stock_age_days" in skus["items"][0]
    assert "listing_days" in skus["items"][0]
    exp = client.get("/api/dashboard/skus/export?scene=accrual")
    assert exp.status_code == 200
    assert "真实库龄" in exp.text

    # 清仓与淘汰专项（15 日计提去化 + 只读台账镜像）
    clr = client.get("/api/dashboard/clearance").json()
    assert len(clr["tier_comparison"]) == 3
    assert len(clr["jiti_trend"]) == 15
    assert clr["ledger"]["read_only_mirror"] is True
    assert "alidocs.dingtalk.com" in clr["ledger"]["dingtalk_sheet_url"]

    # 亏损订单归因（3 桶隔离）
    losses = client.get("/api/dashboard/losses?days=7&bucket_filter=normal_loss").json()
    assert losses["bucket_counts"]["all"] >= losses["bucket_counts"]["normal_loss"]
    assert all(x["exempt_label"] == "建议提至3%" for x in losses["items"])

    # 后台治理权限严格隔离
    assert client.get("/api/admin/sync-health").status_code == 200
    assert client.get("/api/admin/org/tree").status_code == 200

    sup = _switch_to_role(client, "supervisor")
    assert sup["data_scope"]["level"] == "team"
    assert client.get("/api/admin/sync-health").status_code == 403
    assert client.get("/api/admin/org/tree").status_code == 403

    op = _switch_to_role(client, "operator")
    assert op["data_scope"]["level"] == "self"
    op_skus = client.get("/api/dashboard/skus?page=1&page_size=50").json()["items"]
    assert len(op_skus) > 0
    assert all(row["operator_name"] == op["display_name"] for row in op_skus)
    assert client.get("/api/admin/sync-health").status_code == 403


def test_standalone_account_password_reset_and_prod_guard(client: TestClient, monkeypatch):
    dev_info = client.get("/api/auth/dev-users").json()
    assert dev_info["enabled"] is True
    assert dev_info["demo_default_password"] == "Hz123456"

    from app.routers import auth as auth_router

    monkeypatch.setattr(auth_router, "settings", replace(auth_router.settings, dev_quick_login=False))
    prod_info = client.get("/api/auth/dev-users").json()
    assert prod_info["enabled"] is False
    assert prod_info["demo_default_password"] is None
    assert prod_info["users"] == []
    monkeypatch.undo()

    _switch_to_role(client, "manager")
    users = client.get("/api/admin/org/tree").json()["users"]
    target_op = next(u for u in users if u["role"] == "operator" and u["employment_status"] == "active")

    reset = client.post(f"/api/admin/org/users/{target_op['id']}/reset-password")
    assert reset.status_code == 200
    temp_pwd = reset.json()["temp_password"]
    assert len(temp_pwd) >= 8

    login = client.post("/api/auth/login", json={"login_name": target_op["login_name"], "password": temp_pwd})
    assert login.status_code == 200
    assert login.json()["user"]["must_change_password"] is False

    same = client.post("/api/auth/change-password", json={"old_password": temp_pwd, "new_password": temp_pwd})
    assert same.status_code == 400

    ok_chg = client.post("/api/auth/change-password", json={"old_password": temp_pwd, "new_password": "NewSafePass99"})
    assert ok_chg.status_code == 200
    assert client.get("/api/auth/me").json()["user"]["must_change_password"] is False


def test_rectification_flow_effect_verification_and_extensions(client: TestClient):
    mgr = _switch_to_role(client, "manager")
    ov = client.get("/api/dashboard/overview?days=7").json()
    risk = ov["risk_radar"]["risks"][0]

    # 从风险雷达一键发起整改流转（自动携带建单基线指标）
    disp = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "overview",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": risk["top_operator"],
                    "title": f"核查 {risk['top_shop']} {risk['metric_label']}异动",
                    "source_category": "risk_alert",
                    "shop_name": risk["top_shop"],
                    "country": risk["country"],
                    "platform": risk["platform"],
                    "baseline_metric_label": risk["metric_label"],
                    "baseline_metric_value": f"{risk['current_pct']}%",
                }
            ],
        },
    )
    assert disp.status_code == 200
    assert disp.json()["created_count"] == 1
    wi_id = disp.json()["item_ids"][0]

    # 同人同店同类别重复派单自动去重跳过
    dup = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "overview",
            "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": risk["top_operator"],
                    "title": "重复派单测试",
                    "source_category": "risk_alert",
                    "shop_name": risk["top_shop"],
                }
            ],
        },
    )
    assert dup.status_code == 200
    assert dup.json()["created_count"] == 0
    assert len(dup.json()["skipped_duplicates"]) == 1

    # 切一线运营：自建个人待办 + 严格状态机 + 流转时间线 + 复盘统计
    op = _switch_to_role(client, "operator")
    fs = client.get("/api/tasks/floating-summary").json()
    assert "my_todo_tasks" in fs
    assert "pending_confirmations" not in fs

    created = client.post(
        "/api/tasks/quick-create",
        json={
            "title": "核查个人店铺亏损单并调价",
            "assignee_name": op["display_name"],
            "source_category": "loss_order",
            "sku": "HZ-TEST-999",
            "baseline_metric_label": "单笔毛利",
            "baseline_metric_value": "-¥95",
            "deadline_days": 2,
        },
    )
    assert created.status_code == 200
    my_wi_id = created.json()["id"]

    # 状态机：严禁 pending 直接跳 verified
    assert client.post(f"/api/tasks/items/{my_wi_id}/status", json={"status": "verified", "note": "跳步"}).status_code == 400
    assert client.post(f"/api/tasks/items/{my_wi_id}/status", json={"status": "submitted", "note": "已将售价上调 8% 并关停高耗词"}).status_code == 200
    assert client.post(f"/api/tasks/items/{my_wi_id}/status", json={"status": "verified", "note": "自查闭环"}).status_code == 200
    assert client.post(f"/api/tasks/items/{my_wi_id}/status", json={"status": "in_progress"}).status_code == 400

    items = client.get("/api/tasks/items").json()["items"]
    target = next(x for x in items if x["id"] == my_wi_id)
    assert [e["action"] for e in target["events"]] == ["created", "submitted", "verified"]
    assert target["baseline_metric_value"] == "-¥95"

    # 切回经理看复盘统计（包含种子已验证改善案例）
    _switch_to_role(client, "manager")
    stats = client.get("/api/tasks/review-stats").json()
    assert stats["kpis"]["effect_improved_count"] >= 1
    assert len(stats["by_category"]) >= 1

    # 假域名拦截验证
    bad_link = client.post(
        "/api/admin/portal/links",
        json={"category": "internal_tool", "name": "假链接", "url": "http://erp.local/test"},
    )
    assert bad_link.status_code == 400
    assert wi_id > 0 and mgr["id"] > 0
