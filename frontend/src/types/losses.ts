import type { SortParams } from '../utils/tableSort'
import type { SnapshotSource } from './navigation'

/* =============== §5.9 GET /api/losses/unshipped-automation =============== */

export interface UnshippedShiftOption {
  run_day: string
  shift_key: string
  shift_label: string
  total_orders: number
}

export interface UnshippedRouteGroupStat {
  group: string
  executed_overseas_loss?: number
  executed_total?: number
  [key: string]: string | number | null | undefined
}

export interface UnshippedRouteItem {
  key: 'zhuting_raise' | 'ops_transfer' | 'erp_release' | 'manual_handoff' | string
  label: string
  stats: Record<string, number | null | undefined>
  failed_reasons?: Record<string, number>
  by_group?: UnshippedRouteGroupStat[]
}

export interface UnshippedVoidShopRow {
  row_key: string
  group: string
  shop_name: string
  owner_name: string
  owner_user_id: number | null
  owner_match: 'matched' | 'unmatched' | string
  decider_name: string
  pending_orders: number
  blocked_orders: number
  direct_orders: number
  overseas_orders: number
  est_loss_cny: number | null
  avg_loss_cny: number | null
  guidance: string
  dispatched_item_id: number | null
}

export interface UnshippedExceptionOwnerRow {
  row_key: string
  group: string
  owner_name: string
  owner_user_id: number | null
  owner_match: 'matched' | 'unmatched' | string
  problem_type: string
  pending_orders: number
  howto: string
  dispatched_item_id: number | null
}

export interface UnshippedAutomationCurrent {
  run_day: string
  shift_key: string
  shift_label: string
  applied: boolean
  total_orders: number
  routes: UnshippedRouteItem[]
  void_shops: UnshippedVoidShopRow[]
  exception_owners: UnshippedExceptionOwnerRow[]
}

export interface UnshippedAutomationResponse {
  source: SnapshotSource
  shift_options: UnshippedShiftOption[]
  current: UnshippedAutomationCurrent | null
}

/* ============ §5.10 GET /api/losses/unshipped-automation/orders ============ */

export type UnshippedOrderKind = 'void' | 'exception' | 'zhuting' | 'ops' | 'erp'

export interface UnshippedOrdersQuery extends SortParams {
  run_day?: string
  shift?: string
  kind: UnshippedOrderKind
  shop?: string
  owner?: string
  problem_type?: string
  search?: string
  page?: number
  page_size?: number
}

export type UnshippedOrderRecord = Record<string, string | number | boolean | null | undefined>

export interface UnshippedOrderColumnMeta {
  key: string
  raw_label: string
}

export interface UnshippedOrdersResponse {
  kind: UnshippedOrderKind
  run_day?: string
  shift_key?: string
  shift_label?: string
  items: UnshippedOrderRecord[]
  total: number
  page: number
  page_size: number
  columns?: UnshippedOrderColumnMeta[]
  raw_labels?: Record<string, string>
  raw_label?: Record<string, string>
  erp_search_string?: string | null
  source?: SnapshotSource
}

/* ===== §5.26 GET /api/losses/shipped-automation & /items (M7 A6 日更) ===== */

export type ShippedAutomationItemKind = 'failed' | 'auto_ok' | 'exempt'

export type ShippedAutomationDateOption =
  | string
  | {
      ship_date: string
      label?: string
      total_combinations?: number
      failed_manual_count?: number
    }

export interface ShippedWorkbookSummary {
  failed_manual_count?: number
  succeeded_total_count?: number
  auto_raised_count?: number
  already_ge3_count?: number
  exempt_loss_count?: number
  dedup_unshipped_count?: number
  recalc_not_loss_count?: number
  no_reprice_needed_count?: number
  [key: string]: number | null | undefined
}

export interface ShippedOwnerSummaryRow {
  owner_name: string
  supervisor_name?: string
  owner_user_id?: number | null
  owner_match?: 'matched' | 'unmatched' | string
  group?: string
  failed_count?: number
  manual_count?: number
  sku_count?: number
  combo_count?: number
  order_cnt?: number
  order_count?: number
  total_orders?: number
  recalc_loss_cny?: number | null
  orig_profit_cny?: number | null
  recalc_profit_cny?: number | null
  loss_cny?: number | null
  est_loss_cny?: number | null
  problem_type?: string
  top_problem?: string
  problem_types?: string[] | Record<string, number>
}

export interface ShippedAutomationCurrent {
  ship_date: string
  completed_at?: string | null
  status?: string
  total_combinations?: number | null
  eval_counts?: Record<string, number | null | undefined>
  zhuting_summary?: Record<string, number | string | null | undefined>
  workbook_summary?: ShippedWorkbookSummary | null
  owner_summary?: ShippedOwnerSummaryRow[]
}

export interface ShippedAutomationResponse {
  source?: SnapshotSource
  date_options?: ShippedAutomationDateOption[]
  current?: ShippedAutomationCurrent | null
  data_scope?: Record<string, unknown>
}

export interface ShippedAutomationItem {
  row_key?: string
  ship_date?: string
  group?: string
  owner_name: string
  supervisor_name?: string
  owner_user_id?: number | null
  owner_match?: 'matched' | 'unmatched' | string
  shop_name: string
  sku: string
  platform?: string
  country?: string
  site?: string
  fulfillment?: string
  order_cnt?: number | null
  qty?: number | null
  revenue_cny?: number | null
  orig_profit_cny?: number | null
  recalc_profit_cny?: number | null
  orig_margin_pct?: number | null
  recalc_margin_pct?: number | null
  target_margin_pct?: number | null
  price_before?: number | null
  target_price?: number | null
  price_after?: number | null
  action_result?: string
  exempt_reason?: string
  problem_type?: string
  reason_detail?: string
  howto?: string
  dispatched_item_id?: number | null
}

export interface ShippedAutomationItemsQuery extends SortParams {
  ship_date?: string
  kind?: ShippedAutomationItemKind
  owner?: string
  supervisor?: string
  problem_type?: string
  search?: string
  page?: number
  page_size?: number
}

export interface ShippedAutomationItemsResponse {
  ship_date?: string
  kind: ShippedAutomationItemKind | string
  items: ShippedAutomationItem[]
  total: number
  page: number
  page_size: number
  problem_type_options?: string[]
  counts?: Partial<Record<ShippedAutomationItemKind, number>> & Record<string, number>
  source?: SnapshotSource
  data_scope?: Record<string, unknown>
}
