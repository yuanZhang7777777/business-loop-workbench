import type { DashboardTabKey, PageKey } from '../types/navigation'

export type DomainKey = 'domain.perf' | 'domain.pallet' | 'domain.loss' | 'domain.tasks'

export const DEFAULT_PAGE: PageKey = 'perf.overview'

export const PAGE_HASH_MAP: Record<PageKey, string> = {
  'perf.overview': '#/perf/overview',
  'perf.shops': '#/perf/shops',
  'pallet.health': '#/pallet/health',
  'pallet.skus': '#/pallet/skus',
  'pallet.panel_trend': '#/pallet/panel-trend',
  'pallet.clearance': '#/pallet/clearance',
  'pallet.repricing': '#/pallet/repricing',
  'loss.unshipped': '#/loss/unshipped',
  'loss.shipped': '#/loss/shipped',
  'tasks.items': '#/tasks',
  'tasks.review': '#/tasks/review',
  admin: '#/admin',
}

export const PAGE_TITLES: Record<PageKey, string> = {
  'perf.overview': '经营总览与风险雷达',
  'perf.shops': '店铺经营与刊登动销',
  'pallet.health': '货盘健康度总览',
  'pallet.skus': '全量商品货盘 (SKU×国)',
  'pallet.panel_trend': '全量货盘极速趋势',
  'pallet.clearance': '清仓与淘汰专项',
  'pallet.repricing': '定位与自动调价追踪',
  'loss.unshipped': '未发货亏损与缺货自动化',
  'loss.shipped': '已发货亏损订单归因',
  'tasks.items': '整改待办流转',
  'tasks.review': '延期审批与效果复盘',
  admin: '后台与数据治理',
}

export const LEGACY_TAB_TO_PAGE: Record<DashboardTabKey, PageKey> = {
  overview: 'perf.overview',
  shops: 'perf.shops',
  skus: 'pallet.skus',
  clearance: 'pallet.clearance',
  losses: 'loss.shipped',
}

const HASH_PATH_TO_PAGE: Record<string, PageKey> = {
  '/perf/overview': 'perf.overview',
  '/perf/shops': 'perf.shops',
  '/pallet/health': 'pallet.health',
  '/pallet/skus': 'pallet.skus',
  '/pallet/panel-trend': 'pallet.panel_trend',
  '/pallet/clearance': 'pallet.clearance',
  '/pallet/repricing': 'pallet.repricing',
  '/loss/unshipped': 'loss.unshipped',
  '/loss/shipped': 'loss.shipped',
  '/tasks': 'tasks.items',
  '/tasks/items': 'tasks.items',
  '/tasks/review': 'tasks.review',
  '/admin': 'admin',
}

export function isPageKey(val: string | null | undefined): val is PageKey {
  return Boolean(val && val in PAGE_HASH_MAP)
}

export function mapLegacyTabToPage(tab?: string | null): PageKey {
  if (!tab) return DEFAULT_PAGE
  if (isPageKey(tab)) return tab
  return LEGACY_TAB_TO_PAGE[tab as DashboardTabKey] || DEFAULT_PAGE
}

export function getDomainKeyForPage(page: PageKey): DomainKey | null {
  if (page.startsWith('perf.')) return 'domain.perf'
  if (page.startsWith('pallet.')) return 'domain.pallet'
  if (page.startsWith('loss.')) return 'domain.loss'
  if (page.startsWith('tasks.')) return 'domain.tasks'
  return null
}

export interface ParsedHashRoute {
  page: PageKey
  taskId?: number
  params: Record<string, string>
  isLegacy?: boolean
}

export function parseHashRoute(rawHash: string): ParsedHashRoute {
  const hash = (rawHash || '').trim()
  if (!hash || hash === '#' || hash === '#/') {
    return { page: DEFAULT_PAGE, params: {} }
  }

  const stripped = hash.startsWith('#') ? hash.slice(1) : hash
  const [rawPath, rawQuery = ''] = stripped.split('?')
  const path = rawPath.startsWith('/') ? rawPath : `/${rawPath}`
  const qs = new URLSearchParams(rawQuery)
  const params: Record<string, string> = {}
  qs.forEach((v, k) => {
    if (v !== '') params[k] = v
  })

  // 兼容存量 Hermes 机器人深链 #/tasks/:id
  const mTask = path.match(/^\/tasks\/(\d+)$/)
  if (mTask) {
    return { page: 'tasks.items', taskId: Number(mTask[1]), params }
  }

  // 兼容旧扁平看板链接 #/dash?tab=overview|shops|skus|clearance|losses&q=...
  if (path === '/dash' || path === '/dashboard') {
    const mapped = mapLegacyTabToPage(params.tab)
    delete params.tab
    return { page: mapped, params, isLegacy: true }
  }

  const matched = HASH_PATH_TO_PAGE[path]
  if (matched) {
    return { page: matched, params }
  }

  return { page: DEFAULT_PAGE, params }
}

export function buildHashUrl(page: PageKey, params?: Record<string, string | undefined | null>): string {
  const base = PAGE_HASH_MAP[page] || PAGE_HASH_MAP[DEFAULT_PAGE]
  if (!params) return base
  const qs = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== '') {
      qs.set(k, String(v))
    }
  })
  const query = qs.toString()
  return query ? `${base}?${query}` : base
}
