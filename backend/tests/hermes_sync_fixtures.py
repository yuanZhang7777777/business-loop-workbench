"""M5 Stage 2 同步测试用 100% 合成夹具（零真实姓名 / 零真实订单号 / 零真实品名 / 零真实基准金额）。"""
from __future__ import annotations

import gzip
import hashlib
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.services.hermes_bundle_schema import (
    SCHEMA_VERSION,
    TABLE_COLUMNS,
    sum_core_metrics,
    write_bundle,
)

PROTECTED_TABLES: tuple[str, ...] = (
    "departments",
    "users",
    "user_aliases",
    "session_tokens",
    "login_attempts",
    "work_batches",
    "work_items",
    "work_item_events",
    "extension_requests",
    "portal_links",
    "clearance_ledger_entries",
    "notification_logs",
)


def seed_protected_org_and_workflow(db: Session) -> dict[str, Any]:
    """构建完整合成组织树 + 全套受保护业务表 + 初始分析表行（用于验证非破坏与回滚）。"""
    from app.models import (
        AuditEvent,
        ClearanceLedgerEntry,
        Department,
        ErpShopAnomaly,
        ExtensionRequest,
        LoginAttempt,
        NotificationLog,
        PortalLink,
        SessionToken,
        ShipmentDailyMetric,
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
    from app.security import hash_password, hash_secret

    pwd = hash_password("SynthPass123")
    now = utcnow()

    d_root = Department(dingtalk_dept_id=8000, parent_dingtalk_dept_id=None, name="合成总一部", depth=0, dept_path="合成总一部")
    db.add(d_root)
    db.flush()
    d_1 = Department(dingtalk_dept_id=8001, parent_dingtalk_dept_id=8000, name="合成业务一组", depth=1, dept_path="合成总一部-合成业务一组")
    d_2 = Department(dingtalk_dept_id=8002, parent_dingtalk_dept_id=8000, name="合成业务二组", depth=1, dept_path="合成总一部-合成业务二组")
    db.add_all([d_1, d_2])
    db.flush()

    admin_u = User(
        login_name="管理员甲", display_name="管理员甲", role="admin", department_id=d_root.id,
        is_admin=True, is_hr=False, position_title="系统管理员", dingtalk_userid="syn_adm_1", password_hash=pwd,
    )
    mgr_u = User(
        login_name="经理乙", display_name="经理乙", role="manager", department_id=d_root.id,
        is_admin=False, is_hr=False, position_title="事业部经理", dingtalk_userid="syn_mgr_2", password_hash=pwd,
    )
    hr_u = User(
        login_name="人事乙", display_name="人事乙", role="hr", department_id=d_root.id,
        is_admin=False, is_hr=True, position_title="HRBP", dingtalk_userid="syn_hr_2", password_hash=pwd,
    )
    sup_a = User(
        login_name="主管甲", display_name="主管甲", role="supervisor", department_id=d_1.id,
        is_admin=False, is_hr=False, position_title="业务主管", dingtalk_userid="syn_sup_1", password_hash=pwd,
    )
    sup_b = User(
        login_name="主管乙", display_name="主管乙", role="supervisor", department_id=d_2.id,
        is_admin=False, is_hr=False, position_title="业务主管", dingtalk_userid="syn_sup_2", password_hash=pwd,
    )
    db.add_all([admin_u, mgr_u, hr_u, sup_a, sup_b])
    db.flush()

    op_a = User(
        login_name="运营甲", display_name="运营甲", role="operator", department_id=d_1.id,
        supervisor_id=sup_a.id, position_title="运营", dingtalk_userid="syn_op_1", password_hash=pwd,
    )
    op_b = User(
        login_name="运营乙", display_name="运营乙", role="operator", department_id=d_2.id,
        supervisor_id=sup_b.id, position_title="运营", dingtalk_userid="syn_op_2", password_hash=pwd,
    )
    op_resigned = User(
        login_name="离职运营丙", display_name="离职运营丙", role="operator", department_id=d_1.id,
        supervisor_id=sup_a.id, employment_status="resigned", position_title="运营",
        dingtalk_userid="syn_op_3", password_hash=pwd,
    )
    db.add_all([op_a, op_b, op_resigned])
    db.flush()

    db.add(UserAlias(user_id=op_a.id, alias="YYJ-ALIAS", is_active=True))
    db.add(SessionToken(user_id=admin_u.id, token_hash=hash_secret("keep-session-token-1"), expires_at=now + timedelta(days=7)))
    db.add(LoginAttempt(login_name="管理员甲", ip="10.0.0.1", success=True, at=now))

    batch = WorkBatch(
        module_type="dashboard_dispatch", title="合成整改批次", batch_date="2026-12-12",
        status="executing", created_by=mgr_u.id,
    )
    db.add(batch)
    db.flush()

    wi_sku = WorkItem(
        batch_id=batch.id, item_type="report_followup", source_category="pallet_accrual",
        business_key="snap:prov:SYN-SKU-001:TH", country="TH", platform="Shopee",
        shop_name="SYN-SH-01", sku="SYN-SKU-001", title="合成月度计提待办",
        assignee_id=op_a.id, original_assignee_name="运营甲", supervisor_id=sup_a.id,
        status="pending", deadline_at=now + timedelta(days=2),
    )
    wi_loss = WorkItem(
        batch_id=batch.id, item_type="report_followup", source_category="loss_order",
        business_key="dash:loss:SYN-SH-01:SYN-SKU-001", country="TH", platform="Shopee",
        shop_name="SYN-SH-01", sku="SYN-SKU-001", title="合成亏损订单待办",
        metrics_json=json.dumps({"highlight_key": "SYN-ORD-0001"}),
        assignee_id=op_a.id, original_assignee_name="运营甲", supervisor_id=sup_a.id,
        status="in_progress", deadline_at=now + timedelta(days=2),
    )
    db.add_all([wi_sku, wi_loss])
    db.flush()

    db.add(WorkItemEvent(work_item_id=wi_sku.id, actor_id=mgr_u.id, actor_name="经理乙", action="created", note="测试留痕"))
    db.add(
        ExtensionRequest(
            work_item_id=wi_sku.id, applicant_id=op_a.id, approver_id=sup_a.id,
            new_deadline_at=now + timedelta(days=5), reason="合成延期理由", status="pending",
        )
    )
    db.add(
        PortalLink(
            category="company_system", name="合成系统入口", url="https://seller.shopee.cn",
            badge="系统", sort_order=10, is_active=True,
        )
    )
    db.add(
        ClearanceLedgerEntry(
            entry_date="2026-12-10", sku="SYN-SKU-001", country="泰国", positioning="清仓款",
            status="启用", reason="测试镜像", creator_name="运营甲",
        )
    )
    db.add(
        NotificationLog(
            channel="hermes_bot_dm", recipient_user_id=op_a.id, recipient_name="运营甲",
            title="合成通知", content="保持不变", status="sandbox_logged", dry_run=True,
        )
    )
    db.add(
        AuditEvent(
            actor_id=admin_u.id, actor_name="管理员甲", action="seed_init",
            target_type="system", target_id="init", detail_json='{"k":"v"}',
        )
    )
    db.add(
        SystemSetting(
            key="notification_policy", value_json='{"dingtalk_dry_run":true}', updated_by="system",
        )
    )
    # 预置 3 条异常：1) 人工已处理 resolved（不可动）；2) 非 hermes_sync 来源 open（不可动）；3) 过期 [hermes_sync] open（应清理）
    db.add_all(
        [
            ErpShopAnomaly(
                shop_name="SYN-KEEP-RESOLVED", platform="Shopee", country="TH",
                erp_salesperson="未匹配运营丁(TH)", anomaly_type="unmatched", active_sku_count=3,
                temp_assignee_id=op_a.id, status="resolved", note="人工已处理",
            ),
            ErpShopAnomaly(
                shop_name="SYN-KEEP-OTHER", platform="Shopee", country="TH",
                erp_salesperson="手工登记异常人", anomaly_type="unknown_alias", active_sku_count=5,
                status="open", note="其他来源异常不应被删",
            ),
            ErpShopAnomaly(
                shop_name="SYN-STALE-SYNC", platform="Shopee", country="TH",
                erp_salesperson="已修复历史人", anomaly_type="unmatched", active_sku_count=2,
                status="open", note="[hermes_sync] 历史同步过期行",
            ),
        ]
    )
    # 初始分析数据（用于校验回滚后仍完整存在）
    db.add(
        ShipmentDailyMetric(
            scope_profile="F01", biz_date="2026-12-01", week_label="2026-W49",
            country="TH", platform="Shopee", goods_tier="纯小货", warehouse_type="海外仓",
            inventory_bucket="正常货盘", age_bucket="old_60", unit_name="旧部门",
            supervisor_name="主管甲", operator_name="运营甲", shop_name="SYN-OLD-SHOP",
            order_cnt=5, shipped_qty=6, revenue_cny=500.0, ad_fee_cny=50.0,
            marketing_fee_cny=50.0, gross_profit_cny=80.0, deadstock_profit_cny=70.0,
            online_profit_cny=90.0,
        )
    )
    db.add(
        SkuPalletRecord(
            country="TH", platform="Shopee", shop_name="SYN-OLD-SHOP", sku="SYN-OLD-SKU",
            goods_tier="纯小货", warehouse_type="海外仓", inventory_bucket="正常货盘",
            plm_position="平销款", unit_name="旧部门", supervisor_name="主管甲", operator_name="运营甲",
            listing_days=90, stock_age_days=80, daily_sales=0.1, overseas_available_qty=10,
            stock_value_cny=100.0,
        )
    )
    db.add(
        UpstreamHealth(
            source_key="old_src", source_code="F01", category="warehouse",
            source_name="旧源", status="ready", critical_for_release=True, last_sync_at=now,
        )
    )
    db.commit()

    return {
        "admin_id": admin_u.id,
        "mgr_id": mgr_u.id,
        "hr_id": hr_u.id,
        "sup_a_id": sup_a.id,
        "op_a_id": op_a.id,
        "wi_sku_id": wi_sku.id,
        "wi_loss_id": wi_loss.id,
    }


def snapshot_protected_tables(db: Session) -> dict[str, tuple[int, str]]:
    """对全部 12 张受保护表做行数 + 逐行内容 SHA-256 哈希快照，用于非破坏性强断言。"""
    from app.models import (
        ClearanceLedgerEntry,
        Department,
        ExtensionRequest,
        LoginAttempt,
        NotificationLog,
        PortalLink,
        SessionToken,
        User,
        UserAlias,
        WorkBatch,
        WorkItem,
        WorkItemEvent,
    )

    model_map = {
        "departments": Department,
        "users": User,
        "user_aliases": UserAlias,
        "session_tokens": SessionToken,
        "login_attempts": LoginAttempt,
        "work_batches": WorkBatch,
        "work_items": WorkItem,
        "work_item_events": WorkItemEvent,
        "extension_requests": ExtensionRequest,
        "portal_links": PortalLink,
        "clearance_ledger_entries": ClearanceLedgerEntry,
        "notification_logs": NotificationLog,
    }
    snap: dict[str, tuple[int, str]] = {}
    for name in PROTECTED_TABLES:
        mdl = model_map[name]
        cols = [c.name for c in mdl.__table__.columns]
        rows = list(db.scalars(select(mdl).order_by(mdl.id.asc())))
        h = hashlib.sha256()
        for r in rows:
            vals = [str(getattr(r, c)) for c in cols]
            h.update(json.dumps(vals, ensure_ascii=False).encode("utf-8"))
            h.update(b"\n")
        snap[name] = (len(rows), h.hexdigest())
    return snap


def build_synthetic_bundle(
    dest: Path,
    *,
    tamper_snapshot_delta: float = 0.0,
    truncated: bool = False,
) -> tuple[Path, dict[str, dict[str, float]]]:
    """用 hermes_bundle_schema.write_bundle 现场生成完整 10 表合成数仓包及对应基准。"""
    dates = ("2026-12-11", "2026-12-12", "2026-12-13")
    ship_rows: list[dict[str, Any]] = []
    order_rows: list[dict[str, Any]] = []
    sku_daily_rows: list[dict[str, Any]] = []
    loss_rows: list[dict[str, Any]] = []

    for idx, dt in enumerate(dates):
        scale = 1.0 + idx * 0.1
        # 1) 核心运营甲（海外仓）：业务负责人叫「业务负责人甲」，但组织树主管是「主管甲」；
        #    product_ad_fee_cny=100*scale，marketing_fee_cny=250*scale（明显区分两口径）
        ship_rows.append(
            {
                "biz_date": dt, "shop_name": "SYN-SH-01", "platform": "Shopee", "country": "TH",
                "warehouse_type": "海外仓", "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
                "age_bucket": "old_60", "is_accrual": False, "dept_name": "合成业务一组",
                "biz_owner": "业务负责人甲", "salesperson_raw": "运营甲(Shopee)", "is_transition_dept": False,
                "order_cnt": 10, "shipped_qty": 12,
                "revenue_cny": round(1000.0 * scale, 6), "cost_cny": round(350.0 * scale, 6),
                "platform_fee_cny": round(120.0 * scale, 6), "first_leg_fee_cny": round(60.0 * scale, 6),
                "shipping_fee_cny": round(70.0 * scale, 6), "product_ad_fee_cny": round(100.0 * scale, 6),
                "marketing_fee_cny": round(250.0 * scale, 6), "refund_cny": round(30.0 * scale, 6),
                "gross_profit_cny": round(180.0 * scale, 6), "deadstock_profit_cny": round(120.0 * scale, 6),
                "online_profit_cny": round(200.0 * scale, 6),
            }
        )
        # 2) 同店同日不同仓（国内仓）+ 别名认人 YYJ-ALIAS -> 运营甲 -> 主管甲（验证 v2 UQ！）
        ship_rows.append(
            {
                "biz_date": dt, "shop_name": "SYN-SH-01", "platform": "Shopee", "country": "TH",
                "warehouse_type": "国内仓", "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
                "age_bucket": "old_60", "is_accrual": False, "dept_name": "合成业务一组",
                "biz_owner": "业务负责人甲", "salesperson_raw": "YYJ-ALIAS", "is_transition_dept": False,
                "order_cnt": 4, "shipped_qty": 5,
                "revenue_cny": round(400.0 * scale, 6), "cost_cny": round(140.0 * scale, 6),
                "platform_fee_cny": round(48.0 * scale, 6), "first_leg_fee_cny": round(12.0 * scale, 6),
                "shipping_fee_cny": round(28.0 * scale, 6), "product_ad_fee_cny": round(40.0 * scale, 6),
                "marketing_fee_cny": round(100.0 * scale, 6), "refund_cny": round(10.0 * scale, 6),
                "gross_profit_cny": round(72.0 * scale, 6), "deadstock_profit_cny": round(48.0 * scale, 6),
                "online_profit_cny": round(80.0 * scale, 6),
            }
        )
        # 3) 未匹配销售员（核心部门，纳入官方汇总对账；业务口径兜底 -> 外部主管戊；进入 erp_shop_anomalies）
        ship_rows.append(
            {
                "biz_date": dt, "shop_name": "SYN-UNMATCH-02", "platform": "TikTok", "country": "PH",
                "warehouse_type": "海外仓", "goods_tier": "大货(15+16部)", "inventory_bucket": "正常货盘",
                "age_bucket": "old_60", "is_accrual": False, "dept_name": "合成外部组",
                "biz_owner": "外部主管戊", "salesperson_raw": "未匹配运营丁(TH)", "is_transition_dept": False,
                "order_cnt": 5, "shipped_qty": 6,
                "revenue_cny": round(500.0 * scale, 6), "cost_cny": round(200.0 * scale, 6),
                "platform_fee_cny": round(60.0 * scale, 6), "first_leg_fee_cny": round(30.0 * scale, 6),
                "shipping_fee_cny": round(35.0 * scale, 6), "product_ad_fee_cny": round(50.0 * scale, 6),
                "marketing_fee_cny": round(125.0 * scale, 6), "refund_cny": round(15.0 * scale, 6),
                "gross_profit_cny": round(85.0 * scale, 6), "deadstock_profit_cny": round(55.0 * scale, 6),
                "online_profit_cny": round(95.0 * scale, 6),
            }
        )
        # 4) Temu 行 + 过渡部门行（全量入库，但层 2 官方汇总对账必须自动排除！）
        ship_rows.append(
            {
                "biz_date": dt, "shop_name": "SYN-TEMU-03", "platform": "Temu", "country": "MY",
                "warehouse_type": "海外仓", "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
                "age_bucket": "old_60", "is_accrual": False, "dept_name": "合成业务一组",
                "biz_owner": "业务负责人甲", "salesperson_raw": "主管甲", "is_transition_dept": False,
                "order_cnt": 3, "shipped_qty": 3, "revenue_cny": 777.0, "cost_cny": 300.0,
                "platform_fee_cny": 80.0, "first_leg_fee_cny": 40.0, "shipping_fee_cny": 30.0,
                "product_ad_fee_cny": 20.0, "marketing_fee_cny": 45.0, "refund_cny": 10.0,
                "gross_profit_cny": 100.0, "deadstock_profit_cny": 90.0, "online_profit_cny": 110.0,
            }
        )
        ship_rows.append(
            {
                "biz_date": dt, "shop_name": "SYN-TRANS-04", "platform": "Shopee", "country": "VN",
                "warehouse_type": "海外仓", "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
                "age_bucket": "old_60", "is_accrual": False, "dept_name": "合成过渡组",
                "biz_owner": "过渡主管己", "salesperson_raw": "离职运营丙", "is_transition_dept": True,
                "order_cnt": 2, "shipped_qty": 2, "revenue_cny": 888.0, "cost_cny": 350.0,
                "platform_fee_cny": 90.0, "first_leg_fee_cny": 45.0, "shipping_fee_cny": 35.0,
                "product_ad_fee_cny": 25.0, "marketing_fee_cny": 55.0, "refund_cny": 12.0,
                "gross_profit_cny": 110.0, "deadstock_profit_cny": 95.0, "online_profit_cny": 120.0,
            }
        )

        # O01 同店同日两仓（校验 uq_order_daily_v2）
        for wh, oc, amt in (("海外仓", 10, 1000.0 * scale), ("国内仓", 4, 400.0 * scale)):
            order_rows.append(
                {
                    "biz_date": dt, "shop_name": "SYN-SH-01", "platform": "Shopee", "country": "TH",
                    "warehouse_type": wh, "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
                    "dept_name": "合成业务一组", "biz_owner": "业务负责人甲",
                    "salesperson_raw": "运营甲(Shopee)", "is_transition_dept": False,
                    "order_cnt": oc, "order_amount_cny": round(amt, 2),
                    "revised_profit_cny": round(amt * 0.18, 2), "loss_order_cnt": 1, "loss_amount_cny": -15.0,
                }
            )

        # sku_daily 同店同日两仓（校验 uq_sku_daily_v2 + active_sku_count）
        for wh, rev in (("海外仓", 1000.0 * scale), ("国内仓", 400.0 * scale)):
            sku_daily_rows.append(
                {
                    "biz_date": dt, "shop_name": "SYN-SH-01", "platform": "Shopee", "country": "TH",
                    "warehouse_type": wh, "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
                    "sku": "SYN-SKU-001", "product_name": "合成品名01", "category_l1": "家居收纳",
                    "dept_name": "合成业务一组", "biz_owner": "业务负责人甲",
                    "salesperson_raw": "运营甲(Shopee)", "is_transition_dept": False,
                    "shipped_qty": 8, "order_cnt": 6, "revenue_cny": round(rev, 2),
                    "refund_cny": 20.0, "gross_profit_cny": round(rev * 0.18, 2),
                    "deadstock_profit_cny": round(rev * 0.12, 2),
                }
            )
        sku_daily_rows.append(
            {
                "biz_date": dt, "shop_name": "SYN-UNMATCH-02", "platform": "TikTok", "country": "PH",
                "warehouse_type": "海外仓", "goods_tier": "大货(15+16部)", "inventory_bucket": "正常货盘",
                "sku": "SYN-SKU-U1", "product_name": "合成品名02", "category_l1": "厨房用品",
                "dept_name": "合成外部组", "biz_owner": "外部主管戊",
                "salesperson_raw": "未匹配运营丁(TH)", "is_transition_dept": False,
                "shipped_qty": 3, "order_cnt": 3, "revenue_cny": 500.0,
                "refund_cny": 10.0, "gross_profit_cny": 80.0, "deadstock_profit_cny": 50.0,
            }
        )

    loss_rows.append(
        {
            "biz_date": "2026-12-13", "order_id": "SYN-ORD-0001", "shop_name": "SYN-SH-01",
            "platform": "Shopee", "country": "TH", "warehouse_type": "海外仓",
            "goods_tier": "纯小货", "inventory_bucket": "正常货盘", "sku": "SYN-SKU-001",
            "dept_name": "合成业务一组", "biz_owner": "业务负责人甲", "salesperson_raw": "运营甲(Shopee)",
            "is_transition_dept": False, "is_new_shop": False, "is_new_product": False,
            "is_accrual": False, "exempt_label": "建议提至3%", "shipped_qty": 1,
            "revenue_cny": 100.0, "gross_profit_cny": -25.0, "ad_fee_cny": 35.0,
            "shipping_fee_cny": 15.0, "refund_cny": 0.0, "loss_driver": "营销费率飙升",
        }
    )

    finance_rows = [
        {
            "month": "2026-12", "shop_name": "SYN-SH-01", "platform": "Shopee", "country": "TH",
            "warehouse_type": "海外仓", "goods_tier": "纯小货", "inventory_bucket": "正常货盘",
            "dept_name": "合成业务一组", "biz_owner": "业务负责人甲", "salesperson_raw": "运营甲(Shopee)",
            "is_transition_dept": False, "revenue_cny": 3300.0, "refund_cny": 99.0,
            "platform_fee_cny": 396.0, "marketing_fee_cny": 825.0, "product_ad_fee_cny": 330.0,
            "gross_profit_cny": 594.0, "deadstock_profit_cny": 396.0, "order_cnt": 30,
            "covered_days": 3, "is_partial": True,
        },
        {
            "month": "2026-12", "shop_name": "SYN-SH-01", "platform": "Shopee", "country": "TH",
            "warehouse_type": "国内仓", "goods_tier": "大货(15+16部)", "inventory_bucket": "正常货盘",
            "dept_name": "合成业务一组", "biz_owner": "业务负责人甲", "salesperson_raw": "运营甲(Shopee)",
            "is_transition_dept": False, "revenue_cny": 1320.0, "refund_cny": 33.0,
            "platform_fee_cny": 158.4, "marketing_fee_cny": 330.0, "product_ad_fee_cny": 132.0,
            "gross_profit_cny": 237.6, "deadstock_profit_cny": 158.4, "order_cnt": 12,
            "covered_days": 3, "is_partial": True,
        },
    ]

    sku_pallet_rows = [
        # 海外仓：61天，单销 0.1，在库 15，在途 5，真实 unit_cost_cny=12.5 -> stock_value=20*12.5=250.0, 计提=6*12.5=75.0
        {
            "country": "TH", "platform": "Shopee", "shop_name": "SYN-SH-01", "sku": "SYN-SKU-001",
            "goods_tier": "纯小货", "warehouse_type": "海外仓", "inventory_bucket": "正常货盘",
            "plm_position": "平销款", "rule_code": "R1", "dept_name": "合成业务一组",
            "biz_owner": "业务负责人甲", "salesperson_raw": "运营甲(Shopee)", "is_transition_dept": False,
            "listing_days": 61, "stock_age_days": 55, "is_broken_zero": True,
            "daily_sales": 0.1, "sales_30d_qty": 3, "overseas_available_qty": 10,
            "public_pool_qty": 5, "overseas_in_transit_qty": 5, "local_overseas_qty": 0,
            "domestic_real_qty": 0, "unit_cost_cny": 12.5, "turnover_days": 150.0,
            "margin_rate": 8.0, "is_accrual": False, "stock_alert": "正常", "special_tag": "",
        },
        # 国内仓：真仓库存 20 × 单价 10.0 -> stock_value=200.0，不计提
        {
            "country": "TH", "platform": "Shopee", "shop_name": "", "sku": "SYN-SKU-DOM",
            "goods_tier": "纯小货", "warehouse_type": "国内仓", "inventory_bucket": "正常货盘",
            "plm_position": "利润款", "rule_code": "R2", "dept_name": "合成业务一组",
            "biz_owner": "业务负责人甲", "salesperson_raw": "运营甲", "is_transition_dept": False,
            "listing_days": 120, "stock_age_days": 100, "is_broken_zero": True,
            "daily_sales": 0.5, "sales_30d_qty": 15, "overseas_available_qty": 0,
            "public_pool_qty": 0, "overseas_in_transit_qty": 0, "local_overseas_qty": 0,
            "domestic_real_qty": 20, "unit_cost_cny": 10.0, "turnover_days": 40.0,
            "margin_rate": 15.0, "is_accrual": False, "stock_alert": "正常", "special_tag": "",
        },
    ]

    clearance_rows = [
        {
            "month_tag": "2026-12", "dept_name": "合成业务一组", "biz_owner": "业务负责人甲",
            "salesperson_raw": "运营甲", "is_transition_dept": False, "goods_tier": "纯小货",
            "target_value_cny": 10000.0, "consumed_value_cny": 4500.0, "clearance_sales_cny": 5600.0,
            "accrual_sku_count": 12, "accrual_stock_value_cny": 3200.0, "zero_sales_accrual_count": 3,
        }
    ]
    jiti_rows = [
        {
            "biz_date": dt, "sku_count": 100 - idx, "overseas_avail_qty": 1000 - idx * 50,
            "public_pool_qty": 0, "stock_value_cny": 50000.0 - idx * 2000.0,
            "daily_consumed_cny": 2000.0 if idx > 0 else 0.0, "zero_sales_count": 20 - idx,
        }
        for idx, dt in enumerate(dates)
    ]
    listing_rows = [
        {
            "shop_name": "SYN-SH-01", "country": "TH", "platform": "Shopee", "goods_tier": "纯小货",
            "warehouse_type": "海外仓", "dept_name": "合成业务一组", "biz_owner": "业务负责人甲",
            "salesperson_raw": "运营甲(Shopee)", "is_transition_dept": False, "shop_status": "开启",
            "is_3pf": False, "is_vn3pf": False, "open_days": 200, "listing_quota": 1000,
            "total_listings": 300, "effective_listings": 180, "hot_listings": 20, "new_listings_90d": 50,
            "weekly_listing_target": 25, "weekly_listing_actual": 28, "utilization_7d_pct": 85.0,
            "is_zero_order_7d": False,
        },
        {
            "shop_name": "SYN-KEEP-RESOLVED", "country": "TH", "platform": "Shopee", "goods_tier": "纯小货",
            "warehouse_type": "海外仓", "dept_name": "合成外部组", "biz_owner": "外部主管戊",
            "salesperson_raw": "未匹配运营丁(TH)", "is_transition_dept": False, "shop_status": "开启",
            "is_3pf": False, "is_vn3pf": False, "open_days": 120, "listing_quota": 500,
            "total_listings": 100, "effective_listings": 40, "hot_listings": 2, "new_listings_90d": 10,
            "weekly_listing_target": 15, "weekly_listing_actual": 5, "utilization_7d_pct": 40.0,
            "is_zero_order_7d": False,
        },
    ]
    upstream_rows = [
        {
            "source_key": "pg:erp_shipment_sku_daily", "source_code": "F01", "category": "warehouse",
            "source_name": "合成发货数仓", "status": "ready", "critical_for_release": True,
            "schedule_note": "每日 07:36", "row_count_note": "15 行", "detail": "合成校验",
            "last_sync_at": "2026-12-15T08:00:00+08:00",
        },
        {
            "source_key": "pipe:F01", "source_code": "F01", "category": "pipeline",
            "source_name": "F01 发货全量", "status": "ready", "critical_for_release": True,
            "schedule_note": "每日 07:36", "row_count_note": "15 行", "detail": "合成链路",
            "last_sync_at": "2026-12-15T08:05:00+08:00",
        },
    ]

    # 按官方汇总口径（is_transition_dept=False 且 platform != Temu）计算对账快照和基准
    recon_days: dict[str, dict[str, float]] = {}
    benchmarks: dict[str, dict[str, float]] = {}
    for dt in dates:
        official = [
            r for r in ship_rows
            if r["biz_date"] == dt and not r["is_transition_dept"] and r["platform"].lower() != "temu"
        ]
        totals = sum_core_metrics(official)
        benchmarks[dt] = {k: round(v, 2) for k, v in totals.items()}
        snap_day = dict(totals)
        if tamper_snapshot_delta != 0.0 and dt == dates[-1]:
            snap_day["revenue_cny"] = round(snap_day["revenue_cny"] + tamper_snapshot_delta, 6)
        recon_days[dt] = snap_day

    header = {
        "kind": "header",
        "schema_version": SCHEMA_VERSION,
        "extractor_version": "m5.1",
        "extracted_at": "2026-12-15T10:00:00+08:00",
        "params": {"f01_full_months": 4, "sku_days": 35, "loss_days": 30, "jiti_days": 15},
        "manifest": {
            "sources": [
                {"key": "F01", "label": "F01", "latest_file": "syn_f01.xlsx", "date_range": [dates[0], dates[-1]]},
                {"key": "P04", "label": "P04", "latest_file": "syn_p04.jsonl.gz", "date_range": ["2026-12-15"]},
            ],
            "dept_owner_map": {
                "合成业务一组": "业务负责人甲",
                "合成外部组": "外部主管戊",
                "合成过渡组": "过渡主管己",
            },
            "transition_owners": ["过渡主管己"],
            "excluded_platforms": ["temu"],
        },
    }
    tables = {
        "shipment_daily": ship_rows,
        "order_daily": order_rows,
        "sku_daily": sku_daily_rows,
        "finance_monthly": finance_rows,
        "loss_orders": loss_rows,
        "sku_pallet": sku_pallet_rows,
        "clearance_targets": clearance_rows,
        "jiti_trends": jiti_rows,
        "shop_listing": listing_rows,
        "upstream_batches": upstream_rows,
    }

    if truncated:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(dest, "wt", encoding="utf-8") as gz:
            gz.write(json.dumps(header, ensure_ascii=False) + "\n")
            cols = list(TABLE_COLUMNS["jiti_trends"])
            gz.write(json.dumps({"kind": "columns", "table": "jiti_trends", "columns": cols}, ensure_ascii=False) + "\n")
            gz.write(
                json.dumps(
                    {"kind": "rows", "table": "jiti_trends", "rows": [[jiti_rows[0][c] for c in cols]]},
                    ensure_ascii=False,
                )
                + "\n"
            )
            # 故意不写 footer，模拟传输截断
        return dest, benchmarks

    write_bundle(
        dest,
        header,
        tables,
        reconciliation_snapshot={"filter": {"excluded_platforms": ["temu"]}, "days": recon_days},
        chunk_size=2,
    )
    return dest, benchmarks
