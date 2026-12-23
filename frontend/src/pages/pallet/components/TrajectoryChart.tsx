import React, { useMemo, useState } from 'react'
import type { RepriceTrajectoryPoint } from '../../../types/pallet'
import { formatQty } from './palletFormatters'

export interface TrajectoryChartProps {
  data: RepriceTrajectoryPoint[]
}

export const TrajectoryChart: React.FC<TrajectoryChartProps> = ({ data }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)

  const points = useMemo(() => (Array.isArray(data) ? data : []), [data])

  if (points.length === 0) {
    return (
      <div
        style={{
          padding: '18px 12px',
          textAlign: 'center',
          fontSize: 12,
          color: 'var(--wb-text-3)',
          background: 'var(--wb-surface-subtle)',
          borderRadius: 'var(--wb-radius)',
          border: '1px solid var(--wb-border)',
        }}
      >
        暂无 9 日轨迹数据
      </div>
    )
  }

  const width = 460
  const height = 166
  const padL = 42
  const padR = 14
  const padT = 22
  const padB = 26
  const innerW = width - padL - padR
  const innerH = height - padT - padB

  const numericVals = points.flatMap((p) =>
    [p.all_order_qty, p.effective_order_qty].filter((v): v is number => v !== null && Number.isFinite(v)),
  )
  const rawMax = numericVals.length ? Math.max(...numericVals) : 100
  const rawMin = numericVals.length ? Math.min(...numericVals) : 0
  const minVal = Math.max(0, Math.floor(rawMin * 0.85))
  const maxVal = Math.max(minVal + 10, Math.ceil(rawMax * 1.12))
  const span = Math.max(maxVal - minVal, 1)

  const xOf = (i: number) =>
    points.length === 1 ? padL + innerW / 2 : padL + (i / (points.length - 1)) * innerW
  const yOf = (v: number) => padT + innerH - ((v - minVal) / span) * innerH

  const buildPath = (getter: (p: RepriceTrajectoryPoint) => number | null) => {
    const cmds: string[] = []
    points.forEach((p, i) => {
      const val = getter(p)
      if (val === null || !Number.isFinite(val)) return
      cmds.push(`${cmds.length === 0 ? 'M' : 'L'} ${xOf(i).toFixed(1)} ${yOf(val).toFixed(1)}`)
    })
    return cmds.join(' ')
  }

  const allPath = buildPath((p) => p.all_order_qty)
  const effPath = buildPath((p) => p.effective_order_qty)

  // 找到从「调前」切换到「调后」的分界索引
  const postStartIdx = points.findIndex(
    (p, idx) => idx > 0 && p.phase && p.phase !== points[0].phase,
  )
  const splitX =
    postStartIdx > 0 ? (xOf(postStartIdx - 1) + xOf(postStartIdx)) / 2 : null

  const activeIdx = hoverIdx !== null ? hoverIdx : points.length - 1
  const active = points[activeIdx]
  const labelStep = Math.max(1, Math.ceil(points.length / 6))

  return (
    <div
      style={{
        background: 'var(--wb-surface-subtle)',
        border: '1px solid var(--wb-border)',
        borderRadius: 'var(--wb-radius)',
        padding: '10px 10px 6px',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 6,
          marginBottom: 6,
          fontSize: 11,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, color: 'var(--wb-text-2)' }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span
              style={{
                width: 12,
                height: 2,
                background: 'var(--wb-primary)',
                display: 'inline-block',
              }}
            />
            生效组下单量
          </span>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <span
              style={{
                width: 12,
                borderTop: '2px dashed var(--wb-gray-fill)',
                display: 'inline-block',
              }}
            />
            全部下单量
          </span>
        </div>

        {active && (
          <div
            className="wb-num"
            style={{
              color: 'var(--wb-text)',
              background: 'var(--wb-surface)',
              border: '1px solid var(--wb-border)',
              borderRadius: 'var(--wb-radius-sm)',
              padding: '1px 7px',
            }}
          >
            <strong>{active.date.slice(5)}</strong>
            <span style={{ color: 'var(--wb-text-2)', marginLeft: 4 }}>[{active.phase || '—'}]</span>
            {' · '}生效 <strong style={{ color: 'var(--wb-primary)' }}>{formatQty(active.effective_order_qty)}</strong>
            {' / '}全部 <strong>{formatQty(active.all_order_qty)}</strong>
            {active.sum_inv !== undefined && active.sum_inv !== null && (
              <span style={{ color: 'var(--wb-text-2)' }}> · 库存 {formatQty(active.sum_inv)}</span>
            )}
          </div>
        )}
      </div>

      <svg
        viewBox={`0 0 ${width} ${height}`}
        style={{ width: '100%', height: 158, display: 'block' }}
        role="img"
        aria-label="大货 0 单销降价 9 日下单量轨迹"
      >
        {/* 调后区间淡底标注 */}
        {splitX !== null && (
          <rect
            x={splitX}
            y={padT}
            width={Math.max(0, width - padR - splitX)}
            height={innerH}
            fill="var(--wb-primary-bg)"
            opacity={0.55}
          />
        )}

        {/* 横向网格与 Y 轴刻度 */}
        {[0, 0.5, 1].map((ratio) => {
          const y = padT + innerH * (1 - ratio)
          const v = minVal + span * ratio
          return (
            <g key={ratio}>
              <line x1={padL} x2={width - padR} y1={y} y2={y} stroke="var(--wb-border)" strokeWidth={1} />
              <text x={padL - 6} y={y + 3} textAnchor="end" fontSize={10} fill="var(--wb-text-3)">
                {Math.round(v)}
              </text>
            </g>
          )
        })}

        {/* 调前基线 / 调后分界线 */}
        {splitX !== null && (
          <g>
            <line
              x1={splitX}
              x2={splitX}
              y1={padT - 4}
              y2={padT + innerH}
              stroke="var(--wb-primary)"
              strokeDasharray="3 3"
              strokeWidth={1.2}
            />
            <text x={splitX - 6} y={padT - 7} textAnchor="end" fontSize={10} fill="var(--wb-text-2)">
              {points[0]?.phase || '调前基线'}
            </text>
            <text
              x={splitX + 6}
              y={padT - 7}
              textAnchor="start"
              fontSize={10}
              fontWeight={600}
              fill="var(--wb-primary)"
            >
              {points[postStartIdx]?.phase || '调后'}
            </text>
          </g>
        )}

        {/* 全部下单量虚线 */}
        {allPath && (
          <path
            d={allPath}
            fill="none"
            stroke="var(--wb-gray-fill)"
            strokeWidth={1.6}
            strokeDasharray="4 3"
            strokeLinejoin="round"
          />
        )}

        {/* 生效组实线 */}
        {effPath && (
          <path
            d={effPath}
            fill="none"
            stroke="var(--wb-primary)"
            strokeWidth={2.2}
            strokeLinejoin="round"
          />
        )}

        {/* 悬停垂线 */}
        {hoverIdx !== null && (
          <line
            x1={xOf(hoverIdx)}
            x2={xOf(hoverIdx)}
            y1={padT}
            y2={padT + innerH}
            stroke="var(--wb-border-hover)"
            strokeWidth={1}
          />
        )}

        {/* 数据点与交互热区 */}
        {points.map((p, i) => {
          const x = xOf(i)
          const isHover = hoverIdx === i
          const hitW = Math.max(18, innerW / Math.max(points.length, 1))
          return (
            <g
              key={`${p.date}-${i}`}
              onMouseEnter={() => setHoverIdx(i)}
              onMouseLeave={() => setHoverIdx(null)}
              style={{ cursor: 'pointer' }}
            >
              <rect x={x - hitW / 2} y={padT} width={hitW} height={innerH} fill="transparent" />
              {p.all_order_qty !== null && Number.isFinite(p.all_order_qty) && (
                <circle
                  cx={x}
                  cy={yOf(p.all_order_qty)}
                  r={isHover ? 4 : 2.3}
                  fill="var(--wb-gray-fill)"
                />
              )}
              {p.effective_order_qty !== null && Number.isFinite(p.effective_order_qty) && (
                <circle
                  cx={x}
                  cy={yOf(p.effective_order_qty)}
                  r={isHover ? 4.5 : 2.8}
                  fill="var(--wb-primary)"
                />
              )}
              {(i % labelStep === 0 || i === points.length - 1) && (
                <text x={x} y={height - 7} textAnchor="middle" fontSize={10} fill="var(--wb-text-3)">
                  {p.date.slice(5)}
                </text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}
