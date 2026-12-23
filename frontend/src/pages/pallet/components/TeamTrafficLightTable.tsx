import React, { useMemo, useState } from 'react'
import { FilterOutlined, SendOutlined } from '@ant-design/icons'
import { Button, Space, Table, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { EmptyState, StatusLight } from '../../../components/shared'
import { byNumber } from '../../../utils/tableSort'
import type { PalletOperatorHealthRow, PalletTeamHealthRow, ProvisionRuleInfo } from '../../../types/pallet'
import {
  formatCnyExact,
  formatPct,
  formatQty,
  formatTurnoverDays,
  getLightStatusText,
} from './palletFormatters'

export interface TeamTrafficLightTableProps {
  teams: PalletTeamHealthRow[]
  rule: ProvisionRuleInfo
  lockedSupervisor: string | null
  supervisorLockedBySelf: boolean
  highlightKey?: string
  onDrillSupervisor: (supervisorName: string) => void
  onDispatchTeam: (row: PalletTeamHealthRow) => void
  onDispatchOperator?: (team: PalletTeamHealthRow, op: PalletOperatorHealthRow) => void
}

function getRatioColor(val: number | null, limitPct: number, watchRatio: number): string {
  if (val === null || !Number.isFinite(val)) return 'var(--wb-text-3)'
  if (val > limitPct) return 'var(--wb-danger-fg)'
  if (val >= limitPct * watchRatio) return 'var(--wb-warning-fg)'
  return 'var(--wb-success-fg)'
}

export const TeamTrafficLightTable: React.FC<TeamTrafficLightTableProps> = ({
  teams,
  rule,
  lockedSupervisor,
  supervisorLockedBySelf,
  highlightKey,
  onDrillSupervisor,
  onDispatchTeam,
  onDispatchOperator,
}) => {
  const [showAll, setShowAll] = useState(false)
  const revLimit = rule.targets?.prov_to_revenue_max_pct ?? 2.0
  const stockLimit = rule.targets?.prov_to_stock_max_pct ?? 15.0
  const watchRatio = rule.targets?.watch_ratio ?? 0.8

  const sortedTeams = useMemo(
    () => [...teams].sort((a, b) => (b.prov_amount_cny || 0) - (a.prov_amount_cny || 0)),
    [teams],
  )
  const hasFocusInTail = useMemo(() => {
    if (!highlightKey) return false
    return sortedTeams.slice(10).some((t) => t.supervisor_name === highlightKey)
  }, [sortedTeams, highlightKey])
  const visibleTeams = showAll || hasFocusInTail ? sortedTeams : sortedTeams.slice(0, 10)

  const columns: ColumnsType<PalletTeamHealthRow> = [
    {
      title: '主管',
      dataIndex: 'supervisor_name',
      key: 'supervisor_name',
      fixed: 'left',
      width: 78,
      render: (name: string) => (
        <span style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>{name || '未归属'}</span>
      ),
    },
    {
      title: '在库货值',
      dataIndex: 'total_stock_value_cny',
      key: 'total_stock_value_cny',
      align: 'right',
      width: 98,
      sorter: (a, b) => a.total_stock_value_cny - b.total_stock_value_cny,
      render: (v: number, row) => (
        <Tooltip title={`海外在库货值：${formatCnyExact(row.overseas_onhand_value_cny, 2)}`}>
          <span className="wb-num-right">{formatCnyExact(v)}</span>
        </Tooltip>
      ),
    },
    {
      title: '在库周转',
      dataIndex: 'onhand_turnover_days',
      key: 'onhand_turnover_days',
      align: 'right',
      width: 86,
      render: (v: number | null) => {
        const text = (
          <span className="wb-num-right" style={{ color: v === null ? 'var(--wb-text-3)' : v > 999 ? 'var(--wb-danger-fg)' : 'var(--wb-text)', fontWeight: v !== null && v > 999 ? 600 : 400 }}>
            {formatTurnoverDays(v)}
          </span>
        )
        return v !== null && v > 999 ? (
          <Tooltip title={`按 PLM 单销金额加权计算：${Math.round(v).toLocaleString('zh-CN')} 天（极低动销 / 实质滞销）`}>{text}</Tooltip>
        ) : text
      },
    },
    {
      title: '总周转',
      dataIndex: 'total_turnover_days',
      key: 'total_turnover_days',
      align: 'right',
      width: 84,
      render: (v: number | null) => {
        const text = (
          <span className="wb-num-right" style={{ color: v === null ? 'var(--wb-text-3)' : v > 999 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)' }}>
            {formatTurnoverDays(v)}
          </span>
        )
        return v !== null && v > 999 ? (
          <Tooltip title={`按 PLM 单销金额加权计算：${Math.round(v).toLocaleString('zh-CN')} 天（极低动销 / 实质滞销）`}>{text}</Tooltip>
        ) : text
      },
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>月度计提</span>
          <span className="wb-th-sub">金额 / 款数</span>
        </div>
      ),
      dataIndex: 'prov_amount_cny',
      key: 'prov_amount_cny',
      align: 'right',
      width: 102,
      sorter: (a, b) => a.prov_amount_cny - b.prov_amount_cny,
      render: (v: number, row) => (
        <div className="wb-num-right">
          <div style={{ fontWeight: 600, color: v > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>
            {formatCnyExact(v, 2)}
          </div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>{formatQty(row.prov_sku_count)} 款</div>
        </div>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>月度计提/收入</span>
          <span className="wb-th-sub">≤{revLimit}%</span>
        </div>
      ),
      dataIndex: 'prov_to_revenue_pct',
      key: 'prov_to_revenue_pct',
      align: 'right',
      width: 108,
      sorter: byNumber(r => r.prov_to_revenue_pct),
      render: (v: number | null, row) => (
        <Tooltip title={`近30天收入：${formatCnyExact(row.revenue_30d_cny, 2)}`}>
          <span
            className="wb-num-right"
            style={{ fontWeight: 600, color: getRatioColor(v, revLimit, watchRatio) }}
          >
            {formatPct(v)}
          </span>
        </Tooltip>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>月度计提/在库</span>
          <span className="wb-th-sub">≤{stockLimit}%</span>
        </div>
      ),
      dataIndex: 'prov_to_stock_pct',
      key: 'prov_to_stock_pct',
      align: 'right',
      width: 108,
      sorter: byNumber(r => r.prov_to_stock_pct),
      render: (v: number | null) => (
        <span
          className="wb-num-right"
          style={{ fontWeight: 600, color: getRatioColor(v, stockLimit, watchRatio) }}
        >
          {formatPct(v)}
        </span>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>30天准计提</span>
          <span className="wb-th-sub">预估金额</span>
        </div>
      ),
      dataIndex: 'pre_warning_amount_cny',
      key: 'pre_warning_amount_cny',
      align: 'right',
      width: 98,
      sorter: (a, b) => a.pre_warning_amount_cny - b.pre_warning_amount_cny,
      render: (v: number) => (
        <span
          className="wb-num-right"
          style={{ color: v > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-2)', fontWeight: v > 0 ? 600 : 400 }}
        >
          {formatCnyExact(v, 2)}
        </span>
      ),
    },
    {
      title: '状态灯',
      dataIndex: 'status',
      key: 'status',
      width: 72,
      render: (s: PalletTeamHealthRow['status']) => (
        <StatusLight status={s} text={getLightStatusText(s)} compact />
      ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 144,
      render: (_: unknown, row) => {
        const isCurrentLocked = lockedSupervisor === row.supervisor_name
        return (
          <Space size={4}>
            {!supervisorLockedBySelf && (
              <Button
                size="small"
                type={isCurrentLocked ? 'primary' : 'default'}
                ghost={isCurrentLocked}
                icon={<FilterOutlined />}
                style={{ padding: '0 6px' }}
                disabled={isCurrentLocked || !row.supervisor_name}
                onClick={() => onDrillSupervisor(row.supervisor_name)}
              >
                {isCurrentLocked ? '已锁定' : '下钻'}
              </Button>
            )}
            <Button
              size="small"
              icon={<SendOutlined />}
              style={{ padding: '0 6px' }}
              disabled={!row.supervisor_name}
              onClick={() => onDispatchTeam(row)}
            >
              滞后派单
            </Button>
          </Space>
        )
      },
    },
  ]

  const opColumns = (team: PalletTeamHealthRow): ColumnsType<PalletOperatorHealthRow> => [
    {
      title: '运营',
      dataIndex: 'operator_name',
      key: 'operator_name',
      width: 120,
      render: (n: string) => <span style={{ fontWeight: 500 }}>{n || '未归属'}</span>,
    },
    {
      title: '月度计提金额',
      dataIndex: 'prov_amount_cny',
      key: 'prov_amount_cny',
      align: 'right',
      width: 130,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>
          {formatCnyExact(v, 2)}
        </span>
      ),
    },
    {
      title: '月度计提 SKU',
      dataIndex: 'prov_sku_count',
      key: 'prov_sku_count',
      align: 'right',
      width: 110,
      render: (v: number) => <span className="wb-num-right">{formatQty(v)} 款</span>,
    },
    {
      title: '30天准计提预估',
      dataIndex: 'pre_warning_amount_cny',
      key: 'pre_warning_amount_cny',
      align: 'right',
      width: 130,
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-2)' }}>
          {formatCnyExact(v, 2)}
        </span>
      ),
    },
    {
      title: '状态灯',
      dataIndex: 'status',
      key: 'status',
      width: 96,
      render: (s: PalletOperatorHealthRow['status']) => (
        <StatusLight status={s} text={getLightStatusText(s)} compact />
      ),
    },
    ...(onDispatchOperator
      ? [
          {
            title: '操作',
            key: 'op_action',
            width: 100,
            render: (_: unknown, op: PalletOperatorHealthRow) => (
              <Button
                size="small"
                type="link"
                style={{ padding: 0 }}
                disabled={!op.operator_name}
                onClick={() => onDispatchOperator(team, op)}
              >
                派单督办
              </Button>
            ),
          },
        ]
      : []),
  ]

  return (
    <div className="wb-surface-card">
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
          marginBottom: 10,
        }}
      >
        <div>
          <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
            团队月度计提红绿灯排行
          </span>
          <span style={{ fontSize: 12, color: 'var(--wb-text-2)', marginLeft: 8 }}>
            按月度计提金额降序 · 点左侧箭头展开运营明细 · 点「下钻」全局锁定主管
          </span>
        </div>
        {sortedTeams.length > 10 && (
          <Button size="small" type="link" onClick={() => setShowAll((v) => !v)}>
            {showAll ? '收起至 Top 10' : `展开全部（共 ${sortedTeams.length} 个团队）`}
          </Button>
        )}
      </div>

      {sortedTeams.length === 0 ? (
        <EmptyState title="当前筛选下暂无团队货盘数据" hint="请放宽筛选条件或重置后查看。" />
      ) : (
        <Table<PalletTeamHealthRow>
          rowKey="supervisor_name"
          size="small"
          pagination={false}
          dataSource={visibleTeams}
          columns={columns}
          scroll={{ x: 'max-content' }}
          rowClassName={(row) =>
            highlightKey && row.supervisor_name === highlightKey ? 'wb-row-focused' : ''
          }
          expandable={{
            rowExpandable: (row) => Array.isArray(row.operators) && row.operators.length > 0,
            expandedRowRender: (team) => (
              <div
                style={{
                  background: 'var(--wb-surface-subtle)',
                  padding: '8px 12px',
                  borderRadius: 'var(--wb-radius)',
                  border: '1px solid var(--wb-border)',
                }}
              >
                <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text-2)', marginBottom: 6 }}>
                  {team.supervisor_name} 团队 · 运营级月度计提明细（{team.operators.length} 人）
                </div>
                <Table<PalletOperatorHealthRow>
                  rowKey="operator_name"
                  size="small"
                  pagination={false}
                  dataSource={[...team.operators].sort((a, b) => b.prov_amount_cny - a.prov_amount_cny)}
                  columns={opColumns(team)}
                />
              </div>
            ),
          }}
        />
      )}
    </div>
  )
}
