import React, { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useAuth } from './AuthContext'
import { buildHashUrl, DEFAULT_PAGE, parseHashRoute } from '../app/routes'
import type { FocusTarget, GlobalFilters, PageKey } from '../types/navigation'

const STORAGE_KEY = 'wb.globalFilters.v1'

export const DEFAULT_GLOBAL_FILTERS: GlobalFilters = {
  days: 1,
  supervisor: '',
  department: '',
  platform: '',
  country: '',
  pallet: 'all',
  goods_tier: '',
  warehouse_type: '',
  age_bucket: 'all',
  accrual_only: false,
}

function loadStoredFilters(storageKey: string): GlobalFilters {
  try {
    const raw = sessionStorage.getItem(storageKey)
    if (!raw) return { ...DEFAULT_GLOBAL_FILTERS }
    const parsed = JSON.parse(raw) as Partial<GlobalFilters>
    return {
      ...DEFAULT_GLOBAL_FILTERS,
      ...parsed,
      days: typeof parsed.days === 'number' && parsed.days > 0 ? parsed.days : DEFAULT_GLOBAL_FILTERS.days,
      accrual_only: Boolean(parsed.accrual_only),
    }
  } catch {
    return { ...DEFAULT_GLOBAL_FILTERS }
  }
}

export interface GlobalFilterCtx {
  activePage: PageKey
  navigate: (page: PageKey, params?: Record<string, string>) => void
  filters: GlobalFilters
  setFilters: (patch: Partial<GlobalFilters>) => void
  resetFilters: () => void
  lockedSupervisor: string | null
  supervisorLockedBySelf: boolean
  lockSupervisor: (name: string) => void
  clearSupervisor: () => void
  focus: FocusTarget | null
  setFocus: (t: Omit<FocusTarget, 'nonce'>) => void
  clearFocus: () => void
  getQueryParams: (extra?: Record<string, string | number | boolean | undefined>) => Record<string, string | number | boolean>
  toQuery: (extra?: Record<string, string | number | boolean>) => string
  deepLinkTaskId: number | null
  clearDeepLinkTaskId: () => void
}

const GlobalFilterContext = createContext<GlobalFilterCtx | null>(null)

export const GlobalFilterProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user } = useAuth()
  const owner = user ? `${user.id}.${user.role}` : ''
  return <ScopedFilters key={owner} owner={owner}>{children}</ScopedFilters>
}

type FilterScope = { filters: GlobalFilters; manualLockedSupervisor: string | null }

const ScopedFilters: React.FC<React.PropsWithChildren<{ owner: string }>> = ({ children, owner }) => {
  const { user, loading } = useAuth()
  const storageKey = `${STORAGE_KEY}.${owner}`
  const [activePage, setActivePage] = useState<PageKey>(DEFAULT_PAGE)
  const [routeReady, setRouteReady] = useState(false)
  const [scope, setScope] = useState<FilterScope & { original?: FilterScope }>(() => ({
    filters: loadStoredFilters(storageKey), manualLockedSupervisor: null,
  }))
  const { filters, manualLockedSupervisor } = scope
  const [focus, setFocusState] = useState<FocusTarget | null>(null)
  const [deepLinkTaskId, setDeepLinkTaskId] = useState<number | null>(null)

  const appliedHash = useRef<string | null>(null)

  const supervisorLockedBySelf = user?.role === 'supervisor'
  const isOperator = user?.role === 'operator'

  const lockedSupervisor: string | null = useMemo(() => {
    if (!user) return null
    if (supervisorLockedBySelf) return user.display_name
    if (isOperator) return null
    return manualLockedSupervisor
  }, [user, supervisorLockedBySelf, isOperator, manualLockedSupervisor])

  // 临时回查条件不写入用户偏好，定位中刷新或切换账号后仍能恢复。
  const savedFilters = scope.original?.filters ?? filters
  useEffect(() => {
    if (!owner) return
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(savedFilters))
    } catch {
      // ignore storage errors
    }
  }, [owner, storageKey, savedFilters])

  const enterFocus = useCallback((country?: string) => {
    setScope((prev) => ({
      original: prev.original ?? prev,
      filters: { ...DEFAULT_GLOBAL_FILTERS, days: prev.filters.days, country: country || '' },
      manualLockedSupervisor: null,
    }))
  }, [])

  const leaveFocus = useCallback(() => {
    setScope((prev) => prev.original ?? prev)
    setFocusState(null)
  }, [])

  const applyRouteFromHash = useCallback(() => {
    let parsed = parseHashRoute(window.location.hash)
    // 历史记录归属当前身份。保留外部首次打开的深链，切换账号后不沿用他人的定位。
    const routeOwner = window.history.state?.wbFilterOwner
    if (routeOwner && routeOwner !== owner) {
      window.history.replaceState(null, '', buildHashUrl(parsed.page))
      parsed = parseHashRoute(window.location.hash)
    }
    if (owner && routeOwner !== owner) {
      window.history.replaceState({ ...window.history.state, wbFilterOwner: owner }, '')
    }
    // 账号和角色不变时也可能撤销后台权限，刷新会话必须重检。
    if (appliedHash.current === window.location.hash && parsed.page !== 'admin') return
    appliedHash.current = window.location.hash
    setDeepLinkTaskId(parsed.taskId ?? null)
    if (parsed.page === 'admin' && user && !user.can_access_admin) {
      leaveFocus()
      setActivePage(DEFAULT_PAGE)
      return
    }
    setActivePage(parsed.page)

    const p = parsed.params
    const fromTask = /^task:[1-9]\d*$/.test(p.from || '') ? Number(p.from.slice(5)) : undefined
    const drillScope: FilterScope | undefined = window.history.state?.wbShopScope
    if (fromTask) enterFocus(p.country)
    else if (parsed.page === 'perf.shops' && p.from === 'cockpit' && drillScope) {
      // 待办 → 总览 → 店铺须继承榜单当时的范围，退出后再恢复个人筛选。
      setScope((prev) => ({ ...drillScope, original: prev.original ?? prev }))
    } else leaveFocus()
    if (p.sup && !supervisorLockedBySelf && !isOperator) {
      setScope((prev) => ({ ...prev, manualLockedSupervisor: p.sup }))
    }

    if (p.q || p.scene || p.hl || p.run_day || p.shift || p.from) {
      setFocusState({
        page: parsed.page,
        search: p.q || undefined,
        scene: p.scene || undefined,
        country: p.country || undefined,
        highlight: p.hl || undefined,
        runDay: p.run_day || undefined,
        shift: p.shift || undefined,
        sourceTaskId: Number.isFinite(fromTask) ? fromTask : undefined,
        sourceTitle: parsed.isLegacy ? '旧链接直达定位' : fromTask ? `待办 #${fromTask} 定位` : undefined,
        nonce: Date.now(),
      })
    }
  }, [user, supervisorLockedBySelf, isOperator, owner, enterFocus, leaveFocus])

  // 先解析身份与定位，再挂载页面，避免首个请求带上旧账号或定位前的条件。
  useLayoutEffect(() => {
    if (loading) return
    applyRouteFromHash()
    setRouteReady(true)
    window.addEventListener('hashchange', applyRouteFromHash)
    return () => window.removeEventListener('hashchange', applyRouteFromHash)
  }, [applyRouteFromHash, loading])

  const navigate = useCallback(
    (page: PageKey, params?: Record<string, string>) => {
      if (page === 'admin' && user && !user.can_access_admin) {
        return
      }
      const nextHash = buildHashUrl(page, params)
      if (window.location.hash !== nextHash) {
        window.location.hash = nextHash
        if (page === 'perf.shops' && params?.from === 'cockpit') {
          window.history.replaceState({
            ...window.history.state, wbFilterOwner: owner, wbShopScope: { filters, manualLockedSupervisor },
          }, '')
        }
      }
      applyRouteFromHash()
    },
    [user, applyRouteFromHash, owner, filters, manualLockedSupervisor],
  )

  const setFilters = useCallback((patch: Partial<GlobalFilters>) => {
    setScope((prev) => ({ ...prev, filters: { ...prev.filters, ...patch } }))
  }, [])

  const resetFilters = useCallback(() => {
    setScope((prev) => ({ ...prev, filters: { ...DEFAULT_GLOBAL_FILTERS }, manualLockedSupervisor: null }))
  }, [])

  const lockSupervisor = useCallback(
    (name: string) => {
      const clean = (name || '').trim()
      if (!clean || isOperator) return
      if (supervisorLockedBySelf) return
      setScope((prev) => ({ ...prev, manualLockedSupervisor: clean, filters: { ...prev.filters, supervisor: clean } }))
    },
    [isOperator, supervisorLockedBySelf],
  )

  const clearSupervisor = useCallback(() => {
    if (supervisorLockedBySelf) return
    setScope((prev) => ({ ...prev, manualLockedSupervisor: null, filters: { ...prev.filters, supervisor: '' } }))
  }, [supervisorLockedBySelf])

  const setFocus = useCallback(
    (t: Omit<FocusTarget, 'nonce'>) => {
      enterFocus(t.country)
      setDeepLinkTaskId(null)
      const full: FocusTarget = { ...t, nonce: Date.now() }
      setFocusState(full)
      setActivePage(t.page)

      const urlParams: Record<string, string> = {}
      if (t.search) urlParams.q = t.search
      if (t.scene) urlParams.scene = t.scene
      if (t.country) urlParams.country = t.country
      if (t.highlight) urlParams.hl = t.highlight
      if (t.runDay) urlParams.run_day = t.runDay
      if (t.shift) urlParams.shift = t.shift
      if (t.sourceTaskId) urlParams.from = `task:${t.sourceTaskId}`
      const nextHash = buildHashUrl(t.page, urlParams)
      if (window.location.hash !== nextHash) {
        window.location.hash = nextHash
      }
      appliedHash.current = window.location.hash
      window.history.replaceState({ ...window.history.state, wbFilterOwner: owner }, '')
    },
    [enterFocus, owner],
  )

  const clearFocus = useCallback(() => {
    leaveFocus()
    navigate(activePage)
  }, [activePage, leaveFocus, navigate])

  const getQueryParams = useCallback(
    (extra?: Record<string, string | number | boolean | undefined>): Record<string, string | number | boolean> => {
      const out: Record<string, string | number | boolean> = {
        days: filters.days,
      }
      const effSupervisor = lockedSupervisor || filters.supervisor
      if (effSupervisor) out.supervisor = effSupervisor
      if (filters.department) out.department = filters.department
      if (filters.platform) out.platform = filters.platform
      if (filters.country) out.country = filters.country
      if (filters.pallet && filters.pallet !== 'all') out.pallet = filters.pallet
      if (filters.goods_tier) out.goods_tier = filters.goods_tier
      if (filters.warehouse_type) out.warehouse_type = filters.warehouse_type
      if (filters.age_bucket && filters.age_bucket !== 'all') out.age_bucket = filters.age_bucket
      if (filters.accrual_only) out.accrual_only = true

      if (extra) {
        Object.entries(extra).forEach(([k, v]) => {
          if (v !== undefined && v !== null && v !== '') {
            out[k] = v
          }
        })
      }
      return out
    },
    [filters, lockedSupervisor],
  )

  const toQuery = useCallback(
    (extra?: Record<string, string | number | boolean>): string => {
      const params = getQueryParams(extra)
      const qs = new URLSearchParams()
      Object.entries(params).forEach(([k, v]) => {
        qs.set(k, String(v))
      })
      return qs.toString()
    },
    [getQueryParams],
  )

  const clearDeepLinkTaskId = useCallback(() => {
    setDeepLinkTaskId(null)
    if (parseHashRoute(window.location.hash).taskId) {
      window.history.replaceState(window.history.state, '', buildHashUrl('tasks.items'))
      appliedHash.current = window.location.hash
    }
  }, [])

  const value: GlobalFilterCtx = useMemo(
    () => ({
      activePage,
      navigate,
      filters,
      setFilters,
      resetFilters,
      lockedSupervisor,
      supervisorLockedBySelf,
      lockSupervisor,
      clearSupervisor,
      focus,
      setFocus,
      clearFocus,
      getQueryParams,
      toQuery,
      deepLinkTaskId,
      clearDeepLinkTaskId,
    }),
    [
      activePage,
      navigate,
      filters,
      setFilters,
      resetFilters,
      lockedSupervisor,
      supervisorLockedBySelf,
      lockSupervisor,
      clearSupervisor,
      focus,
      setFocus,
      clearFocus,
      getQueryParams,
      toQuery,
      deepLinkTaskId,
      clearDeepLinkTaskId,
    ],
  )

  return <GlobalFilterContext.Provider value={value}>{(routeReady || loading) && children}</GlobalFilterContext.Provider>
}

export function useGlobalFilter(): GlobalFilterCtx {
  const ctx = useContext(GlobalFilterContext)
  if (!ctx) throw new Error('useGlobalFilter must be used inside GlobalFilterProvider')
  return ctx
}
