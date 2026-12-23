export type PageKey =
  | 'perf.overview'
  | 'perf.shops'
  | 'pallet.health'
  | 'pallet.skus'
  | 'pallet.panel_trend'
  | 'pallet.clearance'
  | 'pallet.repricing'
  | 'loss.unshipped'
  | 'loss.shipped'
  | 'tasks.items'
  | 'tasks.review'
  | 'admin'

export type DashboardTabKey = 'overview' | 'shops' | 'skus' | 'clearance' | 'losses'

export type Tone = 'green' | 'amber' | 'red' | 'blue' | 'gray'

export type TargetStatus = 'pass' | 'watch' | 'breach' | 'na'

export type SourceStatus = 'fresh' | 'stale' | 'missing' | 'error'

export type SourceCategory =
  | 'risk_alert'
  | 'loss_order'
  | 'shop_listing'
  | 'clearance_lag'
  | 'inventory_alert'
  | 'reprice_failed'
  | 'unshipped_loss'
  | 'pallet_accrual'
  | 'manual'

export interface SnapshotSource {
  key: string
  label: string
  status: SourceStatus
  generated_at: string | null
  data_as_of: string | null
  file_name: string
  file_path?: string
  parsed_at: string | null
  age_hours: number | null
  stale_after_hours: number
  message: string
}

export interface GlobalFilters {
  days: number
  supervisor: string
  department: string
  platform: string
  country: string
  pallet: 'all' | 'normal' | 'clearance'
  goods_tier: string
  warehouse_type: string
  age_bucket: 'all' | 'new_60' | 'old_60'
  accrual_only: boolean
}

export interface FocusTarget {
  page: PageKey
  search?: string
  scene?: string
  country?: string
  highlight?: string
  runDay?: string
  shift?: string
  sourceTaskId?: number
  sourceTitle?: string
  nonce: number
}

export interface DataLinkInfo {
  page?: PageKey
  tab?: DashboardTabKey
  search?: string
  scene?: string
  country?: string
  highlight?: string
  run_day?: string
  shift?: string
  label: string
}

export interface DashboardJumpTarget {
  tab: DashboardTabKey
  page?: PageKey
  search?: string
  scene?: string
  country?: string
  highlight?: string
  sourceTaskId?: number
  sourceTitle?: string
  nonce: number
}

export interface DispatchDraft {
  assignee_name: string
  title: string
  source_category: SourceCategory
  shop_name?: string
  sku?: string
  country?: string
  platform?: string
  note?: string
  baseline_metric_label?: string
  baseline_metric_value?: string
  sku_record_id?: number | null
  loss_order_id?: number | null
  ref_key?: string
  data_page?: PageKey
  highlight_key?: string
  extra?: Record<string, unknown>
}

export interface WorkItemEventInfo {
  id: number
  actor_name: string
  action: string
  note: string
  created_at: string | null
}

export interface FloatingTodoItem {
  id: number
  item_type: string
  is_daily_routine: boolean
  can_quick_done: boolean
  can_undo: boolean
  source_category: string
  source_category_label?: string
  country: string
  platform: string
  shop_name: string
  sku: string
  title: string
  assignee_id: number | null
  assignee_name: string
  supervisor_name: string
  status: string
  note: string
  latest_submit_note?: string
  baseline_metric_label?: string
  baseline_metric_value?: string
  current_metric_value?: string
  effect_status?: string
  effect_summary?: string
  deadline_at: string | null
  resolved_at?: string | null
  is_overdue: boolean
  has_pending_extension?: boolean
  allowed_actions: string[]
  events?: WorkItemEventInfo[]
  metrics: Record<string, any>
  data_link: DataLinkInfo
}

export interface ExtensionItemInfo {
  id: number
  work_item_id: number
  work_item_title: string
  applicant_id: number
  applicant_name: string
  approver_id: number | null
  approver_name: string
  escalated_to_managers: boolean
  new_deadline_at: string | null
  reason: string
  status: string
  decision_note: string
  can_decide: boolean
  created_at: string | null
}

export interface FloatingTodoSummary {
  today_progress: { completed_today: number; remaining_today: number; total_today: number }
  open_task_count: number
  my_todo_count: number
  to_verify_count: number
  pending_extension_count: number
  overdue_count: number
  total_badge_count: number
  truncated?: boolean
  my_todo_tasks: FloatingTodoItem[]
  to_verify_tasks: FloatingTodoItem[]
  pending_extensions: ExtensionItemInfo[]
  open_tasks: FloatingTodoItem[]
}

export interface DataFreshnessInfo {
  warehouse_imported_at?: string | null
  noncritical_issue_count?: number
  ready: boolean
  issue_count: number
  latest_sync_at: string | null
  latest_date: string
}
