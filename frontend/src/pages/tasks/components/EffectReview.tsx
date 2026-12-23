import { useState } from 'react'
import { Button, Pagination } from 'antd'
import type { TasksReviewResponse } from '../../../types/dashboard'
import type { FloatingTodoItem } from '../../../types/navigation'
import { formatBJ } from '../../../utils/format'
import './effectReview.css'

interface EffectReviewProps {
  kpis: TasksReviewResponse['kpis']
  items?: FloatingTodoItem[]
  itemsComplete: boolean
  onJumpToData: (item: FloatingTodoItem) => void
}

const groups = {
  follow: '未改善',
  improved: '已改善',
  pending: '已验收待回验',
  observing: '验收前观察',
} as const
type Group = keyof typeof groups
const order = Object.keys(groups) as Group[]
const pageSize = 3

function groupItems(items: FloatingTodoItem[]) {
  const result: Record<Group, FloatingTodoItem[]> = { follow: [], improved: [], pending: [], observing: [] }
  for (const item of items) {
    const status = item.effect_status
    if (item.status === 'failed_archived') continue
    if (item.status !== 'verified') {
      if (status === 'improved' || status === 'unchanged' || status === 'worsened') result.observing.push(item)
      continue
    }
    // /items 已将缺少验收后业务日证据的旧结果还原为 pending_check。
    if (status === 'improved') result.improved.push(item)
    else if (status === 'worsened' || status === 'unchanged') result.follow.push(item)
    else result.pending.push(item)
  }
  result.follow.sort((a, b) => Number(b.effect_status === 'worsened') - Number(a.effect_status === 'worsened'))
  return result
}

function resultLabel(item: FloatingTodoItem) {
  if (item.status !== 'verified') return <span className="wb-pill wb-pill-neutral">仅观察</span>
  switch (item.effect_status) {
    case 'improved': return <span className="wb-pill wb-pill-good">已改善</span>
    case 'worsened': return <span className="wb-pill wb-pill-bad">已恶化</span>
    case 'unchanged': return <span className="wb-pill wb-pill-warn">无明显变化</span>
    default: return <span className="wb-pill wb-pill-neutral">待回验</span>
  }
}

export function EffectReview({ kpis, items, itemsComplete, onJumpToData }: EffectReviewProps) {
  const [selected, setSelected] = useState<Group>('follow')
  const [page, setPage] = useState(1)
  const { total, verified_count: verified, effect_checked_count: checked, effect_improved_count: improved } = kpis
  if (verified == null || checked == null || improved == null || improved > checked || checked > verified) {
    return <p className="wb-effect-note">暂缺完整的回验统计，请刷新后重试。</p>
  }

  const follow = checked - improved
  const pending = verified - checked
  const rows = groupItems(itemsComplete ? items ?? [] : [])
  // 汇总按权限内全部待办统计，切换筛选和异步刷新时不以局部明细替代。
  const aligned = itemsComplete && items?.length === total && rows.follow.length === follow
    && rows.improved.length === improved && rows.pending.length === pending
  const active = rows[selected].length ? selected : order.find(key => rows[key].length)
  const current = active ? rows[active] : []
  const currentPage = Math.min(page, Math.ceil(current.length / pageSize)) || 1
  const start = (currentPage - 1) * pageSize

  return (
    <section className="wb-effect-review wb-num" aria-label="整改效果明细">
      <header>
        <strong>验收后回验</strong>
        <span>正式回验 {checked} 件</span>
        <span className="wb-effect-improved">已改善 {improved} 件</span>
        <span className="wb-effect-follow">未改善 {follow} 件</span>
        <span>已验收待回验 {pending} 件</span>
      </header>
      {checked > 0 && (
        <div className="wb-effect-track" aria-hidden="true">
          <span style={{ flex: improved, background: 'var(--wb-success-fill)' }} />
          <span style={{ flex: follow, background: 'var(--wb-warning-fill)' }} />
        </div>
      )}
      <p className="wb-effect-note">
        {verified === 0 ? '暂无已验收的待办。' :
          checked === 0 ? '暂无正式回验结果。请核对建单基线，等待验收日之后的业务数据。' :
          '改善率只统计正式回验结果。异常从清单中消失，不代表已挽回亏损。'}
        验收前的变化只作观察。
      </p>
      {!aligned && !!total && (
        <p className="wb-effect-note">当前仅显示权限范围内的汇总。请清空待办筛选或刷新页面后查看完整明细。</p>
      )}
      {aligned && active && (
        <>
          <div className="wb-effect-groups" role="group" aria-label="选择回验明细">
            {order.map(key => rows[key].length > 0 && (
              <button
                type="button"
                key={key}
                aria-pressed={active === key}
                onClick={() => { setSelected(key); setPage(1) }}
              >
                {groups[key]} {rows[key].length}
              </button>
            ))}
          </div>
          {active === 'follow' && <p className="wb-effect-note">先核对恶化项，再查无明显变化的项目。点业务入口查看最新数据，与责任人确认下一步。</p>}
          <ul className="wb-effect-list" aria-live="polite">
            {current.slice(start, start + pageSize).map(item => (
              <li key={item.id}>
                <div>
                  {resultLabel(item)} <strong>{item.title}</strong>
                  <small>
                    {item.assignee_name || '未指定责任人'}
                    {item.resolved_at && ` · 验收 ${formatBJ(item.resolved_at, 'date')}`}
                    {(active === 'improved' || active === 'follow') && item.metrics?.verified_effect_day &&
                      ` · 回验 ${item.metrics.verified_effect_day}`}
                  </small>
                </div>
                <div>
                  {item.baseline_metric_value
                    ? <>{item.baseline_metric_label || '建单基线'} {item.baseline_metric_value}
                        {active !== 'pending' && item.current_metric_value && <> → <strong>{item.current_metric_value}</strong></>}</>
                    : '未绑定量化基线'}
                  {item.effect_summary && <small>{item.effect_summary}</small>}
                </div>
                {item.data_link?.label && (
                  <Button type="link" size="small" onClick={() => onJumpToData(item)}>{item.data_link.label}</Button>
                )}
              </li>
            ))}
          </ul>
          {current.length > pageSize && (
            <Pagination
              size="small" simple current={currentPage} pageSize={pageSize} total={current.length}
              onChange={setPage} showSizeChanger={false}
            />
          )}
        </>
      )}
    </section>
  )
}
