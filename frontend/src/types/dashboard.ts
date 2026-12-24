import type { DataFreshnessInfo, FloatingTodoItem, ExtensionItemInfo, PageKey, SnapshotSource, SourceStatus } from './navigation'
import type { DailyTrendPoint, JitiTrendPoint } from '../components/MiniCharts'

export interface FilterOptions {
  supervisors: string[]
  departments: string[]
  platforms: string[]
  countries: string[]
  goods_tiers?: string[]
  warehouse_types?: string[]
}

export interface PlatformMixItem {
  platform: string
  revenue_cny: number
  pct: number
  color: string
}

export interface RateHealthItem {
  key: string
  label: string
  value_pct: number
  prev3_pct?: number
  delta_pp?: number
  is_risk: boolean
}

export interface PalletProvisionKpi {
  prov_amount_cny: number
  prov_to_revenue_pct: number | null
  prov_to_stock_pct: number | null
  overall_status: 'green' | 'amber' | 'red' | 'gray'
  pre_warning_amount_cny: number
  prov_sku_count?: number
  pre_warning_sku_count?: number
}

export interface OverviewKpis {
  revenue_cny: number
  order_cnt: number
  shipped_qty: number
  aov_cny: number
  active_shop_count: number
  total_shop_count: number
  platform_mix: PlatformMixItem[]
  deadstock_margin_pct: number
  online_margin_pct: number
  deadstock_delta_3d_pp: number
  online_delta_3d_pp: number
  normal_margin_pct: number
  clearance_margin_pct: number
  ad_rate_pct: number
  refund_rate_pct: number
  rate_health: RateHealthItem[]
  normal_loss_count: number
  normal_loss_cny: number
  normal_loss_share_pct: number
  total_loss_cny: number
  stock_value_cny: number
  sku_count: number
  overseas_available_total: number
  public_pool_total: number
  aging_180_value_cny: number
  aging_180_pct: number
  accrual_value_cny: number
  pallet_provision?: PalletProvisionKpi | null
  clearance_target_cny: number
  clearance_consumed_cny: number
  clearance_rate_pct: number
  clearance_time_progress_pct: number
  clearance_lag_count: number
  weekly_listing_rate_pct: number
  avg_utilization_7d_pct: number
  zero_order_7d_shop_count: number
}

export interface RiskRadarEntry {
  key: string
  metric_key: string
  supervisor_name: string
  platform: string
  country: string
  country_zh: string
  metric_label: string
  current_pct: number
  prev3_pct: number
  delta_pp: number
  revenue_cny: number
  top_shop: string
  top_operator: string
  impact_score: number
}

export interface RiskRadar {
  biz_date?: string
  risks: RiskRadarEntry[]
  improvements: RiskRadarEntry[]
  total_risk_count: number
  total_improvement_count: number
  rule_note: string
}

export interface MarginDragItem {
  supervisor_name: string
  platform: string
  country: string
  revenue_latest_cny: number
  profit_latest_cny: number
  profit_base_avg_cny: number
  delta_profit_cny: number
  margin_latest_pct: number
  delta_margin_pp: number
  main_driver: string
}

export interface MarginDragRanking {
  basis: string
  compare: string
  total_drag_cny: number
  items: MarginDragItem[]
}

export interface StockAgeBucket {
  label: string
  color: string
  stock_value_cny: number
  sku_count: number
  pct: number
}

export interface GoodsTierBucket {
  tier: string
  color: string
  revenue_cny: number
  margin_pct: number
  stock_value_cny: number
}

export interface SupervisorSummaryRow {
  supervisor_name: string
  member_count: number
  order_cnt: number
  revenue_cny: number
  deadstock_margin_pct: number
  online_margin_pct: number
  ad_rate_pct: number
  refund_rate_pct: number
  normal_loss_cny: number
  clearance_rate_pct: number
  weekly_listing_rate_pct: number
  risk_count: number
}

export interface TeamLeaderboardRow {
  operator_name: string
  supervisor_name: string
  unit_name: string
  goods_tier: string
  order_cnt: number
  revenue_cny: number
  deadstock_margin_pct: number
  online_margin_pct: number
  normal_margin_pct: number
  ad_rate_pct: number
  refund_rate_pct: number
  loss_cny: number
  clearance_target_cny: number
  clearance_consumed_cny: number
  clearance_rate_pct: number
  weekly_listing_rate_pct: number
  band: string
}

export interface OverviewResponse {
  data_scope: Record<string, unknown>
  biz_date: string
  slice_label: string
  data_freshness: DataFreshnessInfo
  filter_options: FilterOptions
  kpis: OverviewKpis
  risk_radar: RiskRadar
  margin_drag_ranking?: MarginDragRanking | null
  daily_trend: DailyTrendPoint[]
  stock_age_buckets: StockAgeBucket[]
  goods_tier_buckets: GoodsTierBucket[]
  supervisor_summary: SupervisorSummaryRow[]
  team_leaderboard: TeamLeaderboardRow[]
}

export interface ShopMetricRow {
  multiple_operators: boolean
  shop_name: string
  country: string
  platform: string
  goods_tier: string
  warehouse_type: string
  unit_name: string
  supervisor_name: string
  operator_name: string
  order_cnt: number
  shipped_qty: number
  revenue_cny: number
  real_profit_cny: number
  aov_cny: number
  deadstock_margin_pct: number
  online_margin_pct: number
  margin_delta_3d_pp: number
  ad_rate_pct: number
  refund_rate_pct: number
  loss_count: number
  normal_loss_cny: number
  is_3pf: boolean
  is_vn3pf: boolean
  open_days: number
  has_listing_snapshot: boolean
  total_listings: number
  effective_listings: number
  hot_listings: number
  new_listings_90d: number
  weekly_listing_target: number
  weekly_listing_actual: number
  weekly_listing_rate_pct: number
  utilization_7d_pct: number
  is_zero_order_7d: boolean
  active_task_id: number | null
  active_task_status: string | null
}

export interface ShopsResponse {
  start_date: string
  end_date: string
  items: ShopMetricRow[]
  total: number
  scene: string
  scene_counts: Record<string, number>
  data_scope?: Record<string, unknown>
}

export type SkuSortKey = 'stock_value' | 'prov_amount' | 'pre_amount' | 'sku' | 'goods_tier'
  | 'stock_age_days' | 'listing_days' | 'overseas_qty' | 'daily_sales' | 'sales_30d' | 'dos_days'
  | 'unit_cost' | 'overstock_qty' | 'retain_days' | 'pre_days_left' | 'margin_pct' | 'shop_name'

export interface SkuPalletRow {
  id: number
  country: string
  platform: string
  shop_name: string
  sku: string
  goods_tier: string
  warehouse_type: string
  inventory_bucket: string
  plm_position: string
  unit_name: string
  supervisor_name: string
  operator_name: string
  listing_days: number
  stock_age_days: number
  is_broken_zero: boolean
  daily_sales: number
  sales_30d_qty: number
  overseas_available_qty: number
  public_pool_qty: number
  overseas_in_transit_qty: number
  local_overseas_qty: number
  spot_total_qty: number
  stock_value_cny: number
  turnover_days: number
  margin_rate: number
  is_accrual: boolean
  stock_alert: string
  special_tag: string
  dispatched_item_id: number | null
  // N1 §5.4 新增月度计提字段（优雅兼容可选）
  overseas_onhand_qty?: number
  unit_cost_cny?: number
  prov_eligible?: boolean
  prov_retain_days?: number
  prov_retain_qty?: number
  prov_excess_qty?: number
  prov_amount_cny?: number
  prov_pre_warning?: boolean
  prov_pre_amount_cny?: number
  days_to_threshold?: number | null
  health_bucket?: 'healthy' | 'new_le60' | 'slow_warning' | 'provision'
}

export interface SkusResponse {
  items: SkuPalletRow[]
  total: number
  page: number
  page_size: number
  scene: string
  scene_counts: Record<string, number>
  data_scope?: Record<string, unknown>
}

export interface ClearanceTierComp {
  goods_tier: string
  label: string
  color: string
  sku_count: number
  spot_qty: number
  stock_value_cny: number
  target_value_cny: number
  consumed_value_cny: number
  rate_pct: number
}

export interface ClearanceProgressRow {
  id: number
  operator_name: string
  supervisor_name: string
  goods_tier: string
  target_value_cny: number
  consumed_value_cny: number
  clearance_sales_cny: number
  rate_pct: number
  gap_to_pace_pp: number
  accrual_stock_value_cny: number
  zero_sales_accrual_count: number
  band: string
}

export interface ClearanceLedgerEntry {
  id: number
  entry_date: string
  sku: string
  country: string
  country_code?: string
  positioning: string
  lock_platform: string
  status: string
  reason: string
  creator_name: string
}

export interface ClearanceResponse {
  time_progress_pct: number
  tier_comparison: ClearanceTierComp[]
  jiti_trend: JitiTrendPoint[]
  progress_items: ClearanceProgressRow[]
  ledger: {
    state: 'ready' | 'stale' | 'missing' | 'invalid'
    captured_at: string | null
    matched: number
    page: number
    page_size: number
    total: number
    active_count: number
    dingtalk_sheet_url: string
    items: ClearanceLedgerEntry[]
  }
}

export interface LossSupervisorRank {
  supervisor_name: string
  loss_cny: number
  order_count: number
}

export interface LossOrderRow {
  id: number
  biz_date: string
  order_id: string
  country: string
  platform: string
  shop_name: string
  sku: string
  operator_name: string
  supervisor_name: string
  exempt_label: string
  loss_driver: string
  revenue_cny: number
  gross_profit_cny: number
  ad_fee_cny: number
  refund_cny: number
  dispatched_item_id: number | null
}

export interface LossesResponse {
  bucket_filter?: string
  total: number
  page: number
  page_size: number
  summary: {
    total_orders?: number
    total_count?: number
    total_loss_cny?: number
    normal_loss_count?: number
    normal_loss_cny?: number
    top_drivers?: { driver: string; count: number }[]
  }
  bucket_counts: Record<string, number>
  supervisor_ranking: LossSupervisorRank[]
  items: LossOrderRow[]
}

export interface TasksItemsResponse {
  summary: {
    total?: number
    open?: number
    overdue?: number
    improved?: number
  }
  items: FloatingTodoItem[]
  extensions?: ExtensionItemInfo[]
}

export interface TasksReviewResponse {
  kpis: {
    total?: number
    verified_count?: number
    closure_rate_pct?: number
    effect_improved_count?: number
    effect_checked_count?: number
    effect_improved_rate_pct?: number | null
    on_time_rate_pct?: number | null
    overdue_count?: number
    pending_extension_count?: number
  }
  by_category: {
    category: string
    total: number
    open: number
    verified: number
    improved: number
  }[]
  extensions: ExtensionItemInfo[]
}

export interface AssigneeOption {
  id: number
  display_name: string
  role: string
  department_name?: string
  supervisor_name?: string
}

export interface AutomationSnapshotHealth {
  key: string
  label: string
  status: SourceStatus
  env_var: string
  file_path: string
  file_name: string
  generated_at: string | null
  parsed_at: string | null
  age_hours: number | null
  stale_after_hours: number
  row_counts: Record<string, number | string>
  message: string
}

export interface WarehouseCoverageRange {
  start?: string | null
  end?: string | null
  days?: number
  count?: number
}

export interface WarehouseCoverage {
  shipment?: WarehouseCoverageRange
  order?: WarehouseCoverageRange
  sku_daily?: WarehouseCoverageRange
  loss_orders?: WarehouseCoverageRange
  finance_months?: string[]
  pallet_snapshot_date?: string | null
  jiti?: WarehouseCoverageRange
}

export interface WarehouseOwnerMatch {
  distinct_salespersons?: number
  matched?: number
  unmatched?: number
  departed?: number
  open_anomalies?: number
}

export interface WarehouseReconcileMetric {
  key: string
  label: string
  benchmark_cny: number | null
  bundle_cny: number | null
  db_cny: number | null
  diff_cny: number
  pass: boolean
}

export interface WarehouseReconcileDay {
  biz_date: string
  status: 'pass' | 'fail' | string
  has_benchmark: boolean
  max_abs_diff_cny: number
  metrics: WarehouseReconcileMetric[]
}

export interface WarehouseReconciliation {
  status: 'pass' | 'fail' | string
  tolerance_cny: number
  checked_at: string | null
  days: WarehouseReconcileDay[]
}

export interface WarehouseBundleInfo {
  file_name: string
  file_path: string | null
  exists: boolean
  size_bytes: number
  sha256: string | null
}

export interface WarehouseSyncHealth {
  mode: 'warehouse' | 'synthetic'
  status: SourceStatus
  schema_version: string | null
  synced_at: string | null
  extracted_at: string | null
  data_as_of: string | null
  age_hours: number | null
  stale_after_hours: number
  coverage: WarehouseCoverage
  table_counts: Record<string, number>
  owner_match: WarehouseOwnerMatch
  reconciliation: WarehouseReconciliation
  bundle: WarehouseBundleInfo
  can_import: boolean
  last_error: string
}

export interface WarehouseImportResponse {
  ok: boolean
  dry_run: boolean
  mode: 'warehouse' | 'synthetic'
  synced_at: string | null
  duration_ms: number
  table_counts: Record<string, number>
  reconciliation: WarehouseReconciliation
  owner_match: WarehouseOwnerMatch
}

export interface AdminSyncHealthResponse {
  all_critical_ready: boolean
  warehouses: any[]
  pipelines: any[]
  automation_snapshots?: AutomationSnapshotHealth[]
  clearance_ledger?: Pick<ClearanceResponse['ledger'], 'state' | 'captured_at' | 'total' | 'active_count'> & {
    stale_after_hours: number
  }
  warehouse_sync?: WarehouseSyncHealth
}

/* ============= §5.24 GET /api/automation/cron-hub (M7 6大定时任务全景) ============= */

export interface CronHubSummary {
  total_jobs: number
  fresh_count: number
  stale_count: number
  missing_count: number
  error_count?: number
  active_strategy_count: number
}

export interface CronHubMetricItem {
  label: string
  value: string | number
}

export interface CronHubJobItem {
  key:
    | 'daily_blank_backfill'
    | 'weekly_positioning'
    | 'monday_reprice'
    | 'big_goods_20d_sync'
    | 'unshipped_twice_daily'
    | 'shipped_loss_daily'
    | string
  code: string
  name: string
  category: 'positioning' | 'reprice' | 'clearance' | 'loss' | string
  schedule: string
  status: SourceStatus
  last_run_at: string | null
  biz_date: string | null
  age_hours: number | null
  stale_after_hours: number | null
  file_name: string
  file_path?: string | null
  headline: string
  metrics?: CronHubMetricItem[]
  link_url?: string | null
  target_page?: PageKey | string | null
  message?: string | null
}

export interface CronHubStrategyItem {
  strategy_id: string
  account: string
  pipeline: string
  pair_count: number | null
  submitted_at: string | null
  turned_off: boolean
  turned_off_at: string | null
  status?: string | null
  note?: string | null
}

export interface CronHubStrategyRegistry {
  source?: Partial<SnapshotSource> & {
    status?: SourceStatus
    file_name?: string
    generated_at?: string | null
    message?: string
  }
  total: number
  active_count: number
  turned_off_count: number
  items: CronHubStrategyItem[]
}

export interface CronHubResponse {
  generated_at: string | null
  summary: CronHubSummary
  jobs: CronHubJobItem[]
  strategy_registry?: CronHubStrategyRegistry | null
}

/* ============= §5.32 / §5.33 / §5.34 M10 定时任务日志、钉钉外发器与批量改密 ============= */

export interface AutomationRunHistoryItem {
  run_id: string
  biz_date: string
  ran_at: string | null
  status: string
  summary: string
}

export interface AutomationJobLogResponse {
  job_key: string
  code: string
  label: string
  status: SourceStatus
  log_file_name: string
  file_path?: string | null
  updated_at: string | null
  file_size_bytes: number
  line_count: number
  truncated: boolean
  lines: string[]
  run_history: AutomationRunHistoryItem[]
  message: string
}

export interface DingtalkDispatcherStatus {
  configured: boolean
  dry_run: boolean
  allowlist_enabled: boolean
  allowlist_count: number
  public_base_url: string
  missing_creds: string[]
  counts: {
    pending_hermes_bot: number
    sandbox_logged: number
    sent: number
    failed: number
    unknown: number
  }
}

export interface BatchResetPasswordItem {
  user_id: number
  login_name: string
  display_name: string
  role: string
  department_name: string
  temp_password: string
}
