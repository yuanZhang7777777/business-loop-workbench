import React from 'react'
import { Tooltip } from 'antd'
import { StatusLight } from '../../../components/shared'
import type { CockpitPeriod, Metric, RedlineStatus, WarehouseRowKey } from '../../../types/cockpit'
import {
  REDLINE_LIGHT_MAP,
  formatCny,
  formatCnyAov,
  formatCnyExact,
  formatCompare,
  formatCount,
  formatPct,
} from './cockpitFormat'

export interface MetricCellSpec<TRow> {
  key: string
  title: string
  titleTooltip?: string
  kind: 'cny' | 'aov' | 'count' | 'pct'
  wide?: boolean
  getMetric: (row: TRow) => Metric
  getRedline?: (row: TRow) => {
    shareMetric: Metric
    status: RedlineStatus
    redlinePct: number
    watchRatio: number
  }
}

interface MetricMatrixProps<TRow extends { key: WarehouseRowKey; label: string }> {
  rows: TRow[]
  columns: MetricCellSpec<TRow>[]
  period: CockpitPeriod
}

function formatPrimary(val: number | null, kind: 'cny' | 'aov' | 'count' | 'pct'): string {
  if (val === null || !Number.isFinite(val)) return '—'
  if (kind === 'pct') return formatPct(val)
  if (kind === 'count') return formatCount(val)
  if (kind === 'aov') return formatCnyAov(val)
  return formatCny(val)
}

function formatExactTooltip(val: number | null, kind: 'cny' | 'aov' | 'count' | 'pct'): string {
  if (val === null || !Number.isFinite(val)) return '当前筛选周期内无数据'
  if (kind === 'pct') return `精确值：${formatPct(val)}`
  if (kind === 'count') return `精确值：${formatCount(val)}`
  if (kind === 'aov') return `精确客单价：${formatCnyAov(val)}`
  return `精确金额：${formatCnyExact(val)}`
}

export function MetricMatrix<TRow extends { key: WarehouseRowKey; label: string }>({
  rows,
  columns,
  period,
}: MetricMatrixProps<TRow>) {
  const prevShortLabel = period.granularity === 'week' ? '较上周' : '较昨日'
  const prevFullLabel = period.prev?.label || prevShortLabel
  const showLastWeek = period.granularity === 'day' || period.last_week !== null
  const lastWeekShortLabel = '较上周'
  const lastWeekFullLabel = period.last_week?.label || '较上周同日'
  const overseas = rows.find((row) => row.key === 'overseas')
  const direct = rows.find((row) => row.key === 'direct')

  function warehouseMix(col: MetricCellSpec<TRow>) {
    if (!overseas || !direct || !['order_cnt', 'order_amount_cny', 'revenue_cny', 'ad_spend_cny', 'loss_order_cnt'].includes(col.key)) {
      return null
    }
    const a = col.getMetric(overseas).value
    const b = col.getMetric(direct).value
    if (a === null || b === null || !Number.isFinite(a + b) || a < 0 || b < 0 || a + b === 0) return null
    return (
      <Tooltip title={`海外仓 ${formatPrimary(a, col.kind)} · 直发仓 ${formatPrimary(b, col.kind)}`}>
        <span className="wb-warehouse-track" aria-hidden="true">
          <span style={{ flex: `${a} 1 0` }} />
          <span style={{ flex: `${b} 1 0` }} />
        </span>
      </Tooltip>
    )
  }

  return (
    <div className="wb-matrix-scroll">
      <table className="wb-matrix-table">
        <thead>
          <tr>
            <th>仓别</th>
            {columns.map((col) => (
              <th key={col.key} className={col.wide ? 'wb-matrix-col-wide' : undefined}>
                {col.titleTooltip ? (
                  <Tooltip title={col.titleTooltip}>
                    <span style={{ borderBottom: '1px dashed var(--wb-border-hover)', cursor: 'help' }}>
                      {col.title}
                    </span>
                  </Tooltip>
                ) : (
                  col.title
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key} className={row.key === 'all' ? 'is-all' : undefined}>
              <td>
                <span className={`wb-matrix-row-label wb-wh-${row.key}`}>{row.label}</span>
              </td>
              {columns.map((col) => {
                const metric = col.getMetric(row)
                const redline = col.getRedline?.(row)
                const isNegative =
                  metric.value !== null && Number.isFinite(metric.value) && metric.value < 0
                const isLossAmount = col.key === 'loss_amount_cny'
                const prevFmt = formatCompare(metric.vs_prev, metric.direction, col.kind, prevFullLabel, {
                  isLossAmount,
                })
                const lastWeekFmt = showLastWeek
                  ? formatCompare(metric.vs_last_week, metric.direction, col.kind, lastWeekFullLabel, {
                      isLossAmount,
                    })
                  : null

                const lightInfo = redline ? REDLINE_LIGHT_MAP[redline.status] : null
                const shareTooltip = redline
                  ? `占比：${formatPct(redline.shareMetric.value)}｜红线 ${redline.redlinePct}%（临界 ≥ ${(
                      redline.redlinePct * redline.watchRatio
                    ).toFixed(2)}%）`
                  : ''

                return (
                  <td key={col.key}>
                    <div className="wb-metric-cell">
                      <div className="wb-metric-main-row">
                        <Tooltip title={formatExactTooltip(metric.value, col.kind)}>
                          <span className={`wb-metric-main ${isNegative ? 'is-neg' : ''}`.trim()}>
                            {formatPrimary(metric.value, col.kind)}
                          </span>
                        </Tooltip>
                        {lightInfo && (
                          <Tooltip title={shareTooltip}>
                            <span>
                              <StatusLight status={lightInfo.status} text={lightInfo.text} compact />
                            </span>
                          </Tooltip>
                        )}
                      </div>

                      {row.key === 'all' && metric.value !== null && warehouseMix(col)}
                      {redline && (
                        <Tooltip title={shareTooltip}>
                          <div className="wb-metric-share">
                            占比{' '}
                            <strong
                              style={{
                                color:
                                  redline.status === 'breach'
                                    ? 'var(--wb-danger-fg)'
                                    : redline.status === 'watch'
                                      ? 'var(--wb-warning-fg)'
                                      : 'var(--wb-text)',
                              }}
                            >
                              {formatPct(redline.shareMetric.value)}
                            </strong>
                            <span style={{ color: 'var(--wb-text-3)', marginLeft: 3 }}>
                              (红线{redline.redlinePct}%)
                            </span>
                          </div>
                        </Tooltip>
                      )}

                      <div className="wb-metric-cmps">
                        <Tooltip title={prevFmt.tooltip}>
                          <div className="wb-metric-cmp-row">
                            <span className="wb-metric-cmp-lbl">{prevShortLabel}</span>
                            <span className="wb-metric-cmp-val" style={{ color: prevFmt.color }}>
                              {prevFmt.text}
                            </span>
                          </div>
                        </Tooltip>

                        {lastWeekFmt && (
                          <Tooltip title={lastWeekFmt.tooltip}>
                            <div className="wb-metric-cmp-row">
                              <span className="wb-metric-cmp-lbl">{lastWeekShortLabel}</span>
                              <span className="wb-metric-cmp-val" style={{ color: lastWeekFmt.color }}>
                                {lastWeekFmt.text}
                              </span>
                            </div>
                          </Tooltip>
                        )}
                      </div>
                    </div>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
