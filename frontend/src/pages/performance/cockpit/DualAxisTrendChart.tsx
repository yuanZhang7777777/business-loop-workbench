import React, { useEffect, useId, useMemo, useRef, useState } from 'react'
import { EmptyState } from '../../../components/shared'
import type { CockpitInsights } from '../../../types/cockpit'
import { formatCnyExact, formatCount, formatPct } from './cockpitFormat'

interface DualAxisTrendChartProps {
  trend: CockpitInsights['trend']
}

export const DualAxisTrendChart: React.FC<DualAxisTrendChartProps> = ({ trend }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null)
  const chartRef = useRef<SVGSVGElement>(null)
  const tooltipId = useId()
  const [width, setWidth] = useState(620)

  const days = trend?.days || []
  const leftAxis = trend?.axis?.left
  const rightAxis = trend?.axis?.right

  const hasAnyData = useMemo(
    () =>
      days.some(
        (d) =>
          d.revenue_cny !== null ||
          d.real_profit_cny !== null ||
          d.real_margin_pct !== null,
      ),
    [days],
  )

  const ready = Boolean(days.length && leftAxis?.ticks?.length && rightAxis?.ticks?.length && hasAnyData)
  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    const measure = () => setWidth(Math.max(220, Math.round(chart.getBoundingClientRect().width)))
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(chart)
    return () => observer.disconnect()
  }, [ready])

  if (!ready) {
    return (
      <EmptyState
        title="近 7 天暂无发货趋势数据"
        hint="当前筛选范围内无可展示的日度发货记录。"
      />
    )
  }

  const height = 176
  const padL = 14 + 7 * Math.max(...leftAxis.labels.map((s) => s.length))
  const padR = 12 + 7 * Math.max(...rightAxis.labels.map((s) => s.length))
  const padT = 10
  const padB = 24
  const innerW = width - padL - padR
  const innerH = height - padT - padB

  const leftSpan = Math.max(leftAxis.max - leftAxis.min, 1e-9)
  const rightSpan = Math.max(rightAxis.max - rightAxis.min, 1e-9)

  const yOfLeft = (v: number) => padT + innerH - ((v - leftAxis.min) / leftSpan) * innerH
  const yOfRight = (v: number) => padT + innerH - ((v - rightAxis.min) / rightSpan) * innerH

  const yZeroLeft = yOfLeft(0)
  const yZeroRight = yOfRight(0)

  const slotW = innerW / days.length
  const barW = Math.min(30, slotW * 0.27)
  const cxOf = (i: number) => padL + slotW * (i + 0.5)

  // 将真实一毛率按非空连续段切分：无数据日自动断线、不连跨
  const segments: { idx: number; x: number; y: number }[][] = []
  let currentSeg: { idx: number; x: number; y: number }[] = []
  days.forEach((d, i) => {
    if (d.real_margin_pct !== null && Number.isFinite(d.real_margin_pct)) {
      currentSeg.push({ idx: i, x: cxOf(i), y: yOfRight(d.real_margin_pct) })
    } else if (currentSeg.length > 0) {
      segments.push(currentSeg)
      currentSeg = []
    }
  })
  if (currentSeg.length > 0) {
    segments.push(currentSeg)
  }

  const hoveredDay = hoverIdx !== null ? days[hoverIdx] ?? null : null
  const hoveredHasData =
    hoveredDay !== null &&
    (hoveredDay.revenue_cny !== null ||
      hoveredDay.real_profit_cny !== null ||
      hoveredDay.real_margin_pct !== null)

  // Tooltip 放在悬浮列左/右侧，避免超出容器边缘
  const tooltipOnLeft = hoverIdx !== null && hoverIdx >= Math.ceil(days.length / 2)
  const hoverPct =
    hoverIdx !== null ? ((cxOf(hoverIdx) / width) * 100) : 50

  return (
    <div className="wb-trend-wrap">
      <div className="wb-trend-legend">
        <div className="wb-trend-legend-items">
          <span className="wb-trend-legend-item">
            <span className="wb-legend-swatch" style={{ background: 'var(--wb-cat-2)', opacity: 0.55 }} />
            <span>总收入</span>
          </span>
          <span className="wb-trend-legend-item">
            <span className="wb-legend-swatch" style={{ background: 'var(--wb-success-fill)' }} />
            <span>真实一毛（正）</span>
          </span>
          <span className="wb-trend-legend-item">
            <span className="wb-legend-swatch" style={{ background: 'var(--wb-danger-fill)' }} />
            <span>真实一毛（负）</span>
          </span>
          <span className="wb-trend-legend-item">
            <span className="wb-legend-line" style={{ background: 'var(--wb-primary)' }} />
            <span>真实一毛率（右轴）</span>
          </span>
        </div>
      </div>

      <svg
        ref={chartRef}
        viewBox={`0 0 ${width} ${height}`}
        style={{ width: '100%', height, display: 'block' }}
        tabIndex={0}
        role="group"
        aria-label="近 7 天发货趋势，金额读左轴，一毛率读右轴。用左右方向键查看每日数值"
        aria-describedby={hoveredDay ? tooltipId : undefined}
        onFocus={() => setHoverIdx((i) => i ?? days.length - 1)}
        onBlur={() => setHoverIdx(null)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setHoverIdx(null)
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          event.preventDefault()
          const step = event.key === 'ArrowLeft' ? -1 : 1
          setHoverIdx((i) => Math.max(0, Math.min(days.length - 1, (i ?? days.length - 1) + step)))
        }}
      >
        {/* 横向网格线与左轴刻度（严格渲染后端 axis.left.ticks / labels） */}
        {leftAxis.ticks.map((tick, idx) => {
          const y = yOfLeft(tick)
          const isZero = Math.abs(tick) < 1e-9
          const label = leftAxis.labels[idx] ?? ''
          return (
            <g key={`l-${idx}-${tick}`}>
              <line
                x1={padL}
                x2={width - padR}
                y1={y}
                y2={y}
                stroke={isZero ? 'var(--wb-text-disabled)' : 'var(--wb-divider)'}
                strokeWidth={isZero ? 1.2 : 1}
              />
              <text
                x={padL - 8}
                y={y + 3.5}
                textAnchor="end"
                fontSize={11}
                fill="var(--wb-text-3)"
                style={{ fontVariantNumeric: 'tabular-nums' }}
              >
                {label}
              </text>
            </g>
          )
        })}

        {/* 右轴刻度（严格渲染后端 axis.right.ticks / labels） */}
        {rightAxis.ticks.map((tick, idx) => {
          const y = yOfRight(tick)
          const label = rightAxis.labels[idx] ?? ''
          return (
            <text
              key={`r-${idx}-${tick}`}
              x={width - padR + 8}
              y={y + 3.5}
              textAnchor="start"
              fontSize={11}
              fill="var(--wb-text-3)"
              style={{ fontVariantNumeric: 'tabular-nums' }}
            >
              {label}
            </text>
          )
        })}

        {/* 一毛率 8% 透明度面积（按非空段分别填充） */}
        {segments.map((seg, sIdx) => {
          if (seg.length < 2) return null
          const areaD = [
            `M ${seg[0].x.toFixed(1)} ${yZeroRight.toFixed(1)}`,
            ...seg.map((p) => `L ${p.x.toFixed(1)} ${p.y.toFixed(1)}`),
            `L ${seg[seg.length - 1].x.toFixed(1)} ${yZeroRight.toFixed(1)}`,
            'Z',
          ].join(' ')
          return <path key={`area-${sIdx}`} d={areaD} fill="var(--wb-primary)" fillOpacity={0.08} />
        })}

        {/* 柱状图：总收入柱 + 双向真实一毛柱 */}
        {days.map((d, i) => {
          const cx = cxOf(i)
          const isHover = hoverIdx === i
          const revVal = d.revenue_cny
          const posVal = d.real_profit_pos_cny
          const negVal = d.real_profit_neg_cny

          return (
            <g key={`bars-${d.date}`}>
              {revVal !== null && Number.isFinite(revVal) && revVal !== 0 && (
                <rect
                  x={cx - barW - 2}
                  y={Math.min(yZeroLeft, yOfLeft(revVal))}
                  width={barW}
                  height={Math.abs(yZeroLeft - yOfLeft(revVal))}
                  rx={2}
                  fill="var(--wb-cat-2)"
                  fillOpacity={isHover ? 0.8 : 0.48}
                />
              )}

              {posVal !== null && Number.isFinite(posVal) && posVal > 0 && (
                <rect
                  x={cx + 2}
                  y={yOfLeft(posVal)}
                  width={barW}
                  height={Math.max(1.5, yZeroLeft - yOfLeft(posVal))}
                  rx={2}
                  fill="var(--wb-success-fill)"
                  fillOpacity={isHover ? 1 : 0.88}
                />
              )}

              {negVal !== null && Number.isFinite(negVal) && negVal < 0 && (
                <rect
                  x={cx + 2}
                  y={yZeroLeft}
                  width={barW}
                  height={Math.max(1.5, yOfLeft(negVal) - yZeroLeft)}
                  rx={2}
                  fill="var(--wb-danger-fill)"
                  fillOpacity={isHover ? 1 : 0.88}
                />
              )}
            </g>
          )
        })}

        {/* 真实一毛率折线 */}
        {segments.map((seg, sIdx) => {
          if (seg.length < 2) return null
          const lineD = seg
            .map((p, k) => `${k === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
            .join(' ')
          return (
            <path
              key={`line-${sIdx}`}
              d={lineD}
              fill="none"
              stroke="var(--wb-primary)"
              strokeWidth={2.2}
              strokeLinejoin="round"
              strokeLinecap="round"
            />
          )
        })}

        {/* 悬浮竖线 */}
        {hoverIdx !== null && (
          <line
            x1={cxOf(hoverIdx)}
            x2={cxOf(hoverIdx)}
            y1={padT}
            y2={padT + innerH}
            stroke="var(--wb-text-disabled)"
            strokeDasharray="3 3"
            strokeWidth={1}
          />
        )}

        {/* 折线数据点 */}
        {segments.flat().map((pt) => (
          <circle
            key={`pt-${pt.idx}`}
            cx={pt.x}
            cy={pt.y}
            r={hoverIdx === pt.idx ? 4.5 : 3}
            fill="var(--wb-surface)"
            stroke="var(--wb-primary)"
            strokeWidth={2}
          />
        ))}

        {/* X 轴日期标签 & 悬浮感应热区 */}
        {days.map((d, i) => {
          const cx = cxOf(i)
          return (
            <g
              key={`slot-${d.date}`}
              onMouseEnter={() => setHoverIdx(i)}
              onMouseLeave={() => setHoverIdx(null)}
              onClick={() => setHoverIdx(i)}
              style={{ cursor: 'crosshair' }}
            >
              <rect
                x={padL + i * slotW}
                y={padT}
                width={slotW}
                height={innerH + padB}
                fill="transparent"
              />
              <text
                x={cx}
                y={height - 8}
                textAnchor="middle"
                fontSize={11}
                fontWeight={hoverIdx === i ? 600 : 400}
                fill={hoverIdx === i ? 'var(--wb-text)' : 'var(--wb-text-3)'}
                style={{ fontVariantNumeric: 'tabular-nums' }}
              >
                {slotW < 36 ? d.date.slice(8) : d.date.slice(5)}
              </text>
            </g>
          )
        })}
      </svg>

      {/* 悬浮精确数值 Tooltip（4 个核心指标） */}
      {hoveredDay && (
        <div
          role="tooltip"
          id={tooltipId}
          className="wb-trend-tooltip"
          style={
            width < 440
              ? { left: '50%', transform: 'translateX(-50%)' }
              : tooltipOnLeft
              ? { right: `${Math.max(4, 100 - hoverPct + 2)}%` }
              : { left: `${Math.min(72, hoverPct + 2)}%` }
          }
        >
          <div className="wb-trend-tooltip-date">{hoveredDay.date}</div>
          {!hoveredHasData ? (
            <div style={{ color: 'var(--wb-text-3)' }}>当日无发货数据</div>
          ) : (
            <>
              <div className="wb-trend-tooltip-row">
                <span style={{ color: 'var(--wb-text-2)' }}>总收入</span>
                <strong>{formatCnyExact(hoveredDay.revenue_cny)}</strong>
              </div>
              <div className="wb-trend-tooltip-row">
                <span style={{ color: 'var(--wb-text-2)' }}>真实一毛</span>
                <strong
                  style={{
                    color:
                      hoveredDay.real_profit_cny === null
                        ? 'var(--wb-text-3)'
                        : hoveredDay.real_profit_cny < 0
                          ? 'var(--wb-danger-fg)'
                          : 'var(--wb-success-fg)',
                  }}
                >
                  {formatCnyExact(hoveredDay.real_profit_cny)}
                </strong>
              </div>
              <div className="wb-trend-tooltip-sub">
                正 {formatCnyExact(hoveredDay.real_profit_pos_cny)} / 负{' '}
                {formatCnyExact(hoveredDay.real_profit_neg_cny)}
              </div>
              <div className="wb-trend-tooltip-row">
                <span style={{ color: 'var(--wb-text-2)' }}>真实一毛率</span>
                <strong style={{ color: 'var(--wb-primary)' }}>
                  {formatPct(hoveredDay.real_margin_pct)}
                </strong>
              </div>
              <div className="wb-trend-tooltip-row">
                <span style={{ color: 'var(--wb-text-2)' }}>发货订单量</span>
                <strong>{formatCount(hoveredDay.order_cnt)} 单</strong>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
