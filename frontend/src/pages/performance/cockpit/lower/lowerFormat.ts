import type { HeatCell, HeatGroup, HeatGroupKey } from '../../../../types/cockpit'

export function isFiniteNumber(v: number | null | undefined): v is number {
  return typeof v === 'number' && Number.isFinite(v)
}

export function formatCnyExact(v: number | null | undefined): string {
  if (!isFiniteNumber(v)) return '—'
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  return `${sign}¥${abs.toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`
}

export function formatCnyFinance(v: number | null | undefined): string {
  if (!isFiniteNumber(v)) return '—'
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  if (abs > 0 && abs < 10) {
    return `${sign}¥${abs.toLocaleString('zh-CN', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`
  }
  return `${sign}¥${Math.round(abs).toLocaleString('zh-CN')}`
}

export function formatPct(v: number | null | undefined, digits = 2): string {
  if (!isFiniteNumber(v)) return '—'
  return `${v.toFixed(digits)}%`
}

export function formatSignedPct(v: number | null | undefined, digits = 2): string {
  if (!isFiniteNumber(v)) return '—'
  const prefix = v > 0 ? '+' : ''
  return `${prefix}${v.toFixed(digits)}%`
}

export function formatCount(v: number | null | undefined, digits = 0): string {
  if (!isFiniteNumber(v)) return '—'
  return v.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

export function formatSignedCount(v: number | null | undefined, digits = 1): string {
  if (!isFiniteNumber(v)) return '—'
  const prefix = v > 0 ? '+' : ''
  return `${prefix}${v.toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`
}

export function formatShortDate(iso: string): string {
  if (!iso) return '—'
  const parts = iso.split('-')
  if (parts.length === 3) {
    return `${parts[1]}/${parts[2]}`
  }
  return iso
}

export function formatHeatCellValue(
  v: number | null | undefined,
  unit: HeatGroup['unit'],
): string {
  if (!isFiniteNumber(v)) return '—'
  if (unit === 'count') {
    return Math.round(v).toLocaleString('zh-CN')
  }
  const sign = v < 0 ? '-' : ''
  const abs = Math.abs(v)
  if (abs >= 100_000) {
    return `${sign}¥${(abs / 10_000).toFixed(1)}万`
  }
  if (abs >= 10_000) {
    return `${sign}¥${(abs / 10_000).toFixed(2)}万`
  }
  if (abs > 0 && abs < 10) {
    return `${sign}¥${abs.toFixed(1)}`
  }
  return `${sign}¥${Math.round(abs).toLocaleString('zh-CN')}`
}

export function formatHeatExactValue(
  v: number | null | undefined,
  unit: HeatGroup['unit'],
): string {
  if (!isFiniteNumber(v)) return '当日无数据'
  if (unit === 'count') {
    return `${Math.round(v).toLocaleString('zh-CN')} 单`
  }
  return formatCnyExact(v)
}

export function formatHeatDodDelta(
  v: number | null | undefined,
  unit: HeatGroup['unit'],
): string {
  if (!isFiniteNumber(v)) return '—'
  const prefix = v > 0 ? '+' : ''
  if (unit === 'count') {
    return `${prefix}${Math.round(v).toLocaleString('zh-CN')} 单`
  }
  return `${prefix}${formatCnyExact(v)}`
}

export interface HeatCellAppearance {
  background: string
  color: string
  fontWeight: number
}

/**
 * 热力单元格实色阶（无渐变、WCAG 对比度 ≥ 4.5:1、level ≥ 3 白色字体）
 * 硬性修复：LOSS 组中 polarity = pos/zero 或 level = 0（value ≥ 0）绝不标红，
 * 盈利日显示浅翠绿、零值显示中性浅灰，仅真实亏损（neg + level 1..4）按深度着红。
 */
export function getHeatCellAppearance(
  groupKey: HeatGroupKey,
  tone: HeatGroup['tone'],
  cell: HeatCell | undefined,
): HeatCellAppearance {
  if (!cell || cell.value === null || cell.level === null) {
    return {
      background: 'var(--wb-surface)',
      color: 'var(--wb-text-3)',
      fontWeight: 400,
    }
  }

  if (groupKey === 'loss') {
    if (cell.polarity === 'pos' || cell.value > 0) {
      return {
        background: 'var(--wb-success-bg)',
        color: 'var(--wb-success-fg)',
        fontWeight: 500,
      }
    }
    if (cell.level === 0 || cell.polarity === 'zero' || cell.value >= 0) {
      return {
        background: 'var(--wb-divider)',
        color: 'var(--wb-text-2)',
        fontWeight: 400,
      }
    }
    // 严格仅 polarity === 'neg' 且 value < 0 且 level 1..4 才着红（全部引用 tokens.css 变量）
    switch (cell.level) {
      case 1:
        return { background: 'var(--wb-heat-r1-bg)', color: 'var(--wb-heat-r1-fg)', fontWeight: 500 }
      case 2:
        return { background: 'var(--wb-heat-r2-bg)', color: 'var(--wb-heat-r2-fg)', fontWeight: 600 }
      case 3:
        return { background: 'var(--wb-heat-r3-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      case 4:
        return { background: 'var(--wb-heat-r4-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      default:
        return { background: 'var(--wb-divider)', color: 'var(--wb-text-2)', fontWeight: 400 }
    }
  }

  if (cell.level === 0) {
    return {
      background: 'var(--wb-divider)',
      color: 'var(--wb-text-2)',
      fontWeight: 400,
    }
  }

  if (tone === 'green') {
    switch (cell.level) {
      case 1:
        return { background: 'var(--wb-heat-g1-bg)', color: 'var(--wb-heat-g1-fg)', fontWeight: 500 }
      case 2:
        return { background: 'var(--wb-heat-g2-bg)', color: 'var(--wb-heat-g2-fg)', fontWeight: 600 }
      case 3:
        return { background: 'var(--wb-heat-g3-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      case 4:
        return { background: 'var(--wb-heat-g4-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      default:
        return { background: 'var(--wb-divider)', color: 'var(--wb-text-2)', fontWeight: 400 }
    }
  }

  if (tone === 'blue') {
    switch (cell.level) {
      case 1:
        return { background: 'var(--wb-heat-b1-bg)', color: 'var(--wb-heat-b1-fg)', fontWeight: 500 }
      case 2:
        return { background: 'var(--wb-heat-b2-bg)', color: 'var(--wb-heat-b2-fg)', fontWeight: 600 }
      case 3:
        return { background: 'var(--wb-heat-b3-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      case 4:
        return { background: 'var(--wb-heat-b4-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      default:
        return { background: 'var(--wb-divider)', color: 'var(--wb-text-2)', fontWeight: 400 }
    }
  }

  if (tone === 'amber') {
    switch (cell.level) {
      case 1:
        return { background: 'var(--wb-heat-a1-bg)', color: 'var(--wb-heat-a1-fg)', fontWeight: 500 }
      case 2:
        return { background: 'var(--wb-heat-a2-bg)', color: 'var(--wb-heat-a2-fg)', fontWeight: 600 }
      case 3:
        return { background: 'var(--wb-heat-a3-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      case 4:
        return { background: 'var(--wb-heat-a4-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
      default:
        return { background: 'var(--wb-divider)', color: 'var(--wb-text-2)', fontWeight: 400 }
    }
  }

  // tone === 'red' fallback (非 loss 组)
  switch (cell.level) {
    case 1:
      return { background: 'var(--wb-heat-r1-bg)', color: 'var(--wb-heat-r1-fg)', fontWeight: 500 }
    case 2:
      return { background: 'var(--wb-heat-r2-bg)', color: 'var(--wb-heat-r2-fg)', fontWeight: 600 }
    case 3:
      return { background: 'var(--wb-heat-r3-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
    case 4:
      return { background: 'var(--wb-heat-r4-bg)', color: 'var(--wb-heat-dark-fg)', fontWeight: 600 }
    default:
      return { background: 'var(--wb-divider)', color: 'var(--wb-text-2)', fontWeight: 400 }
  }
}

export function getToneAccentColor(tone: HeatGroup['tone']): string {
  switch (tone) {
    case 'green':
      return 'var(--wb-success-fg)'
    case 'red':
      return 'var(--wb-danger-fg)'
    case 'blue':
      return 'var(--wb-primary)'
    case 'amber':
      return 'var(--wb-warning-fg)'
  }
}

export function getDispatchActionLabel(canDispatch: boolean): string {
  return canDispatch ? '一键派单' : '加入我的待办'
}
