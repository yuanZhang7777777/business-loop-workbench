import { byNumber, byText } from '../../../utils/tableSort'
import React from 'react'
import { FilterOutlined, SendOutlined } from '@ant-design/icons'
import { Button, Card, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { formatWan } from '../../../api/client'
import { EmptyState } from '../../../components/shared'
import { useAuth } from '../../../context/AuthContext'
import type { MarginDragItem, MarginDragRanking } from '../../../types/dashboard'
import type { DispatchDraft } from '../../../types/navigation'
import { COUNTRY_CN, formatCurrency, formatSignedPp } from '../../../utils/format'

interface MarginDragCardProps {
  ranking?: MarginDragRanking | null
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  isSupPlus: boolean
  onLockSupervisor: (name: string) => void
  onDispatch: (targets: DispatchDraft[]) => void
}

export const MarginDragCard: React.FC<MarginDragCardProps> = ({
  ranking,
  canLockSupervisor,
  lockedSupervisor,
  isSupPlus,
  onLockSupervisor,
  onDispatch,
}) => {
  const { user } = useAuth()
  const items = (ranking?.items || []).slice().sort((a, b) => a.delta_profit_cny - b.delta_profit_cny)

  const columns: ColumnsType<MarginDragItem> = [
    {
      title: '#',
      width: 44,
      align: 'center',
      render: (_, __, idx) => (
        <span
          className="wb-num"
          style={{
            fontWeight: 700,
            color: idx < 3 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)',
          }}
        >
          {idx + 1}
        </span>
      ),
    },
    {
      title: '主管 / 平台 / 国家',
      sorter: byText(r => r.supervisor_name),
      width: 210,
      render: (_, r) => (
        <Space size={6} wrap>
          <strong style={{ color: 'var(--wb-text)' }}>{r.supervisor_name}</strong>
          <Tag style={{ margin: 0, fontSize: 11 }}>{r.platform}</Tag>
          <span style={{ color: 'var(--wb-text-2)', fontSize: 12 }}>{COUNTRY_CN[r.country] || r.country}</span>
        </Space>
      ),
    },
    {
      title: '最新日营收',
      sorter: byNumber(r => r.revenue_latest_cny),
      dataIndex: 'revenue_latest_cny',
      align: 'right',
      width: 105,
      render: (v: number) => <span className="wb-num-right">{formatWan(v)}</span>,
    },
    {
      title: 'Δ上线毛利额',
      sorter: byNumber(r => r.delta_profit_cny),
      dataIndex: 'delta_profit_cny',
      align: 'right',
      width: 115,
      render: (v: number) => (
        <strong className="wb-num-right" style={{ color: 'var(--wb-danger-fg)' }}>
          {formatCurrency(v)}
        </strong>
      ),
    },
    {
      title: '最新毛利率 / 变动',
      sorter: byNumber(r => r.margin_latest_pct),
      align: 'right',
      width: 135,
      render: (_, r) => (
        <span className="wb-num-right">
          <strong style={{ color: r.margin_latest_pct < 5 ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>
            {r.margin_latest_pct.toFixed(1)}%
          </strong>
          <span style={{ color: r.delta_margin_pp < 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)', marginLeft: 5 }}>
            ({formatSignedPp(r.delta_margin_pp)})
          </span>
        </span>
      ),
    },
    {
      title: '主因拆解',
      sorter: byText(r => r.main_driver),
      dataIndex: 'main_driver',
      width: 175,
      render: (v: string) => (
        <Tag color="volcano" style={{ margin: 0, fontSize: 11 }}>
          {v || '费率综合波动'}
        </Tag>
      ),
    },
    {
      title: '操作',
      width: 150,
      align: 'right',
      render: (_, r) => {
        const isLockedHere = lockedSupervisor === r.supervisor_name
        return (
          <Space size={4}>
            {canLockSupervisor && (
              <Button
                size="small"
                type={isLockedHere ? 'default' : 'link'}
                icon={<FilterOutlined />}
                disabled={isLockedHere}
                style={{ padding: isLockedHere ? '0 6px' : '0 4px', fontSize: 12 }}
                onClick={() => onLockSupervisor(r.supervisor_name)}
              >
                {isLockedHere ? '已锁定' : '下钻'}
              </Button>
            )}
            <Button
              size="small"
              type="primary"
              danger
              ghost
              icon={<SendOutlined />}
              onClick={() =>
                onDispatch([
                  {
                    assignee_name: isSupPlus ? r.supervisor_name : user?.display_name || '',
                    title: `【毛利拖累】核查 ${r.supervisor_name} ${r.platform} ${COUNTRY_CN[r.country] || r.country} 上线毛利下滑（${r.main_driver || '费率波动'}）`,
                    source_category: 'risk_alert',
                    country: r.country,
                    platform: r.platform,
                    baseline_metric_label: 'Δ上线毛利额',
                    baseline_metric_value: `${formatCurrency(r.delta_profit_cny)}（毛利率 ${r.margin_latest_pct.toFixed(1)}%）`,
                    ref_key: `margin_drag:${r.supervisor_name}:${r.platform}:${r.country}${isSupPlus ? '' : ':u' + user?.id}`,
                    extra: { board: 'margin_drag', supervisor: r.supervisor_name },
                    data_page: 'perf.overview',
                    highlight_key: r.supervisor_name,
                  },
                ])
              }
            >
              {isSupPlus ? '发起整改' : '加待办'}
            </Button>
          </Space>
        )
      },
    },
  ]

  return (
    <Card
      size="small"
      title={
        <Space size={8} wrap>
          <span style={{ fontWeight: 600 }}>毛利异动绝对 ¥ 拖累排行 Top 10</span>
          <span style={{ fontSize: 12, fontWeight: 400, color: 'var(--wb-text-3)' }}>
            上线毛利 · 昨日对比前 3 日日均（按绝对拖累额降序）
          </span>
        </Space>
      }
      extra={
        ranking && ranking.total_drag_cny < 0 ? (
          <Tag color="red" className="wb-num" style={{ margin: 0, fontWeight: 600 }}>
            Top 拖累合计 {formatCurrency(ranking.total_drag_cny)}
          </Tag>
        ) : null
      }
    >
      {items.length > 0 ? (
        <Table
          className="wb-data-table"
          size="small"
          rowKey={(r) => `${r.supervisor_name}:${r.platform}:${r.country}`}
          dataSource={items}
          columns={columns}
          pagination={false}
          scroll={{ x: 880 }}
        />
      ) : (
        <EmptyState
          title="当前范围暂无显著毛利拖累切片"
          hint={
            ranking
              ? '对比前 3 日日均，当前筛选范围内未出现负向毛利拖累项。'
              : '等待后端毛利异动拖累接口数据就绪后自动展示。'
          }
        />
      )}
    </Card>
  )
}
