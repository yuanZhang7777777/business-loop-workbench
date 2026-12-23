"""M10 组织账号全生命周期接口（§5.34）全量合成单元测试。"""
from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

SYNTH_PWD = "SynthOrg#2026"


@pytest.fixture(scope="module", autouse=True)
def _guard_env(tmp_path_factory):
    """确保导入 app.* 前锁定隔离临时数据库，绝不触碰 backend/data/workbench.db。"""
    guard_db = tmp_path_factory.mktemp("wb_m10_admin_ops_guard") / "guard.db"
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{guard_db.as_posix()}")
    os.environ.setdefault("DINGTALK_DRY_RUN", "true")
    os.environ.setdefault("DEV_QUICK_LOGIN", "true")


def _build_env(tmp_path: Path):
    from app.database import build_engine, get_db, init_db
    from app.models import Department, User, UserAlias, utcnow
    from app.routers import admin, admin_ops, auth
    from app.security import hash_password

    db_path = tmp_path / "admin_ops.db"
    eng = build_engine(f"sqlite:///{db_path.as_posix()}")
    init_db(target_engine=eng)
    sf = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    pwd_hash = hash_password(SYNTH_PWD)
    with sf() as db:
        dept_root = Department(
            dingtalk_dept_id=9100,
            parent_dingtalk_dept_id=None,
            name="合成总控部",
            depth=0,
            dept_path="合成总控部",
        )
        dept_a = Department(
            dingtalk_dept_id=9101,
            parent_dingtalk_dept_id=9100,
            name="合成运营一部",
            depth=1,
            dept_path="合成总控部-合成运营一部",
        )
        dept_b = Department(
            dingtalk_dept_id=9102,
            parent_dingtalk_dept_id=9100,
            name="合成运营二部",
            depth=1,
            dept_path="合成总控部-合成运营二部",
        )
        db.add_all([dept_root, dept_a, dept_b])
        db.flush()

        sys_admin = User(
            login_name="syn_admin",
            display_name="合成管理员甲",
            role="admin",
            department_id=dept_root.id,
            is_admin=True,
            position_title="系统管理员",
            dingtalk_userid="syn_dd_admin",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        sys_admin2 = User(
            login_name="syn_admin2",
            display_name="合成管理员乙",
            role="admin",
            department_id=dept_root.id,
            is_admin=True,
            position_title="系统管理员",
            dingtalk_userid="syn_dd_admin2",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        mgr = User(
            login_name="syn_mgr",
            display_name="合成经理甲",
            role="manager",
            department_id=dept_root.id,
            is_admin=True,
            position_title="事业部经理",
            dingtalk_userid="syn_dd_mgr",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        hr = User(
            login_name="syn_hr",
            display_name="合成人事甲",
            role="hr",
            department_id=dept_root.id,
            is_hr=True,
            position_title="HRBP",
            dingtalk_userid="syn_dd_hr",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        sup1 = User(
            login_name="syn_sup1",
            display_name="合成主管甲",
            role="supervisor",
            department_id=dept_a.id,
            position_title="业务主管",
            dingtalk_userid="syn_dd_sup1",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        sup2 = User(
            login_name="syn_sup2",
            display_name="合成主管乙",
            role="supervisor",
            department_id=dept_b.id,
            position_title="业务主管",
            dingtalk_userid="syn_dd_sup2",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        resigned = User(
            login_name="syn_resigned",
            display_name="合成离职员",
            role="operator",
            department_id=dept_a.id,
            employment_status="resigned",
            position_title="运营",
            dingtalk_userid="syn_dd_resigned",
            password_hash=pwd_hash,
            last_login_at=None,
        )
        db.add_all([sys_admin, sys_admin2, mgr, hr, sup1, sup2, resigned])
        db.flush()

        op1 = User(
            login_name="syn_op1",
            display_name="合成运营甲",
            role="operator",
            department_id=dept_a.id,
            supervisor_id=sup1.id,
            position_title="运营",
            dingtalk_userid="syn_dd_op1",
            password_hash=pwd_hash,
            last_login_at=None,
        )
        op2 = User(
            login_name="syn_op2",
            display_name="合成运营乙",
            role="operator",
            department_id=dept_b.id,
            supervisor_id=sup2.id,
            position_title="运营",
            dingtalk_userid="syn_dd_op2",
            password_hash=pwd_hash,
            last_login_at=utcnow(),
        )
        db.add_all([op1, op2])
        db.flush()

        db.add(UserAlias(user_id=op1.id, alias="OP1_ERP_ALIAS", is_active=True))
        db.commit()

        ids = {
            "dept_root": dept_root.id,
            "dept_a": dept_a.id,
            "dept_b": dept_b.id,
            "admin": sys_admin.id,
            "admin2": sys_admin2.id,
            "mgr": mgr.id,
            "hr": hr.id,
            "sup1": sup1.id,
            "sup2": sup2.id,
            "op1": op1.id,
            "op2": op2.id,
            "resigned": resigned.id,
        }

    test_app = FastAPI()
    test_app.include_router(auth.router)
    test_app.include_router(admin.router)
    test_app.include_router(admin_ops.router)

    def _override_get_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    test_app.dependency_overrides[get_db] = _override_get_db
    return eng, sf, TestClient(test_app), ids


def _auth_headers(client: TestClient, login_name: str, password: str = SYNTH_PWD) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"login_name": login_name, "password": password})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_create_org_user_lifecycle_and_validations(tmp_path: Path):
    """覆盖新建员工：成功 + 默认 login_name/position + 临时密码可登录 + 别名生效 + 冲突 409 + 权限 403 + extra 422 + 审计无明文。"""
    from app.models import AuditEvent

    eng, sf, client, ids = _build_env(tmp_path)
    try:
        mgr_h = _auth_headers(client, "syn_mgr")
        admin_h = _auth_headers(client, "syn_admin")
        sup_h = _auth_headers(client, "syn_sup1")
        op_h = _auth_headers(client, "syn_op2")

        # 主管与运营禁止调用 -> 403
        assert client.post("/api/admin/org/users", json={"display_name": "无权新建"}, headers=sup_h).status_code == 403
        assert client.post("/api/admin/org/users", json={"display_name": "无权新建"}, headers=op_h).status_code == 403

        # 非系统管理员不可创建 admin -> 403
        r_forbid_admin = client.post(
            "/api/admin/org/users",
            json={"display_name": "越权管理员", "role": "admin"},
            headers=mgr_h,
        )
        assert r_forbid_admin.status_code == 403

        # 额外未定义字段 -> 422 (extra="forbid")
        r_extra = client.post(
            "/api/admin/org/users",
            json={"display_name": "多余字段员", "unexpected_field": 1},
            headers=mgr_h,
        )
        assert r_extra.status_code == 422

        # 部门不存在 / 离职主管 -> 400
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "无效部门员", "department_id": 999999},
            headers=mgr_h,
        ).status_code == 400
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "离职主管员", "supervisor_id": ids["resigned"]},
            headers=mgr_h,
        ).status_code == 400

        # 经理成功创建一线运营（login_name 省略默认取 display_name，别名去重且跳过与姓名相同项）
        r_ok = client.post(
            "/api/admin/org/users",
            json={
                "display_name": "  合成新运营丙  ",
                "role": "operator",
                "department_id": ids["dept_a"],
                "supervisor_id": ids["sup1"],
                "dingtalk_userid": "  syn_dd_new_op3  ",
                "aliases": ["合成新运营丙", " NEW_OP3_ERP ", "new_op3_erp", ""],
                "note": "合成入职备注",
            },
            headers=mgr_h,
        )
        assert r_ok.status_code == 200, r_ok.text
        body = r_ok.json()
        assert body["ok"] is True
        assert body["password_mode"] == "pinyin_initial"
        temp_pwd = body["temp_password"]
        assert temp_pwd == "hcxyyb123456"
        u = body["user"]
        assert u["login_name"] == "合成新运营丙"
        assert u["display_name"] == "合成新运营丙"
        assert u["role"] == "operator"
        assert u["position_title"] == "运营"
        assert u["department_id"] == ids["dept_a"]
        assert u["department_name"] == "合成运营一部"
        assert u["supervisor_id"] == ids["sup1"]
        assert u["supervisor_name"] == "合成主管甲"
        assert u["dingtalk_userid"] == "syn_dd_new_op3"
        assert u["aliases"] == ["NEW_OP3_ERP"]
        assert u["must_change_password"] is False
        assert u["employment_status"] == "active"

        # 临时密码可直接登录且标记 must_change_password=False
        r_login = client.post(
            "/api/auth/login",
            json={"login_name": "合成新运营丙", "password": temp_pwd},
        )
        assert r_login.status_code == 200, r_login.text
        assert r_login.json()["user"]["must_change_password"] is False

        # ERP 别名立即生效
        r_match = client.post(
            "/api/admin/erp/test-match",
            json={"raw_name": "NEW_OP3_ERP"},
            headers=mgr_h,
        )
        assert r_match.status_code == 200
        assert r_match.json()["matched"] is True
        assert r_match.json()["match_rule"] == "exact_alias"
        assert r_match.json()["user"]["id"] == u["id"]

        # 重复姓名（默认 login_name 重复）-> 409
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成新运营丙"},
            headers=mgr_h,
        ).status_code == 409

        # 重复 dingtalk_userid -> 409
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成重复钉钉员", "dingtalk_userid": "syn_dd_new_op3"},
            headers=mgr_h,
        ).status_code == 409

        # 重复 ERP 别名 -> 409
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成冲突别名员", "aliases": ["OP1_ERP_ALIAS"]},
            headers=mgr_h,
        ).status_code == 409

        # 非法 password_mode -> 422
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成非法模式员", "password_mode": "weak"},
            headers=mgr_h,
        ).status_code == 422

        # 系统管理员可创建 admin 角色（显式指定 random 10 位强随机模式）且空 dingtalk_userid 归一化为 None
        r_adm = client.post(
            "/api/admin/org/users",
            json={
                "display_name": "合成新管理员",
                "login_name": "syn_new_adm",
                "role": "admin",
                "dingtalk_userid": "   ",
                "password_mode": "random",
            },
            headers=admin_h,
        )
        assert r_adm.status_code == 200, r_adm.text
        assert r_adm.json()["password_mode"] == "random"
        assert len(r_adm.json()["temp_password"]) == 10
        adm_user = r_adm.json()["user"]
        assert adm_user["role"] == "admin"
        assert adm_user["position_title"] == "系统管理员"
        assert adm_user["dingtalk_userid"] is None
        assert adm_user["is_admin"] is True

        # 审计日志落库且绝不含明文密码
        with sf() as db:
            events = list(db.scalars(select(AuditEvent).where(AuditEvent.action == "org_user_create")))
            assert len(events) == 2
            for ev in events:
                assert temp_pwd not in ev.detail_json
                assert r_adm.json()["temp_password"] not in ev.detail_json
    finally:
        client.close()
        eng.dispose()


def test_update_org_user_migration_guards_and_aliases(tmp_path: Path):
    """覆盖编辑员工：改角色/部门/钉钉 ID/别名 + 改主管迁移待办与延期 + 禁改自身角色 400 + 经理改 admin 403 + 别名冲突 409。"""
    from app.models import AuditEvent, ExtensionRequest, User, WorkBatch, WorkItem, utcnow

    eng, sf, client, ids = _build_env(tmp_path)
    try:
        # 造合成未闭环待办、已验收待办与待批延期
        with sf() as db:
            batch = WorkBatch(
                module_type="dashboard_dispatch",
                title="合成测试派单批次",
                batch_date="2026-12-16",
                created_by=ids["mgr"],
            )
            db.add(batch)
            db.flush()

            wi_open_sup1 = WorkItem(
                batch_id=batch.id,
                business_key="syn:open1",
                title="合成待办1",
                assignee_id=ids["op1"],
                original_assignee_name="合成运营甲",
                supervisor_id=ids["sup1"],
                status="pending",
            )
            wi_open_none = WorkItem(
                batch_id=batch.id,
                business_key="syn:open2",
                title="合成待办2",
                assignee_id=ids["op1"],
                original_assignee_name="合成运营甲",
                supervisor_id=None,
                status="in_progress",
            )
            wi_verified = WorkItem(
                batch_id=batch.id,
                business_key="syn:done",
                title="合成已验收待办",
                assignee_id=ids["op1"],
                original_assignee_name="合成运营甲",
                supervisor_id=ids["sup1"],
                status="verified",
            )
            db.add_all([wi_open_sup1, wi_open_none, wi_verified])
            db.flush()

            ext_pending = ExtensionRequest(
                work_item_id=wi_open_sup1.id,
                applicant_id=ids["op1"],
                approver_id=ids["sup1"],
                escalated_to_managers=False,
                new_deadline_at=utcnow() + timedelta(days=2),
                reason="合成延期测试",
                status="pending",
            )
            db.add(ext_pending)
            db.commit()
            wi_ids = (wi_open_sup1.id, wi_open_none.id, wi_verified.id)
            ext_id = ext_pending.id

        mgr_h = _auth_headers(client, "syn_mgr")
        hr_h = _auth_headers(client, "syn_hr")
        sup_h = _auth_headers(client, "syn_sup1")
        op2_h = _auth_headers(client, "syn_op2")
        admin_h = _auth_headers(client, "syn_admin")

        # 主管与运营禁止编辑员工 -> 403
        assert client.patch(f"/api/admin/org/users/{ids['op1']}", json={"note": "x"}, headers=sup_h).status_code == 403
        assert client.patch(f"/api/admin/org/users/{ids['op1']}", json={"note": "x"}, headers=op2_h).status_code == 403

        # 404 不存在
        assert client.patch("/api/admin/org/users/999999", json={"note": "x"}, headers=mgr_h).status_code == 404
        # extra="forbid" -> 422
        assert client.patch(f"/api/admin/org/users/{ids['op1']}", json={"bad_key": 1}, headers=mgr_h).status_code == 422
        # 禁止修改自身角色 -> 400
        assert client.patch(
            f"/api/admin/org/users/{ids['mgr']}",
            json={"role": "operator"},
            headers=mgr_h,
        ).status_code == 400
        # 经理与 HR 禁止把他人设为 admin 或修改现有 admin 角色 -> 403
        assert client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={"role": "admin"},
            headers=mgr_h,
        ).status_code == 403
        assert client.patch(
            f"/api/admin/org/users/{ids['admin2']}",
            json={"role": "manager"},
            headers=mgr_h,
        ).status_code == 403
        assert client.patch(
            f"/api/admin/org/users/{ids['admin2']}",
            json={"role": "operator"},
            headers=hr_h,
        ).status_code == 403
        # 禁止将自己设为直属主管 / 离职主管 -> 400
        assert client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={"supervisor_id": ids["op1"]},
            headers=mgr_h,
        ).status_code == 400
        assert client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={"supervisor_id": ids["resigned"]},
            headers=mgr_h,
        ).status_code == 400
        # 别名与其他员工冲突 / 钉钉 ID 冲突 -> 409
        assert client.patch(
            f"/api/admin/org/users/{ids['op2']}",
            json={"aliases": ["op1_erp_alias"]},
            headers=mgr_h,
        ).status_code == 409
        assert client.patch(
            f"/api/admin/org/users/{ids['op2']}",
            json={"dingtalk_userid": "syn_dd_op1"},
            headers=mgr_h,
        ).status_code == 409

        # M6: PATCH 禁止传入 display_name -> 422（extra="forbid"）
        assert client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={"display_name": "合成运营甲改"},
            headers=mgr_h,
        ).status_code == 422
        # M7: 经理与 HR 禁止编辑 admin 账号任意字段或重置 admin 密码 -> 403
        assert client.patch(
            f"/api/admin/org/users/{ids['admin2']}",
            json={"note": "unauthorized"},
            headers=mgr_h,
        ).status_code == 403
        assert client.patch(
            f"/api/admin/org/users/{ids['admin2']}",
            json={"dingtalk_userid": "syn_hijack"},
            headers=hr_h,
        ).status_code == 403
        assert client.post(
            f"/api/admin/org/users/{ids['admin2']}/reset-password",
            headers=mgr_h,
        ).status_code == 403
        assert client.post(
            f"/api/admin/org/users/{ids['admin2']}/reset-password",
            headers=hr_h,
        ).status_code == 403
        # B3: 新建重名（display_name 与现有重名但 login_name 不同）及别名撞他人姓名 -> 409；HR 创建 admin -> 403
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成运营甲", "login_name": "syn_op1_clone", "role": "operator"},
            headers=mgr_h,
        ).status_code == 409
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成运营丁", "login_name": "syn_op_ding", "role": "operator", "aliases": ["合成运营甲"]},
            headers=mgr_h,
        ).status_code == 409
        assert client.post(
            "/api/admin/org/users",
            json={"display_name": "合成HR越权建管", "login_name": "syn_hr_adm", "role": "admin"},
            headers=hr_h,
        ).status_code == 403
        # M5: 主管名下仍有下属/未闭环督办/待批延期时禁止直接降级为 operator -> 409
        assert client.patch(
            f"/api/admin/org/users/{ids['sup1']}",
            json={"role": "operator"},
            headers=mgr_h,
        ).status_code == 409

        # 正常编辑：换部门 + 换主管（自动迁移未闭环待办和待批延期）+ 更新角色/职位/钉钉 ID/别名/备注
        r_upd = client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={
                "role": "hr",
                "department_id": ids["dept_b"],
                "supervisor_id": ids["sup2"],
                "position_title": "资深HRBP",
                "dingtalk_userid": "syn_dd_op1_v2",
                "aliases": ["OP1_ERP_ALIAS", "OP1_NEW_ALIAS", "合成运营甲"],
                "note": "跨组调动完成",
            },
            headers=mgr_h,
        )
        assert r_upd.status_code == 200, r_upd.text
        upd = r_upd.json()
        assert upd["ok"] is True
        assert upd["migrated_tasks"] == 2
        u = upd["user"]
        assert u["display_name"] == "合成运营甲"
        assert u["role"] == "hr"
        assert u["is_hr"] is True
        assert u["is_admin"] is False
        assert u["department_id"] == ids["dept_b"]
        assert u["department_name"] == "合成运营二部"
        assert u["supervisor_id"] == ids["sup2"]
        assert u["supervisor_name"] == "合成主管乙"
        assert u["position_title"] == "资深HRBP"
        assert u["dingtalk_userid"] == "syn_dd_op1_v2"
        assert u["aliases"] == ["OP1_ERP_ALIAS", "OP1_NEW_ALIAS"]
        assert u["note"] == "跨组调动完成"

        # 验证数据库待办与延期迁移状态
        with sf() as db:
            w1, w2, w3 = (db.get(WorkItem, wid) for wid in wi_ids)
            assert w1 is not None and w1.supervisor_id == ids["sup2"]
            assert w2 is not None and w2.supervisor_id == ids["sup2"]
            assert w3 is not None and w3.supervisor_id == ids["sup1"]  # 已验收不迁移
            ex = db.get(ExtensionRequest, ext_id)
            assert ex is not None and ex.approver_id == ids["sup2"] and ex.escalated_to_managers is False

        # 显式传 null 清空 supervisor_id（延期升级给经理）和 department_id、空串归一化 dingtalk_userid=None、传 aliases=None 不清空别名
        r_clear = client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={"supervisor_id": None, "department_id": None, "dingtalk_userid": "  ", "aliases": None},
            headers=mgr_h,
        )
        assert r_clear.status_code == 200, r_clear.text
        assert r_clear.json()["migrated_tasks"] == 2
        assert r_clear.json()["user"]["supervisor_id"] is None
        assert r_clear.json()["user"]["department_id"] is None
        assert r_clear.json()["user"]["dingtalk_userid"] is None
        assert r_clear.json()["user"]["aliases"] == ["OP1_ERP_ALIAS", "OP1_NEW_ALIAS"]

        # 显式传 aliases=[] 清空全部别名
        r_empty_alias = client.patch(
            f"/api/admin/org/users/{ids['op1']}",
            json={"aliases": []},
            headers=mgr_h,
        )
        assert r_empty_alias.status_code == 200
        assert r_empty_alias.json()["user"]["aliases"] == []

        with sf() as db:
            ex = db.get(ExtensionRequest, ext_id)
            assert ex is not None and ex.approver_id is None and ex.escalated_to_managers is True

        # 系统管理员可降级另一名 admin，同步关闭 is_admin
        r_demote = client.patch(
            f"/api/admin/org/users/{ids['admin2']}",
            json={"role": "operator"},
            headers=admin_h,
        )
        assert r_demote.status_code == 200, r_demote.text
        assert r_demote.json()["user"]["role"] == "operator"
        assert r_demote.json()["user"]["is_admin"] is False

        with sf() as db:
            u_adm2 = db.get(User, ids["admin2"])
            assert u_adm2 is not None and u_adm2.is_admin is False
            audits = list(db.scalars(select(AuditEvent).where(AuditEvent.action == "org_user_update")))
            assert len(audits) == 4
    finally:
        client.close()
        eng.dispose()


def test_batch_reset_passwords_guards_and_session_revocation(tmp_path: Path):
    """覆盖批量重置密码：never_logged_in / selected + 跳过管理员本人 + 吊销旧会话与清锁定 + 400/403 护栏 + 审计不落明文。"""
    from app.models import AuditEvent, LoginAttempt

    eng, sf, client, ids = _build_env(tmp_path)
    try:
        admin_h = _auth_headers(client, "syn_admin")
        mgr_h = _auth_headers(client, "syn_mgr")
        hr_h = _auth_headers(client, "syn_hr")
        sup_h = _auth_headers(client, "syn_sup1")
        op2_h = _auth_headers(client, "syn_op2")

        # 经理 / HR / 主管 / 运营一律 403
        for headers in (mgr_h, hr_h, sup_h, op2_h):
            r = client.post(
                "/api/admin/org/users/batch-reset-passwords",
                json={"scope": "never_logged_in", "confirm": True},
                headers=headers,
            )
            assert r.status_code == 403

        # confirm=false -> 400
        assert client.post(
            "/api/admin/org/users/batch-reset-passwords",
            json={"scope": "never_logged_in", "confirm": False},
            headers=admin_h,
        ).status_code == 400

        # selected 但 user_ids 为空 -> 400
        assert client.post(
            "/api/admin/org/users/batch-reset-passwords",
            json={"scope": "selected", "user_ids": [], "confirm": True},
            headers=admin_h,
        ).status_code == 400

        # extra="forbid" -> 422
        assert client.post(
            "/api/admin/org/users/batch-reset-passwords",
            json={"scope": "never_logged_in", "confirm": True, "extra_arg": 1},
            headers=admin_h,
        ).status_code == 422

        # 制造 op1 连续 5 次失败登录锁定（验证批量重置会清除失败记录）
        with sf() as db:
            for _ in range(5):
                db.add(LoginAttempt(login_name="syn_op1", ip="127.0.0.1", success=False))
            db.commit()
        assert client.post(
            "/api/auth/login",
            json={"login_name": "syn_op1", "password": "wrong"},
        ).status_code == 429

        # 1) scope="never_logged_in"：仅重置未登录过的在职员工（op1），跳过已登录和离职员工
        r_never = client.post(
            "/api/admin/org/users/batch-reset-passwords",
            json={"scope": "never_logged_in", "confirm": True},
            headers=admin_h,
        )
        assert r_never.status_code == 200, r_never.text
        b_never = r_never.json()
        assert b_never["ok"] is True
        assert b_never["password_mode"] == "pinyin_initial"
        assert b_never["skipped_self"] is False
        assert b_never["count"] == 1
        assert len(b_never["items"]) == 1
        item_op1 = b_never["items"][0]
        assert item_op1["user_id"] == ids["op1"]
        assert item_op1["login_name"] == "syn_op1"
        assert item_op1["display_name"] == "合成运营甲"
        assert item_op1["role"] == "operator"
        assert item_op1["department_name"] == "合成运营一部"
        op1_new_pwd = item_op1["temp_password"]
        assert op1_new_pwd == "hcyyj123456"

        # op1 失败锁定已解除且可用新临时密码登录，must_change_password=False
        r_op1_login = client.post(
            "/api/auth/login",
            json={"login_name": "syn_op1", "password": op1_new_pwd},
        )
        assert r_op1_login.status_code == 200, r_op1_login.text
        assert r_op1_login.json()["user"]["must_change_password"] is False

        # 2) scope="selected"（显式选 random 模式）：包含管理员本人 + 在职已登录 op2 + 离职员工
        assert client.get("/api/auth/me", headers=op2_h).status_code == 200
        r_sel = client.post(
            "/api/admin/org/users/batch-reset-passwords",
            json={
                "scope": "selected",
                "user_ids": [ids["admin"], ids["op2"], ids["resigned"]],
                "confirm": True,
                "password_mode": "random",
            },
            headers=admin_h,
        )
        assert r_sel.status_code == 200, r_sel.text
        b_sel = r_sel.json()
        assert b_sel["ok"] is True
        assert b_sel["password_mode"] == "random"
        assert b_sel["skipped_self"] is True
        assert b_sel["count"] == 1
        assert [it["user_id"] for it in b_sel["items"]] == [ids["op2"]]
        op2_new_pwd = b_sel["items"][0]["temp_password"]
        assert len(op2_new_pwd) == 10

        # 管理员本人会话与密码完全不受影响
        assert client.get("/api/auth/me", headers=admin_h).status_code == 200
        assert client.post(
            "/api/auth/login",
            json={"login_name": "syn_admin", "password": SYNTH_PWD},
        ).status_code == 200

        # op2 旧会话已被立即吊销，且可用新临时密码重新登录
        assert client.get("/api/auth/me", headers=op2_h).status_code == 401
        r_op2_login = client.post(
            "/api/auth/login",
            json={"login_name": "syn_op2", "password": op2_new_pwd},
        )
        assert r_op2_login.status_code == 200
        assert r_op2_login.json()["user"]["must_change_password"] is False

        # 审计日志仅记元数据，绝不含明文密码
        with sf() as db:
            events = list(
                db.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.action == "org_batch_reset_passwords")
                    .order_by(AuditEvent.id)
                )
            )
            assert len(events) == 2
            d0 = json.loads(events[0].detail_json)
            d1 = json.loads(events[1].detail_json)
            assert d0 == {
                "scope": "never_logged_in",
                "password_mode": "pinyin_initial",
                "count": 1,
                "skipped_self": False,
                "target_user_ids": [ids["op1"]],
            }
            assert d1 == {
                "scope": "selected",
                "password_mode": "random",
                "count": 1,
                "skipped_self": True,
                "target_user_ids": [ids["op2"]],
            }
            for ev in events:
                assert op1_new_pwd not in ev.detail_json
                assert op2_new_pwd not in ev.detail_json
    finally:
        client.close()
        eng.dispose()


def test_pinyin_initial_password_rules_pure_stdlib(monkeypatch: pytest.MonkeyPatch):
    """D0-01 单测：纯标准库（禁用 pypinyin）覆盖二/三字名、多音姓氏、二级字、单字/英文/后缀/兜底及强度校验。"""
    import sys

    from app.security import generate_initial_password, validate_password_strength

    monkeypatch.setitem(sys.modules, "pypinyin", None)

    cases = [
        ("张三", "zs123456"),
        ("李小明", "lxm123456"),
        ("曾强", "zq123456"),
        ("单伟", "sw123456"),
        ("解敏", "xm123456"),
        ("查明", "zm123456"),
        ("仇华", "qh123456"),
        ("区明", "om123456"),
        ("朴勇", "py123456"),
        ("缪芳", "mf123456"),
        ("乐天", "yt123456"),
        ("翟辉", "zh123456"),
        ("林婷", "lt123456"),
        ("周钰", "zy123456"),
        ("闫轩", "yx123456"),
        ("陈琪", "cq123456"),
        ("王煜", "wy123456"),
        ("赵睿", "zr123456"),
        ("林", "lu123456"),
        ("Alice", "alice123456"),
        ("张三(Shopee)", "zs123456"),
        ("12345", "wb123456"),
    ]
    for name, expected in cases:
        pwd = generate_initial_password(name, "pinyin_initial")
        assert pwd == expected, f"{name} -> {pwd}, expected {expected}"
        assert validate_password_strength(pwd) is None

    rand_pwd = generate_initial_password("张三", "random")
    assert len(rand_pwd) == 10 and validate_password_strength(rand_pwd) is None
    with pytest.raises(ValueError):
        generate_initial_password("张三", "invalid")
