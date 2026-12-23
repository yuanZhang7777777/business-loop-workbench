import type { SortParams } from '../utils/tableSort'
import type { DataFreshnessInfo, SnapshotSource, TargetStatus, Tone } from './navigation'
import type { DataScopeInfo } from '../context/AuthContext'
import type { LightStatus } from '../components/shared'

/* ========================= §5.3 GET /api/pallet/health ========================= */

export interface ProvisionRuleTier {
  label: string
  retain_days: number
}

export interface ProvisionRuleInfo {
  version: string
  threshold_listing_days: number
  pre_warning_window: [number, number] | number[]
  tiers: ProvisionRuleTier[]
  targets: {
    prov_to_revenue_max_pct: number
    prov_to_stock_max_pct: number
    watch_ratio: number
  }
  revenue_window_days: number
}

export interface PalletHealthSummary {
  sku_count: number
  total_stock_value_cny: number
  overseas_onhand_value_cny: number
  onhand_turnover_days: number | null
  total_turnover_days: number | null
  prov_amount_cny: number
  prov_sku_count: number
  revenue_30d_cny: number
  prov_to_revenue_pct: number | null
  prov_to_stock_pct: number | null
  revenue_target_status: TargetStatus
  stock_target_status: TargetStatus
  overall_status: LightStatus
  pre_warning_sku_count: number
  pre_warning_amount_cny: number
}

export interface PalletHealthBucket {
  key: 'healthy' | 'new_le60' | 'slow_warning' | 'provision' | string
  label: string
  tone: Tone
  stock_value_cny: number
  sku_count: number
  share_pct: number
}

export interface PalletOperatorHealthRow {
  operator_name: string
  total_stock_value_cny?: number
  overseas_onhand_value_cny?: number
  onhand_turnover_days?: number | null
  total_turnover_days?: number | null
  prov_amount_cny: number
  prov_sku_count: number
  revenue_30d_cny?: number
  prov_to_revenue_pct?: number | null
  prov_to_stock_pct?: number | null
  pre_warning_amount_cny: number
  status: LightStatus
}

export interface PalletTeamHealthRow {
  supervisor_name: string
  total_stock_value_cny: number
  overseas_onhand_value_cny: number
  onhand_turnover_days: number | null
  total_turnover_days: number | null
  prov_amount_cny: number
  prov_sku_count: number
  revenue_30d_cny: number
  prov_to_revenue_pct: number | null
  prov_to_stock_pct: number | null
  pre_warning_amount_cny: number
  status: LightStatus
  operators: PalletOperatorHealthRow[]
}

export interface PreWarningSkuRow {
  sku_record_id: number
  sku: string
  country: string
  shop_name: string
  supervisor_name: string
  operator_name: string
  listing_days: number
  days_to_threshold: number
  daily_sales: number
  overseas_onhand_qty: number
  retain_days: number
  retain_qty: number
  projected_prov_amount_cny: number
  dispatched_item_id: number | null
}

export interface PalletHealthFilterOptions {
  supervisors?: string[]
  departments?: string[]
  platforms?: string[]
  countries?: string[]
  goods_tiers?: string[]
  warehouse_types?: string[]
}

export interface PalletHealthResponse {
  biz_date: string
  rule: ProvisionRuleInfo
  summary: PalletHealthSummary
  health_structure: PalletHealthBucket[]
  teams: PalletTeamHealthRow[]
  pre_warning_top: PreWarningSkuRow[]
  filter_options?: PalletHealthFilterOptions
  data_freshness?: DataFreshnessInfo
  data_scope?: Partial<DataScopeInfo>
}

/* ==================== §5.6 GET /api/pallet/repricing-tracking ==================== */

export interface RepriceScenarioHeadline {
  label: string
  effective_pct: number | null
  control_pct: number | null
}

export interface RepriceScenarioMetric {
  key: string
  label: string
  effective: number | null
  control: number | null
  unit?: 'pct' | 'days' | 'qty' | 'cny' | 'pp' | string
}

export interface RepriceScenarioTier {
  tier: string
  sku_count: number
  succeeded_links: number
  delta_daily_pct: number | null
  avg_price_change_pct?: number | null
  control_delta_daily_pct?: number | null
}

export interface RepriceTrajectoryPoint {
  date: string
  phase: string
  all_order_qty: number | null
  effective_order_qty: number | null
  sum_inv?: number | null
}

export interface RepriceScenarioSiteStat {
  site: string
  sku_count: number
  delta_daily_pct: number | null
  succeeded_links?: number
}

export interface RepriceScenario {
  key: 'small_clearance' | 'big_goods_zero_sales' | 'small_profit_raise' | string
  label: string
  sku_count: number | null
  succeeded_links: number | null
  failed_links: number | null
  avg_price_change_pct: number | null
  headline: RepriceScenarioHeadline | null
  metrics?: RepriceScenarioMetric[]
  tiers?: RepriceScenarioTier[]
  trajectory?: RepriceTrajectoryPoint[]
  sites?: RepriceScenarioSiteStat[]
  pending_fields?: string[]
}

export interface BigGoodsExecStatusCounts {
  success: number | null
  failed: number | null
  pending: number | null
  not_entered: number | null
}

export interface BigGoodsExecSiteStat {
  site: string
  total: number
  success: number
  failed: number
  pending: number
  not_entered: number
}

export interface BigGoodsExecReasonStat {
  reason: string
  status: 'failed' | 'pending' | 'not_entered' | string
  count: number
  suggestion: string
}

export interface BigGoodsExecSummary {
  plan_total: number | null
  sku_total: number | null
  sku_with_success: number | null
  status_counts: BigGoodsExecStatusCounts
  site_stats: BigGoodsExecSiteStat[]
  reasons: BigGoodsExecReasonStat[]
}

export interface RepricingTrackingResponse {
  sources: {
    reprice_tracking: SnapshotSource
    big_goods_exec: SnapshotSource
  }
  workbook_url: string | null
  scenarios: RepriceScenario[]
  big_goods_exec: BigGoodsExecSummary | null
}

/* =============== §5.7 GET /api/pallet/repricing-tracking/exceptions =============== */

export type RepriceExceptionStatus = 'open' | 'failed' | 'pending' | 'not_entered'
export type RepriceExceptionGroupBy = 'sku' | 'row'

export interface RepriceExceptionSkuItem {
  row_key: string
  sku: string
  main_sku: string
  product_name: string
  site: string
  country: string
  shop_names: string[]
  supervisor_name: string
  operator_name: string
  owner_user_id: number | null
  owner_match: 'matched' | 'unmatched' | string
  plan_links: number | null
  failed_links: number
  pending_links: number
  not_entered_links: number
  top_reason: string
  reasons: Record<string, number>
  suggestion: string
  target_price: number | null
  dispatched_item_id: number | null
}

export interface RepriceExceptionRowItem {
  row_key: string
  sku: string
  main_sku?: string
  product_name?: string
  site: string
  country?: string
  shop_name: string
  supervisor_name?: string
  operator_name?: string
  owner_user_id?: number | null
  owner_match?: string
  item_model_id: string
  price_before: number | null
  target_price: number | null
  price_after: number | null
  change_pct: number | null
  status: 'failed' | 'pending' | 'not_entered' | 'success' | string
  reason: string
  suggestion?: string
  platform_message: string
  executed_at: string | null
  dispatched_item_id?: number | null
}

export interface RepriceExceptionsQuery extends SortParams {
  status?: RepriceExceptionStatus
  reason?: string
  site?: string
  supervisor?: string
  operator?: string
  search?: string
  group_by?: RepriceExceptionGroupBy
  page?: number
  page_size?: number
}

export interface RepriceExceptionsResponse<T = RepriceExceptionSkuItem> {
  items: T[]
  total: number
  page: number
  page_size: number
  reason_options: string[]
  source: SnapshotSource
}

/* ==================== §5.8 GET /api/pallet/repricing-rules ==================== */

export interface RepricingRuleItem {
  label: string
  value: string
  note?: string
}

export interface RepricingRuleSection {
  key: string
  title: string
  source: string
  effective_date: string
  items: RepricingRuleItem[]
}

export interface RepricingRulesResponse {
  updated_at: string
  sections: RepricingRuleSection[]
}

/* ============= §5.25 GET /api/pallet/positioning-updates (M7 A1-A4) ============= */

export type DailyBlankDetailKind = 'backfill' | 'ledger_sync' | 'skipped'

export interface PositioningUpdatesQuery {
  detail_kind?: DailyBlankDetailKind
  group?: string
  search?: string
  page?: number
  page_size?: number
}

export interface DailyBlankTotals {
  planned_ids: number
  verified_ids: number
  mismatched_count: number
  outside_changed_count: number
  remaining_null_rows: number
  ledger_sync_ids: number
}

export interface DailyBlankGroupStat {
  group: string
  small_planned: number
  small_verified: number
  big_planned: number
  big_verified: number
  ledger_sync_planned: number
  ledger_sync_verified?: number
  remaining_null: number
  skipped_inactive: number
  by_reason?: Record<string, number>
}

export interface DailyBlankDetailItem {
  row_key?: string
  group: string
  goods_type: string
  country: string
  sku: string
  main_sku?: string
  platform: string
  shop_name?: string
  operator_name: string
  supervisor_name?: string
  daily_sales: number | null
  new_position: string
  old_position: string
  rule_source: string
  note?: string
}

export interface DailyBlankDetailsPayload {
  kind: DailyBlankDetailKind | string
  total: number
  page: number
  page_size: number
  counts?: Partial<Record<DailyBlankDetailKind, number>> & Record<string, number>
  items: DailyBlankDetailItem[]
}

export interface DailyBlankSummary {
  run_date: string | null
  completed_at: string | null
  status: string
  weekly_reference_period?: string | null
  ledger_active_keys: number | null
  totals?: Partial<DailyBlankTotals>
  groups?: DailyBlankGroupStat[]
  details?: DailyBlankDetailsPayload | null
}

export interface WeeklyPositioningGroupStat {
  group: string
  selected_4keys: number
  accepted_4keys: number
  rejected_4keys: number
  expected_orig_ids: number
  verified_orig_ids: number
  plm_hard_locked_ids: number
  mismatched_count: number
  outside_changed_count: number
}

export interface WeeklyPositioningR0Sheet {
  online_name?: string
  alidocs_url?: string | null
  row_count?: number
  dm_sent_count?: number
}

export interface WeeklyPositioningSummary {
  period: string | null
  completed_at: string | null
  status?: string
  groups?: WeeklyPositioningGroupStat[]
  r0_sheet?: WeeklyPositioningR0Sheet | null
}

export interface MondayRepriceBatchItem {
  bkey: string
  account: string
  site: string
  country: string
  strategy_id: string | null
  clean_shop_count: number
  skipped_occupied_count: number
  t1_sku_count: number
  tier_counts?: Record<string, number>
  status?: string
}

export interface MondayRepriceSummary {
  period: string | null
  completed_at: string | null
  status: string
  clearance_sku_rows: number | null
  online_sheet_url?: string | null
  batch_count: number
  total_shops: number
  total_t1_skus: number
  tier_totals?: Record<string, number>
  batches?: MondayRepriceBatchItem[]
}

export interface BigGoods20dWindow {
  active: boolean
  day_index: number | null
  total_days: number
  start_date: string | null
  end_date: string | null
}

export interface BigGoods20dDiff {
  sku_row_count: number | null
  zero_inv_count: number | null
  gap_gt0_count: number | null
  inv_total_before: number | null
  inv_total_after: number | null
  inv_total_delta: number | null
  inv_value_before: number | null
  inv_value_after: number | null
  inv_value_delta: number | null
  weighted_turnover_plm_before: number | null
  weighted_turnover_plm_after: number | null
  weighted_turnover_b01_before: number | null
  weighted_turnover_b01_after: number | null
}

export interface BigGoods20dHistoryRow {
  date: string
  day_index: number | null
  inv_value_after: number | null
  inv_value_delta: number | null
  inv_total_after?: number | null
  inv_total_delta?: number | null
  zero_inv_count: number | null
  gap_gt0_count: number | null
  weighted_turnover_plm_after: number | null
  weighted_turnover_b01_after?: number | null
}

export interface BigGoods20dSummary {
  status: string
  run_at: string | null
  note_text?: string | null
  workbook_url?: string | null
  window?: BigGoods20dWindow | null
  diff?: BigGoods20dDiff | null
  history?: BigGoods20dHistoryRow[]
}

export interface PositioningUpdatesResponse {
  sources?: {
    daily_blank?: SnapshotSource
    weekly_positioning?: SnapshotSource
    monday_reprice?: SnapshotSource
    big_goods_20d?: SnapshotSource
  }
  daily_blank?: DailyBlankSummary | null
  weekly_positioning?: WeeklyPositioningSummary | null
  monday_reprice?: MondayRepriceSummary | null
  big_goods_20d?: BigGoods20dSummary | null
  data_scope?: Partial<DataScopeInfo>
}
