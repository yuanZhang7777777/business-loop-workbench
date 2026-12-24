import type { PageKey } from '../types/navigation'

type GlossaryKey = Exclude<PageKey, 'admin' | 'tasks.items' | 'tasks.review'> | 'tasks.board'

interface GlossaryEntry {
  label: string
  source: string
  formulas: string[]
  boundary: string
}

export function glossaryKey(page: PageKey | 'tasks.board'): GlossaryKey {
  if (page === 'tasks.items' || page === 'tasks.review') return 'tasks.board'
  return page === 'admin' ? 'perf.overview' : page
}

export const dataGlossary: Record<GlossaryKey, GlossaryEntry> = {
  'perf.overview': {
    label: '经营总览',
    source: '每日更新。F01 的 141 列发货明细按发货日统计收入和毛利，O01 下单基础表按下单日统计订单和下单金额。',
    formulas: [
      '双毛利率分别用死库前毛利、上线毛利 ÷ 发货收入',
      '六大费率分别用商品成本、营销费、平台费、头程费、退款、尾程运费 ÷ 发货收入',
      '雷达变动 = 最新日比率 − 前 3 个有数据日的合计比率。绝对变动 ≥ 2pp 且最新日收入 ≥ ¥500 时提示',
    ],
    boundary: '默认看 T-1 营业日，遇延迟以最新业务日为准。下单和发货可能跨日，未发货的 AIBP00704 不计入发货业绩。',
  },
  'perf.shops': {
    label: '店铺动销',
    source: 'F01 每日发货数据按店铺汇总，再匹配 ERP 店铺主档与小货 Listing 刊登统计。刊登和 7 天利用率取最新快照。',
    formulas: [
      '客单价 = 发货收入 ÷ 发货订单数',
      '周刊登达成率 = 本周实际刊登数 ÷ 周目标数',
      '毛利率变化 = 最新日死库前毛利率 − 前 3 个有数据日的合计毛利率',
    ],
    boundary: '切换发货日期不会回溯刊登快照。主档零单店也可显示，缺少快照不能判为零刊登。',
  },
  'pallet.health': {
    label: '货盘健康',
    source: 'PLM 真仓库存每日更新。按经理 12/11 确认的规则，海外仓上架超过 60 天才计算月度死库计提。',
    formulas: [
      '海外在库 = 海外可用 + 公共池 + 本地海外库存，不含在途',
      '日销 < 0.3 留 90 天，0.3 至 1 留 150 天，> 1 留 300 天',
      '月度计提 = max(海外在库 − 日销 × 保留天数, 0) × 单位成本',
      '双红线为计提 ÷ 近 30 天发货收入 ≤ 2%，计提 ÷ 海外在库货值 ≤ 15%',
    ],
    boundary: '上架 31 至 60 天的超储商品进入 30 天准计提预警，按不扣减自然销售的上限估算。12.2 计提名单是历史专项，不能当作月度计提。',
  },
  'pallet.skus': {
    label: '商品货盘',
    source: '每日按 SKU × 国家对齐 PLM 存量与 BI 近 7 日、30 日单销。库存看快照，动销看对应窗口。',
    formulas: [
      '金额加权在库周转天数 = Σ(在库件数 × 单位成本) ÷ Σ(日销 × 单位成本)',
      '总周转的分子再加在途货值。成本日销为零时回退到件数口径',
    ],
    boundary: '周转剔除标识符和低价虚拟占位码。没有有效日销时周转天数留空，不能按 0 天理解。',
  },
  'pallet.panel_trend': {
    label: '极速趋势',
    source: '按日更新近 30 天经营趋势和 F01 财务五率。在线刊登来自 PG16 的 Shopee、TikTok 在线底表，快照日期见趋势页。',
    formulas: [
      '财务五率逐项计算 = Σ分子 ÷ Σ总收入',
      '近 7 日有单销的商品，不会仅因缺少在线记录就判为无链接',
    ],
    boundary: '在线表不含 Lazada、Temu。DeepSeek 只分析脱敏汇总，分析结果不能替代原始指标。',
  },
  'pallet.clearance': {
    label: '清仓淘汰',
    source: '每日跟踪 12.2 计提名单近 15 日去化轨迹，对照月度清仓目标和清仓台账的最新快照。',
    formulas: [
      '月度清仓达成率 = 已去化货值 ÷ 当月目标货值',
      '进度差（百分点）= 清仓达成率 − 当月时间进度',
    ],
    boundary: '12.2 计提名单是专项历史范围。月度计提随库存、日销和上架天数重新测算，两者不能相加。',
  },
  'pallet.repricing': {
    label: '定位调价',
    source: 'A1 每日补空，A2 周五调整定位，A3 周一分五档拉单，A4 每日跟踪大货 20 天去化。执行结果随 S1、S2 回执更新。',
    formulas: [
      'S1 按三种调价场景分别比较调价组与对照组的表现',
      'S2 按执行回执区分已成功、失败和未进入执行的商品',
    ],
    boundary: '工作台只读接入，不回写上游。进入调价计划不代表已改价，活动锁价等异常要查执行回执。',
  },
  'loss.unshipped': {
    label: '未发货',
    source: 'S3 读取 AIBP00704 午间、晚班两份交付包，按业务日和班次更新亏损、缺货处置结果。',
    formulas: [
      '自动处置战果按所选班次的自动处理结果统计',
      '人工兜底只跟进仍有待处理订单的异常负责人和作废店铺',
    ],
    boundary: '午间与晚班可能重复覆盖同一订单，不能直接相加。转人工不算自动处理成功，也不计入 F01 已发货亏损。',
  },
  'loss.shipped': {
    label: '已发货',
    source: 'F01 每日按发货日拆分亏损原因。A6 每日更新亏损订单自动调价回执。',
    formulas: [
      '分三桶看建议提至 3%、海外仓清仓或淘汰免涨、直发新店或新品免涨',
      '亏损额 = Σ max(0, −同一可见订单的毛利净额)',
    ],
    boundary: '同单多行先抵扣盈亏。跨桶或跨主管时各自按可见行结算，分组亏损相加可能不等于全盘。免涨仍可能有亏损。',
  },
  'tasks.board': {
    label: '整改与回验',
    source: '派单、提交、延期审批随操作更新。自动待办只聚合 S2 大货调价、S3 未发货、A6 已发货调价三类人工兜底。',
    formulas: [
      '自动卡片按源业务日、责任人和异常类别汇总，卡片数不等于订单数',
      '今日进度 = 今日已完成数 ÷（今日已完成数 + 本人剩余待办数）',
      '次日真数回验按建单基线对比最新指标，判断改善、持平或恶化',
    ],
    boundary: '自动待办不含 7 天准计提。正式整改单所有角色均禁止自验，提交后需由他人验收，延期获批也不代表已完成。',
  },
}
