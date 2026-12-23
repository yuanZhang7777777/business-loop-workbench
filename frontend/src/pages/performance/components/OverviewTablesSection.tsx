import { byNumber, byText } from '../../../utils/tableSort'
import React from 'react'
import { FilterOutlined } from '@ant-design/icons'
import { Button, Card, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { formatWan } from '../../../api/client'
import type { SupervisorSummaryRow, TeamLeaderboardRow } from '../../../types/dashboard'

interface OverviewTablesSectionProps {
  isSupPlus: boolean
  isSelfScope: boolean
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  supervisorSummary: SupervisorSummaryRow[]
  teamLeaderboard: TeamLeaderboardRow[]
  focusKey: string
  onLockSupervisor: (name: string) => void
}

export const OverviewTablesSection: React.FC<OverviewTablesSectionProps> = ({
  isSupPlus,
  isSelfScope,
  canLockSupervisor,
  lockedSupervisor,
  supervisorSummary,
  teamLeaderboard,
  focusKey,
  onLockSupervisor,
}) => {
  const matchFocus = (text: string) =>
    Boolean(focusKey && text.toLowerCase().includes(focusKey.toLowerCase()))

  const supCols: ColumnsType<SupervisorSummaryRow> = [
    {
      title: '主管 / 团队',
      sorter: byText(r => r.supervisor_name),
      width: 150,
      fixed: 'left',
      render: (_, r) => (
        <Space size={4}>
          <strong style={{ color: 'var(--wb-primary)' }}>{r.supervisor_name}</strong>
          <span style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>({r.member_count}人)</span>
        </Space>
      ),
    },
    {
      title: '发货营收',
      sorter: byNumber(r => r.revenue_cny),
      dataIndex: 'revenue_cny',
      align: 'right',
      width: 96,
      render: (v: number) => <span className="wb-num-right">{formatWan(v)}</span>,
    },
    {
      title: '死库前毛利',
      sorter: byNumber(r => r.deadstock_margin_pct),
      dataIndex: 'deadstock_margin_pct',
      align: 'right',
      width: 92,
      render: (v: number) => (
        <strong className="wb-num-right" style={{ color: v < 5 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)' }}>
          {v}%
        </strong>
      ),
    },
    {
      title: '上线毛利',
      sorter: byNumber(r => r.online_margin_pct),
      dataIndex: 'online_margin_pct',
      align: 'right',
      width: 84,
      render: (v: number) => <span className="wb-num-right">{v}%</span>,
    },
    {
      title: '营销费率',
      sorter: byNumber(r => r.ad_rate_pct),
      dataIndex: 'ad_rate_pct',
      align: 'right',
      width: 82,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v >= 14 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)' }}>
          {v}%
        </span>
      ),
    },
    {
      title: '退款率',
      sorter: byNumber(r => r.refund_rate_pct),
      dataIndex: 'refund_rate_pct',
      align: 'right',
      width: 76,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v >= 6 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)' }}>
          {v}%
        </span>
      ),
    },
    {
      title: '正常品亏损',
      sorter: byNumber(r => r.normal_loss_cny),
      dataIndex: 'normal_loss_cny',
      align: 'right',
      width: 92,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)' }}>
          ¥{Math.round(v).toLocaleString('zh-CN')}
        </span>
      ),
    },
    {
      title: '月清仓进度',
      sorter: byNumber(r => r.clearance_rate_pct),
      dataIndex: 'clearance_rate_pct',
      align: 'right',
      width: 90,
      render: (v: number) => <span className="wb-num-right">{v}%</span>,
    },
    {
      title: '周刊登率',
      sorter: byNumber(r => r.weekly_listing_rate_pct),
      dataIndex: 'weekly_listing_rate_pct',
      align: 'right',
      width: 82,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v < 80 ? 'var(--wb-warning-fg)' : 'var(--wb-success-fg)' }}>
          {v}%
        </span>
      ),
    },
    {
      title: '>2pp 风险',
      sorter: byNumber(r => r.risk_count),
      dataIndex: 'risk_count',
      align: 'center',
      width: 82,
      render: (v: number) =>
        v > 0 ? (
          <Tag color="red" style={{ margin: 0 }}>
            {v} 项
          </Tag>
        ) : (
          <Tag color="green" style={{ margin: 0 }}>
            正常
          </Tag>
        ),
    },
    ...(canLockSupervisor
      ? [
          {
            title: '全局下钻',
            width: 88,
            align: 'right' as const,
            render: (_: unknown, r: SupervisorSummaryRow) => {
              const locked = lockedSupervisor === r.supervisor_name
              return (
                <Button
                  size="small"
                  type={locked ? 'default' : 'link'}
                  icon={<FilterOutlined />}
                  disabled={locked}
                  style={{ padding: locked ? '0 6px' : '0 4px', fontSize: 12 }}
                  onClick={(e) => {
                    e.stopPropagation()
                    onLockSupervisor(r.supervisor_name)
                  }}
                >
                  {locked ? '已锁定' : '下钻'}
                </Button>
              )
            },
          },
        ]
      : []),
  ]

  const leaderCols: ColumnsType<TeamLeaderboardRow> = [
    {
      title: '运营 / 主管',
      sorter: byText(r => r.operator_name),
      width: 155,
      fixed: 'left',
      render: (_, r) => (
        <div>
          <strong>{r.operator_name}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
            {r.supervisor_name} · {r.goods_tier}
          </div>
        </div>
      ),
    },
    {
      title: '营收',
      sorter: byNumber(r => r.revenue_cny),
      dataIndex: 'revenue_cny',
      align: 'right',
      width: 92,
      render: (v: number) => <span className="wb-num-right">{formatWan(v)}</span>,
    },
    {
      title: '死库前 / 上线毛利',
      sorter: byNumber(r => r.deadstock_margin_pct),
      align: 'right',
      width: 132,
      render: (_, r) => (
        <span className="wb-num-right">
          <strong style={{ color: r.deadstock_margin_pct < 5 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)' }}>
            {r.deadstock_margin_pct}%
          </strong>
          <span style={{ color: 'var(--wb-text-3)' }}> / {r.online_margin_pct}%</span>
        </span>
      ),
    },
    {
      title: '营销 / 退款率',
      sorter: byNumber(r => r.ad_rate_pct),
      align: 'right',
      width: 118,
      render: (_, r) => (
        <span className="wb-num-right">
          {r.ad_rate_pct}% / {r.refund_rate_pct}%
        </span>
      ),
    },
    {
      title: '正常亏损',
      sorter: byNumber(r => r.loss_cny),
      dataIndex: 'loss_cny',
      align: 'right',
      width: 88,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)' }}>
          ¥{Math.round(v).toLocaleString('zh-CN')}
        </span>
      ),
    },
    {
      sorter: byNumber(r => r.clearance_rate_pct),
      title: '月清仓进度',
      dataIndex: 'clearance_rate_pct',
      align: 'right',
      width: 90,
      render: (v: number) => <span className="wb-num-right">{v}%</span>,
    },
    {
      sorter: byNumber(r => r.weekly_listing_rate_pct),
      title: '周刊登率',
      dataIndex: 'weekly_listing_rate_pct',
      align: 'right',
      width: 82,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v < 80 ? 'var(--wb-warning-fg)' : 'var(--wb-success-fg)' }}>
          {v}%
        </span>
      ),
    },
    {
      title: '清仓状态',
      sorter: byText(r => r.band),
      dataIndex: 'band',
      width: 86,
      render: (v: string) => (
        <Tag color={v === '进度达标' ? 'green' : v === '进度滞后' ? 'red' : 'blue'} style={{ margin: 0 }}>
          {v}
        </Tag>
      ),
    },
  ]

  return (
    <>
      {isSupPlus && supervisorSummary.length > 0 && (
        <Card
          size="small"
          title="主管 / 团队经营总览"
          extra={
            canLockSupervisor ? (
              <span style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>点击任意主管行即可锁定全局主管上下文</span>
            ) : null
          }
        >
          <Table
            className="wb-data-table"
            size="small"
            rowKey="supervisor_name"
            dataSource={supervisorSummary}
            columns={supCols}
            pagination={false}
            scroll={{ x: 960 }}
            rowClassName={(r) =>
              `${canLockSupervisor ? 'wb-clickable-row' : ''} ${matchFocus(r.supervisor_name) ? 'wb-row-focused' : ''}`.trim()
            }
            onRow={(r) => ({
              onClick: () => {
                if (canLockSupervisor) onLockSupervisor(r.supervisor_name)
              },
            })}
          />
        </Card>
      )}

      <Card size="small" title={isSelfScope ? '我的经营与清仓进度明细' : '运营经营与清仓龙虎榜'}>
        <Table
          className="wb-data-table"
          size="small"
          rowKey="operator_name"
          dataSource={teamLeaderboard}
          columns={leaderCols}
          rowClassName={(r) => (matchFocus(`${r.operator_name} ${r.supervisor_name}`) ? 'wb-row-focused' : '')}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          scroll={{ x: 860 }}
        />
      </Card>
    </>
  )
}
