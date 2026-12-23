from __future__ import annotations

import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.time_utils import bj_now


# 合成测试夹具生成器（严禁出现任何真实员工姓名、真实订单号或实盘 Excel）
def _write_s1_log_wrapped(target_dir: Path, filename: str, generated_at: str) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "status": "ok", "generated_at": generated_at,
        "data_freshness": {
            "p04_latest_date": "2026-12-10", "p01_latest_date": "2026-12-09", "has_post_weekly_for_small": False,
        },
        "scenario_1_small_clearance": {
            "source_mode": "P04每日7日单销实盘",
            "effective_summary": {
                "sku_count": 120, "succeeded_links": 5400, "failed_links": 12, "avg_price_change_pct": -0.0993,
                "delta_daily_pct": 0.1991, "spot_depleted": 320.0, "spot_depleted_pct": 0.0571,
                "weighted_spot_turnover_t0": 180.4, "weighted_spot_turnover_post": 141.9, "broken_zero_count": 15,
                "break_zero_rate": 0.1477, "inv_value_depleted": 12345.67, "recovered_healthy_rate": 0.2783,
            },
            "control_summary": {
                "sku_count": 5, "succeeded_links": 0, "failed_links": 5, "delta_daily_pct": -0.2221,
                "spot_depleted": 12.0, "spot_depleted_pct": 0.0273, "weighted_spot_turnover_t0": 188.4,
                "weighted_spot_turnover_post": 235.6, "broken_zero_count": 0, "break_zero_rate": None,
                "inv_value_depleted": 210.5, "recovered_healthy_rate": 0.2,
            },
            "by_tier": {
                "T2:清仓1-30天(×0.97)": {
                    "sku_count": 40, "succeeded_links": 1800, "failed_links": 2, "avg_price_change_pct": -0.03,
                    "delta_daily_pct": 0.1251, "spot_depleted_pct": 0.0765, "spot_depleted": 120.0,
                    "weighted_spot_turnover_t0": 64.4, "weighted_spot_turnover_post": 52.8, "broken_zero_count": 3,
                }
            },
        },
        "scenario_2_big_goods": {
            "maturity_label": "T+2天",
            "effective_summary": {
                "sku_count": 42, "succeeded_links": 330, "failed_links": 18, "avg_price_change_pct": -0.0998,
                "b01_pre7_sum_daily": 16.5, "b01_post_sum_daily": 20.1, "b01_delta_daily_pct": 0.2197,
                "break_zero_b01_rate": 0.3318, "stock_depleted_pct": 0.0088, "weighted_turnover_b01_pre7": 311.8,
                "weighted_turnover_b01_post": 253.4,
            },
            "control_summary": {"sku_count": 10, "b01_delta_daily_pct": None},
            "by_site_effective": {
                "泰国(TH)": {
                    "sku_count": 26, "succeeded_links": 210, "failed_links": 12, "b01_pre7_sum_daily": 10.5,
                    "b01_post_sum_daily": 13.1, "b01_delta_daily_pct": 0.2444, "broken_zero_b01_count": 9,
                    "stock_depleted_pct": 0.0096,
                }
            },
            "daily_trajectory": [
                {
                    "date": f"2026-12-0{i}", "phase": "调前基线" if i <= 5 else "调后", "all_active_skus": 20 + i,
                    "all_order_qty": 100.0 + i * 5, "effective_active_skus": 18 + i,
                    "effective_order_qty": 90.0 + i * 4, "sum_inv": 5000.0 - i * 10,
                }
                for i in range(1, 10)
            ],
        },
        "scenario_3_small_profit_raise": {
            "has_post_weekly": False, "sales_source_label": "P04实盘单销 · 毛利率待下期周报回填",
            "effective_summary": {
                "sku_count": 320, "succeeded_links": 6900, "failed_links": 95, "avg_price_change_pct": 0.1208,
                "zt_avg_old_hwc_margin": 0.0192, "zt_avg_new_hwc_margin": 0.08, "sum_daily_t0": 520.0,
                "sum_daily_post": 455.73, "sales_retention_rate": 0.8764, "weighted_margin_t0": 0.031,
                "weighted_margin_post": None, "delta_profit_yuan": None,
            },
            "control_summary": {
                "sku_count": 8, "sales_retention_rate": None, "weighted_margin_post": None,
                "delta_profit_yuan": None,
            },
        },
        "online_workbook": {"workbook_url": "https://alidocs.dingtalk.com/i/nodes/SYNTHETIC_NODE_001"},
    }
    wrapped = (
        "\ufeffDuration: 1m12s\n"
        "Command exited with code 0.\n\n"
        "Command output:\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
        + "\nTrailing log line ignored\n"
    )
    out = target_dir / filename
    out.write_text(wrapped, encoding="utf-8")
    return out


def _write_s2_synthetic(root: Path, generated_at: str) -> Path:
    campaign_dir = root / "big-goods-pricing-request-20261210"
    campaign_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "generated_at": generated_at, "plan_total": 100, "sku_total": 4, "sku_with_success": 3,
        "status_counts": {"调价成功": 95, "调价失败": 3, "调价中": 1, "未入库/拦截": 1},
        "reason_counts": {
            "成功": 95, "Shopee同链接高低价差/5倍限制": 2, "商品参与平台活动锁定": 1, "队列处理中(调价中)": 1, "竹亭未生成任务(3PF未入库/降幅>50%或无变化)": 1,
        },
        "site_stats": {
            "PH": {"total": 60, "调价成功": 56, "调价失败": 2, "调价中": 1, "未入库/拦截": 1},
            "TH": {"total": 40, "调价成功": 39, "调价失败": 1},
        },
    }
    (campaign_dir / "execution_final_receipt_summary_20261212.json").write_text(
        json.dumps(summary, ensure_ascii=False), encoding="utf-8"
    )

    # 写一个更长文件名的同日重跑版，验证优先选最短文件名
    wb_long = openpyxl.Workbook()
    ws_long = wb_long.active
    ws_long.title = "失败与未入库明细(0行)"
    ws_long.append(["店铺名称", "站点", "匹配子SKU", "执行状态"])
    wb_long.save(campaign_dir / "大货20天缺口降价_竹亭最终执行回执明细_活动解除重跑版_20261212.xlsx")
    wb_long.close()

    # 正式合成回执：刻意打乱列顺序 + 金额与降幅用字符串，验证按表头名映射与强转 float
    wb = openpyxl.Workbook()
    ws_exc = wb.active
    ws_exc.title = "失败与未入库明细(5行)"
    long_msg = "ERR:" + "X" * 260
    ws_exc.append(["执行状态", "匹配子SKU", "主SKU", "站点", "国家", "店铺名称", "品名", "主管/运营", "子产品id", "计划前有效售价", "目标新价(L)", "竹亭实盘调前价",
        "竹亭实盘调后价", "实盘降幅%", "结果/失败原因归类", "平台原始返回", "执行时间", "竹亭任务ID"])
    ws_exc.append(["调价失败", "SYN-SKU-101", "SYN-MAIN-1", "PH", "菲律宾", "SYN-SHOP-PH1", "合成测试台灯A", "测试主管甲/测试运营甲(XH)",
        "100000101", "255.5", "179", "255.5", "179", "-0.2994", "Shopee同链接高低价差/5倍限制", long_msg, "2026-12-12 14:00:07",
        "TASK-001"])
    ws_exc.append(["调价失败", "SYN-SKU-101", "SYN-MAIN-1", "PH", "菲律宾", "SYN-SHOP-PH2", "合成测试台灯A", "测试主管甲/测试运营甲(XH)",
        "100000102", "255.5", "179", "255.5", "179", "-0.2994", "Shopee同链接高低价差/5倍限制", "5x ratio error",
        "2026-12-12 14:00:08", "TASK-002"])
    ws_exc.append(["未入库/拦截", "SYN-SKU-202", "SYN-MAIN-2", "PH", "菲律宾", "SYN-SHOP-PH3", "合成测试风扇B", "测试主管乙/测试运营乙(Shopee)",
        "100000201", "400", "150", "400", "150", "-0.625", "竹亭未生成任务(3PF未入库/降幅>50%或无变化)", "drop > 50%",
        "2026-12-12 14:01:00", "TASK-003"])
    ws_exc.append(["调价中", "SYN-SKU-101", "SYN-MAIN-1", "PH", "菲律宾", "SYN-SHOP-PH1", "合成测试台灯A", "测试主管甲/测试运营甲(XH)",
        "100000103", "255.5", "179", "255.5", "179", "-0.2994", "队列处理中(调价中)", "queued", "2026-12-12 14:02:00", "TASK-004"])
    ws_exc.append(["调价失败", "SYN-SKU-999", "SYN-MAIN-9", "TH", "泰国", "SYN-SHOP-TH9", "合成测试未匹配品C", "未知主管/神秘未匹配人(SZ)",
        "100000999", "199", "149", "199", "149", "-0.2513", "商品参与平台活动锁定", "promo locked", "2026-12-12 14:03:00",
        "TASK-005"])

    ws_sku = wb.create_sheet("按SKU执行汇总(3款)")
    ws_sku.append(["匹配子SKU", "国家", "站点", "品名", "主管/运营", "目标新价(L)", "计划链接数", "成功数", "失败数", "未入库/50%拦截", "队列中"])
    ws_sku.append(["SYN-SKU-101", "菲律宾", "PH", "合成测试台灯A", "测试主管甲/测试运营甲(XH)", "179", "30", "27", "2", "0", "1"])
    ws_sku.append(["SYN-SKU-202", "菲律宾", "PH", "合成测试风扇B", "测试主管乙/测试运营乙(Shopee)", "150", "20", "19", "0", "1", "0"])
    ws_sku.append(["SYN-SKU-999", "泰国", "TH", "合成测试未匹配品C", "未知主管/神秘未匹配人(SZ)", "149", "10", "9", "1", "0", "0"])

    xlsx_path = campaign_dir / "大货20天缺口降价_竹亭最终执行回执明细_20261212.xlsx"
    wb.save(xlsx_path)
    wb.close()
    return xlsx_path


def _write_s3_shift(
    shift_dir: Path,
    run_day: str,
    shift_key: str,
    total_orders: int,
    generated_at: str,
    loss_a: str = "-246.75",
    loss_b: str = "-380.50",
) -> None:
    shift_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "runDay": run_day, "shift": shift_key, "apply": True, "generated_at": generated_at,
        "totalOrders": total_orders,
        "zhutingSummary": {
            "candidates": 30, "lt3pct": 10, "ge3pctAlreadyOk": 18, "submittedPairs": 8, "rejectedMarkdownTasks": 1,
            "outcomes": {"SUCCESS": 22, "FAILED": 6, "PENDING": 2},
        },
        "opsSummary": {
            "plannedRows": 10, "submittedRows": 4, "succeededRows": 8,
            "failedOrderIds": ["SYN-ORD-F1", "SYN-ORD-F2"],
            "failedReasonsByOrder": {"SYN-ORD-F1": "可用数量不足", "SYN-ORD-F2": "可用数量不足"},
            "skippedAlreadyTransferred": ["SYN-ORD-S1", "SYN-ORD-S2", "SYN-ORD-S3"],
        },
        "erpSummary": {
            "集团一部": {
                "executedUnblock": 0, "executedDirect": 0, "executedOverseasLoss": 12,
                "executedOverseasAutoAlloc": 0,
            },
            "集团八部": {
                "executedUnblock": 0, "executedDirect": 0, "executedOverseasLoss": 3,
                "executedOverseasAutoAlloc": 0,
            },
        },
        "handoffManifest": {
            "voidCandidateCount": 3, "voidShopCount": 3, "exceptionOrderCount": 3, "s7DirectUploadRowCount": 5,
        },
    }
    (shift_dir / "shift_run_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    # 01 表：重度亏损待主管确认标作废表
    wb1 = openpyxl.Workbook()
    ws1_sum = wb1.active
    ws1_sum.title = "按店铺集中度汇总(主管决策)"
    ws1_sum.append(["集团", "店铺", "店铺负责人", "待决策重亏单数", "其中禁发单数", "直发单数", "海外仓单数", "合计预估亏损_CNY", "单均亏损_CNY", "决策与一键操作说明"])
    ws1_sum.append(["集团一部", "SYN-SHOP-A", "测试运营甲(Shopee)", 2, 2, 0, 2, loss_a, "-123.38", "确认作废说明A"])
    ws1_sum.append(["集团一部", "SYN-SHOP-B", "测试运营乙(XH)", 5, 1, 0, 5, loss_b, "-76.10", "确认作废说明B"])
    ws1_sum.append(["集团一部", "SYN-SHOP-U", "神秘未匹配人(Shopee)", 1, 1, 0, 1, "-50.00", "-50.00", "未匹配店铺说明"])

    ws1_paste = wb1.create_sheet("确认作废_ERP一键粘贴列")
    ws1_paste.append(["订单编号(A2起整列复制粘入批改作废)", "集团", "店铺", "店铺负责人", "销售员", "履约类型", "实体海外仓", "禁止发货", "修正一次毛利_CNY", "原自定义状态",
        "ERP搜索框逗号拼接串(仅首行)"])
    ws1_paste.append(["SYN-ORD-0001", "集团一部", "SYN-SHOP-A", "测试运营甲(Shopee)", "测试运营甲(Shopee)", "海外仓", "菲律宾海外仓", "是",
        "-33.996", "待处理亏损订单-销售处理", "SYN-ORD-0001,SYN-ORD-0002,SYN-ORD-0003"])
    ws1_paste.append(["SYN-ORD-0002", "集团一部", "SYN-SHOP-B", "测试运营乙(XH)", "测试运营乙(XH)", "海外仓", "菲律宾海外仓", "否", "-45.12",
        "待处理亏损订单-销售处理", None])
    ws1_paste.append(["SYN-ORD-0003", "集团一部", "SYN-SHOP-U", "神秘未匹配人(Shopee)", "神秘未匹配人(Shopee)", "海外仓", "泰国海外仓", "是",
        "-50.00", "待处理亏损订单-销售处理", None])
    wb1.save(shift_dir / f"01_重度亏损待主管确认标作废表_{run_day}.xlsx")
    wb1.close()

    # 02 表：异常需人工跟进与跨部调拨表
    wb2 = openpyxl.Workbook()
    ws2_sum = wb2.active
    ws2_sum.title = "按负责人汇总"
    ws2_sum.append(["集团", "通知对象(店铺负责人/销售员)", "问题类型", "待处理单数", "怎么处理"])
    ws2_sum.append(["集团一部", "测试运营甲(Shopee)", "活动锁价改不了价", 2, "去平台改活动价"])
    ws2_sum.append(["集团一部", "测试运营乙(XH)", "OPS账面有货但ERP仍标缺货", 4, "核查OPS库存并人工调拨"])
    ws2_sum.append(["集团一部", "神秘未匹配人(SZ)", "跨部协调调拨", 1, "找调出方确认后直传OPS"])

    ws2_det = wb2.create_sheet("异常订单明细")
    ws2_det.append(["通知对象", "集团", "订单号", "所属平台", "店铺", "店铺负责人", "销售员", "国家", "履约类型", "实体海外仓", "修正一次毛利_CNY", "AI判断类型",
        "备注说明", "问题类型(大白话)", "怎么处理(傻瓜步骤)"])
    ws2_det.append(["测试运营甲(Shopee)", "集团一部", "SYN-EXC-001", "Shopee", "SYN-SHOP-A", "测试运营甲(Shopee)", "测试运营甲(Shopee)",
        "菲律宾", "海外仓", "菲律宾海外仓", "-12.34", "L4_提价失败", "活动锁价", "活动锁价改不了价", "去平台改活动价"])
    ws2_det.append(["测试运营乙(XH)", "集团一部", "SYN-EXC-002", "Shopee", "SYN-SHOP-B", "测试运营乙(XH)", "测试运营乙(XH)", "菲律宾", "海外仓",
        "菲律宾海外仓", "-5.67", "L5_库存异常", "OPS锁库", "OPS账面有货但ERP仍标缺货", "核查OPS库存并人工调拨"])
    ws2_det.append(["神秘未匹配人(SZ)", "集团一部", "SYN-EXC-003", "Shopee", "SYN-SHOP-U", "神秘未匹配人(SZ)", "神秘未匹配人(SZ)", "泰国", "海外仓",
        "泰国海外仓", "3.61", "L6_跨部调拨", "他部有货", "跨部协调调拨", "找调出方确认后直传OPS"])
    wb2.save(shift_dir / f"02_异常需人工跟进与跨部调拨表_{run_day}.xlsx")
    wb2.close()

    # 03 表：本班自动执行回执总览
    wb3 = openpyxl.Workbook()
    ws3_ov = wb3.active
    ws3_ov.title = "本班执行总览"
    ws3_ov.append(["模块", "指标", "数值", "说明"])
    ws3_ov.append(["班次信息", "业务日期与班次", f"{run_day} {shift_dir.name}", "合成测试"])

    ws3_zt = wb3.create_sheet("竹亭3%提价回执")
    ws3_zt.append(["集团", "竹亭工号", "履约类型", "店铺", "本地子SKU", "触发订单数", "提价前在线利润率", "在线预检分类", "策略编号", "价格变动", "回执状态", "结果说明"])
    ws3_zt.append(["集团一部", "SYN-ZT-1", "海外仓", "SYN-SHOP-A", "SYN-SKU-101", 2, "3.0%", "GE_3PCT_SKIP", "-", "保持现价", "SUCCESS", "已达标放行"])
    ws3_zt.append(["集团一部", "SYN-ZT-1", "海外仓", "SYN-SHOP-B", "SYN-SKU-202", 1, "-4.5%", "LT_3PCT_RAISE", "P1", "100->112", "FAILED", "活动锁价"])

    ws3_ops = wb3.create_sheet("OPS同仓自动调拨明细")
    ws3_ops.append(["*子SKU(必填)", "*减销售员(必填)", "*减海外仓(必填)", "*减海外仓库存(必填)", "*加销售员(必填)", "*加海外仓(必填)", "备注"])
    ws3_ops.append(["SYN-SKU-101", "测试运营乙(XH)", "菲律宾海外仓", 2, "测试运营甲(Shopee)", "菲律宾海外仓", "同仓自动调拨"])
    ws3_ops.append(["SYN-SKU-999", "神秘未匹配人(SZ)", "泰国海外仓", 1, "测试运营乙(XH)", "泰国海外仓", "同仓自动调拨"])

    ws3_erp = wb3.create_sheet("ERP自动解禁与转物流明细")
    ws3_erp.append(["集团", "订单号", "店铺", "履约类型", "是否同步解禁", "写入目标状态"])
    ws3_erp.append(["集团一部", "SYN-ERP-001", "SYN-SHOP-A", "海外仓", "否", "海外仓亏损订单已处理--物流部"])
    ws3_erp.append(["集团一部", "SYN-ERP-002", "SYN-SHOP-B", "海外仓", "是", "海外仓亏损订单已处理--物流部"])

    wb3.save(shift_dir / f"03_本班自动执行回执总览_{run_day}.xlsx")
    wb3.close()


# 测试夹具：独立 TestClient + 合成三层账号（测试结束后自动清理，不污染其他用例）
@pytest.fixture(scope="module")
def snap_ctx(tmp_path_factory):
    if "app.database" not in sys.modules:
        db_path = tmp_path_factory.mktemp("wb_real_snap") / "test_real_snap.db"
        os.environ["DATABASE_URL"] = f"sqlite:///{Path(db_path).as_posix()}"
        os.environ["DINGTALK_DRY_RUN"] = "true"
        os.environ["DEV_QUICK_LOGIN"] = "true"

    from app import main
    from app.database import SessionLocal
    from app.models import AuditEvent, User, WorkBatch, WorkItem
    from app.security import hash_password

    with TestClient(main.app) as client:
        created_user_ids: list[int] = []
        created_batch_ids: list[int] = []

        with SessionLocal() as db:
            pwd_hash = hash_password("TestPass123")

            def account(suffix, name, role, **kwargs):
                user = User(login_name="syn_test_" + suffix, display_name=name, role=role,
                            employment_status="active", password_hash=pwd_hash, **kwargs)
                db.add(user)
                return user

            admin = account("admin", "测试管理员", "admin", is_admin=True)
            mgr = account("mgr", "测试经理甲", "manager", is_admin=False)
            sup_a = account("sup_a", "测试主管甲", "supervisor")
            sup_b = account("sup_b", "测试主管乙", "supervisor")
            db.flush()
            op_a = account("op_a", "测试运营甲", "operator", supervisor_id=sup_a.id)
            op_b = account("op_b", "测试运营乙", "operator", supervisor_id=sup_b.id)
            db.flush()
            users = dict(admin=admin, mgr=mgr, sup_a=sup_a, sup_b=sup_b, op_a=op_a, op_b=op_b)
            created_user_ids.extend(u.id for u in users.values())

            # 构造合成在途待办（验证 snap:<ref_key> 回查，同时验证已关闭待办不回填）
            batch = WorkBatch(
                module_type="dashboard_dispatch", title="合成快照测试批次", batch_date="2026-12-12", status="executing",
                created_by=mgr.id,
            )
            db.add(batch)
            db.flush()
            created_batch_ids.append(batch.id)

            wi_bg_open = WorkItem(
                batch_id=batch.id, source_category="reprice_failed", business_key="snap:bg:20261212:SYN-SKU-101:PH",
                sku="SYN-SKU-101", country="PH", title="SYN-SKU-101 调价失败处理", assignee_id=op_a.id,
                original_assignee_name=op_a.display_name, supervisor_id=sup_a.id, status="pending",
            )
            wi_bg_closed = WorkItem(
                batch_id=batch.id, source_category="reprice_failed", business_key="snap:bg:20261212:SYN-SKU-202:PH",
                sku="SYN-SKU-202", country="PH", title="SYN-SKU-202 已闭环", assignee_id=op_b.id,
                original_assignee_name=op_b.display_name, supervisor_id=sup_b.id, status="verified",
            )
            wi_unshipped_void = WorkItem(
                batch_id=batch.id, source_category="unshipped_loss",
                business_key="snap:unshipped:void:2026-12-12:SYN-SHOP-A", shop_name="SYN-SHOP-A",
                title="SYN-SHOP-A 重亏作废确认", assignee_id=sup_a.id, original_assignee_name=sup_a.display_name,
                supervisor_id=mgr.id, status="in_progress",
            )
            wi_unshipped_exc = WorkItem(
                batch_id=batch.id, source_category="unshipped_loss",
                business_key="snap:unshipped:exc:2026-12-12:测试运营甲:活动锁价改不了价", shop_name="SYN-SHOP-A",
                title="测试运营甲 活动锁价跟进", assignee_id=op_a.id, original_assignee_name=op_a.display_name,
                supervisor_id=sup_a.id, status="pending",
            )
            db.add_all([wi_bg_open, wi_bg_closed, wi_unshipped_void, wi_unshipped_exc])
            db.commit()

            ctx = {
                "client": client,
                "users": {key: user.id for key, user in users.items()},
                "work_items": {
                    "bg_open": wi_bg_open.id, "bg_closed": wi_bg_closed.id, "unshipped_void": wi_unshipped_void.id,
                    "unshipped_exc": wi_unshipped_exc.id,
                },
            }

        yield ctx

        # 清理合成记录，避免影响同进程内其他测试模块
        with SessionLocal() as db:
            db.execute(delete(AuditEvent).where(AuditEvent.action == "real_snapshot_refresh"))
            if created_batch_ids:
                db.execute(delete(WorkItem).where(WorkItem.batch_id.in_(created_batch_ids)))
                db.execute(delete(WorkBatch).where(WorkBatch.id.in_(created_batch_ids)))
            if created_user_ids:
                db.execute(delete(User).where(User.id.in_(created_user_ids)))
            db.commit()


def _switch(client: TestClient, user_id: int) -> dict:
    r = client.post("/api/auth/dev-switch", json={"user_id": user_id})
    assert r.status_code == 200
    return r.json()["user"]


def _configure_env(monkeypatch, s1_dir: Path, s2_root: Path, s3_root: Path, cache_dir: Path, enabled: bool = True) -> None:
    from app.services.real_data_ingestor import clear_memory_cache

    monkeypatch.setenv("REAL_SNAPSHOT_ENABLED", "true" if enabled else "false")
    monkeypatch.setenv("REPRICE_TRACKING_DIR", str(s1_dir))
    monkeypatch.setenv("BIG_GOODS_EXEC_ROOT", str(s2_root))
    monkeypatch.setenv("UNSHIPPED_DELIVERY_ROOT", str(s3_root))
    monkeypatch.setenv("REAL_SNAPSHOT_CACHE_DIR", str(cache_dir))
    monkeypatch.setenv("REAL_SNAPSHOT_RECHECK_SECONDS", "0")
    monkeypatch.setenv("UNSHIPPED_KEEP_SHIFTS", "14")
    clear_memory_cache()


def _get(client: TestClient, url: str):
    response = client.get(url)
    assert response.status_code == 200
    return response.json()


# 1. S1 日志包裹 JSON、比率转百分数、null 保留、S2 表头映射与规则速查
def test_repricing_tracking_s1_log_wrapped_and_s2_parsing(snap_ctx, tmp_path, monkeypatch):
    client: TestClient = snap_ctx["client"]
    now_iso = (bj_now() - timedelta(hours=2)).replace(microsecond=0).isoformat()

    s1_dir, s2_root, s3_root = tmp_path / "s1", tmp_path / "s2", tmp_path / "s3"
    cache_dir = tmp_path / "cache"

    # 放两份 S1 文件：20261209 旧件 + 20261210 日志包裹件 + 同日更长重跑件
    _write_s1_log_wrapped(s1_dir, "effect_tracking_deploy_receipt_20261209.json", now_iso)
    _write_s1_log_wrapped(s1_dir, "effect_tracking_deploy_receipt_20261210.json", now_iso)
    _write_s1_log_wrapped(s1_dir, "effect_tracking_deploy_receipt_rerun_20261210.json", now_iso)
    _write_s2_synthetic(s2_root, now_iso)

    _configure_env(monkeypatch, s1_dir, s2_root, s3_root, cache_dir)
    _switch(client, snap_ctx["users"]["mgr"])

    data = _get(client, "/api/pallet/repricing-tracking")

    # S1：选到 20261210 最短文件名，且普通接口严禁暴露 file_path
    s1_src = data["sources"]["reprice_tracking"]
    assert s1_src["status"] == "fresh"
    assert s1_src["file_name"] == "effect_tracking_deploy_receipt_20261210.json"
    assert "file_path" not in s1_src
    assert data["workbook_url"].endswith("SYNTHETIC_NODE_001")

    sc_map = {s["key"]: s for s in data["scenarios"]}
    assert set(sc_map.keys()) == {"small_clearance", "big_goods_zero_sales", "small_profit_raise"}

    # 比率转百分数（×100 保留 2 位）
    sc1 = sc_map["small_clearance"]
    assert sc1["sku_count"] == 120
    assert sc1["avg_price_change_pct"] == -9.93
    assert sc1["headline"]["effective_pct"] == 19.91
    assert sc1["headline"]["control_pct"] == -22.21
    assert len(sc1["tiers"]) == 1

    # 场景 2 含 9 日轨迹 & control_pct 为 None 不伪造 0
    sc2 = sc_map["big_goods_zero_sales"]
    assert sc2["headline"]["effective_pct"] == 21.97
    assert sc2["headline"]["control_pct"] is None
    assert len(sc2["trajectory"]) == 9

    # 场景 3 利润字段 null 保留，不转为 0
    sc3 = sc_map["small_profit_raise"]
    assert sc3["headline"]["effective_pct"] == 87.64
    assert "delta_profit_yuan" in sc3["pending_fields"]
    assert "weighted_margin_post" in sc3["pending_fields"]
    m3 = {m["key"]: m for m in sc3["metrics"]}
    assert m3["margin_new_pct"]["effective"] == 8.0
    assert m3["weighted_margin_post_pct"]["effective"] is None
    assert m3["delta_profit_cny"]["effective"] is None

    # S2：选中最短文件名（跳过 _活动解除重跑版），状态漏斗与建议正确
    s2_src = data["sources"]["big_goods_exec"]
    assert s2_src["status"] == "fresh"
    assert s2_src["file_name"] == "大货20天缺口降价_竹亭最终执行回执明细_20261212.xlsx"
    assert "file_path" not in s2_src

    bg = data["big_goods_exec"]
    assert bg["plan_total"] == 100
    assert bg["sku_total"] == 4
    assert bg["status_counts"] == {"success": 95, "failed": 3, "pending": 1, "not_entered": 1}
    assert len(bg["site_stats"]) == 2
    assert bg["reasons"][0]["reason"] == "Shopee同链接高低价差/5倍限制"
    assert "5 倍" in bg["reasons"][0]["suggestion"]

    # 缓存文件已原子落盘
    assert (cache_dir / "reprice_tracking.json").is_file()
    assert (cache_dir / "big_goods_exec.json").is_file()

    # 规则速查接口
    rules = _get(client, "/api/pallet/repricing-rules")
    sec_keys = {s["key"] for s in rules["sections"]}
    assert {
        "small_clearance_ladder", "big_goods_zero_sales", "small_profit_raise", "big_goods_20d_gap",
        "unshipped_3pct_raise", "loss_exempt_policy", "monthly_provision",
    }.issubset(sec_keys)


# 2. S2 异常明细：权限裁剪、表头映射强转、snap:<ref_key> 回查、聚合/行级视图
def test_repricing_exceptions_scope_and_dispatch_lookup(snap_ctx, tmp_path, monkeypatch):
    client: TestClient = snap_ctx["client"]
    now_iso = (bj_now() - timedelta(hours=1)).replace(microsecond=0).isoformat()

    s1_dir, s2_root, s3_root = tmp_path / "s1", tmp_path / "s2", tmp_path / "s3"
    cache_dir = tmp_path / "cache"
    _write_s2_synthetic(s2_root, now_iso)
    _configure_env(monkeypatch, s1_dir, s2_root, s3_root, cache_dir)

    # 管理层：默认 status=open（failed + not_entered），可见全部 3 个 SKU（含未匹配 SYN-SKU-999）
    _switch(client, snap_ctx["users"]["mgr"])
    d_mgr = _get(client, "/api/pallet/repricing-tracking/exceptions?status=open&group_by=sku")
    assert d_mgr["total"] == 3
    by_sku = {it["sku"]: it for it in d_mgr["items"]}

    # 括号后缀剥离 + 认人 + snap:<ref_key> 回查（open 回填 ID，verified 不回填）
    sku101 = by_sku["SYN-SKU-101"]
    assert sku101["supervisor_name"] == "测试主管甲"
    assert sku101["operator_name"] == "测试运营甲"
    assert sku101["owner_match"] == "matched"
    assert sku101["owner_user_id"] == snap_ctx["users"]["op_a"]
    assert sku101["plan_links"] == 30
    assert sku101["failed_links"] == 2
    assert sku101["target_price"] == 179.0
    assert sku101["dispatched_item_id"] == snap_ctx["work_items"]["bg_open"]

    sku202 = by_sku["SYN-SKU-202"]
    assert sku202["not_entered_links"] == 1
    assert sku202["dispatched_item_id"] is None  # verified 状态不回填

    sku999 = by_sku["SYN-SKU-999"]
    assert sku999["owner_match"] == "unmatched"
    assert sku999["owner_user_id"] is None

    # 行级视图：验证字符串转浮点 + platform_message 截断 ≤ 200 字
    rows = _get(client, "/api/pallet/repricing-tracking/exceptions?status=failed&group_by=row&site=PH")["items"]
    assert len(rows) == 2
    assert rows[0]["price_before"] == 255.5
    assert rows[0]["target_price"] == 179.0
    assert rows[0]["change_pct"] == -29.94
    assert len(rows[0]["platform_message"]) <= 200

    # status=pending 筛选
    r_pend = _get(client, "/api/pallet/repricing-tracking/exceptions?status=pending&group_by=row")
    assert r_pend["total"] == 1
    assert r_pend["items"][0]["status"] == "pending"

    # 主管甲：仅看下属（测试运营甲），不可见运营乙与未匹配行
    _switch(client, snap_ctx["users"]["sup_a"])
    r_sup = _get(client, "/api/pallet/repricing-tracking/exceptions?status=open&group_by=sku")
    assert [it["sku"] for it in r_sup["items"]] == ["SYN-SKU-101"]

    # 运营甲：仅看本人行，不可见他人及未匹配行
    _switch(client, snap_ctx["users"]["op_a"])
    r_op = _get(client, "/api/pallet/repricing-tracking/exceptions?status=open&group_by=sku")
    assert [it["sku"] for it in r_op["items"]] == ["SYN-SKU-101"]


# 3. S3 未发货多班次发现、忽略无 manifest 目录、字符串金额、跨班次去重与权限裁剪
def test_unshipped_automation_shifts_money_scope_and_orders(snap_ctx, tmp_path, monkeypatch):
    client: TestClient = snap_ctx["client"]
    t_noon = (bj_now() - timedelta(hours=4)).replace(microsecond=0).isoformat()
    t_eve = (bj_now() - timedelta(hours=1)).replace(microsecond=0).isoformat()

    s1_dir, s2_root, s3_root = tmp_path / "s1", tmp_path / "s2", tmp_path / "s3"
    cache_dir = tmp_path / "cache"

    day_dir = s3_root / "未发货交付包_2026-12-12"
    _write_s3_shift(day_dir / "午间补跑14点", "2026-12-12", "morning_catchup_1400", 1800, t_noon)
    _write_s3_shift(day_dir / "晚班17点", "2026-12-12", "evening", 2269, t_eve)

    # 故意创建无 manifest 的附件目录，验证自动忽略不报错
    ignored_dir = day_dir / "主管群正式发送附件"
    ignored_dir.mkdir(parents=True, exist_ok=True)
    (ignored_dir / "readme.txt").write_text("no manifest here", encoding="utf-8")

    # 确保晚班 mtime 晚于午班
    noon_ts = (bj_now() - timedelta(hours=4)).timestamp()
    eve_ts = (bj_now() - timedelta(hours=1)).timestamp()
    os.utime(day_dir / "午间补跑14点" / "shift_run_manifest.json", (noon_ts, noon_ts))
    os.utime(day_dir / "午间补跑14点", (noon_ts, noon_ts))
    os.utime(day_dir / "晚班17点" / "shift_run_manifest.json", (eve_ts, eve_ts))
    os.utime(day_dir / "晚班17点", (eve_ts, eve_ts))

    _configure_env(monkeypatch, s1_dir, s2_root, s3_root, cache_dir)
    _switch(client, snap_ctx["users"]["mgr"])

    d = _get(client, "/api/losses/unshipped-automation")

    assert d["source"]["status"] == "fresh"
    assert "file_path" not in d["source"]
    assert len(d["shift_options"]) == 2
    assert d["shift_options"][0]["shift_key"] == "evening"
    assert d["shift_options"][0]["shift_label"] == "晚班17点"

    cur = d["current"]
    assert cur["total_orders"] == 2269
    routes = {rt["key"]: rt for rt in cur["routes"]}
    assert routes["zhuting_raise"]["stats"]["success"] == 22
    assert routes["ops_transfer"]["failed_reasons"] == {"可用数量不足": 2}
    assert routes["erp_release"]["stats"]["executed_total"] == 15
    assert routes["manual_handoff"]["stats"]["cross_dept_transfer_rows"] == 5

    # void_shops 按 est_loss_cny 升序（最亏在前），字符串金额正确转为 float，decider_name 正确推断主管
    vshops = cur["void_shops"]
    assert [v["shop_name"] for v in vshops] == ["SYN-SHOP-B", "SYN-SHOP-A", "SYN-SHOP-U"]
    assert vshops[0]["est_loss_cny"] == -380.5
    assert vshops[1]["est_loss_cny"] == -246.75
    assert vshops[1]["decider_name"] == "测试主管甲"
    assert vshops[1]["dispatched_item_id"] == snap_ctx["work_items"]["unshipped_void"]

    # exception_owners 回查 dispatched_item_id
    eowners = {e["owner_name"]: e for e in cur["exception_owners"]}
    assert eowners["测试运营甲"]["dispatched_item_id"] == snap_ctx["work_items"]["unshipped_exc"]

    # 切到同日午班：跨班次去重键不含班次，因此依然回填同一个 dispatched_item_id
    noon_cur = _get(client, "/api/losses/unshipped-automation?run_day=2026-12-12&shift=morning_catchup_1400")["current"]
    assert noon_cur["shift_label"] == "午间补跑14点"
    noon_shop_a = next(v for v in noon_cur["void_shops"] if v["shop_name"] == "SYN-SHOP-A")
    assert noon_shop_a["dispatched_item_id"] == snap_ctx["work_items"]["unshipped_void"]

    # 校验缓存文件按 unshipped/<run_day>_<shift_key>.json 落盘
    assert (cache_dir / "unshipped" / "2026-12-12_evening.json").is_file()
    assert (cache_dir / "unshipped" / "2026-12-12_morning_catchup_1400.json").is_file()

    # 5 种明细分页接口 + erp_search_string + raw_labels
    vd = _get(client, "/api/losses/unshipped-automation/orders?kind=void")
    assert vd["total"] == 3
    assert vd["erp_search_string"] == "SYN-ORD-0001,SYN-ORD-0002,SYN-ORD-0003"
    assert vd["items"][0]["gross_profit_cny"] == -34.0
    assert "order_id" in vd["raw_labels"]

    for k in ("exception", "zhuting", "ops", "erp"):
        rk = _get(client, f"/api/losses/unshipped-automation/orders?kind={k}")
        assert rk["total"] >= 2
        assert len(rk["columns"]) >= 4

    # 切一线运营甲：只看本人店铺与订单，且 erp_search_string 不泄露他人订单号
    _switch(client, snap_ctx["users"]["op_a"])
    op_cur = _get(client, "/api/losses/unshipped-automation")["current"]
    assert [v["shop_name"] for v in op_cur["void_shops"]] == ["SYN-SHOP-A"]
    assert [e["owner_name"] for e in op_cur["exception_owners"]] == ["测试运营甲"]

    r_op_void = _get(client, "/api/losses/unshipped-automation/orders?kind=void")
    assert r_op_void["total"] == 1
    assert r_op_void["erp_search_string"] == "SYN-ORD-0001"

    r_op_exc = _get(client, "/api/losses/unshipped-automation/orders?kind=exception")
    assert [x["order_id"] for x in r_op_exc["items"]] == ["SYN-EXC-001"]


# 4. 降级矩阵（目录缺失有缓存→stale / 无缓存→missing / 损坏→error / 绝不 500）
def test_degradation_matrix_and_admin_sentinel_refresh(snap_ctx, tmp_path, monkeypatch):
    client: TestClient = snap_ctx["client"]
    now_iso = (bj_now() - timedelta(hours=1)).replace(microsecond=0).isoformat()

    s1_dir = tmp_path / "s1_live"
    s2_root = tmp_path / "s2_live"
    s3_root = tmp_path / "s3_live"
    cache_dir = tmp_path / "cache_deg"

    _write_s1_log_wrapped(s1_dir, "effect_tracking_deploy_receipt_20261210.json", now_iso)
    _write_s2_synthetic(s2_root, now_iso)
    _write_s3_shift(s3_root / "未发货交付包_2026-12-12" / "晚班17点", "2026-12-12", "evening", 500, now_iso)

    _configure_env(monkeypatch, s1_dir, s2_root, s3_root, cache_dir)
    _switch(client, snap_ctx["users"]["mgr"])

    # 先预热写入本地缓存
    assert client.get("/api/pallet/repricing-tracking").status_code == 200
    assert client.get("/api/losses/unshipped-automation").status_code == 200

    # 系统管理员可见实际路径，经理只看健康信息。
    manager_snaps = _get(client, "/api/admin/sync-health")["automation_snapshots"]
    assert len(manager_snaps) == 3 and all(s["file_path"] == "" for s in manager_snaps)
    _switch(client, snap_ctx["users"]["admin"])
    sh = _get(client, "/api/admin/sync-health")
    snaps = {x["key"]: x for x in sh["automation_snapshots"]}
    assert set(snaps.keys()) == {"reprice_tracking", "big_goods_exec", "unshipped_automation"}
    assert snaps["reprice_tracking"]["status"] == "fresh"
    assert snaps["reprice_tracking"]["env_var"] == "REPRICE_TRACKING_DIR"
    assert snaps["reprice_tracking"]["file_path"]
    assert snaps["big_goods_exec"]["row_counts"]["exception_rows"] == 5

    # 管理员手动强制刷新 + 审计留痕
    ref = client.post("/api/admin/real-snapshots/refresh")
    assert ref.status_code == 200
    assert ref.json()["ok"] is True
    assert len(ref.json()["results"]) == 3
    audit = client.get("/api/admin/audit?limit=10").json()["items"]
    assert any(a["action"] == "real_snapshot_refresh" for a in audit)

    # 主管和运营调用哨兵和刷新必须 403
    _switch(client, snap_ctx["users"]["sup_a"])
    assert client.get("/api/admin/sync-health").status_code == 403
    assert client.post("/api/admin/real-snapshots/refresh").status_code == 403
    _switch(client, snap_ctx["users"]["op_a"])
    assert client.post("/api/admin/real-snapshots/refresh").status_code == 403

    # 切回管理层：把三源目录指向不存在的路径，但保留 cache_dir → 全部降级为 stale 并仍返回缓存数据
    _switch(client, snap_ctx["users"]["mgr"])
    missing_root = tmp_path / "does_not_exist"
    _configure_env(monkeypatch, missing_root / "s1", missing_root / "s2", missing_root / "s3", cache_dir)

    r_stale_rep = _get(client, "/api/pallet/repricing-tracking")
    assert r_stale_rep["sources"]["reprice_tracking"]["status"] == "stale"
    assert r_stale_rep["sources"]["big_goods_exec"]["status"] == "stale"
    assert len(r_stale_rep["scenarios"]) == 3
    assert r_stale_rep["big_goods_exec"]["plan_total"] == 100

    r_stale_un = _get(client, "/api/losses/unshipped-automation")
    assert r_stale_un["source"]["status"] == "stale"
    assert r_stale_un["current"]["total_orders"] == 500

    # 目录缺失且无缓存 → 全部返回 200 + status=missing + 空结构（数组 []，数值 null）
    empty_cache = tmp_path / "cache_empty"
    _configure_env(monkeypatch, missing_root / "s1", missing_root / "s2", missing_root / "s3", empty_cache)

    r_miss_rep = _get(client, "/api/pallet/repricing-tracking")
    assert r_miss_rep["sources"]["reprice_tracking"]["status"] == "missing"
    assert r_miss_rep["sources"]["big_goods_exec"]["status"] == "missing"
    assert r_miss_rep["scenarios"] == []
    assert r_miss_rep["big_goods_exec"]["plan_total"] is None

    r_miss_un = _get(client, "/api/losses/unshipped-automation")
    assert r_miss_un["source"]["status"] == "missing"
    assert r_miss_un["shift_options"] == []
    assert r_miss_un["current"] is None

    # 文件损坏且无缓存 → 200 + status=error（绝不 500）
    bad_s1 = tmp_path / "bad_s1"
    bad_s1.mkdir(parents=True, exist_ok=True)
    (bad_s1 / "effect_tracking_deploy_receipt_20261214.json").write_text("NOT JSON AT ALL", encoding="utf-8")
    _configure_env(monkeypatch, bad_s1, missing_root / "s2", missing_root / "s3", tmp_path / "cache_err")

    r_err = _get(client, "/api/pallet/repricing-tracking")
    assert r_err["sources"]["reprice_tracking"]["status"] == "error"
    assert r_err["scenarios"] == []
    # S-1: 非管理员/普通接口错误消息绝不泄露服务器路径
    err_msg = r_err["sources"]["reprice_tracking"]["message"]
    assert str(tmp_path) not in err_msg
    assert ":/" not in err_msg and ":\\" not in err_msg

    # 过期阈值校验：S1 超过 192h 自动标 stale
    old_s1 = tmp_path / "old_s1"
    old_iso = (bj_now() - timedelta(hours=220)).replace(microsecond=0).isoformat()
    _write_s1_log_wrapped(old_s1, "effect_tracking_deploy_receipt_20261201.json", old_iso)
    _configure_env(monkeypatch, old_s1, missing_root / "s2", missing_root / "s3", tmp_path / "cache_old")
    r_old = _get(client, "/api/pallet/repricing-tracking")
    assert r_old["sources"]["reprice_tracking"]["status"] == "stale"
    assert r_old["sources"]["reprice_tracking"]["age_hours"] > 192

    # REAL_SNAPSHOT_ENABLED=false 时三源均返回 missing
    _configure_env(monkeypatch, old_s1, missing_root / "s2", missing_root / "s3", tmp_path / "cache_off", enabled=False)
    r_off_rep = _get(client, "/api/pallet/repricing-tracking")
    assert r_off_rep["sources"]["reprice_tracking"]["status"] == "missing"
    assert r_off_rep["sources"]["big_goods_exec"]["status"] == "missing"
    r_off_un = _get(client, "/api/losses/unshipped-automation")
    assert r_off_un["source"]["status"] == "missing"
    _configure_env(monkeypatch, old_s1, missing_root / "s2", missing_root / "s3", tmp_path / "cache_old", enabled=True)


def test_s3_noon_shift_variant_headers_and_operator_void_guard(snap_ctx, tmp_path, monkeypatch):
    """S-2 午间班 02 表使用「异常类型」表头且无「怎么处理」列时，row_key 不撞车且可按 problem_type 查询；运营不可派发重亏作废单。"""
    s3_root = tmp_path / "s3_noon_only"
    shift_dir = s3_root / "未发货交付包_2026-12-12" / "午间补跑14点"
    shift_dir.mkdir(parents=True, exist_ok=True)
    (shift_dir / "shift_run_manifest.json").write_text(
        json.dumps(
            {
                "runDay": "2026-12-12", "shift": "morning_catchup_1400", "apply": True, "totalOrders": 120,
                "handoffManifest": {"voidCandidateCount": 1, "voidShopCount": 1, "exceptionOrderCount": 2},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    wb2 = openpyxl.Workbook()
    ws_owner = wb2.active
    ws_owner.title = "按负责人汇总"
    ws_owner.append(["集团", "通知对象(店铺负责人/销售员)", "异常类型", "待处理单数"])
    ws_owner.append(["集团一部", "测试运营甲(Shopee)", "S3_同仓缺货", 2])
    ws_owner.append(["集团一部", "测试运营甲(Shopee)", "L4_活动锁价", 3])

    ws_det = wb2.create_sheet("异常订单明细")
    ws_det.append(["通知对象", "集团", "订单号", "所属平台", "店铺", "店铺负责人", "销售员", "国家", "履约类型", "实体海外仓", "修正一次毛利_CNY", "AI判断类型", "备注说明"])
    ws_det.append(["测试运营甲(Shopee)", "集团一部", "SYN-NOON-1", "Shopee", "SYN-SHOP-A", "测试运营甲", "测试运营甲", "PH", "海外仓", "菲律宾海外仓", "-12.50", "S3_同仓缺货", "待补货"])
    ws_det.append(["测试运营甲(Shopee)", "集团一部", "SYN-NOON-2", "Shopee", "SYN-SHOP-A", "测试运营甲", "测试运营甲", "PH", "海外仓", "菲律宾海外仓", "-8.00", "L4_活动锁价", "活动期间"])
    wb2.save(shift_dir / "02_异常需人工跟进与跨部调拨表_2026-12-12_午间补跑14点.xlsx")
    wb2.close()

    _configure_env(monkeypatch, tmp_path / "no1", tmp_path / "no2", s3_root, tmp_path / "cache_noon")
    client = snap_ctx["client"]
    _switch(client, snap_ctx["users"]["mgr"])

    owners = _get(client, "/api/losses/unshipped-automation")["current"]["exception_owners"]
    assert len(owners) == 2
    row_keys = {o["row_key"] for o in owners}
    assert len(row_keys) == 2
    assert {o["problem_type"] for o in owners} == {"S3_同仓缺货", "L4_活动锁价"}

    ro = _get(client, "/api/losses/unshipped-automation/orders?kind=exception&problem_type=S3_同仓缺货")
    assert ro["total"] == 1
    assert ro["items"][0]["order_id"] == "SYN-NOON-1"

    # 一线运营不能派发重亏作废单（unshipped:void:*）
    _switch(client, snap_ctx["users"]["op_a"])
    r_deny = client.post(
        "/api/dashboard/dispatch",
        json={
            "source_tab": "loss.unshipped", "deadline_days": 2,
            "targets": [
                {
                    "assignee_name": "测试运营甲", "title": "尝试派发重亏作废单", "source_category": "unshipped_loss",
                    "ref_key": "unshipped:void:2026-12-12:SYN-SHOP-A", "data_page": "loss.unshipped",
                }
            ],
        },
    )
    assert r_deny.status_code == 403
