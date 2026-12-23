import { useServerSort } from '../../utils/tableSort'
import { useMemo } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { apiFetch } from '../client'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { AutomationJobLogResponse, CronHubResponse } from '../../types/dashboard'
import type {
  ShippedAutomationItemsQuery,
  ShippedAutomationItemsResponse,
  ShippedAutomationResponse,
  UnshippedAutomationResponse,
  UnshippedOrdersQuery,
  UnshippedOrdersResponse,
} from '../../types/losses'
import type { PositioningUpdatesQuery, PositioningUpdatesResponse } from '../../types/pallet'

export function useUnshippedAutomation(
  query?: { run_day?: string; shift?: string },
  refreshTick = 0,
) {
  const { getQueryParams } = useGlobalFilter()

  const params = useMemo(() => {
    const globalParams = getQueryParams()
    const out: Record<string, string | number | boolean | undefined> = {
      run_day: query?.run_day || undefined,
      shift: query?.shift || undefined,
      supervisor: typeof globalParams.supervisor === 'string' ? globalParams.supervisor : undefined,
    }
    return out
  }, [getQueryParams, query?.run_day, query?.shift])

  return useQuery<UnshippedAutomationResponse>({
    queryKey: ['losses', 'unshipped-automation', params, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<UnshippedAutomationResponse>('/api/losses/unshipped-automation', {
        params, signal,
      }),
    staleTime: 60_000,
  })
}

export function useUnshippedOrders(
  query: UnshippedOrdersQuery,
  options?: { enabled?: boolean; refreshTick?: number },
) {
  const { getQueryParams } = useGlobalFilter()
  const refreshTick = options?.refreshTick ?? 0

  const params = useMemo(() => {
    const globalParams = getQueryParams()
    const out: Record<string, string | number | boolean | undefined> = {
      run_day: query.run_day || undefined,
      shift: query.shift || undefined,
      kind: query.kind,
      shop: query.shop || undefined,
      owner: query.owner || undefined,
      problem_type: query.problem_type || undefined,
      search: query.search?.trim() || undefined,
      sort_by: query.sort_by,
      sort_dir: query.sort_dir,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
      supervisor: typeof globalParams.supervisor === 'string' ? globalParams.supervisor : undefined,
    }
    return out
  }, [
    getQueryParams,
    query.kind,
    query.owner,
    query.sort_by,
    query.sort_dir,
    query.page,
    query.page_size,
    query.problem_type,
    query.run_day,
    query.search,
    query.shift,
    query.shop,
  ])

  return useQuery<UnshippedOrdersResponse>({
    queryKey: ['losses', 'unshipped-orders', params, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<UnshippedOrdersResponse>('/api/losses/unshipped-automation/orders', {
        params, signal,
      }),
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
  })
}

/* ==================== §5.24 Hermes 6 大定时任务全景 ==================== */

export function useCronHub(options?: { enabled?: boolean; refreshTick?: number }) {
  const refreshTick = options?.refreshTick ?? 0
  return useQuery<CronHubResponse>({
    queryKey: ['automation', 'cron-hub', refreshTick],
    queryFn: ({ signal }) => apiFetch<CronHubResponse>('/api/automation/cron-hub', { signal }),
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
  })
}

/* ============ §5.25 A1-A4 定位修改、周一拉单与大货 20 天日更 ============ */

export function usePositioningUpdates(
  query?: PositioningUpdatesQuery,
  options?: { enabled?: boolean; refreshTick?: number },
) {
  const refreshTick = options?.refreshTick ?? 0

  const params = useMemo(() => {
    const out: Record<string, string | number | boolean | undefined> = {
      detail_kind: query?.detail_kind || 'backfill',
      group: query?.group || undefined,
      search: query?.search?.trim() || undefined,
      page: query?.page ?? 1,
      page_size: query?.page_size ?? 20,
    }
    return out
  }, [query?.detail_kind, query?.group, query?.page, query?.page_size, query?.search])

  // 排序状态只在当前组件树使用，select 不改变缓存里的接口响应。
  const sorting = useServerSort()
  return useQuery({
    select: (data: PositioningUpdatesResponse) => ({ ...data, sorting }),
    queryKey: ['automation', 'positioning-updates', params, sorting.params, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<PositioningUpdatesResponse>('/api/pallet/positioning-updates', {
        params: { ...params, ...sorting.params }, signal,
      }),
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
  })
}

/* =========== §5.26 A6 昨日已发货亏损自动调价日更（汇总与明细） =========== */

export function useShippedAutomation(
  query?: { ship_date?: string; supervisor?: string },
  options?: { enabled?: boolean; refreshTick?: number },
) {
  const { getQueryParams } = useGlobalFilter()
  const refreshTick = options?.refreshTick ?? 0

  const params = useMemo(() => {
    const globalParams = getQueryParams()
    const sup =
      query?.supervisor !== undefined
        ? query.supervisor || undefined
        : typeof globalParams.supervisor === 'string'
          ? globalParams.supervisor
          : undefined
    const out: Record<string, string | number | boolean | undefined> = {
      ship_date: query?.ship_date || undefined,
      supervisor: sup,
    }
    return out
  }, [getQueryParams, query?.ship_date, query?.supervisor])

  return useQuery<ShippedAutomationResponse>({
    queryKey: ['automation', 'shipped-automation', params, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<ShippedAutomationResponse>('/api/losses/shipped-automation', {
        params, signal,
      }),
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export function useShippedAutomationItems(
  query: ShippedAutomationItemsQuery,
  options?: { enabled?: boolean; refreshTick?: number },
) {
  const { getQueryParams } = useGlobalFilter()
  const refreshTick = options?.refreshTick ?? 0

  const params = useMemo(() => {
    const globalParams = getQueryParams()
    const sup =
      query.supervisor !== undefined
        ? query.supervisor || undefined
        : typeof globalParams.supervisor === 'string'
          ? globalParams.supervisor
          : undefined
    const out: Record<string, string | number | boolean | undefined> = {
      ship_date: query.ship_date || undefined,
      kind: query.kind || 'failed',
      owner: query.owner || undefined,
      supervisor: sup,
      problem_type: query.problem_type || undefined,
      search: query.search?.trim() || undefined,
      sort_by: query.sort_by,
      sort_dir: query.sort_dir,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
    }
    return out
  }, [
    getQueryParams,
    query.kind,
    query.owner,
    query.sort_by,
    query.sort_dir,
    query.page,
    query.page_size,
    query.problem_type,
    query.search,
    query.ship_date,
    query.supervisor,
  ])

  return useQuery<ShippedAutomationItemsResponse>({
    queryKey: ['automation', 'shipped-automation-items', params, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<ShippedAutomationItemsResponse>('/api/losses/shipped-automation/items', {
        params, signal,
      }),
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

/* =========== §5.32 自动化定时任务运行日志只读查看（M10） =========== */

export function useAutomationJobLogs(
  jobKey: string | null,
  tailLines = 120,
  refreshTick = 0,
) {
  return useQuery<AutomationJobLogResponse>({
    queryKey: ['automation', 'cron-hub', 'logs', jobKey, tailLines, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<AutomationJobLogResponse>(`/api/automation/cron-hub/${encodeURIComponent(jobKey || '')}/logs`, {
        params: { tail_lines: tailLines }, signal,
      }),
    enabled: Boolean(jobKey),
    staleTime: 30_000,
  })
}
