import React, { useState } from 'react'
import { formatWan } from '../api/client'

export interface DailyTrendPoint {
  biz_date: string
  total_rev: number
  deadstock_margin: number
  online_margin: number
  normal_margin: number
  clearance_margin: number
  ad_rate: number
  refund_rate: number
  cost_rate: number
}

export const DualMarginTrendChart: React.FC<{ data: DailyTrendPoint[] }> = ({ data }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  if (!data || data.length === 0) {
    return <div style={{ padding: 28, textAlign: 'center', color: 'var(--wb-text-3)' }}>当前筛选条件下暂无趋势数据</div>
  }

  const width = 760
  const height = 215
  const padL = 58
  const padR = 44
  const padT = 18
  const padB = 28
  const innerW = width - padL - padR
  const innerH = height - padT - padB

  const maxRev = Math.max(...data.map((d) => d.total_rev), 100)
  const allRates = data.flatMap((d) => [d.deadstock_margin, d.online_margin, d.ad_rate])
  const minM = Math.min(...allRates, 0)
  const maxM = Math.max(...allRates, 20)
  const spanM = Math.max(maxM - minM, 6)

  const xOf = (i: number) => (data.length === 1 ? padL + innerW / 2 : padL + (i / (data.length - 1)) * innerW)
  const yOfM = (m: number) => padT + innerH - ((m - minM) / spanM) * innerH
  const barW = Math.max(6, Math.min(22, (innerW / Math.max(data.length, 1)) * 0.5))

  const deadPath = data
    .map((d, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i).toFixed(1)} ${yOfM(d.deadstock_margin).toFixed(1)}`)
    .join(' ')
  const onlinePath = data
    .map((d, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i).toFixed(1)} ${yOfM(d.online_margin).toFixed(1)}`)
    .join(' ')
  const adPath = data
    .map((d, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i).toFixed(1)} ${yOfM(d.ad_rate).toFixed(1)}`)
    .join(' ')

  const active = hoverIdx !== null ? data[hoverIdx] : data[data.length - 1]
  const labelStep = Math.max(1, Math.ceil(data.length / 7))

  return (
    <div>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 8,
          marginBottom: 8,
        }}
      >
        <div style={{ display: 'flex', gap: 14, fontSize: 12, color: 'var(--wb-text-2)', flexWrap: 'wrap' }}>
          <span>
            <span
              style={{
                display: 'inline-block',
                width: 10,
                height: 10,
                background: 'var(--wb-chart-rev)',
                borderRadius: 2,
                marginRight: 5,
              }}
            />
            日发货营收
          </span>
          <span>
            <span
              style={{
                display: 'inline-block',
                width: 14,
                height: 2.5,
                background: 'var(--wb-primary)',
                verticalAlign: 'middle',
                marginRight: 5,
              }}
            />
            死库前毛利率
          </span>
          <span>
            <span
              style={{
                display: 'inline-block',
                width: 14,
                borderTop: '2px dashed #6b6f7e',
                verticalAlign: 'middle',
                marginRight: 5,
              }}
            />
            上线毛利率
          </span>
          <span>
            <span
              style={{
                display: 'inline-block',
                width: 14,
                borderTop: '2px dotted #f26d5b',
                verticalAlign: 'middle',
                marginRight: 5,
              }}
            />
            营销费率
          </span>
        </div>
        {active && (
          <div
            style={{
              fontSize: 12,
              color: 'var(--wb-text-2)',
              background: 'var(--wb-surface-subtle)',
              padding: '2px 10px',
              borderRadius: 'var(--wb-radius)',
              border: '1px solid var(--wb-border)',
            }}
            className="wb-num"
          >
            <strong style={{ color: 'var(--wb-text)' }}>{active.biz_date}</strong> · 营收 {formatWan(active.total_rev)} ·
            死库前 <strong style={{ color: 'var(--wb-primary)' }}>{active.deadstock_margin.toFixed(1)}%</strong> · 上线{' '}
            <strong style={{ color: 'var(--wb-text)' }}>{active.online_margin.toFixed(1)}%</strong> · 营销{' '}
            <strong style={{ color: 'var(--wb-warning-fg)' }}>{active.ad_rate.toFixed(1)}%</strong> · 退款{' '}
            {active.refund_rate.toFixed(1)}%
          </div>
        )}
      </div>

      <svg viewBox={`0 0 ${width} ${height}`} style={{ width: '100%', height: 215, display: 'block' }}>
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const y = padT + innerH * (1 - t)
          const mv = minM + spanM * t
          return (
            <g key={t}>
              <line x1={padL} x2={width - padR} y1={y} y2={y} stroke="#f1f5f9" strokeWidth={1} />
              <text x={width - padR + 6} y={y + 3} fontSize={10} fill="#64748b">
                {mv.toFixed(0)}%
              </text>
            </g>
          )
        })}

        {minM < 0 && maxM > 0 && (
          <line
            x1={padL}
            x2={width - padR}
            y1={yOfM(0)}
            y2={yOfM(0)}
            stroke="#cbd5e1"
            strokeDasharray="3 3"
            strokeWidth={1}
          />
        )}

        {data.map((d, i) => {
          const x = xOf(i)
          const h = (d.total_rev / maxRev) * (innerH * 0.76)
          const y = padT + innerH - h
          return (
            <rect
              key={d.biz_date}
              x={x - barW / 2}
              y={y}
              width={barW}
              height={Math.max(2, h)}
              rx={3}
              fill={hoverIdx === i ? '#d7d1fa' : '#e8ebf4'}
            />
          )
        })}

        <path d={deadPath} fill="none" stroke="#5c4ce6" strokeWidth={2.2} strokeLinejoin="round" />
        <path d={onlinePath} fill="none" stroke="#6b6f7e" strokeWidth={1.8} strokeDasharray="5 3" strokeLinejoin="round" />
        <path d={adPath} fill="none" stroke="#f26d5b" strokeWidth={1.6} strokeDasharray="2 3" strokeLinejoin="round" />

        {data.map((d, i) => {
          const x = xOf(i)
          const isHover = hoverIdx === i
          return (
            <g
              key={`pt-${d.biz_date}`}
              onMouseEnter={() => setHoverIdx(i)}
              onMouseLeave={() => setHoverIdx(null)}
              style={{ cursor: 'pointer' }}
            >
              <rect
                x={x - Math.max(8, innerW / Math.max(data.length * 2, 2))}
                y={padT}
                width={Math.max(16, innerW / Math.max(data.length, 1))}
                height={innerH}
                fill="transparent"
              />
              <circle cx={x} cy={yOfM(d.deadstock_margin)} r={isHover ? 4.5 : 2.5} fill="#5c4ce6" />
              <circle cx={x} cy={yOfM(d.online_margin)} r={isHover ? 4 : 2.2} fill="#6b6f7e" />
              <circle cx={x} cy={yOfM(d.ad_rate)} r={isHover ? 3.8 : 2} fill="#f26d5b" />
              {(i % labelStep === 0 || i === data.length - 1) && (
                <text x={x} y={height - 8} textAnchor="middle" fontSize={10} fill="#64748b">
                  {d.biz_date.slice(5)}
                </text>
              )}
            </g>
          )
        })}

        <text x={padL - 6} y={padT + 4} textAnchor="end" fontSize={10} fill="#64748b">
          {formatWan(maxRev)}
        </text>
        <text x={padL - 6} y={padT + innerH} textAnchor="end" fontSize={10} fill="#64748b">
          ¥0
        </text>
      </svg>
    </div>
  )
}

export interface JitiTrendPoint {
  biz_date: string
  sku_count: number
  overseas_avail_qty: number
  public_pool_qty: number
  stock_value_cny: number
  daily_consumed_cny: number
  zero_sales_count: number
}

export const JitiDepletionChart: React.FC<{ data: JitiTrendPoint[] }> = ({ data }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  if (!data || data.length === 0) {
    return <div style={{ padding: 20, textAlign: 'center', color: 'var(--wb-text-3)' }}>暂无 12.2 计提名单去化趋势</div>
  }

  const width = 760
  const height = 168
  const padL = 62
  const padR = 24
  const padT = 16
  const padB = 26
  const innerW = width - padL - padR
  const innerH = height - padT - padB

  const vals = data.map((d) => d.stock_value_cny)
  const minV = Math.min(...vals) * 0.92
  const maxV = Math.max(...vals) * 1.04
  const spanV = Math.max(maxV - minV, 1000)

  const xOf = (i: number) => (data.length === 1 ? padL + innerW / 2 : padL + (i / (data.length - 1)) * innerW)
  const yOf = (v: number) => padT + innerH - ((v - minV) / spanV) * innerH
  const linePath = data
    .map((d, i) => `${i === 0 ? 'M' : 'L'} ${xOf(i).toFixed(1)} ${yOf(d.stock_value_cny).toFixed(1)}`)
    .join(' ')

  const active = hoverIdx !== null ? data[hoverIdx] : data[data.length - 1]
  const labelStep = Math.max(1, Math.ceil(data.length / 6))

  return (
    <div>
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 8,
          marginBottom: 6,
        }}
      >
        <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-text)' }}>
          12.2 计提名单（4,229 SKU）近 15 日剩余货值去化走势
        </span>
        {active && (
          <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }} className="wb-num">
            <strong style={{ color: 'var(--wb-text)' }}>{active.biz_date}</strong> · 剩余货值{' '}
            <strong style={{ color: 'var(--wb-primary)' }}>{formatWan(active.stock_value_cny)}</strong> · 当日去化{' '}
            {formatWan(active.daily_consumed_cny)} · 零动销 {active.zero_sales_count} 款
          </span>
        )}
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} style={{ width: '100%', height: 168, display: 'block' }}>
        {[0, 0.5, 1].map((t) => {
          const y = padT + innerH * (1 - t)
          return <line key={t} x1={padL} x2={width - padR} y1={y} y2={y} stroke="#f1f5f9" strokeWidth={1} />
        })}
        <path d={linePath} fill="none" stroke="#5c4ce6" strokeWidth={2.2} strokeLinejoin="round" />
        {data.map((d, i) => {
          const x = xOf(i)
          return (
            <g
              key={d.biz_date}
              onMouseEnter={() => setHoverIdx(i)}
              onMouseLeave={() => setHoverIdx(null)}
              style={{ cursor: 'pointer' }}
            >
              <rect x={x - 14} y={padT} width={28} height={innerH} fill="transparent" />
              <circle cx={x} cy={yOf(d.stock_value_cny)} r={hoverIdx === i ? 4.5 : 2.6} fill="#5c4ce6" />
              {(i % labelStep === 0 || i === data.length - 1) && (
                <text x={x} y={height - 6} textAnchor="middle" fontSize={10} fill="#64748b">
                  {d.biz_date.slice(5)}
                </text>
              )}
            </g>
          )
        })}
        <text x={padL - 6} y={padT + 4} textAnchor="end" fontSize={10} fill="#64748b">
          {formatWan(maxV)}
        </text>
        <text x={padL - 6} y={padT + innerH} textAnchor="end" fontSize={10} fill="#64748b">
          {formatWan(minV)}
        </text>
      </svg>
    </div>
  )
}

export interface HorizontalBarItem {
  label: string
  color: string
  valueText: string
  metaText: string
  pct: number
}

export const HorizontalBarList: React.FC<{ items: HorizontalBarItem[] }> = ({ items }) => {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 11 }}>
      {items.map((it) => (
        <div key={it.label}>
          <div
            style={{
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'baseline',
              flexWrap: 'wrap',
              gap: '2px 8px',
              fontSize: 12,
              marginBottom: 4,
            }}
          >
            <span style={{ fontWeight: 500, color: 'var(--wb-text)' }}>{it.label}</span>
            <span className="wb-num" style={{ color: 'var(--wb-text-2)' }}>
              <strong style={{ color: 'var(--wb-text)' }}>{it.valueText}</strong>
              <span style={{ color: 'var(--wb-text-3)', marginLeft: 6 }}>{it.metaText}</span>
            </span>
          </div>
          <div style={{ height: 7, background: 'var(--wb-divider)', borderRadius: 4, overflow: 'hidden' }}>
            <div
              style={{
                width: `${Math.min(100, Math.max(2, it.pct))}%`,
                height: '100%',
                background: it.color,
                borderRadius: 4,
                transition: 'width 140ms ease',
              }}
            />
          </div>
        </div>
      ))}
    </div>
  )
}
