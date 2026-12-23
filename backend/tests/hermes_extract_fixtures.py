"""M5-EXTRACT 合成测试夹具工厂（严格零真实 PII：合成姓名、订单号、SKU 与金额）。"""
from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path
from typing import Any

import openpyxl

F01_HEADERS_V3: list[str] = [
    "订单号", "订单时间", "发货时间", "商品数量", "部门", "销售员", "店铺", "国家", "所属平台",
    "仓库类型", "开发部门", "大小货", "商品编号", "商品名称", "一级目录",
    "总收入", "店铺广告返点", "退款", "刊登费", "炒分费", "VPS及平台专用",
    "商品成本", "平台费用", "收款费用", "产品广告费", "店铺广告费",
    "纠偏营销费", "联盟营销费", "VAT税", "资金费用", "修正运费", "头程运费",
    "sku加权Qc费", "sku加权卸载费", "sku加权上架费", "批次包材费",
    "仓储费", "包材费用", "海外仓出库费", "修正毛利",
]

O01_HEADERS_V4: list[str] = [
    "日期", "店铺名称", "店铺属性", "国家", "订单数量", "总收入(不含运费RMB)",
    "总收入(不含运费USD)", "总成本", "物流成本", "平台费", "paypal费", "包材费",
    "利润", "利润率", "平台名称", "部门名称", "店铺负责人", "数据源", "负责人", "周期",
]

_F01_STR_COLS = frozenset({
    "订单号", "订单时间", "发货时间", "部门", "销售员", "店铺", "国家", "所属平台",
    "仓库类型", "开发部门", "大小货", "商品编号", "商品名称", "一级目录",
})


def _f01_row(**fields: Any) -> list[Any]:
    return [fields.get(h, "" if h in _F01_STR_COLS else 0.0) for h in F01_HEADERS_V3]


def _save_xlsx(path: Path, sheets: list[tuple[str, list[list[Any]]]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    for idx, (title, rows) in enumerate(sheets):
        ws = wb.active if idx == 0 else wb.create_sheet(title)
        ws.title = title
        for r in rows:
            ws.append(r)
    wb.save(path)
    wb.close()
    return path


def build_synthetic_hermes_root(root: Path, *, p04_use_fallback_xlsx: bool = False) -> dict[str, Any]:
    """在 tmp_path 下构造完整的合成 Hermes 上游目录树，并返回手工核算的预期对账基准。"""
    root.mkdir(parents=True, exist_ok=True)

    # 1) 部门负责人映射表
    dept_csv = root / "group1_shop_daily" / "department_owner_map.csv"
    dept_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(dept_csv, "w", encoding="utf-8-sig", newline="") as fp:
        csv.writer(fp).writerows([
            ["部门", "部门负责人"],
            ["Shopee测试一部", "测试主管甲"],
            ["TikTok测试二部", "测试主管乙"],
            ["Lazada测试三部", "测试主管甲"],
            ["过渡测试部", "过渡主管丙"],
        ])

    # 2) F01 发货 Excel（窗口外 07-15 + 窗口内 08-10 + 12-11 / 12-12 / 12-13）
    dl_dir = root / "group1_shop_daily" / "downloads"
    _save_xlsx(dl_dir / "send_download_sku_2026-07-15.xlsx", [("发货数据", [
        F01_HEADERS_V3,
        _f01_row(订单号="SYN-OLD-001", 订单时间="2026-07-14 10:00:00", 发货时间="2026-07-15 11:00:00", 商品数量=1,
                 部门="Shopee测试一部", 销售员="测试运营甲(Shopee)", 店铺="SYN-SP-TH-01", 国家="泰国", 所属平台="Shopee",
                 仓库类型="海外仓", 开发部门="开发15部", 大小货="小货", 商品编号="SYN-SKU-A1", 商品名称="合成收纳箱A",
                 一级目录="家居收纳", 总收入=999.0, 商品成本=300.0, 修正毛利=200.0),
    ])])

    legacy_headers = ["营销费用" if h == "纠偏营销费" else ("计算营销费" if h == "联盟营销费" else h) for h in F01_HEADERS_V3]
    _save_xlsx(dl_dir / "send_download_sku_2026-08-10.xlsx", [("发货数据", [
        legacy_headers,
        _f01_row(订单号="SYN-AUG-001", 订单时间="2026-08-09 09:00:00", 发货时间="2026-08-10 12:00:00", 商品数量=2,
                 部门="Shopee测试一部", 销售员="测试运营甲(Shopee)", 店铺="SYN-SP-TH-01", 国家="泰国", 所属平台="Shopee",
                 仓库类型="海外仓", 开发部门="开发15部", 大小货="小货", 商品编号="SYN-SKU-A1", 商品名称="合成收纳箱A",
                 一级目录="家居收纳", 总收入=200.0, 店铺广告返点=2.0, 退款=10.0, 商品成本=80.0, 平台费用=25.0,
                 产品广告费=12.0, 店铺广告费=6.0, 纠偏营销费=4.0, 联盟营销费=5.0, 修正运费=10.0, 头程运费=8.0, 修正毛利=40.0),
    ])])

    _save_xlsx(dl_dir / "send_download_sku_2026-12-11.xlsx", [("发货数据", [
        F01_HEADERS_V3,
        _f01_row(订单号="SYN-ORD-1001", 订单时间="2026-12-10 15:00:00", 发货时间="2026-12-11 08:00:00", 商品数量=3,
                 部门="Shopee测试一部", 销售员="测试运营甲(Shopee)", 店铺="SYN-SP-TH-01", 国家="泰国", 所属平台="Shopee",
                 仓库类型="海外仓", 开发部门="开发15部", 大小货="小货", 商品编号="SYN-SKU-CLR1", 商品名称="合成清仓灯具",
                 一级目录="家居收纳", 总收入=100.1234, 店铺广告返点=1.5, 退款=5.004, 刊登费=0.5, 炒分费=0.2,
                 VPS及平台专用=0.3, 商品成本=40.111, 平台费用=15.222, 收款费用=1.1, 产品广告费=8.333, 店铺广告费=3.2,
                 纠偏营销费=2.0, 联盟营销费=4.5, VAT税=1.0, 资金费用=0.5, 修正运费=4.0, 头程运费=6.125,
                 sku加权Qc费=0.4, sku加权卸载费=0.3, sku加权上架费=0.2, 批次包材费=0.1, 仓储费=0.5, 包材费用=0.2,
                 海外仓出库费=0.8, 修正毛利=12.5),
        _f01_row(订单号="SYN-ORD-SPLIT", 订单时间="2026-12-11 09:00:00", 发货时间="2026-12-11 18:00:00", 商品数量=1,
                 部门="TikTok测试二部", 销售员="测试运营乙(Tiktok)", 店铺="SYN-TK-PH-02", 国家="菲律宾", 所属平台="TikTok",
                 仓库类型="国内仓", 开发部门="开发17部", 大小货="大货", 商品编号="SYN-SKU-NEW1", 商品名称="合成新品挂钩",
                 一级目录="厨房用品", 总收入=80.004, 店铺广告返点=0.5, 退款=2.004, 商品成本=30.0, 平台费用=10.0,
                 产品广告费=6.0, 店铺广告费=2.0, 纠偏营销费=1.0, 联盟营销费=3.0, 修正运费=5.0, 头程运费=2.0, 修正毛利=5.0),
        _f01_row(订单号="SYN-ORD-TEMU1", 订单时间="2026-12-11 10:00:00", 发货时间="2026-12-11 19:00:00", 商品数量=2,
                 部门="Shopee测试一部", 销售员="测试运营甲(Shopee)", 店铺="SYN-TM-MY-01", 国家="马来西亚", 所属平台="Temu",
                 仓库类型="国内仓", 开发部门="开发3部", 大小货="小货", 商品编号="SYN-SKU-T1", 商品名称="合成杯垫",
                 一级目录="厨房用品", 总收入=500.0, 商品成本=200.0, 平台费用=50.0, 修正毛利=100.0),
        _f01_row(订单号="SYN-ORD-TRANS1", 订单时间="2026-12-11 11:00:00", 发货时间="2026-12-11 20:00:00", 商品数量=1,
                 部门="过渡测试部", 销售员="测试运营丙(Shopee)", 店铺="SYN-SP-VN-01", 国家="越南", 所属平台="Shopee",
                 仓库类型="海外仓", 开发部门="开发3部", 大小货="小货", 商品编号="SYN-SKU-TR1", 商品名称="合成过滤网",
                 一级目录="家居收纳", 总收入=300.0, 商品成本=120.0, 平台费用=30.0, 修正毛利=50.0),
    ])])

    _save_xlsx(dl_dir / "send_download_sku_2026-12-12.xlsx", [("发货数据", [
        F01_HEADERS_V3,
        _f01_row(订单号="SYN-ORD-SPLIT", 订单时间="2026-12-11 09:00:00", 发货时间="2026-12-12 09:00:00", 商品数量=1,
                 部门="TikTok测试二部", 销售员="测试运营乙(Tiktok)", 店铺="SYN-TK-PH-02", 国家="菲律宾", 所属平台="TikTok",
                 仓库类型="国内仓", 开发部门="开发17部", 大小货="大货", 商品编号="SYN-SKU-NEW2", 商品名称="合成新品刷子",
                 一级目录="厨房用品", 总收入=60.0, 退款=12.0, 商品成本=25.0, 平台费用=8.0, 产品广告费=18.0,
                 店铺广告费=4.0, 联盟营销费=6.0, 修正运费=5.0, 头程运费=2.0, 修正毛利=-18.0),
        _f01_row(订单号="SYN-ORD-ORPHAN", 订单时间="2026-12-10 21:00:00", 发货时间="2026-12-12 10:00:00", 商品数量=1,
                 部门="Lazada测试三部", 销售员="测试运营甲(Shopee)", 店铺="SYN-LZ-BR-99", 国家="巴西", 所属平台="Lazada",
                 仓库类型="海外仓", 开发部门="开发3部", 大小货="小货", 商品编号="SYN-SKU-CLR1", 商品名称="合成清仓灯具",
                 一级目录="家居收纳", 总收入=50.0, 退款=20.0, 商品成本=22.0, 平台费用=8.0, 产品广告费=5.0,
                 修正运费=4.0, 头程运费=6.0, 修正毛利=-15.0),
        _f01_row(订单号="SYN-ORD-CONF1", 订单时间="2026-12-12 08:00:00", 发货时间="2026-12-12 14:00:00", 商品数量=1,
                 部门="Shopee测试一部", 销售员="测试运营丁(Shopee)", 店铺="SYN-SP-TH-01", 国家="泰国", 所属平台="Shopee",
                 仓库类型="海外仓", 开发部门="开发15部", 大小货="小货", 商品编号="SYN-SKU-CLR1", 商品名称="合成清仓灯具",
                 一级目录="家居收纳", 总收入=40.0, 商品成本=15.0, 平台费用=5.0, 产品广告费=2.0, 头程运费=3.0, 修正毛利=8.0),
    ])])

    _save_xlsx(dl_dir / "send_download_sku_2026-12-13.xlsx", [("发货数据", [
        F01_HEADERS_V3,
        _f01_row(订单号="SYN-ORD-1301", 订单时间="2026-12-13 08:00:00", 发货时间="2026-12-13 15:00:00", 商品数量=4,
                 部门="Shopee测试一部", 销售员="测试运营甲(Shopee)", 店铺="SYN-SP-TH-01", 国家="泰国", 所属平台="Shopee",
                 仓库类型="海外仓", 开发部门="开发16部", 大小货="小货", 商品编号="SYN-SKU-A1", 商品名称="合成收纳箱A",
                 一级目录="家居收纳", 总收入=250.5, 店铺广告返点=2.5, 退款=10.0, 商品成本=95.0, 平台费用=32.5,
                 产品广告费=15.0, 店铺广告费=5.0, 纠偏营销费=3.0, 联盟营销费=7.5, 修正运费=12.0, 头程运费=14.0, 修正毛利=52.0),
        _f01_row(订单号="SYN-ORD-UNMAP", 订单时间="2026-12-13 09:00:00", 发货时间="2026-12-13 16:00:00", 商品数量=1,
                 部门="未映射测试二十部", 销售员="测试运营戊(Tiktok)", 店铺="SYN-TK-ID-01", 国家="印尼", 所属平台="TikTok",
                 仓库类型="国内仓", 开发部门="开发3部", 大小货="小货", 商品编号="SYN-SKU-U1", 商品名称="合成垫片",
                 一级目录="汽车用品", 总收入=180.0, 商品成本=70.0, 平台费用=18.0, 修正毛利=30.0),
    ])])

    # 3) O01 三张基础表（主线 → 精品组 → 深圳）
    o01_dir = root / "_internal" / "bases"
    _save_xlsx(o01_dir / "主线数据源基础表.xlsx", [("数据源", [
        O01_HEADERS_V4,
        [20261211.0, "SYN-SP-TH-01", "主线", "泰国", 10, 500.0, 70.0, 200.0, 30.0, 60.0, 0, 5, 80.0, 0.16, "Shopee", "Shopee测试一部", "测试运营甲(Shopee)", "海外仓", "测试主管甲", "D"],
        [20261214.0, "SYN-SP-TH-01", "主线", "泰国", 12, 620.0, 86.0, 240.0, 35.0, 72.0, 0, 6, 95.0, 0.15, "Shopee", "Shopee测试一部", "测试运营甲(Shopee)", "海外仓", "测试主管甲", "D"],
    ])])
    _save_xlsx(o01_dir / "精品组数据源-每日追加基础表.xlsx", [("数据源", [
        O01_HEADERS_V4,
        [20261211.0, "SYN-SP-TH-01", "精品", "泰国", 99, 9999.0, 0, 0, 0, 0, 0, 0, 0, 0, "Shopee", "Shopee测试一部", "测试运营甲(Shopee)", "海外仓", "测试主管甲", "D"],
        [20261211.0, "SYN-TK-PH-02", "精品", "菲律宾", 8, 320.0, 45.0, 120.0, 20.0, 40.0, 0, 3, 45.0, 0.14, "TikTok", "TikTok测试二部", "测试运营乙(Tiktok)", "直发", "测试主管乙", "D"],
    ])])
    _save_xlsx(o01_dir / "深圳团队数据源-每日追加基础表.xlsx", [("数据源", [
        O01_HEADERS_V4,
        [20261211.0, "SYN-TK-PH-02", "深圳", "菲律宾", 88, 8888.0, 0, 0, 0, 0, 0, 0, 0, 0, "TikTok", "TikTok测试二部", "测试运营乙(Tiktok)", "直发", "测试主管乙", "D"],
        [20261214.0, "SYN-SP-VN-3PF", "深圳", "越南", 5, 210.0, 29.0, 80.0, 15.0, 25.0, 0, 2, 30.0, 0.14, "Shopee", "Shopee测试一部", "测试运营甲(Shopee)", "海外仓", "测试主管甲", "D"],
    ])])

    # 4) P04 真仓库存定存
    p04_records = [
        {"子SKU": "SYN-SKU-CLR1", "国家": "泰国", "集团": "集团一部", "产品定位名称": "清仓款", "销售员": "测试运营甲(Shopee)",
         "组别": "Shopee测试一部", "开发部门": "开发15部", "单销": 0.4, "成本价": 20.5, "头程费用": 4.5,
         "海外仓可发": 50, "公共池库存": 10, "本地海外仓库存": 15, "本地海外仓可发": 999, "海外仓在途": 20, "真仓库存": 5,
         "海外仓库龄": 110, "最后一次上架时间": "2026-09-01"},
        {"子SKU": "SYN-SKU-NEW1", "国家": "菲律宾", "集团": "集团一部", "产品定位名称": "淘汰款", "销售员": "测试运营乙(Tiktok)",
         "组别": "非映射组别", "开发部门": "开发17部", "单销": 1.2, "成本价": 12.0, "头程费用": 3.0,
         "海外仓可发": 0, "公共池库存": 0, "本地海外仓可发": 0, "海外仓在途": 0, "真仓库存": 30, "海外仓库龄": 45},
        {"子SKU": "SYN-SKU-NEW2", "国家": "菲律宾", "集团": "集团一部", "产品定位名称": "利润款", "销售员": "测试运营乙(Tiktok)",
         "组别": "TikTok测试二部", "开发部门": "开发17部", "单销": 0.0, "成本价": 10.0, "头程费用": 2.0,
         "海外仓可发": 0, "公共池库存": 0, "本地海外仓库存": 0, "海外仓在途": 0, "真仓库存": 0, "海外仓库龄": 20, "最后一次上架时间": "2026-11-25"},
        {"子SKU": "SYN-SKU-G8", "国家": "泰国", "集团": "集团八部", "产品定位名称": "利润款", "销售员": "测试八部人(Shopee)",
         "组别": "八部测试组", "开发部门": "开发15部", "单销": 5.0, "成本价": 30.0, "头程费用": 5.0,
         "海外仓可发": 100, "公共池库存": 0, "本地海外仓库存": 0, "海外仓在途": 0, "真仓库存": 0, "海外仓库龄": 90},
    ]
    if p04_use_fallback_xlsx:
        p04_fb = root / "clearance_daily_plm" / "cache" / "2026-12-14" / "plm_main_20261214.xlsx"
        keys = list(dict.fromkeys(k for rec in p04_records for k in rec))
        _save_xlsx(p04_fb, [("Sheet1", [keys, *[[rec.get(k) for k in keys] for rec in p04_records]])])
    else:
        p04_gz = root / "clearance_inventory_group1_group8" / "daily" / "sources" / "2026-12-14" / "summary_group1_group8_raw.jsonl.gz"
        p04_gz.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(p04_gz, "wt", encoding="utf-8") as gz:
            for rec in p04_records:
                gz.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # 5) CT 清仓月度目标（V6 calculation.json）
    ct_file = root / "clearance_target_tracking" / "daily" / "dec_run_20261213" / "calculation.json"
    ct_file.parent.mkdir(parents=True, exist_ok=True)
    ct_file.write_text(json.dumps({
        "targets": [
            {"salesperson": "测试运营甲(Shopee)", "supervisor": "测试主管甲", "weekly_sales_target": 5000.0, "november_sales_target": 20000.0, "november_cost_target": 12000.0},
            {"salesperson": "测试运营乙(Tiktok)", "supervisor": "测试主管乙", "weekly_sales_target": 3000.0, "november_sales_target": 12000.0, "november_cost_target": 8000.0},
        ],
        "daily": [
            {"date": "2026-12-11", "salesperson": "测试运营甲(Shopee)", "supervisor": "测试主管甲", "taotai_cost": 400.0, "clearance_cost": 600.0, "consumed_cost": 1000.0, "sales_amount": 1500.0, "quantity": 30},
            {"date": "2026-12-12", "salesperson": "测试运营甲(Shopee)", "supervisor": "测试主管甲", "taotai_cost": 500.0, "clearance_cost": 700.0, "consumed_cost": 1200.0, "sales_amount": 1800.0, "quantity": 35},
            {"date": "2026-12-12", "salesperson": "测试运营乙(Tiktok)", "supervisor": "测试主管乙", "taotai_cost": 300.0, "clearance_cost": 200.0, "consumed_cost": 500.0, "sales_amount": 750.0, "quantity": 12},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    # 6) JT 12.2 计提历史
    jt_dir = root / "clearance_target_tracking" / "jiti_history"
    jt_dir.mkdir(parents=True, exist_ok=True)
    (jt_dir / "rejected_dates.json").write_text(json.dumps(["2026-12-12"]), encoding="utf-8")
    (jt_dir / "readme_meta.json").write_text(json.dumps({"note": "ignored"}), encoding="utf-8")
    (jt_dir / "2026-12-11.json").write_text(json.dumps({"SYN-SKU-CLR1": [0.5, 100, 200, 2500.0], "SYN-SKU-Z0": [0.0, 40, 999, 800.0]}), encoding="utf-8")
    (jt_dir / "2026-12-12.json").write_text(json.dumps({"SYN-SKU-BAD": [0.0, 999, 999, 99999.0]}), encoding="utf-8")
    (jt_dir / "2026-12-13.json").write_text(json.dumps({"SYN-SKU-CLR1": [0.6, 85, 141.7, 2100.0], "SYN-SKU-Z0": [0.0, 40, 999, 800.0]}), encoding="utf-8")

    # 7) LS 小货 Listing 全量留存
    ls_file = root / "output" / "sales_system_yange_sku" / "listing_stats" / "full" / "小货listing统计-全量留存.xlsx"
    _save_xlsx(ls_file, [
        ("店铺维度-listing", [
            ["店铺名称", "销售员", "主管", "平台", "国家", "刊登额度", "在线数量",
             "①爆款12.11", "②有效12.11", "③刊登量(近三个月）12.11", "总计12.11",
             "①爆款12.13", "②有效12.13", "③刊登量(近三个月）12.13", "总计12.13"],
            ["SYN-SP-TH-01", "测试运营甲(Shopee)", "测试主管甲", "Shopee", "泰国", 1000, 320, 10, 110, 40, 300, 15, 140, 55, 325],
            ["SYN-SP-VN-3PF", "测试运营甲(Shopee)", "测试主管甲", "Shopee", "越南", 800, 120, 2, 30, 10, 115, 3, 35, 12, 122],
        ]),
        ("销售员维度-listing", [
            ["销售员", "主管", "刊登量目标", "优化量目标", "实际刊登量12.11", "实际刊登量12.13"],
            ["测试运营甲(Shopee)", "测试主管甲", 30, 10, 18, 26],
        ]),
    ])

    expected_benchmarks = {
        "days": {
            "2026-12-11": {
                "revenue_cny": 180.13, "refund_cny": 7.01, "cost_cny": 70.11, "platform_fee_cny": 25.22,
                "marketing_fee_cny": 25.03, "product_ad_fee_cny": 14.33, "first_leg_fee_cny": 8.12,
                "deadstock_profit_cny": 26.53, "gross_profit_cny": 17.50,
            },
            "2026-12-12": {
                "revenue_cny": 150.00, "refund_cny": 32.00, "cost_cny": 62.00, "platform_fee_cny": 21.00,
                "marketing_fee_cny": 35.00, "product_ad_fee_cny": 25.00, "first_leg_fee_cny": 11.00,
                "deadstock_profit_cny": -20.00, "gross_profit_cny": -25.00,
            },
            "2026-12-13": {
                "revenue_cny": 250.50, "refund_cny": 10.00, "cost_cny": 95.00, "platform_fee_cny": 32.50,
                "marketing_fee_cny": 25.00, "product_ad_fee_cny": 15.00, "first_leg_fee_cny": 14.00,
                "deadstock_profit_cny": 59.00, "gross_profit_cny": 52.00,
            },
        }
    }
    return {"root": root, "benchmarks": expected_benchmarks}
