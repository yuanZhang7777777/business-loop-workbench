import { keepPreviousData, useQuery, type QueryClient } from '@tanstack/react-query'
import { apiFetch } from '../client'
import { useAuth } from '../../context/AuthContext'
import type { AssigneeOption, TasksItemsResponse, TasksReviewResponse } from '../../types/dashboard'
import type { FloatingTodoSummary } from '../../types/navigation'

export function useFloatingTodoSummary(enabled: boolean) {
  const { user } = useAuth()
  return useQuery<FloatingTodoSummary>({
    queryKey: ['tasks', 'floating-summary', user?.id],
    queryFn: () => apiFetch<FloatingTodoSummary>('/api/tasks/floating-summary'),
    enabled: Boolean(user) && enabled,
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  })
}

export interface TaskItemsParams {
  status_filter: string
  source_category: string
  overdue_only: boolean
  search: string
}

export function useTaskItems(params: TaskItemsParams, enabled = true) {
  const { user } = useAuth()
  return useQuery<TasksItemsResponse>({
    queryKey: ['tasks', 'items', user?.id, params],
    queryFn: () =>
      apiFetch<TasksItemsResponse>('/api/tasks/items', {
        params: {
          status_filter: params.status_filter,
          source_category: params.source_category,
          overdue_only: params.overdue_only,
          search: params.search,
        },
      }),
    enabled: Boolean(user) && enabled,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  })
}

export function useTaskReviewStats() {
  const { user } = useAuth()
  return useQuery<TasksReviewResponse>({
    queryKey: ['tasks', 'review-stats', user?.id],
    queryFn: () => apiFetch<TasksReviewResponse>('/api/tasks/review-stats'),
    enabled: Boolean(user),
    staleTime: 60_000,
  })
}

export function useTaskAssignees() {
  const { user } = useAuth()
  return useQuery<AssigneeOption[]>({
    queryKey: ['tasks', 'assignees', user?.id],
    queryFn: async () => {
      const res = await apiFetch<{ items: AssigneeOption[] }>('/api/tasks/assignees')
      return res.items || []
    },
    enabled: Boolean(user),
    staleTime: 5 * 60_000,
  })
}

export function invalidateTasksQueries(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ queryKey: ['tasks'] })
}
