from __future__ import annotations

from typing import Any

# ============================================================================
# 调价失败 / 未入库原因 → 处理建议映射（基线 §2.4.4）
# 上游口径变更时同步更新本文件与基线文档
# ============================================================================

REPRICE_REASON_SUGGESTIONS: dict[str, str] = {
    "Shopee同链接高低价差/5倍限制": "同链接最高/最低变体价差超过 5 倍：先调整高低价变体或拆分链接，再重新提交",
    "商品参与平台活动锁定": "去 Shopee 后台退出活动或修改活动价，活动结束后重新提交",
    "商品状态异常/已下架/变体不存在": "核对链接状态与变体映射，已下架/已删除的从计划中剔除",
    "Shopee平台最低价限制(<5)": "目标价低于平台最低价：按最低价执行或转清仓处理",
    "信用卡分期最低价门槛(<1000)": "关闭分期或调整目标价",
    "活动已退出但竹亭折扣缓存未同步": "竹亭同步折扣后重试",
    "店铺物流渠道联动限制(SPX)": "核对店铺物流渠道设置后重试",
    "竹亭未生成任务(3PF未入库/降幅>50%或无变化)": "3PF 店先确认入库；降幅 >50% 需人工复核目标价",
    "队列处理中(调价中)": "无需处理，下一份回执自动更新",
}

DEFAULT_FAILURE_SUGGESTION = "核对平台原始报错并人工复核目标价后重试"


def get_reprice_reason_suggestion(reason: str) -> str:
    """按 S2 原因归类原文返回处理建议（兼容带括号补充说明的变体）。"""
    clean = (reason or "").strip()
    if not clean or clean == "成功":
        return ""
    if clean in REPRICE_REASON_SUGGESTIONS:
        return REPRICE_REASON_SUGGESTIONS[clean]
    for key, suggestion in REPRICE_REASON_SUGGESTIONS.items():
        if clean.startswith(key) or key in clean:
            return suggestion
    return DEFAULT_FAILURE_SUGGESTION


# ============================================================================
# 定位、自动调价、免涨与月度计提规则速查（GET /api/pallet/repricing-rules · §5.8）
# ============================================================================

REPRICING_RULES_UPDATED_AT = "2026-12-14"

REPRICING_RULE_SECTIONS: list[dict[str, Any]] = [
    {
        "key": "small_clearance_ladder",
        "title": "小货清仓降价阶梯（T2~T5）",
        "source": "auto-product-positioning 2026-12-08 定稿",
        "effective_date": "2026-12-08",
        "items": [
            {"label": "T2 清仓 1–30 天", "value": "原价 × 0.97（降幅 3%）"},
            {"label": "T3 清仓 30–60 天", "value": "原价 × 0.95（降幅 5%）"},
            {"label": "T4 清仓 >60 天", "value": "原价 × 0.90（降幅 10%）"},
            {"label": "T5 无动销清仓", "value": "原价 × 0.85（降幅 15%）"},
        ],
    },
    {
        "key": "big_goods_zero_sales",
        "title": "大货 0 单销降价规则",
        "source": "auto-product-positioning 2026-12-08 定稿",
        "effective_date": "2026-12-08",
        "items": [
            {"label": "触发条件", "value": "大货（15/16 部）在库有货且 0 单销"},
            {"label": "调价动作", "value": "统一降价 10%（原价 × 0.90），按日追踪 9 日破零与日销轨迹"},
            {"label": "实验对照", "value": "保留未改价对照组同步跟踪日销与库存去化"},
        ],
    },
    {
        "key": "small_profit_raise",
        "title": "小货利润款 T1 提价规则",
        "source": "auto-product-positioning 2026-12-08 定稿",
        "effective_date": "2026-12-08",
        "items": [
            {"label": "适用范围", "value": "小货海外仓利润款（T1）且现行海外仓毛利低于 8%"},
            {"label": "提价目标", "value": "提价至海外仓毛利 8%，保留锁价对照组"},
            {"label": "效果评估", "value": "重点盯防销量留存率；实盘加权毛利与利润增量待下期周报自动回填"},
        ],
    },
    {
        "key": "big_goods_20d_gap",
        "title": "大货 20 天缺口降价专项",
        "source": "auto-product-positioning 2026-12-10 专项",
        "effective_date": "2026-12-10",
        "items": [
            {"label": "定价原则", "value": "按大货 20 天库存去化缺口测算目标新价，批量提交竹亭执行"},
            {"label": "防误杀拦截", "value": "降幅 >50%、目标价无变化或 3PF 未入库的链接自动拦截不入库，转人工复核"},
            {"label": "失败兜底", "value": "5 倍高低价差、活动锁定、平台最低价等失败链接在工作台按 SKU 聚合转整改待办"},
        ],
    },
    {
        "key": "unshipped_3pct_raise",
        "title": "未发货亏损单 3% 自动提价（AIBP00704）",
        "source": "自动调价 / AIBP00704 两班自动化",
        "effective_date": "2026-12-07",
        "items": [
            {"label": "执行节奏", "value": "每日午间补跑（14 点）+ 晚班（17 点）两班全自动执行"},
            {"label": "在线预检 <3%", "value": "竹亭在线利润率 <3% 的亏损候选单自动提价至 3%"},
            {"label": "在线预检 ≥3%", "value": "当前在线利润率已 ≥3% 时免下传防降价，直接达标放行"},
            {"label": "配套处置", "value": "同仓缺货自动 OPS 调拨、达标单 ERP 自动解禁转物流；重亏待作废与异常单转人工跟进"},
        ],
    },
    {
        "key": "loss_exempt_policy",
        "title": "12/7 亏损订单免涨口径",
        "source": "自动调价 2026-12-07 定稿",
        "effective_date": "2026-12-07",
        "items": [
            {"label": "直发 60 天新店/新品", "value": "免涨（允许前期测款与冷启动投入）"},
            {"label": "海外仓清仓/淘汰盘", "value": "免涨（优先去化滞销库存，不强制提价）"},
            {"label": "其余正常品亏损单", "value": "建议提价至毛利 ≥3%，并纳入每日亏损整改闭环"},
        ],
    },
    {
        "key": "monthly_provision",
        "title": "月度死库计提（12/11 新规）",
        "source": "经理钉钉 2026-12-11 19:22",
        "effective_date": "2026-12-11",
        "items": [
            {"label": "纳入范围", "value": "仅海外仓在库（不含在途）且最近一次上架天数 >60 天；国内仓与 ≤60 天不计提"},
            {"label": "单销 < 0.3", "value": "保留 90 天库存，超出部分按单位成本计提"},
            {"label": "0.3 ≤ 单销 ≤ 1", "value": "保留 150 天库存，超出部分按单位成本计提"},
            {"label": "单销 > 1", "value": "保留 300 天库存，超出部分按单位成本计提"},
            {"label": "30 天准计提预警", "value": "海外仓上架 31–60 天且海外在库 > 保留件数，提前预警预估新增计提"},
            {"label": "双红线目标", "value": "计提 / 月度总收入 ≤ 2%，计提 / 海外在库金额 ≤ 15%（≥80% 红线亮黄预警）"},
        ],
    },
]


def get_repricing_rules_catalog() -> dict[str, Any]:
    """返回规则速查抽屉数据（深拷贝安全副本）。"""
    return {
        "updated_at": REPRICING_RULES_UPDATED_AT,
        "sections": [
            {
                "key": s["key"],
                "title": s["title"],
                "source": s["source"],
                "effective_date": s["effective_date"],
                "items": [{"label": it["label"], "value": it["value"]} for it in s["items"]],
            }
            for s in REPRICING_RULE_SECTIONS
        ],
    }
