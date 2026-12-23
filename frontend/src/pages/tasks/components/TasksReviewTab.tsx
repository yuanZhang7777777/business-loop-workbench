import { byNumber, byText, byDate } from '../../../utils/tableSort'
import React from 'react'
import { Button, Card, Space, Table, Tag } from 'antd'
import { ErrorState, KpiCard, PageSkeleton } from '../../../components/shared'
import type { TasksReviewResponse } from '../../../types/dashboard'
import type { FloatingTodoItem } from '../../../types/navigation'
import { SOURCE_CATEGORY_META, formatBJ } from '../../../utils/format'
import { EffectReview } from './EffectReview'

interface TasksReviewTabProps {
  reviewData?: TasksReviewResponse
  items?: FloatingTodoItem[]
  itemsComplete: boolean
  onJumpToData: (item: FloatingTodoItem) => void
  isLoading: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  onDecideExt: (extId: number, decision: 'approved' | 'rejected') => void
}

export const TasksReviewTab: React.FC<TasksReviewTabProps> = ({
  reviewData,
  items,
  itemsComplete,
  onJumpToData,
  isLoading,
  isError,
  error,
  onRetry,
  onDecideExt,
}) => {
  if (isLoading && !reviewData) {
    return <PageSkeleton variant="page" />
  }
  if (isError || !reviewData) {
    return <ErrorState error={error} onRetry={onRetry} />
  }

  const rk = reviewData.kpis

  return (
    <Space direction="vertical" size={14} style={{ width: '100%' }}>
      <div className="wb-kpi-auto-grid">
        <KpiCard
          title="待办总闭环率"
          status="blue"
          value={<span style={{ color: 'var(--wb-primary)' }}>{rk.closure_rate_pct ?? 0}%</span>}
          sub={`已闭环 ${rk.verified_count || 0} / 总单 ${rk.total || 0}`}
        />
        <KpiCard
          title="验收后回验改善率"
          status={rk.effect_improved_rate_pct == null ? 'blue' : rk.effect_improved_rate_pct === 100 ? 'green' : 'amber'}
          value={rk.effect_improved_rate_pct == null ? '暂无样本' : `${rk.effect_improved_rate_pct}%`}
          sub={`已改善 ${rk.effect_improved_count || 0} / 已回验 ${rk.effect_checked_count || 0}`}
        />
        <KpiCard
          title="按时闭环率"
          status={(rk.overdue_count || 0) > 0 ? 'amber' : 'green'}
          value={rk.on_time_rate_pct == null ? '暂无样本' : `${rk.on_time_rate_pct}%`}
          sub={`当前超期在途 ${rk.overdue_count || 0} 件`}
        />
        <KpiCard
          title="待审批延期申请"
          status={(rk.pending_extension_count || 0) > 0 ? 'amber' : 'green'}
          value={
            <span
              style={{
                color: (rk.pending_extension_count || 0) > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-success-fg)',
              }}
            >
              {rk.pending_extension_count || 0} 件
            </span>
          }
          sub="禁止申请人自批"
        />
      </div>

      <EffectReview kpis={rk} items={items} itemsComplete={itemsComplete} onJumpToData={onJumpToData} />

      <Card size="small" title="按问题来源查看闭环与验收后改善">
        <Table
          className="wb-data-table"
          size="small"
          rowKey="category"
          dataSource={reviewData?.by_category || []}
          pagination={false}
          scroll={{ x: 640 }}
          columns={[
            {
              title: '问题来源',
              sorter: byText(r => r.category),
              dataIndex: 'category',
              render: (v: string) => {
                const m = SOURCE_CATEGORY_META[v] || { label: v, color: 'default' }
                return <Tag color={m.color}>{m.label}</Tag>
              },
            },
            { title: '累计发起', sorter: byNumber(r => r.total), dataIndex: 'total', align: 'right', render: (v) => <span className="wb-num-right">{v}</span> },
            { title: '在途处理中', sorter: byNumber(r => r.open), dataIndex: 'open', align: 'right', render: (v) => <span className="wb-num-right">{v}</span> },
            { title: '已验收闭环', sorter: byNumber(r => r.verified), dataIndex: 'verified', align: 'right', render: (v) => <span className="wb-num-right">{v}</span> },
            {
              title: '验收后已改善',
              sorter: byNumber(r => r.improved),
              dataIndex: 'improved',
              align: 'right',
              render: (v) => (
                <strong className="wb-num-right" style={{ color: 'var(--wb-success-fg)' }}>
                  {v} 件
                </strong>
              ),
            },
          ]}
        />
      </Card>

      <Card size="small" title="延期申请审批记录">
        <Table
          className="wb-data-table"
          size="small"
          rowKey="id"
          dataSource={reviewData?.extensions || []}
          pagination={{ pageSize: 8, showSizeChanger: false }}
          scroll={{ x: 840 }}
          columns={[
            { title: '关联整改待办', sorter: byText(r => r.work_item_title), dataIndex: 'work_item_title' },
            { title: '申请人', sorter: byText(r => r.applicant_name), dataIndex: 'applicant_name', width: 92 },
            { title: '审批人', sorter: byText(r => r.approver_name), dataIndex: 'approver_name', width: 100 },
            {
              title: '申请延至',
              sorter: byDate(r => r.new_deadline_at),
              dataIndex: 'new_deadline_at',
              width: 110,
              render: (v) => <span className="wb-num">{formatBJ(v, 'date')}</span>,
            },
            { title: '延期理由', sorter: byText(r => r.reason), dataIndex: 'reason' },
            {
              title: '状态',
              sorter: byText(r => r.status),
              dataIndex: 'status',
              width: 88,
              render: (v) => (
                <Tag color={v === 'approved' ? 'green' : v === 'rejected' ? 'red' : v === 'expired' ? 'default' : 'orange'}>
                  {v === 'approved' ? '已同意' : v === 'rejected' ? '已驳回' : v === 'expired' ? '已失效' : '待审批'}
                </Tag>
              ),
            },
            {
              title: '操作',
              width: 135,
              render: (_, r) =>
                r.can_decide ? (
                  <Space size={4}>
                    <Button size="small" type="primary" onClick={() => onDecideExt(r.id, 'approved')}>
                      同意
                    </Button>
                    <Button size="small" danger ghost onClick={() => onDecideExt(r.id, 'rejected')}>
                      驳回
                    </Button>
                  </Space>
                ) : (
                  <span style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>{r.status === 'expired' ? '任务已完结' : r.decision_note || '-'}</span>
                ),
            },
          ]}
        />
      </Card>
    </Space>
  )
}
