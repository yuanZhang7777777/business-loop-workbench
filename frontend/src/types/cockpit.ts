import type { DataFreshnessInfo, DispatchDraft } from './navigation'

export type CockpitGranularity = 'day' | 'week'
export type MetricDirection = 'up_good' | 'up_bad' | 'neutral'
export type RedlineStatus = 'pass' | 'watch' | 'breach' | 'na'
export type WarehouseRowKey = 'all' | 'overseas' | 'direct'
export type RankSort = 'revenue' | 'real_profit' | 'real_margin'

export interface CockpitQueryParams {
  date?: string
  granularity: CockpitGranularity
  operator?: string
}

export interface Compare {
  base: number | null
  delta: number | null
  delta_pct: number | null
  delta_pp: number | null
}

export interface Metric {
  value: number | null
  vs_prev: Compare | null
  vs_last_week: Compare | null
  direction: MetricDirection
}

export interface PeriodRange {
  start_date: string
  end_date: string
  label: string
}

export interface CockpitPeriod {
  granularity: CockpitGranularity
  anchor_date: string
  start_date: string
  end_date: string
  label: string
  prev: PeriodRange | null
  last_week: PeriodRange | null
}

export interface CockpitLayout {
  columns: 3 | 4
  org_column_visible: boolean
  is_personal: boolean
  scope_label: string
  focus_operator: string | null
}

export interface CockpitRules {
  loss_order_share_redline_pct: number
  loss_amount_share_redline_pct: number
  watch_ratio: number
  noise_min_revenue_cny: number
}

export interface CockpitMeta {
  biz_date_latest: string
  date_options: string[]
  operator_options: { name: string; supervisor_name: string }[]
  platform_options: string[]
  layout: CockpitLayout
  data_mode: 'synthetic' | 'warehouse' | 'unknown'
  data_freshness: DataFreshnessInfo
  data_scope: Record<string, unknown>
  rules: CockpitRules
}

// 板块 1–2
export interface OrderRow {
  key: WarehouseRowKey
  label: string
  order_cnt: Metric
  order_amount_cny: Metric
  revised_profit_cny: Metric
  revised_margin_pct: Metric
  avg_order_value_cny: Metric
  loss_order_cnt: Metric
  loss_order_share_pct: Metric
  loss_order_status: RedlineStatus
  loss_amount_cny: Metric
  loss_amount_share_pct: Metric
  loss_amount_status: RedlineStatus
}

export interface ShipmentRow {
  key: WarehouseRowKey
  label: string
  revenue_cny: Metric
  order_cnt: Metric
  gross_profit_cny: Metric
  gross_margin_pct: Metric
  ad_spend_cny: Metric
  real_profit_cny: Metric
  real_margin_pct: Metric
}

export interface CockpitSummary {
  meta: CockpitMeta
  period: CockpitPeriod
  orders: { basis_label: string; rows: OrderRow[] }
  shipments: { basis_label: string; rows: ShipmentRow[] }
}

// 板块 3
export interface AxisSpec {
  min: number
  max: number
  step: number
  ticks: number[]
  labels: string[]
  unit: 'cny' | 'pct'
  divisor: 1 | 10000
}

export interface TrendDay {
  date: string
  revenue_cny: number | null
  real_profit_cny: number | null
  real_profit_pos_cny: number | null
  real_profit_neg_cny: number | null
  real_margin_pct: number | null
  order_cnt: number | null
}

export interface ShopRankRow {
  multiple_operators: boolean
  shop_name: string
  owner_name: string
  supervisor_name: string
  platform: string
  country: string
  revenue_cny: number
  real_profit_cny: number
  real_margin_pct: number | null
  order_cnt: number
  row_key?: string
  dispatched_item_id?: number | null
}

export interface SkuRankRow {
  sku: string
  product_name: string
  category_l1: string
  shipped_qty: number
  revenue_cny: number
  real_profit_cny: number
  real_margin_pct: number | null
  main_shop_name: string
  owner_name: string
}

export interface CategoryRow {
  category_l1: string
  revenue_cny: number
  shipped_qty: number
  share_pct: number | null
  real_margin_pct: number | null
}

export interface CountryShareRow {
  country: string
  label: string
  revenue_cny: number
  share_pct: number | null
  real_margin_pct: number | null
}

export interface OrgRow {
  name: string
  supervisor_name?: string
  revenue_cny: number
  real_profit_cny: number
  real_margin_pct: number | null
  order_cnt: number
}

export interface CockpitInsights {
  period: CockpitPeriod
  trend: {
    basis_label: string
    days: TrendDay[]
    axis: { left: AxisSpec; right: AxisSpec }
  }
  shops: {
    ranking: Record<RankSort, ShopRankRow[]>
    loss_top: ShopRankRow[]
  }
  products: {
    ranking: Record<RankSort, SkuRankRow[]>
    category_top: CategoryRow[]
  }
  countries: {
    items: CountryShareRow[]
    margin_extremes: {
      min_revenue_cny: number
      top: ShopRankRow[]
      bottom: ShopRankRow[]
    }
  }
  org: {
    departments: OrgRow[]
    groups: OrgRow[]
    salespeople: OrgRow[]
  } | null
}

// 板块 4
export interface OwnerShop {
  shop_name: string
  owner_name: string
  supervisor_name: string
  platform: string
  country: string
}

export interface RefundSkuRow {
  row_key: string
  sku: string
  product_name: string
  category_l1: string
  refund_rate_pct: number | null
  refund_cny: number
  revenue_cny: number
  shipped_qty: number
  main_shop: OwnerShop
  shop_count: number
  dispatched_item_id: number | null
}

export interface CockpitRefundSkus {
  period: CockpitPeriod
  basis_label: string
  min_revenue_cny: number
  sites: { key: string; label: string; sku_count: number }[]
  items_by_site: Record<string, RefundSkuRow[]>
  layout: { is_personal: boolean; label: string }
}

// 板块 5
export type HeatGroupKey = 'gmv' | 'loss' | 'order' | 'prod'

export interface HeatCell {
  date: string
  value: number | null
  dod_delta: number | null
  dod_pct: number | null
  level: 0 | 1 | 2 | 3 | 4 | null
  polarity: 'pos' | 'neg' | 'zero' | null
}

export interface HeatRow {
  key: string
  name: string
  sub_label: string
  owner_name: string
  supervisor_name: string
  sum_7d: number | null
  cells: HeatCell[]
}

export interface HeatGroup {
  key: HeatGroupKey
  label: string
  tone: 'green' | 'red' | 'blue' | 'amber'
  unit: 'cny' | 'count'
  total_rows: number
  rows: HeatRow[]
}

export interface OrderSwingRow {
  row_key: string
  shop_name: string
  owner_name: string
  supervisor_name: string
  platform: string
  country: string
  current_orders: number
  baseline_orders: number
  delta: number
  delta_pct: number | null
  dispatched_item_id: number | null
}

export interface CockpitHeatmap {
  period: CockpitPeriod
  basis_label: string
  dates: string[]
  groups: HeatGroup[]
  order_swings: {
    basis_label: string
    baseline_label: string
    min_orders: number
    surge: OrderSwingRow[]
    drop: OrderSwingRow[]
  }
}

// 板块 6
export type FinanceColumnKey =
  | 'revenue_cny'
  | 'refund_cny'
  | 'platform_fee_cny'
  | 'marketing_fee_cny'
  | 'product_ad_fee_cny'
  | 'gross_profit_cny'
  | 'real_profit_cny'

export interface FinanceCell {
  amount: number | null
  pct: number | null
}

export interface FinanceNode {
  key: string
  label: string
  level: 0 | 1 | 2
  cells: Record<FinanceColumnKey, FinanceCell>
  real_margin_pct: number | null
  children: FinanceNode[]
}

export interface CockpitFinanceMonthly {
  month: string
  month_options: { month: string; label: string; is_partial: boolean }[]
  dimension: 'platform' | 'department'
  columns: {
    key: FinanceColumnKey | 'real_margin_pct'
    label: string
    pct_basis: 'root_revenue' | 'row_revenue' | null
  }[]
  roots: FinanceNode[]
  data_mode: 'synthetic' | 'warehouse' | 'unknown'
  data_scope: Record<string, unknown>
}

// 板块 4–6 容器（FE-B 实现，FE-A 只挂载）
export interface CockpitFocus {
  kind: 'shop_loss' | 'sku_refund' | 'order_drop' | 'order_surge'
  date: string
  site?: string
  key: string
  raw: string
}

export interface CockpitLowerBoardsProps {
  params: CockpitQueryParams
  layout: CockpitLayout
  canDispatch: boolean
  focus: CockpitFocus | null
  focusNonce?: number
  onDispatch: (drafts: DispatchDraft[]) => void
  onFocusResolved: (found: boolean) => void
}
