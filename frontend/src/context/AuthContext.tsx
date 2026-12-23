import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { message } from 'antd'
import { apiFetch } from '../api/client'
import { fetchSession, loginSession, type SessionInfo } from '../api/auth'

export interface DataScopeInfo {
  level: 'all' | 'team' | 'self'
  tier_label: string
  label: string
  visible_user_count: number
  subordinate_count: number
}

export interface AuthUser {
  id: number
  login_name: string
  display_name: string
  role: 'manager' | 'supervisor' | 'operator' | 'admin' | 'hr'
  department_id: number | null
  department_name: string
  supervisor_id: number | null
  is_admin: boolean
  is_hr: boolean
  can_access_admin: boolean
  can_dispatch: boolean
  position_title: string
  dingtalk_userid: string | null
  employment_status: string
  must_change_password: boolean
  has_seen_guide: boolean
  data_scope: DataScopeInfo
}

export interface DevUserOption {
  id: number
  display_name: string
  login_name: string
  role: string
  position_title: string
  department_name: string
  direct_report_count: number
  can_access_admin: boolean
}

interface AuthContextValue {
  user: AuthUser | null
  loading: boolean
  dingtalkDryRun: boolean
  devQuickLogin: boolean
  demoDefaultPassword: string | null
  backendOffline: boolean
  devUsers: DevUserOption[]
  login: (loginName: string, password: string) => Promise<void>
  devSwitch: (userId: number) => Promise<void>
  logout: () => Promise<void>
  refreshMe: () => Promise<void>
}

const AuthContext = createContext<AuthContextValue | null>(null)

// 指引阅读状态等非授权字段变化时，保留当前页面、筛选及查询缓存。
function sessionScope(user: AuthUser | null) {
  if (!user) return 'anonymous'
  return JSON.stringify([
    user.id, user.role, user.department_id, user.supervisor_id, user.is_admin, user.is_hr,
    user.can_access_admin, user.can_dispatch, user.employment_status, user.must_change_password,
    user.data_scope?.level, user.data_scope?.visible_user_count, user.data_scope?.subordinate_count,
  ])
}

export const AuthProvider: React.FC<{ children: React.ReactNode; initialSession?: SessionInfo }> = ({ children, initialSession }) => {
  const [user, setUser] = useState<AuthUser | null>(initialSession?.user ?? null)
  const [loading, setLoading] = useState(!initialSession)
  const [dingtalkDryRun, setDingtalkDryRun] = useState(initialSession?.dingtalk_dry_run ?? true)
  const [devQuickLogin, setDevQuickLogin] = useState(initialSession?.dev_quick_login ?? false)
  const [demoDefaultPassword, setDemoDefaultPassword] = useState<string | null>(null)
  const [backendOffline, setBackendOffline] = useState(false)
  const [devUsers, setDevUsers] = useState<DevUserOption[]>([])
  const sessionRevision = useRef(0)

  const applySession = useCallback((session: SessionInfo | null) => {
    sessionRevision.current++
    setUser(session?.user ?? null)
    setLoading(false)
    if (session) {
      setDingtalkDryRun(Boolean(session.dingtalk_dry_run))
      setDevQuickLogin(Boolean(session.dev_quick_login))
    }
  }, [])

  const loadDevUsers = useCallback(async () => {
    try {
      const res = await apiFetch<{ enabled: boolean; users: DevUserOption[]; demo_default_password?: string | null }>(
        '/api/auth/dev-users',
      )
      setBackendOffline(false)
      setDevQuickLogin(Boolean(res.enabled))
      setDemoDefaultPassword(res.enabled ? res.demo_default_password || null : null)
      setDevUsers(res.users || [])
    } catch {
      setBackendOffline(true)
      setDevQuickLogin(false)
      setDemoDefaultPassword(null)
      setDevUsers([])
    }
  }, [])

  const refreshMe = useCallback(async () => {
    // 较早的 /me 不得在退出、401 或切换账号后恢复旧身份。
    const revision = ++sessionRevision.current
    try {
      const res = await fetchSession()
      if (sessionRevision.current === revision) applySession(res)
    } catch {
      if (sessionRevision.current === revision) applySession(null)
    }
  }, [applySession])

  useEffect(() => {
    if (!initialSession) refreshMe()
    if (!initialSession || initialSession.dev_quick_login) loadDevUsers()
    const onUnauthorized = () => applySession(null)
    window.addEventListener('wb:unauthorized', onUnauthorized)
    return () => window.removeEventListener('wb:unauthorized', onUnauthorized)
  }, [initialSession, refreshMe, loadDevUsers, applySession])

  const login = useCallback(async (loginName: string, password: string) => {
    applySession(await loginSession(loginName, password))
  }, [applySession])

  const devSwitch = useCallback(async (userId: number) => {
    const res = await apiFetch<SessionInfo>('/api/auth/dev-switch', {
      params: { cookie_only: true },
      method: 'POST',
      body: { user_id: userId },
    })
    applySession(res)
  }, [applySession])

  const logout = useCallback(async () => {
    try {
      await apiFetch('/api/auth/logout', { method: 'POST' })
    } catch {
      message.error('退出未完成，请检查网络并重试。当前账号可能仍处于登录状态。')
      return
    }
    applySession(null)
  }, [applySession])

  return (
    <AuthContext.Provider
      key={sessionScope(user)}
      value={{
        user,
        loading,
        dingtalkDryRun,
        devQuickLogin,
        demoDefaultPassword,
        backendOffline,
        devUsers,
        login,
        devSwitch,
        logout,
        refreshMe,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider')
  return ctx
}
