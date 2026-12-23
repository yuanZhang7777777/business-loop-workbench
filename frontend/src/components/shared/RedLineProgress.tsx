import React from 'react'
import { Tooltip } from 'antd'
import type { TargetStatus } from '../../types/navigation'
import { StatusLight } from './StatusLight'

export interface RedLineProgressProps {
  label: string
  valuePct: number | null
  limitPct: number
  watchRatio?: number
  status: TargetStatus
  extraNote?: string
}

const STATUS_TO_LIGHT = {
  pass: { light: 'green' as const, label: '达标', fill: 'var(--wb-success-fill)' },
  watch: { light: 'amber' as const, label: '临界', fill: 'var(--wb-warning-fill)' },
  breach: { light: 'red' as const, label: '超线', fill: 'var(--wb-danger-fill)' },
  na: { light: 'gray' as const, label: '无基数', fill: 'var(--wb-gray-fill)' },
}

export const RedLineProgress: React.FC<RedLineProgressProps> = ({
  label,
  valuePct,
  limitPct,
  watchRatio = 0.8,
  status,
  extraNote,
}) => {
  const cfg = STATUS_TO_LIGHT[status] || STATUS_TO_LIGHT.na
  // 量程设为红线的 1.5 倍（若实值更大则自动扩展），让红线刻度落在 66.7% 位置清晰可读
  const scaleMax = Math.max(limitPct * 1.5, valuePct !== null ? valuePct * 1.1 : limitPct * 1.5, 0.1)
  const limitPosPct = Math.min(96, (limitPct / scaleMax) * 100)
  const watchPosPct = Math.min(94, ((limitPct * watchRatio) / scaleMax) * 100)
  const fillWidthPct = valuePct !== null && valuePct >= 0 ? Math.min(100, (valuePct / scaleMax) * 100) : 0

  const valueText = valuePct !== null && Number.isFinite(valuePct) ? `${valuePct.toFixed(2)}%` : '—'
  const statusText =
    status === 'breach' && valuePct !== null
      ? `超线 ${(valuePct - limitPct).toFixed(2)}pp`
      : status === 'watch'
        ? `临界（≥${(limitPct * watchRatio).toFixed(1)}%）`
        : cfg.label

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--wb-text-2)' }}>{label}</span>
        <StatusLight status={cfg.light} text={statusText} compact />
      </div>

      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 8 }}>
        <span className="wb-num" style={{ fontSize: 22, fontWeight: 600, color: 'var(--wb-text)' }}>
          {valueText}
        </span>
        <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
          红线 ≤ {limitPct}%{extraNote ? ` · ${extraNote}` : ''}
        </span>
      </div>

      <Tooltip
        title={`当前 ${valueText}，红线 ≤ ${limitPct}%，临界线 ${(limitPct * watchRatio).toFixed(2)}%（红线 ${Math.round(watchRatio * 100)}%）`}
      >
        <div
          style={{
            position: 'relative',
            height: 10,
            borderRadius: 'var(--wb-radius-sm)',
            background: 'var(--wb-divider)',
            overflow: 'visible',
          }}
        >
          <div
            style={{
              height: '100%',
              width: `${fillWidthPct}%`,
              background: cfg.fill,
              borderRadius: 'var(--wb-radius-sm)',
              transition: 'width 150ms ease',
            }}
          />
          {/* 临界虚线（80% 红线） */}
          <div
            aria-hidden="true"
            style={{
              position: 'absolute',
              top: -2,
              bottom: -2,
              left: `${watchPosPct}%`,
              borderLeft: '1px dashed var(--wb-warning-fill)',
            }}
          />
          {/* 红线实线刻度 */}
          <div
            aria-hidden="true"
            style={{
              position: 'absolute',
              top: -3,
              bottom: -3,
              left: `${limitPosPct}%`,
              width: 2,
              background: 'var(--wb-danger-fill)',
            }}
          />
        </div>
      </Tooltip>

      <div
        className="wb-num"
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          fontSize: 11,
          color: 'var(--wb-text-3)',
        }}
      >
        <span>0%</span>
        <span>临界 {(limitPct * watchRatio).toFixed(1)}% · 红线 {limitPct}%</span>
      </div>
    </div>
  )
}
