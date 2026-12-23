import type { AuthUser } from '../context/AuthContext'
import { apiFetch } from './client'

export interface SessionInfo {
  user: AuthUser
  dingtalk_dry_run: boolean
  dev_quick_login: boolean
}

export function loginSession(loginName: string, password: string, signal?: AbortSignal) {
  return apiFetch<SessionInfo>('/api/auth/login', {
    params: { cookie_only: true },
    method: 'POST',
    body: { login_name: loginName, password },
    signal,
  })
}

export const fetchSession = (signal?: AbortSignal) => apiFetch<SessionInfo>('/api/auth/me', { signal })

export const insecureConnection = window.location.protocol === 'http:' && !window.isSecureContext &&
  !['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)
