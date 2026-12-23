import { useMemo } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { apiFetch } from '../client'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type {
  CockpitFinanceMonthly,
  CockpitHeatmap,
  CockpitInsights,
  CockpitQueryParams,
  CockpitRefundSkus,
  CockpitSummary,
} from '../../types/cockpit'

function stripUnsupportedGlobalParams(
  raw: Record<string, string | number | boolean>,
): Record<string, string | number | boolean | undefined> {
  const {
    days: _days,
    warehouse_type: _wh,
    age_bucket: _age,
    accrual_only: _accrual,
    ...rest
  } = raw
  return rest
}

function useCockpitBaseParams(
  p: CockpitQueryParams,
  extra?: Record<string, string | number | boolean | undefined>,
) {
  const { getQueryParams } = useGlobalFilter()
  const extraKey = JSON.stringify(extra ?? {})

  return useMemo(() => {
    const merged = getQueryParams({
      date: p.date || undefined,
      granularity: p.granularity,
      operator: p.operator || undefined,
      ...(extra ?? {}),
    })
    return stripUnsupportedGlobalParams(merged)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [getQueryParams, p.date, p.granularity, p.operator, extraKey])
}

export function useCockpitSummary(
  p: CockpitQueryParams,
  options?: { enabled?: boolean },
) {
  const { user } = useAuth()
  const params = useCockpitBaseParams(p)

  return useQuery<CockpitSummary>({
    queryKey: ['dashboard', 'cockpit/summary', user?.id, params],
    queryFn: ({ signal }) => apiFetch<CockpitSummary>('/api/dashboard/cockpit/summary', { params, signal }),
    enabled: Boolean(user) && (options?.enabled ?? true),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export function useCockpitInsights(
  p: CockpitQueryParams,
  options?: { enabled?: boolean },
) {
  const { user } = useAuth()
  const params = useCockpitBaseParams(p)

  return useQuery<CockpitInsights>({
    queryKey: ['dashboard', 'cockpit/insights', user?.id, params],
    queryFn: ({ signal }) => apiFetch<CockpitInsights>('/api/dashboard/cockpit/insights', { params, signal }),
    enabled: Boolean(user) && (options?.enabled ?? true),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}

export function useCockpitRefundSkus(
  p: CockpitQueryParams & { limit?: number },
  options?: { enabled?: boolean },
) {
  const { user } = useAuth()
  const params = useCockpitBaseParams(p, p.limit !== undefined ? { limit: p.limit } : undefined)

  return useQuery<CockpitRefundSkus>({
    queryKey: ['dashboard', 'cockpit/refund-skus', user?.id, params],
    queryFn: ({ signal }) => apiFetch<CockpitRefundSkus>('/api/dashboard/cockpit/refund-skus', { params, signal }),
    enabled: Boolean(user) && (options?.enabled ?? true),
    staleTime: 60_000,
  })
}

export function useCockpitHeatmap(
  p: CockpitQueryParams & { limit?: number },
  options?: { enabled?: boolean },
) {
  const { user } = useAuth()
  const params = useCockpitBaseParams(p, p.limit !== undefined ? { limit: p.limit } : undefined)

  return useQuery<CockpitHeatmap>({
    queryKey: ['dashboard', 'cockpit/heatmap', user?.id, params],
    queryFn: ({ signal }) => apiFetch<CockpitHeatmap>('/api/dashboard/cockpit/heatmap', { params, signal }),
    enabled: Boolean(user) && (options?.enabled ?? true),
    staleTime: 60_000,
  })
}

export function useCockpitFinanceMonthly(
  p: { month?: string; dimension: 'platform' | 'department'; operator?: string },
  options?: { enabled?: boolean },
) {
  const { user } = useAuth()
  const { getQueryParams } = useGlobalFilter()

  const params = useMemo(() => {
    const merged = getQueryParams({
      month: p.month || undefined,
      dimension: p.dimension,
      operator: p.operator || undefined,
    })
    return stripUnsupportedGlobalParams(merged)
  }, [getQueryParams, p.month, p.dimension, p.operator])

  return useQuery<CockpitFinanceMonthly>({
    queryKey: ['dashboard', 'cockpit/finance-monthly', user?.id, params],
    queryFn: ({ signal }) =>
      apiFetch<CockpitFinanceMonthly>('/api/dashboard/cockpit/finance-monthly', { params, signal }),
    enabled: Boolean(user) && (options?.enabled ?? true),
    staleTime: 60_000,
    placeholderData: keepPreviousData,
  })
}
