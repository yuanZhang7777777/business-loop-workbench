import type { ReactNode } from 'react'
import './metricBars.css'

interface BarRow {
  key: string | number
  label: string
  value: number
  formatted: string
  detail?: ReactNode
  onSelect?: () => void
}

interface MetricBarsProps {
  title: string
  note?: string
  color: string
  rows: BarRow[]
}

/** 只比较后端已汇总的非负值。主管净亏损等分组不可相加，条长按最大值缩放。 */
export function MetricBars({ title, note, color, rows }: MetricBarsProps) {
  const max = Math.max(0, ...rows.map(({ value }) => Number.isFinite(value) ? value : 0))
  if (!rows.length) return null
  return (
    <figure className="wb-metric-bars">
      <figcaption>
        <strong>{title}</strong>
        {note && <span>{note}</span>}
      </figcaption>
      {rows.map(({ key, label, value, formatted, detail, onSelect }) => {
        const valid = Number.isFinite(value) && value >= 0
        const width = valid && max > 0 ? (value / max) * 100 : 0
        const content = (
          <>
            <span className="wb-metric-name">{label}</span>
            <span className="wb-metric-track" aria-hidden="true">
              <span style={{ width: `${width}%`, background: color }} />
            </span>
            <span className="wb-metric-value wb-num">
              {detail}
              <strong>{valid ? formatted : '—'}</strong>
            </span>
          </>
        )
        return onSelect ? (
          <button key={key} className="wb-metric-row" type="button" onClick={onSelect}>{content}</button>
        ) : (
          <div key={key} className="wb-metric-row">{content}</div>
        )
      })}
    </figure>
  )
}
