import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '../client'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type {
  PalletHealthResponse,
  RepriceExceptionSkuItem,
  RepriceExceptionsQuery,
  RepriceExceptionsResponse,
  RepricingRulesResponse,
  RepricingTrackingResponse,
} from '../../types/pallet'

export function usePalletHealth(options?: { preTop?: number; refreshTick?: number }) {
  const { getQueryParams } = useGlobalFilter()
  const preTop = options?.preTop ?? 20
  const refreshTick = options?.refreshTick ?? 0

  const params = useMemo(() => {
    const base = getQueryParams({ pre_top: preTop })
    // §5.3: days 不参与月度计提计算，月度收入窗口固定近 30 天
    const { days: _omitDays, ...rest } = base
    return rest
  }, [getQueryParams, preTop])

  return useQuery<PalletHealthResponse>({
    queryKey: ['pallet', 'health', params, refreshTick],
    queryFn: ({ signal }) => apiFetch<PalletHealthResponse>('/api/pallet/health', { params, signal }),
    staleTime: 60_000,
  })
}

export function useRepricingTracking(refreshTick = 0) {
  return useQuery<RepricingTrackingResponse>({
    queryKey: ['pallet', 'repricing-tracking', refreshTick],
    queryFn: ({ signal }) => apiFetch<RepricingTrackingResponse>('/api/pallet/repricing-tracking', { signal }),
    staleTime: 60_000,
  })
}

export function useRepricingExceptions<T = RepriceExceptionSkuItem>(
  query: RepriceExceptionsQuery,
  options?: { enabled?: boolean; refreshTick?: number; inheritGlobalSupervisor?: boolean },
) {
  const { getQueryParams } = useGlobalFilter()
  const inheritSupervisor = options?.inheritGlobalSupervisor ?? true
  const refreshTick = options?.refreshTick ?? 0

  const params = useMemo(() => {
    const globalParams = getQueryParams()
    const out: Record<string, string | number | boolean | undefined> = {
      status: query.status ?? 'open',
      reason: query.reason || undefined,
      site: query.site || undefined,
      supervisor:
        query.supervisor !== undefined
          ? query.supervisor || undefined
          : inheritSupervisor && typeof globalParams.supervisor === 'string'
            ? globalParams.supervisor
            : undefined,
      operator: query.operator || undefined,
      search: query.search?.trim() || undefined,
      group_by: query.group_by ?? 'sku',
      sort_by: query.sort_by,
      sort_dir: query.sort_dir,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20,
    }
    return out
  }, [
    getQueryParams,
    inheritSupervisor,
    query.group_by,
    query.operator,
    query.sort_by,
    query.sort_dir,
    query.page,
    query.page_size,
    query.reason,
    query.search,
    query.site,
    query.status,
    query.supervisor,
  ])

  return useQuery<RepriceExceptionsResponse<T>>({
    queryKey: ['pallet', 'repricing-exceptions', params, refreshTick],
    queryFn: ({ signal }) =>
      apiFetch<RepriceExceptionsResponse<T>>('/api/pallet/repricing-tracking/exceptions', {
        params, signal,
      }),
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
  })
}

export function useRepricingRules(enabled = true) {
  return useQuery<RepricingRulesResponse>({
    queryKey: ['pallet', 'repricing-rules'],
    queryFn: ({ signal }) => apiFetch<RepricingRulesResponse>('/api/pallet/repricing-rules', { signal }),
    enabled,
    staleTime: 5 * 60_000,
  })
}
