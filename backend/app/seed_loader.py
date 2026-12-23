from __future__ import annotations

import json
import random
import sqlite3
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import SEED_REF_DIR, settings
from .models import (
    AuditEvent,
    ClearanceLedgerEntry,
    ClearanceTargetProgress,
    Department,
    ErpShopAnomaly,
    ExtensionRequest,
    JitiDailyTrend,
    LossOrderDetail,
    NotificationLog,
    ShipmentDailyMetric,
    ShopListingMetric,
    SkuPalletRecord,
    SystemSetting,
    UpstreamHealth,
    User,
    UserAlias,
    WorkBatch,
    WorkItem,
    WorkItemEvent,
    utcnow,
)
from .portal_catalog import install_company_links
from .security import hash_password
from .time_utils import bj_deadline_end_of_day, bj_today


def _load_org_from_snapshot(db: Session, password_hash: str) -> bool:
    snap_path = SEED_REF_DIR / "dingtalk_org_snapshot.json"
    if not snap_path.exists():
        return False

    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    departments = snap.get("departments", [])
    members_by_dept = snap.get("membersByDept", {})
    if not departments:
        return False

    ref_users_by_name: dict[str, dict] = {}
    ref_users_by_id: dict[int, str] = {}
    ref_aliases_by_name: dict[str, list[str]] = {}
    ref_db = SEED_REF_DIR / "initial-roster-68.db"
    if ref_db.exists():
        con = sqlite3.connect(str(ref_db))
        cur = con.cursor()
        try:
            for row in cur.execute(
                "SELECT id, display_name, role, is_admin, is_hr, supervisor_id, position_raw FROM users"
            ).fetchall():
                ref_users_by_id[row[0]] = row[1]
                ref_users_by_name[row[1]] = {
                    "id": row[0],
                    "role": row[2],
                    "is_admin": bool(row[3]),
                    "is_hr": bool(row[4]),
                    "supervisor_id": row[5],
                    "position_raw": row[6] or "",
                }
            for uname, alias in cur.execute(
                "SELECT u.display_name, a.alias FROM user_aliases a JOIN users u ON u.id=a.user_id WHERE a.is_active=1"
            ).fetchall():
                ref_aliases_by_name.setdefault(uname, []).append(alias)
        finally:
            con.close()

    dept_map: dict[int, Department] = {}
    dept_mgr_userids: set[str] = set()
    dept_mgr_names: set[str] = set()

    for d in departments:
        dt_id = int(d["deptId"])
        info_res = (d.get("info") or {}).get("result") or {}
        mgrs = info_res.get("deptManagers") or []
        mgr_ids: list[str] = []
        for m in mgrs:
            uid = str(m.get("userid") or m.get("userId") or "").strip()
            mname = str(m.get("name") or "").strip()
            if uid:
                mgr_ids.append(uid)
                dept_mgr_userids.add(uid)
            if mname:
                dept_mgr_names.add(mname)

        dept = Department(
            dingtalk_dept_id=dt_id,
            parent_dingtalk_dept_id=int(d["parentId"]) if d.get("parentId") is not None else None,
            name=d["deptName"],
            depth=int(d.get("depth", 0)),
            dept_path=str(info_res.get("deptPathName") or d["deptName"]),
            manager_dingtalk_ids_json=json.dumps(mgr_ids, ensure_ascii=False),
            is_active=True,
        )
        db.add(dept)
        db.flush()
        dept_map[dt_id] = dept

    created_users_by_name: dict[str, User] = {}
    seen_userids: set[str] = set()

    for d in sorted(departments, key=lambda x: int(x.get("depth", 0))):
        dt_id = int(d["deptId"])
        dept = dept_map[dt_id]
        depth = int(d.get("depth", 0))
        members = members_by_dept.get(str(dt_id), [])

        for m in members:
            name = str(m.get("name") or "").strip()
            uid = str(m.get("userId") or m.get("userid") or "").strip()
            if not name or (uid and uid in seen_userids) or name in created_users_by_name:
                continue
            if uid:
                seen_userids.add(uid)

            ref = ref_users_by_name.get(name, {})
            ref_role = ref.get("role", "operator")
            is_admin = bool(ref.get("is_admin", False))
            is_hr = bool(ref.get("is_hr", False))
            pos_title = ref.get("position_raw") or ""

            if ref_role == "manager":
                role = "manager"
                is_admin = True
                pos_title = pos_title or "事业部经理"
            elif depth == 0 and ref_role == "none" and not is_admin:
                role = "hr"
                is_hr = True
                pos_title = pos_title or "HRBP"
            elif is_admin and ref_role == "none":
                role = "admin"
                pos_title = pos_title or "系统管理员"
            elif ref_role == "supervisor" or (uid and uid in dept_mgr_userids) or (name in dept_mgr_names):
                role = "supervisor"
                pos_title = pos_title or "业务主管"
            else:
                role = "operator"
                pos_title = pos_title or "运营"

            user = User(
                login_name=name,
                display_name=name,
                role=role,
                department_id=dept.id,
                is_admin=is_admin,
                is_hr=is_hr,
                position_title=pos_title,
                dingtalk_userid=uid or None,
                employment_status="active",
                password_hash=password_hash,
                must_change_password=False,
            )
            db.add(user)
            db.flush()
            created_users_by_name[name] = user

            for alias in ref_aliases_by_name.get(name, []):
                clean_alias = alias.strip()
                if not clean_alias or clean_alias == name:
                    continue
                exists = db.scalar(select(UserAlias).where(UserAlias.alias == clean_alias))
                if not exists:
                    db.add(UserAlias(user_id=user.id, alias=clean_alias, is_active=True))

    dept_by_id = {dept.id: dept for dept in dept_map.values()}
    supervisor_by_dept_dtid: dict[int, User] = {}
    for u in created_users_by_name.values():
        if u.role == "supervisor" and u.department_id:
            dt_id = dept_by_id[u.department_id].dingtalk_dept_id
            supervisor_by_dept_dtid.setdefault(dt_id, u)

    for name, user in created_users_by_name.items():
        if user.role in {"manager", "admin", "hr"}:
            continue
        ref = ref_users_by_name.get(name, {})
        ref_sup_id = ref.get("supervisor_id")
        if ref_sup_id and ref_sup_id in ref_users_by_id:
            sup_name = ref_users_by_id[ref_sup_id]
            sup_user = created_users_by_name.get(sup_name)
            if sup_user and sup_user.id != user.id:
                user.supervisor_id = sup_user.id
                continue
        if user.department_id:
            cur_dept = dept_by_id.get(user.department_id)
            while cur_dept is not None:
                cand = supervisor_by_dept_dtid.get(cur_dept.dingtalk_dept_id)
                if cand and cand.id != user.id:
                    user.supervisor_id = cand.id
                    break
                parent_dt = cur_dept.parent_dingtalk_dept_id
                cur_dept = dept_map.get(parent_dt) if parent_dt else None

    db.flush()
    return True


def _load_synthetic_org(db: Session, password_hash: str) -> None:
    """无 seed-reference 目录时（CI/测试）生成脱敏组织树。"""
    root = Department(dingtalk_dept_id=1000, parent_dingtalk_dept_id=None, name="集团事业一部", depth=0, dept_path="集团事业一部")
    db.add(root)
    db.flush()
    d_ops1 = Department(dingtalk_dept_id=1001, parent_dingtalk_dept_id=1000, name="Shopee十五部", depth=1, dept_path="集团事业一部-Shopee十五部")
    d_ops2 = Department(dingtalk_dept_id=1002, parent_dingtalk_dept_id=1000, name="TikTok十部", depth=1, dept_path="集团事业一部-TikTok十部")
    d_adm = Department(dingtalk_dept_id=1003, parent_dingtalk_dept_id=1000, name="综合管理", depth=1, dept_path="集团事业一部-综合管理")
    db.add_all([d_ops1, d_ops2, d_adm])
    db.flush()

    m1 = User(login_name="经理甲", display_name="经理甲", role="manager", department_id=root.id, is_admin=True, position_title="事业部经理", dingtalk_userid="demo_m1", password_hash=password_hash)
    hr = User(login_name="人事专员", display_name="人事专员", role="hr", department_id=root.id, is_hr=True, position_title="HRBP", dingtalk_userid="demo_hr", password_hash=password_hash)
    adm = User(login_name="系统管理员", display_name="系统管理员", role="admin", department_id=d_adm.id, is_admin=True, position_title="系统管理员", dingtalk_userid="demo_adm", password_hash=password_hash)
    s1 = User(login_name="主管甲", display_name="主管甲", role="supervisor", department_id=d_ops1.id, position_title="业务主管", dingtalk_userid="demo_s1", password_hash=password_hash)
    s2 = User(login_name="主管乙", display_name="主管乙", role="supervisor", department_id=d_ops2.id, position_title="业务主管", dingtalk_userid="demo_s2", password_hash=password_hash)
    db.add_all([m1, hr, adm, s1, s2])
    db.flush()

    o1 = User(login_name="运营甲", display_name="运营甲", role="operator", department_id=d_ops1.id, supervisor_id=s1.id, position_title="运营", dingtalk_userid="demo_o1", password_hash=password_hash)
    o2 = User(login_name="运营乙", display_name="运营乙", role="operator", department_id=d_ops1.id, supervisor_id=s1.id, position_title="运营", dingtalk_userid="demo_o2", password_hash=password_hash)
    o3 = User(login_name="运营丙", display_name="运营丙", role="operator", department_id=d_ops2.id, supervisor_id=s2.id, position_title="运营", dingtalk_userid="demo_o3", password_hash=password_hash)
    o4 = User(login_name="运营丁", display_name="运营丁", role="operator", department_id=d_ops2.id, supervisor_id=None, position_title="运营", dingtalk_userid="demo_o4", password_hash=password_hash)
    db.add_all([o1, o2, o3, o4])
    db.flush()

    db.add_all([
        UserAlias(user_id=o1.id, alias="YYJ-TH"),
        UserAlias(user_id=o2.id, alias="YYY-MY"),
        UserAlias(user_id=o3.id, alias="YYB-VN"),
    ])
    db.flush()


def _seed_portal_and_settings(db: Session) -> None:
    """首次建库只安装显式提供的入口，已有环境的配置由管理员维护。"""
    if settings.portal_urls_json:
        install_company_links(db, json.loads(settings.portal_urls_json))

    db.add(
        SystemSetting(
            key="notification_policy",
            value_json=json.dumps(
                {
                    "dingtalk_dry_run": settings.dingtalk_dry_run,
                    "workdays": [1, 2, 3, 4, 5, 6],
                    "holidays": ["2027-01-01"],
                    "workday_overrides": [],
                    "daily_push_time": "09:00",
                    "sandbox_note": "本地开发默认开启试运行保护，所有提醒仅写入 Hermes 机器人队列，不外发真实同事。",
                },
                ensure_ascii=False,
            ),
            updated_by="system",
        )
    )
    db.flush()


def _seed_business_warehouse_and_ops(db: Session) -> None:
    rng = random.Random(20261209)
    now = utcnow()
    today = bj_today()
    month_tag = today.strftime("%Y-%m")

    all_users = list(db.scalars(select(User).order_by(User.id)))
    user_by_id = {u.id: u for u in all_users}
    dept_by_id = {d.id: d for d in db.scalars(select(Department))}

    managers = [u for u in all_users if u.role in {"manager", "admin"}]
    supervisors = [u for u in all_users if u.role == "supervisor"]
    operators = [u for u in all_users if u.role == "operator" and u.employment_status == "active"]
    if not operators:
        operators = all_users[:4]
    lead_mgr = managers[0] if managers else all_users[0]

    def _sup_name(u: User) -> str:
        if u.supervisor_id and u.supervisor_id in user_by_id:
            return user_by_id[u.supervisor_id].display_name
        return supervisors[0].display_name if supervisors else lead_mgr.display_name

    def _unit_name(u: User) -> str:
        d = dept_by_id.get(u.department_id) if u.department_id else None
        return d.name if d else "东南亚海外仓运营组"

    # 对齐 Hermes PG16 实盘：4 平台（Shopee/TikTok/Lazada/Temu）× 6 国（泰/菲/马/越/巴西/印尼）
    sea_countries = ["TH", "PH", "MY", "VN"]
    country_zh = {"TH": "泰国", "PH": "菲律宾", "MY": "马来西亚", "VN": "越南", "BR": "巴西", "ID": "印尼"}
    goods_tiers = ["纯小货", "深圳小货(17部)", "大货(15+16部)"]
    tier_weights = [0.56, 0.24, 0.20]

    op_profiles: list[dict] = []
    for idx, op in enumerate(operators):
        c1 = sea_countries[idx % len(sea_countries)]
        c2 = "BR" if idx % 11 == 0 else ("ID" if idx % 13 == 0 else sea_countries[(idx + 1) % len(sea_countries)])
        if idx % 10 == 8 or (len(operators) <= 8 and idx == 3):
            p1, p2 = "Lazada", "Shopee"
        elif idx % 12 == 11:
            p1, p2 = "Temu", "TikTok"
        elif idx % 3 == 2:
            p1, p2 = "TikTok", "Shopee"
        else:
            p1, p2 = "Shopee", "TikTok"

        tier = rng.choices(goods_tiers, weights=tier_weights, k=1)[0]
        # 刻意设定部分团队/店铺在最近 1 天出现 >2pp 费率恶化或显著改善，确保风险雷达真实有信号
        anomaly_mode = "normal"
        if idx % 6 == 0:
            anomaly_mode = "ad_spike"  # 营销费率飙升 +3.8pp、死库前毛利跌 -4.2pp
        elif idx % 6 == 1:
            anomaly_mode = "refund_spike"  # 退款率异常 +3.1pp
        elif idx % 6 == 2:
            anomaly_mode = "improved"  # 广告压缩与客单提升，毛利改善 +3.5pp

        is_vn3pf_shop = (c1 == "VN" or c2 == "VN") and (idx % 3 == 0)
        is_zero_7d_shop = (idx % 9 == 4)

        op_profiles.append(
            {
                "user": op,
                "supervisor_name": _sup_name(op),
                "unit_name": _unit_name(op),
                "tier": tier,
                "anomaly_mode": anomaly_mode,
                "is_vn3pf": is_vn3pf_shop,
                "is_zero_7d": is_zero_7d_shop,
                "shops": [
                    {
                        "shop_name": f"{p1[:2].upper()}-{c1}-{op.display_name}-主力店",
                        "country": c1,
                        "platform": p1,
                        "warehouse": "海外仓",
                        "is_vn3pf": is_vn3pf_shop and c1 == "VN",
                        "is_zero_7d": False,
                    },
                    {
                        "shop_name": f"{p2[:2].upper()}-{c2}-{op.display_name}-{'成长3PF店' if (is_vn3pf_shop and c2 == 'VN') else '扩展店'}",
                        "country": c2,
                        "platform": p2,
                        "warehouse": "国内仓" if idx % 2 == 0 else "海外仓",
                        "is_vn3pf": is_vn3pf_shop and c2 == "VN",
                        "is_zero_7d": is_zero_7d_shop,
                    },
                ],
            }
        )

    # 1. 35 天全量发货日表（完整包含双毛利 + 六大费率：商品成本/平台费/头程/营销广告/退款/尾程运费）
    ship_batch: list[ShipmentDailyMetric] = []
    for day_offset in range(1, 36):
        d = today - timedelta(days=day_offset)
        biz_date = d.strftime("%Y-%m-%d")
        iso_year, iso_week, _ = d.isocalendar()
        week_label = f"{iso_year}-W{iso_week:02d}"
        is_latest_day = day_offset == 1

        for p_idx, prof in enumerate(op_profiles):
            op: User = prof["user"]
            tier = prof["tier"]
            sup_name = prof["supervisor_name"]
            unit_name = prof["unit_name"]
            amode = prof["anomaly_mode"]

            for s_idx, shop in enumerate(prof["shops"]):
                # 7 天零单空转店：近 7 天不出单，只在 8~35 天有少量历史记录
                if shop["is_zero_7d"] and day_offset <= 7:
                    continue

                wh = shop["warehouse"]
                plat_scale = {"Shopee": 1.25, "TikTok": 0.95, "Lazada": 0.55, "Temu": 0.48}.get(shop["platform"], 1.0)
                tier_scale = 1.28 if tier == "大货(15+16部)" else 1.0
                rev = round(rng.uniform(1600, 6400) * plat_scale * tier_scale, 2)

                # 基线六大费率（贴近东南亚海外仓真实成本结构）
                cost_r = rng.uniform(0.31, 0.39)
                plat_r = rng.uniform(0.11, 0.15)
                first_leg_r = rng.uniform(0.06, 0.10) if wh == "海外仓" else rng.uniform(0.02, 0.04)
                ad_r = rng.uniform(0.07, 0.12)
                refund_r = rng.uniform(0.02, 0.045)
                ship_r = rng.uniform(0.07, 0.11)

                # 最近一天叠加真实异动（>2pp 风险或改善，仅作用于主力店）
                if is_latest_day and s_idx == 0:
                    if amode == "ad_spike":
                        ad_r += rng.uniform(0.045, 0.072)
                        cost_r += rng.uniform(0.012, 0.022)
                    elif amode == "refund_spike":
                        refund_r += rng.uniform(0.038, 0.062)
                        first_leg_r += rng.uniform(0.015, 0.025)
                    elif amode == "improved":
                        ad_r = max(0.035, ad_r - rng.uniform(0.032, 0.048))
                        refund_r = max(0.01, refund_r - rng.uniform(0.012, 0.022))

                cost = round(rev * cost_r, 2)
                plat_fee = round(rev * plat_r, 2)
                first_leg = round(rev * first_leg_r, 2)
                ad_fee = round(rev * ad_r, 2)
                refund_amt = round(rev * refund_r, 2)
                ship_fee = round(rev * ship_r, 2)

                # 死库前毛利 ≈ 收入 - 全部成本费用；上线毛利 ≈ 死库前毛利 + 1.8% 死库/配置缓冲
                deadstock_gp = round(rev - cost - plat_fee - first_leg - ad_fee - refund_amt - ship_fee, 2)
                online_gp = round(deadstock_gp + rev * rng.uniform(0.015, 0.028), 2)
                revised_gp = round(deadstock_gp - rev * rng.uniform(0.005, 0.012), 2)

                qty = max(3, int(rev / rng.uniform(42, 92)))
                orders = max(2, int(qty * rng.uniform(0.68, 0.90)))
                age_b = "new_60" if (p_idx + day_offset + s_idx) % 5 == 0 else "old_60"

                ship_batch.append(
                    ShipmentDailyMetric(
                        scope_profile="F01",
                        biz_date=biz_date,
                        week_label=week_label,
                        country=shop["country"],
                        platform=shop["platform"],
                        goods_tier=tier,
                        warehouse_type=wh,
                        inventory_bucket="正常货盘",
                        age_bucket=age_b,
                        is_accrual=False,
                        is_transition_dept=(p_idx % 17 == 0),
                        unit_name=unit_name,
                        supervisor_name=sup_name,
                        operator_name=op.display_name,
                        shop_name=shop["shop_name"],
                        order_cnt=orders,
                        shipped_qty=qty,
                        revenue_cny=rev,
                        cost_cny=cost,
                        platform_fee_cny=plat_fee,
                        first_leg_fee_cny=first_leg,
                        ad_fee_cny=ad_fee,
                        marketing_fee_cny=ad_fee,
                        refund_cny=refund_amt,
                        shipping_fee_cny=ship_fee,
                        gross_profit_cny=revised_gp,
                        deadstock_profit_cny=deadstock_gp,
                        online_profit_cny=online_gp,
                    )
                )

                # 海外仓额外生成清仓淘汰盘切片（国内仓严格 100% 归正常货盘）
                if wh == "海外仓" and s_idx == 0:
                    c_rev = round(rng.uniform(420, 1950) * plat_scale, 2)
                    c_cost = round(c_rev * rng.uniform(0.46, 0.56), 2)
                    c_plat = round(c_rev * rng.uniform(0.11, 0.14), 2)
                    c_first = round(c_rev * rng.uniform(0.08, 0.12), 2)
                    c_ad = round(c_rev * rng.uniform(0.05, 0.10), 2)
                    c_ref = round(c_rev * rng.uniform(0.02, 0.05), 2)
                    c_ship = round(c_rev * rng.uniform(0.09, 0.13), 2)
                    c_dead = round(c_rev - c_cost - c_plat - c_first - c_ad - c_ref - c_ship, 2)
                    c_online = round(c_dead + c_rev * 0.02, 2)
                    c_qty = max(2, int(c_rev / rng.uniform(28, 56)))
                    ship_batch.append(
                        ShipmentDailyMetric(
                            scope_profile="F01",
                            biz_date=biz_date,
                            week_label=week_label,
                            country=shop["country"],
                            platform=shop["platform"],
                            goods_tier=tier,
                            warehouse_type="海外仓",
                            inventory_bucket="清仓淘汰盘",
                            age_bucket="old_60",
                            is_accrual=((p_idx + day_offset) % 3 == 0),
                            is_transition_dept=False,
                            unit_name=unit_name,
                            supervisor_name=sup_name,
                            operator_name=op.display_name,
                            shop_name=shop["shop_name"],
                            order_cnt=max(1, int(c_qty * 0.82)),
                            shipped_qty=c_qty,
                            revenue_cny=c_rev,
                            cost_cny=c_cost,
                            platform_fee_cny=c_plat,
                            first_leg_fee_cny=c_first,
                            ad_fee_cny=c_ad,
                            marketing_fee_cny=c_ad,
                            refund_cny=c_ref,
                            shipping_fee_cny=c_ship,
                            gross_profit_cny=round(c_dead - c_rev * 0.008, 2),
                            deadstock_profit_cny=c_dead,
                            online_profit_cny=c_online,
                        )
                    )
    db.add_all(ship_batch)

    # 2. 店铺主档与 Listing 刊登动销宽表（对齐 08:25 Listing 四维统计 + 11:30 7天店铺利用率 + VN3pf）
    listing_batch: list[ShopListingMetric] = []
    for p_idx, prof in enumerate(op_profiles):
        op: User = prof["user"]
        for s_idx, shop in enumerate(prof["shops"]):
            quota = 1000 if shop["platform"] == "Shopee" else (800 if shop["platform"] == "TikTok" else 600)
            is_zero = shop["is_zero_7d"]
            total_l = rng.randint(45, 160) if is_zero else rng.randint(180, 680)
            eff_l = int(total_l * rng.uniform(0.08, 0.22)) if is_zero else int(total_l * rng.uniform(0.32, 0.68))
            hot_l = 0 if is_zero else max(1, int(eff_l * rng.uniform(0.06, 0.18)))
            new_90d = rng.randint(2, 18) if is_zero else rng.randint(35, 165)
            wk_target = 25 if s_idx == 0 else 15
            # 刻意让约 30% 的店铺周刊登不达标，方便运营与主管快速识别
            wk_actual = rng.randint(3, 14) if (is_zero or (p_idx + s_idx) % 3 == 0) else rng.randint(wk_target, wk_target + 18)
            util_7d = 0.0 if is_zero else round(rng.uniform(42.0, 96.0), 1)
            listing_batch.append(
                ShopListingMetric(
                    shop_name=shop["shop_name"],
                    country=shop["country"],
                    platform=shop["platform"],
                    goods_tier=prof["tier"],
                    warehouse_type=shop["warehouse"],
                    unit_name=prof["unit_name"],
                    supervisor_name=prof["supervisor_name"],
                    operator_name=op.display_name,
                    shop_status="开启",
                    is_3pf=(shop["is_vn3pf"] or (p_idx % 5 == 0 and s_idx == 0)),
                    is_vn3pf=shop["is_vn3pf"],
                    open_days=rng.randint(28, 55) if (p_idx % 7 == 0 and s_idx == 1) else rng.randint(85, 480),
                    listing_quota=quota,
                    total_listings=total_l,
                    effective_listings=eff_l,
                    hot_listings=hot_l,
                    new_listings_90d=new_90d,
                    weekly_listing_target=wk_target,
                    weekly_listing_actual=wk_actual,
                    utilization_7d_pct=util_7d,
                    is_zero_order_7d=is_zero,
                )
            )
    db.add_all(listing_batch)

    # 3. 全量商品货盘宽表（SKU × 国家，严格区分上架天数 vs 真实库龄 + 11 种 PLM 定位枚举）
    sku_batch: list[SkuPalletRecord] = []
    sku_seq = 1001
    for p_idx, prof in enumerate(op_profiles):
        op: User = prof["user"]
        sup_name = prof["supervisor_name"]
        tier = prof["tier"]
        s0 = prof["shops"][0]
        s1 = prof["shops"][1]

        archetypes = [
            # (shop, wh, bucket, plm_pos, ldays, age_days, broken, dsales, oa, pp, transit, local_os, margin, is_accrual, alert, tag)
            (s0, "海外仓", "正常货盘", "利润款", rng.randint(80, 165), rng.randint(35, 78), True, round(rng.uniform(3.2, 11.5), 1), rng.randint(4, 12), rng.randint(0, 8), rng.randint(35, 130), rng.randint(5, 18), round(rng.uniform(11.5, 22.0), 1), False, "即将断货", "主推补货关注"),
            (s0, "海外仓", "正常货盘", "利润款", rng.randint(95, 175), rng.randint(50, 95), True, round(rng.uniform(1.8, 5.2), 1), rng.randint(30, 95), rng.randint(10, 35), rng.randint(15, 45), rng.randint(12, 35), round(rng.uniform(2.2, 6.8), 1), False, "正常", "利润款低毛利预警"),
            (s0, "海外仓", "清仓淘汰盘", "清仓款", rng.randint(185, 320), rng.randint(145, 260), True, round(rng.uniform(0.3, 1.6), 1), rng.randint(25, 140), rng.randint(10, 60), 0, rng.randint(20, 90), round(rng.uniform(-6.0, 5.5), 1), False, "高库龄积压", "清淘有货"),
            (s0, "海外仓", "清仓淘汰盘", "淘汰款", rng.randint(215, 390), rng.randint(190, 340), False, 0.0, rng.randint(35, 180), rng.randint(15, 70), 0, rng.randint(18, 80), round(rng.uniform(-15.0, -2.0), 1), True, "零动销预警", "计提压货专项"),
            (s0, "海外仓", "正常货盘", "引流款" if p_idx % 2 == 0 else "平销款", rng.randint(18, 52), rng.randint(12, 42), True, round(rng.uniform(0.8, 3.6), 1), rng.randint(20, 90), rng.randint(5, 30), rng.randint(10, 50), rng.randint(10, 40), round(rng.uniform(8.0, 16.5), 1), False, "正常", "60天新品已破零"),
            (s1, s1["warehouse"], "正常货盘", "稳定款" if p_idx % 3 == 0 else "平销款", rng.randint(16, 48), rng.randint(14, 44), False, 0.0, rng.randint(15, 55), rng.randint(0, 20), 0, rng.randint(0, 18), 0.0, False, "零动销预警", "上架超15天未破零"),
        ]

        for shop, wh, bucket, plm_pos, ldays, age_d, broken, dsales, oa, pp, transit, local_os, mrate, is_acc, alert, tag in archetypes:
            unit_cost = rng.uniform(38, 135) if tier == "大货(15+16部)" else rng.uniform(14, 48)
            stock_val = round((oa + pp + local_os * 0.4) * unit_cost, 2)
            turnover = round((oa + pp) / dsales, 1) if dsales > 0.05 else 999.0
            sku_code = f"HZ-{shop['country']}-{sku_seq:04d}"
            sku_seq += 1
            sku_batch.append(
                SkuPalletRecord(
                    country=shop["country"],
                    platform=shop["platform"],
                    shop_name=shop["shop_name"],
                    sku=sku_code,
                    goods_tier=tier,
                    warehouse_type=wh,
                    inventory_bucket=bucket,
                    plm_position=plm_pos,
                    rule_code="",
                    unit_name=prof["unit_name"],
                    supervisor_name=sup_name,
                    operator_name=op.display_name,
                    listing_days=ldays,
                    stock_age_days=age_d,
                    is_broken_zero=broken,
                    daily_sales=dsales,
                    sales_30d_qty=int(round(dsales * 30)),
                    overseas_available_qty=oa,
                    public_pool_qty=pp,
                    overseas_in_transit_qty=transit,
                    local_overseas_qty=local_os,
                    stock_value_cny=stock_val,
                    turnover_days=turnover,
                    margin_rate=mrate,
                    is_accrual=is_acc,
                    stock_alert=alert,
                    special_tag=tag,
                )
            )
    db.add_all(sku_batch)
    db.flush()

    # 4. 月度清仓目标（44 运营 / 6 主管）+ 15 日 4,229 计提产品去化走势
    ct_batch: list[ClearanceTargetProgress] = []
    sup_seen_idx: dict[str, int] = {}
    for prof in op_profiles:
        op: User = prof["user"]
        sup_name = prof["supervisor_name"]
        s_rank = sup_seen_idx.get(sup_name, 0)
        sup_seen_idx[sup_name] = s_rank + 1

        target_val = round(rng.uniform(22000, 68000), 2)
        if s_rank == 0:
            ratio = rng.uniform(0.14, 0.22)  # 明显滞后于月内时间进度
        elif s_rank % 3 == 1:
            ratio = rng.uniform(0.36, 0.58)  # 进度达标
        else:
            ratio = rng.uniform(0.24, 0.34)  # 推进中
        consumed = round(target_val * ratio, 2)
        op_acc_skus = [s for s in sku_batch if s.operator_name == op.display_name and s.is_accrual]
        op_acc_zero = [s for s in op_acc_skus if s.daily_sales <= 0.1]
        ct_batch.append(
            ClearanceTargetProgress(
                month_tag=month_tag,
                unit_name=prof["unit_name"],
                supervisor_name=sup_name,
                operator_name=op.display_name,
                goods_tier=prof["tier"],
                target_value_cny=target_val,
                consumed_value_cny=consumed,
                clearance_sales_cny=round(consumed * rng.uniform(1.18, 1.42), 2),
                accrual_sku_count=len(op_acc_skus) + rng.randint(85, 110),
                accrual_stock_value_cny=round(sum(s.stock_value_cny for s in op_acc_skus) + rng.uniform(8500, 32000), 2),
                zero_sales_accrual_count=len(op_acc_zero) + rng.randint(12, 34),
            )
        )
    db.add_all(ct_batch)

    jiti_val = 2860000.0
    jiti_avail = 198400
    jiti_pool = 42600
    jiti_zero = 1640
    for d_off in range(15, 0, -1):
        dt = (today - timedelta(days=d_off)).strftime("%Y-%m-%d")
        daily_cons = round(rng.uniform(26000, 48000), 2)
        jiti_val = max(1200000.0, round(jiti_val - daily_cons, 2))
        jiti_avail = max(80000, jiti_avail - rng.randint(1400, 2900))
        jiti_pool = max(15000, jiti_pool - rng.randint(240, 620))
        jiti_zero = max(900, jiti_zero - rng.randint(6, 22))
        db.add(
            JitiDailyTrend(
                biz_date=dt,
                sku_count=4229,
                overseas_avail_qty=jiti_avail,
                public_pool_qty=jiti_pool,
                stock_value_cny=jiti_val,
                daily_consumed_cny=daily_cons,
                zero_sales_count=jiti_zero,
            )
        )

    # 5. 每日亏损订单明细（隔离正常品真亏损 / 清仓淘汰放血 / 60 天免涨）
    drivers = ["营销费率飙升", "优惠券叠加失控", "头程运费上浮", "退款率异常", "商品成本偏高"]
    loss_batch: list[LossOrderDetail] = []
    for idx, prof in enumerate(op_profiles):
        op: User = prof["user"]
        sup_name = prof["supervisor_name"]
        tier = prof["tier"]
        op_skus = [s for s in sku_batch if s.operator_name == op.display_name]
        for k in range(3 if idx % 2 == 0 else 2):
            sku_rec = op_skus[k % len(op_skus)]
            biz_d = (today - timedelta(days=rng.randint(1, 6))).strftime("%Y-%m-%d")
            wh = sku_rec.warehouse_type
            bucket = sku_rec.inventory_bucket
            is_new_prod = sku_rec.listing_days <= 60
            is_new_shop = (idx + k) % 7 == 0

            if wh == "国内仓" and (is_new_shop or is_new_prod):
                exempt = "直发60天新店/新品免涨"
            elif wh == "海外仓" and bucket == "清仓淘汰盘":
                exempt = "海外仓清仓/淘汰免涨"
            else:
                exempt = "建议提至3%"

            rev = round(rng.uniform(115, 690), 2)
            loss_gp = -round(rng.uniform(24, 178), 2)
            ad_f = round(rev * rng.uniform(0.14, 0.34), 2)
            ship_f = round(rev * rng.uniform(0.10, 0.21), 2)
            ref_f = round(rev * rng.uniform(0.03, 0.14), 2) if (idx + k) % 4 == 3 else 0.0
            loss_batch.append(
                LossOrderDetail(
                    scope_profile="F01",
                    biz_date=biz_d,
                    order_id=f"ORD{today.strftime('%y%m%d')}{idx:02d}{k}{rng.randint(100, 999)}",
                    country=sku_rec.country,
                    platform=sku_rec.platform,
                    goods_tier=tier,
                    warehouse_type=wh,
                    inventory_bucket=bucket,
                    unit_name=prof["unit_name"],
                    shop_name=sku_rec.shop_name,
                    supervisor_name=sup_name,
                    operator_name=op.display_name,
                    sku=sku_rec.sku,
                    is_new_shop=is_new_shop,
                    is_new_product=is_new_prod,
                    is_accrual=sku_rec.is_accrual,
                    exempt_label=exempt,
                    shipped_qty=rng.randint(1, 6),
                    revenue_cny=rev,
                    gross_profit_cny=loss_gp,
                    ad_fee_cny=ad_f,
                    shipping_fee_cny=ship_f,
                    refund_cny=ref_f,
                    loss_driver=drivers[(idx + k) % len(drivers)],
                )
            )
    db.add_all(loss_batch)

    # 6. 纯净的整改待办流转池（含：风险异动单 / 亏损单整改 / 刊登与空转督办 / 清仓滞后督办 / 库存预警 + 已闭环带效果回验案例）
    b_dispatch = WorkBatch(
        module_type="dashboard_dispatch",
        title=f"{today.strftime('%Y-%m-%d')} 全量经营看板异常流转批次",
        batch_date=today.strftime("%Y-%m-%d"),
        status="executing",
        created_by=lead_mgr.id,
    )
    db.add(b_dispatch)
    db.flush()

    seed_tasks_spec = [
        # (op_idx, sku_offset, source_cat, status, overdue, title_tpl, base_label, base_val, cur_val, eff_st, eff_sum, note)
        (0, 1, "risk_alert", "pending", False, "【>2pp风险】核查 {shop} 营销费率飙升并压缩高耗词", "营销费率", "18.4%", "待次日回流", "pending_check", "整改后次日自动对比费率变化", ""),
        (1, 0, "loss_order", "pending", True, "【亏损止损】复盘 {shop} 正常品亏损单（{sku}）并提价至毛利≥3%", "单笔毛利", "-¥128", "待次日回流", "pending_check", "已超期，待核查调价结果", ""),
        (2, 2, "clearance_lag", "in_progress", False, "【清仓督办】本月清仓进度落后时间进度，制定 {sku} 去化方案", "本月清仓进度", "17.2%", "24.8%", "improved", "较建单推进 +7.6pp，持续跟进", "已配置满减与站内清仓活动，预计本周清出 1.2 万货值"),
        (3, 5, "shop_listing", "in_progress", False, "【刊登与空转】跟进 {shop} 周刊登达标与 7 天零单激活", "周刊登完成率", "32.0%", "64.0%", "improved", "本周已补刊登 11 款新品", "已安排每日上新 4 款，并排查主图点击率"),
        (0, 2, "inventory_alert", "submitted", False, "【长周期积压】处理 {sku} 上架超 180 天高库龄库存", "在库可发", "126 件", "88 件", "improved", "可发库存已下降 30.2%，请主管验收", "已完成站内秒杀提报并下调售价 8%，库存已去化 38 件"),
        (4 % len(operators), 1, "risk_alert", "verified", False, "【>2pp风险】压降 {shop} 死库前毛利率下滑异常", "死库前毛利率", "-2.4%", "+6.8%", "improved", "次日真数回验：毛利回升 +9.2pp 已转正", "已关闭 3 组高耗低转广告词并调整运费模板"),
        (5 % len(operators), 0, "loss_order", "verified", False, "【亏损止损】修复 {shop} 优惠券叠加导致的正常品亏损", "正常品亏损额", "-¥960/日", "-¥85/日", "improved", "次日真数回验：日亏损压降 91.1%", "已取消叠加满减券并将底价回拉至毛利 5% 以上"),
        (6 % len(operators), 3, "clearance_lag", "verified", False, "【计提去化】推进 {sku} 计提零动销品破零出清", "7天日均单销", "0.0 单", "1.4 单", "improved", "次日真数回验：已成功破零出清", "已改主图并绑定热卖品做加购清仓"),
    ]

    inbox_items: list[WorkItem] = []
    for idx, (op_i, sku_off, scat, st, is_od, tpl, blab, bval, cval, est, esum, note) in enumerate(seed_tasks_spec):
        op = operators[op_i % len(operators)]
        sku_rec = sku_batch[((op_i % len(op_profiles)) * 6) + (sku_off % 6)]
        metrics = {"source_category": scat, "priority": "高" if is_od else "常规"}
        if st == "verified":
            metrics["verified_effect_day"] = today.isoformat()
        wi = WorkItem(
            batch_id=b_dispatch.id, item_type="report_followup", source_category=scat,
            business_key=f"flow:{scat}:{sku_rec.shop_name}:{sku_rec.sku}:{idx}",
            country=sku_rec.country,
            platform=sku_rec.platform,
            shop_name=sku_rec.shop_name,
            sku=sku_rec.sku if scat in {"loss_order", "clearance_lag", "inventory_alert"} else "",
            title=tpl.format(shop=sku_rec.shop_name, sku=sku_rec.sku),
            assignee_id=op.id,
            original_assignee_name=op.display_name,
            supervisor_id=op.supervisor_id or (supervisors[0].id if supervisors else lead_mgr.id),
            status=st, created_at=now - timedelta(hours=36 if st == "verified" else 18),
            deadline_at=(now - timedelta(hours=8)) if is_od else bj_deadline_end_of_day(2, base_utc=now),
            resolved_at=(now - timedelta(days=1)) if st == "verified" else None,
            note=note,
            baseline_metric_label=blab,
            baseline_metric_value=bval,
            current_metric_value=cval,
            effect_status=est,
            effect_summary=esum,
            metrics_json=json.dumps(metrics, ensure_ascii=False),
        )
        inbox_items.append(wi)
    db.add_all(inbox_items)
    db.flush()

    for wi in inbox_items:
        db.add(
            WorkItemEvent(
                work_item_id=wi.id,
                actor_id=lead_mgr.id,
                actor_name=lead_mgr.display_name,
                action="created",
                note=f"由经营看板发起流转（基线：{wi.baseline_metric_label} {wi.baseline_metric_value}）",
                created_at=wi.created_at,
            )
        )
        if wi.status in {"in_progress", "submitted", "verified"}:
            db.add(
                WorkItemEvent(
                    work_item_id=wi.id,
                    actor_id=wi.assignee_id,
                    actor_name=wi.original_assignee_name,
                    action="started",
                    note="已接单开始核查整改",
                    created_at=now - timedelta(hours=28 if wi.status == "verified" else 10),
                )
            )
        if wi.status in {"submitted", "verified"}:
            db.add(
                WorkItemEvent(
                    work_item_id=wi.id,
                    actor_id=wi.assignee_id,
                    actor_name=wi.original_assignee_name,
                    action="submitted",
                    note=wi.note or "已完成整改并提交验收",
                    created_at=now - timedelta(hours=26 if wi.status == "verified" else 2),
                )
            )
        if wi.status == "verified":
            db.add(
                WorkItemEvent(
                    work_item_id=wi.id,
                    actor_id=wi.supervisor_id or lead_mgr.id,
                    actor_name=user_by_id[wi.supervisor_id].display_name if wi.supervisor_id in user_by_id else lead_mgr.display_name,
                    action="verified", note=f"已验收闭环；{wi.effect_summary}",
                    created_at=wi.resolved_at,
                )
            )

    if len(inbox_items) >= 2:
        ext_item = inbox_items[1]
        db.add(
            ExtensionRequest(
                work_item_id=ext_item.id,
                applicant_id=ext_item.assignee_id or operators[0].id,
                approver_id=ext_item.supervisor_id or lead_mgr.id,
                escalated_to_managers=False,
                new_deadline_at=bj_deadline_end_of_day(3, base_utc=now),
                reason="Shopee 站点正在大促锁价窗口，活动结束后立即补调售价并核验毛利",
                status="pending",
            )
        )

    # 7. 《淘汰清仓名单》只读镜像样例（主写仍在钉钉原表）
    ledger_samples = [
        ("2026-12-03", sku_batch[2].sku, "泰国", "清仓款", "Shopee", "启用", "高库龄积压加速周转", operators[0].display_name, "", "", ""),
        ("2026-12-04", sku_batch[3].sku, "泰国", "淘汰款", "全平台(Shopee+TikTok)", "启用", "长周期计提零动销", operators[0].display_name, "", "", ""),
        ("2026-12-05", sku_batch[8].sku if len(sku_batch) > 8 else "HZ-PH-1009", "菲律宾", "清仓款", "Shopee", "启用", "季节换季清尾", operators[min(1, len(operators)-1)].display_name, "", "", ""),
        ("2026-12-05", sku_batch[9].sku if len(sku_batch) > 9 else "HZ-PH-1010", "菲律宾", "淘汰款", "全平台(Shopee+TikTok)", "启用", "差评率偏高主动淘汰", operators[min(1, len(operators)-1)].display_name, "", "", ""),
        ("2026-12-06", sku_batch[15].sku if len(sku_batch) > 15 else "HZ-MY-1016", "马来西亚", "淘汰款", "全平台(Shopee+TikTok)", "停用", "曾拟淘汰", operators[min(2, len(operators)-1)].display_name, "2026-12-07", lead_mgr.display_name, "近7天自然回暖转回正常定位"),
        ("2026-12-07", sku_batch[20].sku if len(sku_batch) > 20 else "HZ-VN-1021", "越南", "清仓款", "TikTok", "启用", "海外仓上架超180天", operators[min(3, len(operators)-1)].display_name, "", "", ""),
    ]
    for a_date, b_sku, c_country, d_pos, e_plat, f_status, g_reason, h_creator, i_udate, j_uby, k_unote in ledger_samples:
        db.add(
            ClearanceLedgerEntry(
                entry_date=a_date,
                sku=b_sku,
                country=c_country,
                positioning=d_pos,
                lock_platform=e_plat,
                status=f_status,
                reason=g_reason,
                creator_name=h_creator,
                unlock_date=i_udate,
                unlock_by=j_uby,
                unlock_note=k_unote,
                sync_status="synced",
            )
        )

    # 8. Hermes PG16 中心数仓 6 大数据集 + 6 条全量日更业务链哨兵（仅管理层后台可见）
    health_rows = [
        ("pg_erp_ship_22", "F01", "warehouse", "ERP 发货 70 列毛利宽表（22 部门全盘）", "ready", True, "每日 07:36", "256 万行 · 覆盖 4 平台 682 活跃店", "支撑：经营总览与风险雷达 / 店铺经营", now - timedelta(hours=1, minutes=20)),
        ("pg_erp_ship_fin", "F03", "warehouse", "ERP 财务总盘发货宽表（一/八部共享源）", "ready", True, "每日 07:03", "249 万行 · 亏损监控与小货业绩同源", "支撑：亏损订单归因 / 月度清仓消耗", now - timedelta(hours=1, minutes=45)),
        ("pg_plm_inv", "P04", "warehouse", "PLM 真仓定存全量库存与定位快照", "ready", True, "每日 06:00", "510 万行 · 5.5 万子SKU × 多国四维库存", "支撑：全量商品货盘 / 清仓与计提专项", now - timedelta(hours=2, minutes=10)),
        ("pg_bi_sales", "B01", "warehouse", "BI 下单口径日单销宽表（DataAPI）", "ready", True, "每日 06:40", "42.5 万行 · 核算周转天数与破零状态", "支撑：全量商品货盘 / 零动销预警", now - timedelta(hours=1, minutes=50)),
        ("pg_shop_master", "ORG", "warehouse", "ERP 68 列脱敏店铺主表 & 权威定人视图", "ready", True, "每日 07:10", "72 万行 · 1,366 一部店 + 覆盖表定人", "支撑：三层数据权限隔离 / 异常店铺识别", now - timedelta(hours=1, minutes=30)),
        ("sheet_ledger", "OPS", "warehouse", "《淘汰清仓名单》钉钉在线表只读镜像", "ready", False, "每 30 分钟", "与钉钉原表只读镜像同步（防双写冲突）", "支撑：清仓与淘汰专项底部台账检索", now - timedelta(minutes=18)),
        ("pipe_shop_daily", "L-03", "pipeline", "一部店铺日报 & 经理/主管/运营风险晨报链", "ready", True, "每日 07:36~09:00", "四主管分表 + >2pp 异动引擎已就绪", "影响页签：经营总览与风险雷达", now - timedelta(hours=1)),
        ("pipe_listing_4d", "L-04", "pipeline", "小货 Listing 四维统计 / 周刊登率 / 7天利用率", "ready", True, "每日 08:25 / 周三", "15 天热窗 + 钉盘全量归档回读一致", "影响页签：店铺经营与刊登动销", now - timedelta(minutes=50)),
        ("pipe_sku_panel", "L-05", "pipeline", "全量商品货盘（SKU × 国家 30 天日序）", "ready", True, "每日 07:35", "P01/P04 智能兜底融合完成", "影响页签：全量商品货盘", now - timedelta(hours=1, minutes=15)),
        ("pipe_clearance_jiti", "L-11", "pipeline", "12 月清仓目标跟进 & 4,229 计提产品日更", "ready", True, "每日 09:20 / 09:30", "44 运营 / 6 主管目标消耗与计提趋势已更", "影响页签：清仓与淘汰专项", now - timedelta(minutes=35)),
        ("pipe_loss_monitor", "L-08", "pipeline", "每日亏损订单监控 & 店铺亏损晨报", "ready", True, "每日 07:40 / 09:00", "已剔除清仓淘汰整单，仅报正常品真亏损", "影响页签：亏损订单归因", now - timedelta(hours=1, minutes=10)),
        ("pipe_storage_pg", "OPS", "pipeline", "凌晨 PG16 自动备份 + 空间自愈 + 核心源增量入库", "ready", False, "每日 02:38 / 03:18", "磁盘水位健康，未来 3 个月分区已预建", "影响页签：全站底层数仓健康", now - timedelta(hours=6)),
    ]
    for skey, scode, cat, sname, st, crit, sched, rnote, det, lsync in health_rows:
        db.add(
            UpstreamHealth(
                source_key=skey,
                source_code=scode,
                category=cat,
                source_name=sname,
                status=st,
                critical_for_release=crit,
                schedule_note=sched,
                row_count_note=rnote,
                detail=det,
                last_sync_at=lsync,
            )
        )

    # 9. ERP 认人异常店铺
    db.add_all(
        [
            ErpShopAnomaly(shop_name="SP-TH-老张备用店", platform="Shopee", country="TH", erp_salesperson="张伟(离职)", anomaly_type="resigned_owner", active_sku_count=46, status="open", note="ERP 仍挂接历史离职员工，待指派临时接手人"),
            ErpShopAnomaly(shop_name="TK-PH-海外仓测试3店", platform="TikTok", country="PH", erp_salesperson="XH-未命名运营09", anomaly_type="unknown_alias", active_sku_count=18, status="open", note="后缀剥离后未匹配到在职花名册"),
            ErpShopAnomaly(shop_name="LZ-MY-综合铺货2店", platform="Lazada", country="MY", erp_salesperson="公共池-未分配", anomaly_type="unassigned", active_sku_count=31, status="open", note="新开店铺尚未在 ERP 绑定运营人"),
        ]
    )

    # 10. 初始试运行通知与审计
    db.add(
        NotificationLog(
            channel="hermes_bot_dm",
            recipient_user_id=lead_mgr.id,
            recipient_name=lead_mgr.display_name,
            title="经营闭环工作台 v1.0 晨间数据就绪",
            content="全量 4 平台经营数据、店铺刊登动销、5.5 万 SKU 货盘与清仓计提已完成校验；今日风险雷达已产出重点关注项，可在看板一键发起整改流转。",
            status="sandbox_logged",
            dry_run=True,
        )
    )
    db.add(
        AuditEvent(
            actor_id=lead_mgr.id,
            actor_name="system",
            action="bootstrap_v1_seed",
            target_type="system",
            target_id="v1.0",
            detail_json=json.dumps(
                {
                    "users": len(all_users),
                    "shipment_rows": len(ship_batch),
                    "shop_listings": len(listing_batch),
                    "sku_rows": len(sku_batch),
                    "loss_rows": len(loss_batch),
                },
                ensure_ascii=False,
            ),
        )
    )
    db.flush()


def seed_if_empty(db: Session) -> bool:
    if (db.scalar(select(func.count(User.id))) or 0) > 0:
        return False
    if not settings.dev_quick_login and not settings.default_demo_password:
        raise RuntimeError("生产空库初始化需显式配置 INITIAL_SEED_PASSWORD")
    pw_hash = hash_password(settings.default_demo_password)
    loaded_real = _load_org_from_snapshot(db, pw_hash)
    if not settings.dev_quick_login and (not loaded_real or db.scalar(select(User.id).limit(1)) is None):
        raise RuntimeError("生产空库缺少有效组织快照，禁止生成模拟账号")
    if not loaded_real:
        _load_synthetic_org(db, pw_hash)
    _seed_portal_and_settings(db)
    if settings.dev_quick_login:
        _seed_business_warehouse_and_ops(db)
    db.commit()
    return True
