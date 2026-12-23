import type { FloatingTodoItem } from '../../../types/navigation'
import { STATUS_META } from '../../../utils/format'
import '../../metricBars.css'

const stages = [
  ['pending', 'var(--wb-warning-fill)'],
  ['in_progress', 'var(--wb-info-fill)'],
  ['submitted', 'var(--wb-primary)'],
  ['returned', 'var(--wb-danger-fill)'],
  ['verified', 'var(--wb-success-fill)'],
  ['failed_archived', 'var(--wb-gray-fill)'],
  ['other', 'var(--wb-cat-5)'],
] as const

// 接口 summary 是权限内全量，items 才是当前筛选后的全部任务，表格仅在本地分页。
export function TaskStatusDistribution({ items, updating }: { items: FloatingTodoItem[]; updating: boolean }) {
  if (!items.length) return null
  const counts = new Map<string, { total: number; overdue: number }>()
  for (const item of items) {
    const status = stages.some(([key]) => key === item.status) ? item.status : 'other'
    const count = counts.get(status) ?? { total: 0, overdue: 0 }
    count.total++
    if (item.is_overdue) count.overdue++
    counts.set(status, count)
  }
  const visible = stages.filter(([key]) => counts.has(key))
  return (
    <figure className="wb-task-stages wb-num" aria-busy={updating}>
      <figcaption>
        <strong>整改状态分布</strong>
        <span>{updating ? '筛选更新中，暂示上次结果' : '当前筛选'} · 共 {items.length.toLocaleString('zh-CN')} 项</span>
      </figcaption>
      <div className="wb-task-stages-track" aria-hidden="true">
        {visible.map(([key, color]) => (
          <span key={key} style={{ flex: counts.get(key)!.total, background: color }} />
        ))}
      </div>
      <div className="wb-task-stages-key">
        {visible.map(([key, color]) => {
          const { total, overdue } = counts.get(key)!
          return (
            <span key={key}>
              <i aria-hidden="true" style={{ background: color }} />
              {STATUS_META[key]?.label ?? '其他状态'} <strong>{total.toLocaleString('zh-CN')}</strong>
              {overdue > 0 && <em>其中超期 {overdue.toLocaleString('zh-CN')}</em>}
            </span>
          )
        })}
      </div>
    </figure>
  )
}
