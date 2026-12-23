import React, { useMemo, useState } from 'react'
import { Tooltip } from 'antd'
import type { CountryShareRow } from '../../../types/cockpit'
import { formatCnyExact, formatCnyShort, formatPct } from './cockpitFormat'

interface CountryDonutProps {
  items: CountryShareRow[]
}

// 负收入或无有效分母时，环图和堆叠条都无法表示真实占比，保留列表原值。
export function canChartCountries(items: CountryShareRow[]) {
  return items.every((row) =>
    Number.isFinite(row.revenue_cny) && row.revenue_cny >= 0 &&
    row.share_pct !== null && row.share_pct >= 0 && row.share_pct <= 100,
  ) && items.some((row) => row.revenue_cny > 0)
}

const SLICE_COLORS = [
  'var(--wb-cat-1)',
  'var(--wb-cat-2)',
  'var(--wb-cat-3)',
  'var(--wb-cat-4)',
  'var(--wb-cat-5)',
  'var(--wb-cat-6)',
  'var(--wb-cat-7)',
  'var(--wb-cat-8)',
]

export const CountryDonut: React.FC<CountryDonutProps> = ({ items }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const canChart = canChartCountries(items)
  const totalRevenue = useMemo(
    () => items.reduce((sum, it) => sum + it.revenue_cny, 0),
    [items],
  )

  if (!items.length) {
    return <div className="wb-inline-empty">暂无国家分布数据</div>
  }

  const size = 132
  const cx = size / 2
  const cy = size / 2
  const radius = 48
  const strokeWidth = 18
  const circumference = 2 * Math.PI * radius
  const gap = items.filter((it) => it.revenue_cny > 0).length > 1 ? 1.5 : 0

  let cumulative = 0
  const slices = items.map((it, idx) => {
    const ratio = canChart ? it.revenue_cny / totalRevenue : 0
    const rawLen = ratio * circumference
    const dashLen = rawLen - Math.min(rawLen * 0.1, gap)
    const offset = -cumulative
    cumulative += rawLen
    return {
      item: it,
      color: SLICE_COLORS[idx % SLICE_COLORS.length],
      dashArray: `${dashLen} ${circumference - dashLen}`,
      dashOffset: offset,
    }
  })

  const hovered = hoverIdx !== null ? slices[hoverIdx] : null

  return (
    <div className="wb-donut-wrap">
      {canChart ? <svg
        width={size}
        height={size}
        viewBox={`0 0 ${size} ${size}`}
        role="img"
        aria-label="各国家发货收入占比环形图"
      >
        <circle
          cx={cx}
          cy={cy}
          r={radius}
          fill="none"
          stroke="var(--wb-divider)"
          strokeWidth={strokeWidth}
        />
        <g transform={`rotate(-90 ${cx} ${cy})`}>
          {slices.map((s, idx) => (
            <circle
              key={s.item.country}
              cx={cx}
              cy={cy}
              r={radius}
              fill="none"
              stroke={s.color}
              strokeWidth={hoverIdx === idx ? strokeWidth + 2.5 : strokeWidth}
              strokeDasharray={s.dashArray}
              strokeDashoffset={s.dashOffset}
              style={{ cursor: 'pointer', transition: 'stroke-width 120ms ease' }}
              onMouseEnter={() => setHoverIdx(idx)}
              onMouseLeave={() => setHoverIdx(null)}
            />
          ))}
        </g>

        <text
          x={cx}
          y={cy - 4}
          textAnchor="middle"
          fontSize={12.5}
          fontWeight={700}
          fill="var(--wb-text)"
          style={{ fontVariantNumeric: 'tabular-nums' }}
        >
          {hovered
            ? formatPct(hovered.item.share_pct, 1)
            : formatCnyShort(totalRevenue)}
        </text>
        <text
          x={cx}
          y={cy + 13}
          textAnchor="middle"
          fontSize={10.5}
          fill="var(--wb-text-3)"
        >
          {hovered ? `${hovered.item.label || hovered.item.country}` : '总发货收入'}
        </text>
      </svg> : <span className="wb-sub-hint">收入包含负值或占比不可用，显示各国原值</span>}

      <div className="wb-donut-legend">
        {slices.map((s, idx) => {
          const it = s.item
          return (
            <Tooltip
              key={it.country}
              title={`${it.label || it.country} (${it.country})：收入 ${formatCnyExact(it.revenue_cny)} · 占比 ${formatPct(it.share_pct)} · 真实一毛率 ${formatPct(it.real_margin_pct)}`}
            >
              <div
                className={`wb-donut-legend-row ${hoverIdx === idx ? 'active' : ''}`.trim()}
                onMouseEnter={() => setHoverIdx(idx)}
                onMouseLeave={() => setHoverIdx(null)}
              >
                <span className="wb-donut-legend-left">
                  {canChart && <span className="wb-donut-dot" style={{ background: s.color }} />}
                  <span style={{ color: 'var(--wb-text)', fontWeight: 500 }}>
                    {it.label || it.country}
                  </span>
                  <span style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>{it.country}</span>
                </span>
                <span className="wb-donut-legend-right">
                  <span style={{ color: 'var(--wb-text)' }}>
                    {canChart ? formatCnyShort(it.revenue_cny) : formatCnyExact(it.revenue_cny)}
                  </span>
                  <strong style={{ color: 'var(--wb-text-2)', minWidth: 42, textAlign: 'right' }}>
                    {formatPct(it.share_pct, 1)}
                  </strong>
                </span>
              </div>
            </Tooltip>
          )
        })}
      </div>
    </div>
  )
}
