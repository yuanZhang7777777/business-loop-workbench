interface RevenueBarProps {
  value: number
  rows: { revenue_cny: number }[]
}

/** 条长参照本榜最高收入，与国家占比、毛利率的分母无关。 */
export function RevenueBar({ value, rows }: RevenueBarProps) {
  const max = Math.max(...rows.map((r) => r.revenue_cny))
  if (rows.length < 2 || !Number.isFinite(max) || max <= 0 || !Number.isFinite(value) || value < 0) return null
  return (
    <span className="wb-rank-revenue" title="条长按本榜最高收入对比" aria-hidden="true">
      <i style={{ width: `${(value / max) * 100}%` }} />
    </span>
  )
}
