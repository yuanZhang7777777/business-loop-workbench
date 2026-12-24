import { useRef, useState } from 'react'
import { Button, Tag, message } from 'antd'
import { apiFetch } from '../../api/client'
import type { FloatingTodoItem, FloatingTodoSummary } from '../../types/navigation'
import './todoActions.css'

type BatchResult = { updated_ids: number[]; skipped: { id: number; reason: string }[] }

export function useTodoActions(refresh: () => void) {
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<number[]>([])
  const [selected, setSelected] = useState<number[]>([])
  const running = useRef(false)

  async function undo(ids: number[], key: string) {
    message.destroy(key)
    const results = await Promise.allSettled(ids.map(id => apiFetch('/api/tasks/items/' + id + '/undo', { method: 'POST' })))
    const failed = results.filter(r => r.status === 'rejected')
    if (failed.length) message.error(failed.length + ' 项未能撤销，请检查最新状态')
    else message.success('已恢复待办')
    refresh()
  }

  async function run(ids: number[], action: 'quick_done' | 'verify', batch = true) {
    if (running.current || !ids.length) return
    running.current = true
    setBusy(true)
    try {
      let updated = ids
      if (batch) {
        const result = await apiFetch<BatchResult>('/api/tasks/items/batch-action', {
          method: 'POST', body: { item_ids: ids, action },
        })
        updated = result.updated_ids
        if (result.skipped.length) message.warning('已跳过 ' + result.skipped.length + ' 项，' + result.skipped[0].reason)
      } else {
        await apiFetch('/api/tasks/items/' + ids[0] + '/quick-done', { method: 'POST' })
      }
      if (!updated.length) return
      if (action === 'verify') {
        message.success('已验收 ' + updated.length + ' 项')
      } else {
        setDone(updated)
        if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
          await new Promise(resolve => setTimeout(resolve, 330))
        }
        const key = 'done-' + updated[0]
        message.success({
          key, duration: 3,
          content: <span>已处理 {updated.length} 项，做得好！
            <Button type="link" size="small" onClick={() => undo(updated, key)}>撤销</Button>
          </span>,
        })
      }
    } catch (err) {
      message.error(err instanceof Error ? err.message : '操作失败，请稍后重试')
    } finally {
      setSelected([])
      setDone([])
      refresh()
      running.current = false
      setBusy(false)
    }
  }

  return { busy, selected, setSelected, done, run }
}

export function TodoCheck({ item, actions }: { item: FloatingTodoItem; actions: ReturnType<typeof useTodoActions> }) {
  if (!item.can_quick_done) return null
  const checked = actions.done.includes(item.id)
  const label = item.item_type === 'report_followup' ? '一键提交验收' : '一键已办'
  return <button type="button" className="wb-quick-check" role="checkbox" aria-checked={checked}
    aria-label={label + ' ' + item.title} title={label} disabled={actions.busy}
    onClick={e => { e.stopPropagation(); void actions.run([item.id], 'quick_done', false) }}>
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
      <path d="M3 8l3 3 7-7" stroke="currentColor" fill="none" strokeWidth="2" strokeLinecap="round" />
    </svg>
  </button>
}

export function TodoOrigin({ item }: { item: FloatingTodoItem }) {
  if (item.is_daily_routine) {
    const day = item.metrics?.routine_date
    return <Tag color="geekblue">每日自动{day ? ` · 数据 ${day.slice(5, 10).replace('-', '/')}` : ''}</Tag>
  }
  if (item.item_type === 'report_followup') return <Tag>主管派单</Tag>
  return null
}

export function TodoProgress({ data }: { data?: FloatingTodoSummary['today_progress'] }) {
  if (!data?.total_today) return null
  return <div className="wb-todo-progress">
    <div className="wb-num" aria-live="polite">今日已办 {data.completed_today} / {data.total_today}</div>
    <progress aria-label="今日待办进度" value={data.completed_today} max={data.total_today} />
    {data.remaining_today === 0 && (
      <div className="wb-todo-cheer" role="status">今日待办全部清空，干得漂亮！</div>
    )}
  </div>
}
