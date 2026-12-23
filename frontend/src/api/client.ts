export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

// 旧版同时写入了浏览器存储和 HttpOnly Cookie。升级后只保留同源 Cookie。
try {
  window.localStorage.removeItem('wb_v1_token')
} catch {
  // 隐私模式可能禁用浏览器存储，不影响 Cookie 会话。
}

function humanizeErrorDetail(detail: unknown, status: number): string {
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim()
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as any
    const rawMsg = String(first?.msg || '')
    if (rawMsg.includes('at least')) return '输入内容长度不足，请补充完整后再提交'
    if (rawMsg.includes('at most')) return '输入内容超出长度限制，请适当精简'
    if (rawMsg.includes('required') || rawMsg.includes('Field required')) return '请填写所有必填项后再提交'
    if (rawMsg.includes('pattern') || rawMsg.includes('string_pattern')) return '输入格式不符合要求，请检查后重试'
    return '提交参数校验未通过，请检查表单内容后重试'
  }
  if (status === 401) return '登录会话已过期，请重新登录'
  if (status === 403) return '当前账号无权执行该操作'
  if (status === 404) return '目标记录不存在或已被处理'
  if (status === 409) return '数据已被更新或重复提交，请刷新后重试'
  return `请求失败 (${status})`
}

export async function apiFetch<T = any>(
  path: string,
  options: { method?: string; body?: unknown; params?: Record<string, string | number | boolean | undefined>; signal?: AbortSignal } = {},
): Promise<T> {
  const { method = 'GET', body, params } = options
  let url = path
  if (params) {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') {
        qs.set(k, String(v))
      }
    })
    const str = qs.toString()
    if (str) url += (url.includes('?') ? '&' : '?') + str
  }

  const headers: Record<string, string> = {}
  if (body !== undefined) {
    headers['Content-Type'] = 'application/json'
  }

  const resp = await fetch(url, {
    method,
    headers,
    signal: options.signal,
    credentials: 'include',
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })

  if (!resp.ok) {
    let msg = `请求失败 (${resp.status})`
    try {
      const data = await resp.json()
      msg = humanizeErrorDetail(data?.detail, resp.status)
    } catch {
      msg = humanizeErrorDetail(null, resp.status)
    }
    if (resp.status === 401 && !path.startsWith('/api/auth/login') && !path.startsWith('/api/auth/me')) {
      window.dispatchEvent(new Event('wb:unauthorized'))
    }
    throw new ApiError(resp.status, msg)
  }

  const ct = resp.headers.get('content-type') || ''
  if (ct.includes('application/json')) {
    return (await resp.json()) as T
  }
  return (await resp.text()) as unknown as T
}

export function formatWan(val: number): string {
  if (!Number.isFinite(val)) return '¥0'
  if (Math.abs(val) >= 10000) {
    return `¥${(val / 10000).toFixed(2)}万`
  }
  return `¥${Math.round(val).toLocaleString('zh-CN')}`
}
