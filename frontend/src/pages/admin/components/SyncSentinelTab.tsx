import React, { useState } from 'react'
import { ReloadOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Space, Table, Tag, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { EmptyState, StatusLight } from '../../../components/shared'
import type { LightStatus } from '../../../components/shared'
import type { AdminSyncHealthResponse, AutomationSnapshotHealth } from '../../../types/dashboard'
import type { SourceStatus } from '../../../types/navigation'
import { formatBJ } from '../../../utils/format'
import { CronHubPanel } from './CronHubPanel'
import { WarehouseSyncCard } from './WarehouseSyncCard'

const SNAPSHOT_STATUS_MAP: Record<SourceStatus, { light: LightStatus; text: string }> = {
  fresh: { light: 'green', text: '正常就绪' },
  stale: { light: 'amber', text: '已过期' },
  missing: { light: 'red', text: '目录/文件未就绪' },
  error: { light: 'red', text: '解析异常' },
}

const LEDGER_STATUS_MAP = {
  ready: SNAPSHOT_STATUS_MAP.fresh,
  stale: SNAPSHOT_STATUS_MAP.stale,
  missing: { light: 'red', text: '快照缺失' },
  invalid: { light: 'red', text: '校验失败' },
} as const

const healthCols: ColumnsType<any> = [
  {
    title: '编号 / 数据源名称',
    width: 280,
    render: (_, r) => (
      <Space>
        <Tag color="blue" style={{ margin: 0, fontWeight: 700 }}>
          {r.source_code}
        </Tag>
        <strong>{r.source_name}</strong>
      </Space>
    ),
  },
  {
    title: '同步状态',
    dataIndex: 'status',
    width: 105,
    render: (v: string) => <Tag color={v === 'ready' ? 'green' : 'red'}>{v === 'ready' ? '就绪正常' : v}</Tag>,
  },
  { title: '调度周期', dataIndex: 'schedule_note', width: 115 },
  { title: '体量 / 产出摘要', dataIndex: 'row_count_note', width: 220 },
  { title: '对应数仓对象', dataIndex: 'detail' },
  {
    title: '放行校验',
    dataIndex: 'critical_for_release',
    width: 95,
    render: (v: boolean) => (v ? <Tag color="orange">核心必检</Tag> : <Tag>辅助观测</Tag>),
  },
]

interface SyncSentinelTabProps {
  healthData?: AdminSyncHealthResponse
  loading?: boolean
  error?: string | null
  scanningSnapshots: boolean
  onRefreshSnapshots: () => void
  onReloadHealth?: () => void | Promise<void>
  onGoErpTab?: () => void
}

export const SyncSentinelTab: React.FC<SyncSentinelTabProps> = ({
  healthData,
  loading,
  error,
  scanningSnapshots,
  onRefreshSnapshots,
  onReloadHealth,
  onGoErpTab,
}) => {
  const queryClient = useQueryClient()
  const [cronTick, setCronTick] = useState(0)
  const snapshots = healthData?.automation_snapshots || []
  const ledger = healthData?.clearance_ledger
  const ledgerStatus = ledger && LEDGER_STATUS_MAP[ledger.state]

  const handleRefreshAllSnapshots = () => {
    onRefreshSnapshots()
    setCronTick((t) => t + 1)
    queryClient.invalidateQueries({ queryKey: ['automation', 'cron-hub'] })
  }

  const renderSnapshotCard = (snap: AutomationSnapshotHealth) => {
    const st = SNAPSHOT_STATUS_MAP[snap.status] || SNAPSHOT_STATUS_MAP.missing
    const rowCountEntries = Object.entries(snap.row_counts || {})
    return (
      <div key={snap.key} className="wb-sentinel-card">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
          <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>{snap.label}</strong>
          <StatusLight
            status={st.light}
            compact
            text={
              snap.status === 'stale' && snap.age_hours !== null
                ? `已过期 ${Math.round(snap.age_hours)}h`
                : st.text
            }
          />
        </div>

        <div style={{ fontSize: 12, color: 'var(--wb-text-2)', display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div>
            环境变量：
            <code style={{ background: 'var(--wb-surface-subtle)', padding: '1px 5px', borderRadius: 4, fontSize: 11 }}>
              {snap.env_var || '—'}
            </code>
          </div>
          <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            文件名：
            <Tooltip title={snap.file_name || '未命中文件'}>
              <strong style={{ color: 'var(--wb-text)' }}>{snap.file_name || '—'}</strong>
            </Tooltip>
          </div>
          {snap.file_path && (
            <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              路径：
              <Tooltip title={snap.file_path}>
                <span style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>{snap.file_path}</span>
              </Tooltip>
            </div>
          )}
          <div className="wb-num" style={{ display: 'flex', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
            <span>产出：{formatBJ(snap.generated_at, 'short')}</span>
            <span>解析：{formatBJ(snap.parsed_at, 'short')}</span>
          </div>
          <div className="wb-num" style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>
            已历时 {snap.age_hours !== null ? `${snap.age_hours.toFixed(1)}h` : '—'} · 过期阈值 {snap.stale_after_hours}h
          </div>
        </div>

        {rowCountEntries.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {rowCountEntries.map(([k, v]) => (
              <Tag key={k} className="wb-num" style={{ margin: 0, fontSize: 11 }}>
                {k}: {typeof v === 'number' ? v.toLocaleString('zh-CN') : v}
              </Tag>
            ))}
          </div>
        )}

        {snap.message && (
          <div
            style={{
              fontSize: 11,
              color: snap.status === 'fresh' ? 'var(--wb-text-2)' : 'var(--wb-warning-fg)',
              background: snap.status === 'fresh' ? 'var(--wb-surface-subtle)' : 'var(--wb-warning-bg)',
              padding: '4px 8px',
              borderRadius: 'var(--wb-radius-sm)',
            }}
          >
            {snap.message}
          </div>
        )}
      </div>
    )
  }

  if (!healthData) {
    return (
      <Space direction="vertical" size={16} style={{ width: '100%' }}>
        {loading && <Card size="small" loading />}
        <CronHubPanel refreshTick={cronTick} />
      </Space>
    )
  }

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <WarehouseSyncCard
        warehouseSync={healthData.warehouse_sync}
        loading={loading}
        error={error}
        onRetry={onReloadHealth}
        onImported={() => onReloadHealth?.()}
        onGoErpTab={onGoErpTab}
      />

      <CronHubPanel refreshTick={cronTick} />

      <Card
        size="small"
        title="实盘自动化快照哨兵"
        extra={
          <Button
            size="small"
            type="primary"
            icon={<ReloadOutlined spin={scanningSnapshots} />}
            loading={scanningSnapshots}
            onClick={handleRefreshAllSnapshots}
          >
            重新扫描 S1–S3
          </Button>
        }
      >
        <div className="wb-sentinel-grid">
          {snapshots.map(renderSnapshotCard)}
          {ledger && ledgerStatus && (
            <div className="wb-sentinel-card">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>钉钉淘汰清仓台账快照</strong>
                <StatusLight status={ledgerStatus.light} compact text={ledgerStatus.text} />
              </div>
              <div className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                采集：{formatBJ(ledger.captured_at, 'short')} · 过期阈值 {ledger.stale_after_hours}h
              </div>
              {ledger.captured_at && (
                <div className="wb-num">
                  <Tag>总计 {ledger.total.toLocaleString('zh-CN')} 条</Tag>
                  <Tag>启用 {ledger.active_count.toLocaleString('zh-CN')} 条</Tag>
                </div>
              )}
              <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>主同步成功后自动刷新，只读展示</span>
            </div>
          )}
        </div>
        {!snapshots.length && (
          <EmptyState
            title="暂无实盘自动化快照状态"
            hint="等待实盘快照解析接口返回 S1 / S2 / S3 状态，或点击右上角「重新扫描 S1–S3」手动触发。"
          />
        )}
      </Card>

      <Alert
        type={healthData.all_critical_ready ? 'success' : 'warning'}
        showIcon
        message={
          healthData.all_critical_ready
            ? 'Hermes 中心数仓与自动化同步链路运行正常（此页面仅管理员 / 管理层可见，不打扰日常业务同事）'
            : '检测到上游数仓同步存在延迟或异常，请核查下方标红项'
        }
      />

      <div>
        <Typography.Title level={5} style={{ marginTop: 0 }}>
          Hermes PG16 中心数仓 6 大源表健康态
        </Typography.Title>
        <Table
          className="wb-data-table"
          size="small"
          rowKey="id"
          dataSource={healthData.warehouses || []}
          columns={healthCols}
          pagination={false}
          scroll={{ x: 'max-content' }}
        />
      </div>

      <div>
        <Typography.Title level={5} style={{ marginTop: 0 }}>
          核心自动化调度链路状态
        </Typography.Title>
        <Table
          className="wb-data-table"
          size="small"
          rowKey="id"
          dataSource={healthData.pipelines || []}
          columns={healthCols}
          pagination={false}
          scroll={{ x: 'max-content' }}
        />
      </div>
    </Space>
  )
}
