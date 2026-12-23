import type { LightStatus } from '../../../components/shared'
import type { Compare, MetricDirection, RedlineStatus } from '../../../types/cockpit'

export const REDLINE_LIGHT_MAP: Record<RedlineStatus, { status: LightStatus; text: string }> = {
  pass: { status: 'green', text: '达标' },
  watch: { status: 'amber', text: '临界' },
  breach: { status: 'red', text: '超线' },
  na: { status: 'gray', text: '无数据' },
}

export function formatCny(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  if (abs >= 1_000_000) {
    return `${sign}¥${(abs / 10000).toFixed(1)}万`
  }
  if (abs > 0 && abs < 1) {
    return `${sign}¥${abs.toFixed(2)}`
  }
  return `${sign}¥${Math.round(abs).toLocaleString('zh-CN')}`
}

export function formatCnyAov(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  return `${sign}¥${abs.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export function formatCnyExact(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  return `${sign}¥${abs.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export function formatCnyShort(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  if (abs >= 10_000) {
    return `${sign}¥${(abs / 10000).toFixed(2)}万`
  }
  return `${sign}¥${Math.round(abs).toLocaleString('zh-CN')}`
}

export function formatCount(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return Math.round(val).toLocaleString('zh-CN')
}

export function formatPct(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return `${val.toFixed(digits)}%`
}

export interface FormattedCompare {
  text: string
  color: string
  tooltip: string
}

function colorForDelta(change: number, direction: MetricDirection): string {
  if (direction === 'neutral' || Math.abs(change) < 1e-9) {
    return 'var(--wb-text-2)'
  }
  if (direction === 'up_good') {
    return change > 0 ? 'var(--wb-success-fg)' : 'var(--wb-danger-fg)'
  }
  // up_bad: 上升为红、下降为绿
  return change > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)'
}

export function formatCompare(
  cmp: Compare | null | undefined,
  direction: MetricDirection,
  kind: 'cny' | 'aov' | 'count' | 'pct',
  label: string,
  options?: { isLossAmount?: boolean },
): FormattedCompare {
  if (!cmp) {
    return {
      text: '—',
      color: 'var(--wb-text-3)',
      tooltip: `${label}：对比期无数据`,
    }
  }

  const isLossAmount = Boolean(options?.isLossAmount)

  const formatBase = (v: number | null) => {
    if (v === null) return '—'
    if (kind === 'pct') return formatPct(v)
    if (kind === 'count') return formatCount(v)
    if (kind === 'aov') return formatCnyAov(v)
    return formatCnyExact(v)
  }

  if (kind === 'pct') {
    const pp = cmp.delta_pp
    if (pp === null || !Number.isFinite(pp)) {
      return {
        text: '—',
        color: 'var(--wb-text-3)',
        tooltip: `${label}：对比期分母为 0 或无数据`,
      }
    }
    const arrow = pp > 0 ? '↑' : pp < 0 ? '↓' : ''
    const sign = pp > 0 ? '+' : ''
    const text = `${arrow}${sign}${pp.toFixed(1)}pp`
    return {
      text,
      color: colorForDelta(pp, direction),
      tooltip: `${label}：基准 ${formatBase(cmp.base)}，变动 ${sign}${pp.toFixed(2)}pp`,
    }
  }

  const pct = cmp.delta_pct
  if (pct === null || !Number.isFinite(pct)) {
    const hasDelta = cmp.delta !== null && Number.isFinite(cmp.delta) && Math.abs(cmp.delta) > 1e-9
    const absDeltaFormatted =
      cmp.delta !== null && Number.isFinite(cmp.delta)
        ? kind === 'count'
          ? formatCount(Math.abs(cmp.delta))
          : formatCnyExact(Math.abs(cmp.delta))
        : ''
    const deltaDesc = hasDelta
      ? isLossAmount
        ? `，亏损额${cmp.delta! > 0 ? '扩大' : '收窄'} ${absDeltaFormatted}`
        : `，绝对变动 ${cmp.delta! > 0 ? '+' : '-'}${absDeltaFormatted}`
      : ''

    // 基准为 0 但 up_bad 指标恶化（如亏损单 0 → 5）时，显式展示带颜色的绝对变动，避免恶化信号被灰色隐藏
    if (hasDelta && direction === 'up_bad' && cmp.delta! > 0) {
      const compactDelta =
        kind === 'count' ? formatCount(cmp.delta) : formatCny(cmp.delta)
      return {
        text: `↑+${compactDelta}`,
        color: colorForDelta(cmp.delta!, direction),
        tooltip: `${label}：基准 ${formatBase(cmp.base)}（基准为 0 无比例）${deltaDesc}`,
      }
    }

    return {
      text: '—',
      color: 'var(--wb-text-3)',
      tooltip: `${label}：基准期为 0 或无数据，无法计算环比比例${deltaDesc}`,
    }
  }

  const arrow = pct > 0 ? '↑' : pct < 0 ? '↓' : ''
  const sign = pct > 0 ? '+' : ''
  const text = `${arrow}${sign}${pct.toFixed(1)}%`
  const deltaTooltip =
    cmp.delta !== null && Number.isFinite(cmp.delta)
      ? isLossAmount
        ? cmp.delta > 0
          ? `亏损额扩大 ${formatCnyExact(Math.abs(cmp.delta))}`
          : cmp.delta < 0
            ? `亏损额收窄 ${formatCnyExact(Math.abs(cmp.delta))}`
            : '亏损额持平'
        : `变动 ${cmp.delta > 0 ? '+' : ''}${kind === 'count' ? formatCount(cmp.delta) : formatCnyExact(cmp.delta)}`
      : '变动 —'
  return {
    text,
    color: colorForDelta(pct, direction),
    tooltip: `${label}：基准 ${formatBase(cmp.base)}，${deltaTooltip}（${sign}${pct.toFixed(2)}%）`,
  }
}
