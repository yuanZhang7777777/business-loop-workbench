import { useMutation, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { apiFetch } from '../client'
import { useAuth } from '../../context/AuthContext'
import type {
  PluginRegistryResponse,
  SkuPanelRefreshResponse,
  SkuPanelStatusResponse,
} from '../../types/plugins'

export function usePluginRegistry(enabled = true, refreshTick = 0) {
  const { user } = useAuth()
  return useQuery<PluginRegistryResponse>({
    queryKey: ['plugins', 'registry', user?.id, refreshTick],
    queryFn: () => apiFetch<PluginRegistryResponse>('/api/plugins/registry'),
    enabled: Boolean(user) && enabled,
    staleTime: 60_000,
  })
}

export function useSkuPanelStatus(enabled = true, refreshTick = 0) {
  const { user } = useAuth()
  return useQuery<SkuPanelStatusResponse>({
    queryKey: ['plugins', 'sku-panel-status', user?.id, refreshTick],
    queryFn: () => apiFetch<SkuPanelStatusResponse>('/api/plugins/sku-panel/status'),
    enabled: Boolean(user) && enabled,
    staleTime: 60_000,
  })
}

export function useRefreshSkuPanel() {
  const queryClient = useQueryClient()
  return useMutation<SkuPanelRefreshResponse, Error, void>({
    mutationFn: () =>
      apiFetch<SkuPanelRefreshResponse>('/api/plugins/sku-panel/refresh', {
        method: 'POST',
      }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['plugins'] })
    },
  })
}

export function invalidatePluginQueries(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ queryKey: ['plugins'] })
}
