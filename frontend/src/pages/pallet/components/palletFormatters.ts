import type { LightStatus } from '../../../components/shared'

export function formatCnyExact(val: number | null | undefined, decimals = 0): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  const formatted =
    decimals > 0
      ? abs.toLocaleString('zh-CN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
      : Math.round(abs).toLocaleString('zh-CN')
  return `${sign}¥${formatted}`
}

/** §6.5: KPI 卡 ≥ 100 万时显示 ¥123.4万，其余 ¥1,234,567 */
export function formatCnyKpi(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  if (abs >= 1_000_000) {
    return `${sign}¥${(abs / 10_000).toFixed(1)}万`
  }
  return `${sign}¥${Math.round(abs).toLocaleString('zh-CN')}`
}

export function formatPct(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return `${val.toFixed(digits)}%`
}

export function formatSignedPct(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const prefix = val > 0 ? '+' : ''
  return `${prefix}${val.toFixed(digits)}%`
}

export function formatSignedPp(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const prefix = val > 0 ? '+' : ''
  return `${prefix}${val.toFixed(digits)}pp`
}

export function formatQty(val: number | null | undefined, decimals = 0): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  if (decimals > 0) {
    return val.toLocaleString('zh-CN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
  }
  return Math.round(val).toLocaleString('zh-CN')
}

export function formatTurnoverDays(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—（零动销）'
  if (val > 999) return '>999 天'
  return `${val.toFixed(1)} 天`
}

export function getLightStatusText(status: LightStatus): string {
  switch (status) {
    case 'green':
      return '达标'
    case 'amber':
      return '临界'
    case 'red':
      return '超线'
    default:
      return '无基数'
  }
}
