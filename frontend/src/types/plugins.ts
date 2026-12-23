import type { PageKey, SourceStatus } from './navigation'

export type PluginKind = 'embedded_app' | 'data_receipt'

export type PluginStatus = SourceStatus | 'disabled'

export interface PluginEntry {
  id: string
  code: string
  kind: PluginKind
  name: string
  description: string
  upstream_repo: string
  mount_page: PageKey | string
  route_hash: string
  embed_url?: string | null
  enabled: boolean
  status: PluginStatus
  latest_day: string | null
  generated_at: string | null
  age_hours: number | null
  stale_after_hours: number
  headline: string
  supports_dispatch: boolean
  scope_mode: string
  message: string
}

export interface PluginRegistrySummary {
  total: number
  embedded_apps: number
  data_receipts: number
  enabled: number
  fresh: number
  degraded: number
}

export interface PluginRegistryResponse {
  generated_at: string | null
  summary: PluginRegistrySummary
  plugins: PluginEntry[]
}

export interface SkuPanelGroupStat {
  rowCount: number
  latestDay?: string | null
  invDay?: string | null
  [key: string]: unknown
}

export interface SkuPanelDataScope {
  level: 'all' | 'team' | 'self' | string
  tier_label?: string
  label?: string
  visible_user_count?: number
  subordinate_count?: number
}

export interface SkuPanelSummaryStats {
  totalInv?: number
  totalVal?: number
  fin30dPreDeadMargin?: number | null
  [key: string]: unknown
}

export interface SkuPanelStatusResponse {
  plugin_id: string
  enabled: boolean
  status: PluginStatus
  message: string
  embed_url: string
  latest_day: string | null
  generated_at: string | null
  age_hours: number | null
  stale_after_hours: number
  has_finance: boolean
  schema_version: number | null
  finance_schema_version: number | null
  total_rows_unscoped: number
  visible_rows: number
  scope_mode: string
  data_scope: SkuPanelDataScope
  groups: Record<string, SkuPanelGroupStat>
  summary: SkuPanelSummaryStats
}

export interface SkuPanelRefreshResponse extends SkuPanelStatusResponse {
  ok?: boolean
  cleared_cache_entries?: number
}

export interface SkuPanelWbReadyPayload {
  schemaVersion: number
  financeSchemaVersion: number
  latestDay: string
  rowCount: number
  groups?: Record<string, SkuPanelGroupStat>
}

export interface SkuPanelDispatchMetrics {
  latestSales: number | null
  sales7d: number | null
  sales30d: number | null
  latestInv: number | null
  latestVal: number | null
  latestTurnover: number | null
  turnover7d: number | null
  inTransit: number | null
  age: number | null
  fin30dRev: number | null
  fin30dPreDeadMargin: number | null
  fin30dOnlineMargin: number | null
  fin30dMktRate: number | null
  fin30dCostRate: number | null
  fin30dGross1Margin: number | null
  fin7dRev: number | null
  fin7dPreDeadMargin: number | null
  fin7dOnlineMargin: number | null
  fin7dMktRate: number | null
  fin7dCostRate: number | null
  fin7dGross1Margin: number | null
}

export interface SkuPanelWbDispatchPayload {
  note?: string
  taskTitle?: string
  sku: string
  mainSku?: string
  title?: string
  country: string
  bizGroup?: string
  dept?: string
  loc?: string
  seller?: string
  supervisor?: string
  warehouse?: string
  latestDay?: string
  metrics?: Partial<SkuPanelDispatchMetrics>
}
