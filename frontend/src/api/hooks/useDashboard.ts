import type { SortDirection, SortParams } from '../../utils/tableSort'
import { keepPreviousData, useQuery, type QueryClient } from '@tanstack/react-query'
import { apiFetch } from '../client'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type {
  ClearanceResponse,
  FilterOptions,
  LossesResponse,
  OverviewResponse,
  ShopsResponse,
  SkuSortKey,
  SkusResponse,
} from '../../types/dashboard'
import type { DataFreshnessInfo } from '../../types/navigation'

export function useDashboardOverview() {
  const { user } = useAuth()
  const { getQueryParams } = useGlobalFilter()
  const params = getQueryParams()

  return useQuery<OverviewResponse>({
    queryKey: ['dashboard', 'overview', user?.id, params],
    queryFn: ({ signal }) => apiFetch<OverviewResponse>('/api/dashboard/overview', { params, signal }),
    enabled: Boolean(user),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export interface DashboardMeta {
  filter_options: FilterOptions
  data_freshness: DataFreshnessInfo
  biz_date: string
}

/** 供非总览页复用筛选选项（主管/部门等）与数据新鲜度角标 */
export function useDashboardMeta() {
  const { user } = useAuth()
  return useQuery<DashboardMeta>({
    queryKey: ['dashboard', 'meta', user?.id],
    queryFn: ({ signal }) => apiFetch<DashboardMeta>('/api/dashboard/meta', { signal }),
    enabled: Boolean(user),
    staleTime: 5 * 60_000,
  })
}

export function useDashboardShops(scene: string, search: string, drill?: {
  anchor_date: string
  operator?: string
  exact_shop: string
  days: number
}) {
  const { user } = useAuth()
  const { getQueryParams } = useGlobalFilter()
  const params = getQueryParams({ scene, search, ...drill })
  if (drill) {
    delete params.warehouse_type
    delete params.age_bucket
    delete params.accrual_only
  }

  return useQuery<ShopsResponse>({
    queryKey: ['dashboard', 'shops', user?.id, params],
    queryFn: ({ signal }) => apiFetch<ShopsResponse>('/api/dashboard/shops', { params, signal }),
    enabled: Boolean(user),
    staleTime: 60_000,
  })
}

export function useDashboardSkus(
  scene: string,
  search: string,
  sort: SkuSortKey,
  page: number,
  pageSize = 20,
  sortDir: SortDirection = 'desc',
) {
  const { user } = useAuth()
  const { getQueryParams } = useGlobalFilter()
  const params = getQueryParams({ scene, search, sort, sort_dir: sortDir, page, page_size: pageSize })

  return useQuery<SkusResponse>({
    queryKey: ['dashboard', 'skus', user?.id, params],
    queryFn: ({ signal }) => apiFetch<SkusResponse>('/api/dashboard/skus', { params, signal }),
    enabled: Boolean(user),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export function useDashboardClearance(ledgerStatus: string, ledgerSearch: string, ledgerPage: number, sort: SortParams = {}) {
  const { user } = useAuth()
  const { getQueryParams } = useGlobalFilter()
  const scope = getQueryParams()
  // 清仓专项不展示货盘选择器，不能带入上一页隐藏的货盘条件。
  delete scope.pallet
  const params = {
    ...scope, ledger_status: ledgerStatus, ledger_search: ledgerSearch, ledger_page: ledgerPage,
    ledger_sort_by: sort.sort_by, ledger_sort_dir: sort.sort_dir,
  }

  return useQuery<ClearanceResponse>({
    queryKey: ['dashboard', 'clearance', user?.id, scope, ledgerStatus, ledgerSearch, ledgerPage, sort],
    queryFn: ({ signal }) => apiFetch<ClearanceResponse>('/api/dashboard/clearance', { params, signal }),
    enabled: Boolean(user),
    staleTime: 60_000,
    placeholderData: (previous, query) =>
      query?.queryKey[2] === user?.id && JSON.stringify(query?.queryKey[3]) === JSON.stringify(scope)
        ? previous : undefined,
  })
}

export function useDashboardLosses(
  bucketFilter: string,
  search: string,
  page = 1,
  pageSize = 15,
  enabled = true,
  sort: SortParams = {},
) {
  const { user } = useAuth()
  const { getQueryParams } = useGlobalFilter()
  const params = getQueryParams({
    ...sort,
    bucket_filter: bucketFilter,
    search,
    page,
    page_size: pageSize,
  })

  return useQuery<LossesResponse>({
    queryKey: ['dashboard', 'losses', user?.id, params],
    queryFn: ({ signal }) => apiFetch<LossesResponse>('/api/dashboard/losses', { params, signal }),
    enabled: Boolean(user) && enabled,
    staleTime: 60_000,
    // 可直接派单，切换筛选或页码时不能沿用上一批可操作明细。
  })
}

export function invalidateDashboardQueries(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ queryKey: ['dashboard'] })
}
