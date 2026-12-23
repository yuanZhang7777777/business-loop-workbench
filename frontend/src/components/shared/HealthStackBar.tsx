import React from 'react'
import { Tooltip } from 'antd'
import type { Tone } from '../../types/navigation'

export interface HealthSegment {
  key: string
  label: string
  tone: Tone
  stock_value_cny: number
  sku_count: number
  share_pct: number
}

export interface HealthStackBarProps {
  segments: HealthSegment[]
  onSegmentClick?: (key: string) => void
}

const TONE_COLOR: Record<Tone, string> = {
  green: 'var(--wb-success-fill)',
  blue: 'var(--wb-info-fill)',
  amber: 'var(--wb-warning-fill)',
  red: 'var(--wb-danger-fill)',
  gray: 'var(--wb-gray-fill)',
}

const ORDER = ['healthy', 'new_le60', 'slow_warning', 'provision']

function fmtCny(v: number): string {
  if (!Number.isFinite(v)) return '¥0'
  if (Math.abs(v) >= 10000) return `¥${(v / 10000).toFixed(2)}万`
  return `¥${Math.round(v).toLocaleString('zh-CN')}`
}

export const HealthStackBar: React.FC<HealthStackBarProps> = ({ segments, onSegmentClick }) => {
  const ordered = [...segments].sort((a, b) => {
    const ia = ORDER.indexOf(a.key)
    const ib = ORDER.indexOf(b.key)
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib)
  })

  const totalVal = ordered.reduce((acc, s) => acc + (s.stock_value_cny || 0), 0)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div
        style={{
          display: 'flex',
          width: '100%',
          height: 14,
          borderRadius: 'var(--wb-radius-sm)',
          overflow: 'hidden',
          background: 'var(--wb-divider)',
          gap: 1,
        }}
      >
        {ordered.map((seg) => {
          const pct = totalVal > 0 ? (seg.stock_value_cny / totalVal) * 100 : 0
          if (pct <= 0) return null
          return (
            <Tooltip
              key={seg.key}
              title={`${seg.label}：¥${Math.round(seg.stock_value_cny).toLocaleString('zh-CN')}（${seg.share_pct.toFixed(2)}%，${seg.sku_count.toLocaleString('zh-CN')} SKU）${onSegmentClick ? ' · 点击查看明细' : ''}`}
            >
              <div
                role={onSegmentClick ? 'button' : undefined}
                tabIndex={onSegmentClick ? 0 : undefined}
                aria-label={`${seg.label} ${seg.share_pct.toFixed(1)}%`}
                onClick={() => onSegmentClick?.(seg.key)}
                onKeyDown={(e) => {
                  if (onSegmentClick && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault()
                    onSegmentClick(seg.key)
                  }
                }}
                style={{
                  width: `${pct}%`,
                  minWidth: pct > 0 ? 4 : 0,
                  height: '100%',
                  background: TONE_COLOR[seg.tone] || TONE_COLOR.gray,
                  cursor: onSegmentClick ? 'pointer' : 'default',
                }}
              />
            </Tooltip>
          )
        })}
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 18px' }}>
        {ordered.map((seg) => (
          <button
            key={seg.key}
            type="button"
            onClick={() => onSegmentClick?.(seg.key)}
            disabled={!onSegmentClick}
            className="wb-num"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '2px 4px',
              border: 'none',
              background: 'transparent',
              cursor: onSegmentClick ? 'pointer' : 'default',
              fontSize: 12,
              color: 'var(--wb-text)',
            }}
          >
            <span
              aria-hidden="true"
              style={{
                width: 9,
                height: 9,
                borderRadius: 2,
                background: TONE_COLOR[seg.tone] || TONE_COLOR.gray,
                flexShrink: 0,
              }}
            />
            <span style={{ fontWeight: 600 }}>{seg.label}</span>
            <span>{fmtCny(seg.stock_value_cny)}</span>
            <span style={{ color: 'var(--wb-text-2)' }}>
              ({seg.share_pct.toFixed(1)}% · {seg.sku_count.toLocaleString('zh-CN')} SKU)
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}
