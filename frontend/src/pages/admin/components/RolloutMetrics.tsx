import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Alert, Button, Segmented, Select, Skeleton, Space } from 'antd'
import { apiFetch } from '../../../api/client'
import { KpiCard } from '../../../components/shared'

interface Metrics {
  login_rate_pct: number | null
  logged_in_count: number
  active_user_count: number
  closure_rate_pct: number | null
  verified_task_count: number
  total_task_count: number
  overdue_rate_pct: number | null
  overdue_count: number
  open_task_count: number
  effect_improved_rate_pct: number | null
  effect_improved_count: number
  effect_checked_count: number
}

const rate = (v: number | null) => v == null ? '暂无样本' : `${v}%`

export function RolloutMetrics({ userId, supervisors }: {
  userId: number
  supervisors: { id: number; role: string; display_name: string; department_name: string }[]
}) {
  const [period, setPeriod] = useState('7d')
  const [supervisorId, setSupervisorId] = useState<number>()
  const query = useQuery({
    queryKey: ['admin-settings', userId, 'rollout/metrics', period, supervisorId],
    queryFn: () => apiFetch<Metrics>('/api/admin/rollout/metrics', { params: { period, supervisor_id: supervisorId } }),
    retry: false,
    staleTime: 0,
  })
  const m = query.data
  return (
    <Space direction="vertical" size={10} style={{ width: '100%' }}>
      <Space wrap>
        <strong>推行进度</strong>
        <Segmented value={period} onChange={setPeriod} options={[{ label: '近 7 天', value: '7d' }, { label: '累计', value: 'all' }]} />
        <Select
          aria-label="推行统计范围" allowClear placeholder="全事业部" style={{ width: 186 }}
          value={supervisorId} onChange={setSupervisorId}
          options={supervisors.filter((s) => s.role === 'supervisor').map((s) => ({
            value: s.id, label: `${s.display_name} · ${s.department_name || '主管团队'}`,
          }))}
        />
        <span style={{ color: 'var(--wb-text-2)', fontSize: 12 }}>
          {period === '7d' ? '北京时间含今日 7 天' : '全部历史'} · 登录看最近一次，任务按建单日统计
          {supervisorId != null && ' · 仅统计主管及下属，不筛选账号表'}
        </span>
      </Space>
      {query.isError && <Alert type="error" showIcon message={`推行进度加载失败${m ? '，保留上次结果' : ''}`}
        description={query.error.message} action={<Button size="small" loading={query.isFetching} onClick={() => query.refetch()}>重试</Button>} />}
      {query.isPending && <Skeleton active paragraph={{ rows: 2 }} />}
      {m && <div className="wb-kpi-auto-grid">
        <KpiCard title="账号登录率" status="blue" value={rate(m.login_rate_pct)}
          sub={`已登录 ${m.logged_in_count} / ${m.active_user_count} 人`} />
        <KpiCard title="待办闭环率" status={m.total_task_count ? 'blue' : 'gray'} value={rate(m.closure_rate_pct)}
          sub={`已验收 ${m.verified_task_count} / ${m.total_task_count} 件`} />
        <KpiCard title="在途超期率" status={m.overdue_count ? 'red' : m.open_task_count ? 'green' : 'gray'}
          value={rate(m.overdue_rate_pct)} sub={`超期 ${m.overdue_count} / 在途 ${m.open_task_count} 件`} />
        <KpiCard title="验收后改善率" status={m.effect_checked_count ? 'blue' : 'gray'} value={rate(m.effect_improved_rate_pct)}
          sub={`改善 ${m.effect_improved_count} / 已回验 ${m.effect_checked_count} 件`} />
      </div>}
    </Space>
  )
}
