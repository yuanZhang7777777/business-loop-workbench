import React, { useMemo, useState } from 'react'
import { CopyOutlined, FileTextOutlined, ReloadOutlined } from '@ant-design/icons'
import { Alert, Button, Drawer, Select, Space, Table, Typography, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useAutomationJobLogs } from '../../../api/hooks/useAutomation'
import { EmptyState, ErrorState, PageSkeleton, StatusLight } from '../../../components/shared'
import type { LightStatus } from '../../../components/shared'
import type { AutomationRunHistoryItem } from '../../../types/dashboard'
import type { SourceStatus } from '../../../types/navigation'
import { formatBJ } from '../../../utils/format'

export interface AutomationLogDrawerProps {
  jobKey: string | null
  onClose: () => void
}

const TAIL_OPTIONS = [
  { value: 60, label: '最近 60 行' },
  { value: 120, label: '最近 120 行' },
  { value: 200, label: '最近 200 行' },
  { value: 300, label: '最近 300 行' },
]

const STATUS_META: Record<SourceStatus, { light: LightStatus; text: string }> = {
  fresh: { light: 'green', text: '正常就绪' },
  stale: { light: 'amber', text: '已过期' },
  missing: { light: 'red', text: '日志缺失' },
  error: { light: 'red', text: '读取异常' },
}

const MONO_FONT = 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace'

function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return '—'
  if (bytes < 1024) return `${Math.round(bytes)} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function resolveRunStatusPill(status: string): { cls: string; label: string } {
  const s = (status || '').toLowerCase()
  if (['completed', 'ok', 'success', 'fresh', 'pass', 'sent'].includes(s)) {
    return { cls: 'wb-pill wb-pill-good', label: status || '成功' }
  }
  if (['failed', 'error', 'missing', 'aborted'].includes(s)) {
    return { cls: 'wb-pill wb-pill-bad', label: status || '失败' }
  }
  if (['running', 'partial', 'stale', 'warn', 'warning', 'skipped', 'dry_run'].includes(s)) {
    return { cls: 'wb-pill wb-pill-warn', label: status || '警告' }
  }
  return { cls: 'wb-pill wb-pill-neutral', label: status || '—' }
}

export const AutomationLogDrawer: React.FC<AutomationLogDrawerProps> = ({ jobKey, onClose }) => {
  const [tailLines, setTailLines] = useState<number>(120)
  const [refreshTick, setRefreshTick] = useState<number>(0)

  const { data, isLoading, isFetching, isError, error, refetch } = useAutomationJobLogs(
    jobKey,
    tailLines,
    refreshTick,
  )

  const statusInfo = STATUS_META[data?.status || 'missing'] || STATUS_META.missing
  const lines = data?.lines || []
  const runHistory = data?.run_history || []
  const logText = useMemo(() => lines.join('\n'), [lines])

  const handleCopyLogs = async () => {
    if (!logText) return
    try {
      await navigator.clipboard?.writeText(logText)
      message.success(`已复制 ${lines.length} 行脱敏日志`)
    } catch {
      message.warning('浏览器剪贴板受限，请手动选中日志文本复制')
    }
  }

  const historyColumns: ColumnsType<AutomationRunHistoryItem> = [
    {
      title: '业务日',
      dataIndex: 'biz_date',
      key: 'biz_date',
      width: 108,
      render: (v: string) => (
        <span className="wb-num" style={{ whiteSpace: 'nowrap', fontWeight: 500 }}>
          {v || '—'}
        </span>
      ),
    },
    {
      title: '运行时间',
      dataIndex: 'ran_at',
      key: 'ran_at',
      width: 148,
      render: (v: string | null) => (
        <span className="wb-num" style={{ whiteSpace: 'nowrap', color: 'var(--wb-text-2)' }}>
          {v ? formatBJ(v, 'datetime') : '—'}
        </span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 104,
      render: (v: string) => {
        const pill = resolveRunStatusPill(v)
        return <span className={pill.cls}>{pill.label}</span>
      },
    },
    {
      title: '摘要',
      dataIndex: 'summary',
      key: 'summary',
      render: (v: string, r) => (
        <div style={{ fontSize: 12, color: 'var(--wb-text)' }}>
          <span>{v || '—'}</span>
          {r.run_id && (
            <span style={{ marginLeft: 8, fontFamily: MONO_FONT, fontSize: 11, color: 'var(--wb-text-3)' }}>
              {r.run_id}
            </span>
          )}
        </div>
      ),
    },
  ]

  return (
    <Drawer
      open={Boolean(jobKey)}
      onClose={onClose}
      width={840}
      styles={{ body: { padding: 16, background: 'var(--wb-canvas)' } }}
      title={
        <Space size={8} wrap>
          <FileTextOutlined style={{ color: 'var(--wb-primary)' }} />
          {data?.code && (
            <span className="wb-pill wb-pill-primary" style={{ fontWeight: 700 }}>
              {data.code}
            </span>
          )}
          <span style={{ fontWeight: 600, color: 'var(--wb-text)' }}>
            {data?.label || jobKey || '自动化任务运行日志'}
          </span>
          {data && <StatusLight status={statusInfo.light} text={statusInfo.text} compact />}
        </Space>
      }
      extra={
        <Space size={8} wrap>
          <Select
            size="small"
            value={tailLines}
            options={TAIL_OPTIONS}
            style={{ width: 118 }}
            onChange={(val) => setTailLines(val)}
          />
          <Button
            size="small"
            icon={<ReloadOutlined spin={isFetching && !isLoading} />}
            loading={isFetching && !isLoading}
            onClick={() => setRefreshTick((t) => t + 1)}
          >
            刷新
          </Button>
        </Space>
      }
    >
      {isLoading && !data ? (
        <PageSkeleton variant="table" />
      ) : isError && !data ? (
        <ErrorState
          error={error}
          onRetry={() => refetch()}
          title="自动化任务运行日志加载失败"
        />
      ) : !data ? (
        <EmptyState title="未选择任务" hint="请从定时任务列表选择一项任务查看尾部运行日志。" />
      ) : (
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          {isError && (
            <Alert
              type="warning"
              showIcon
              message="日志刷新失败，当前展示上次加载结果"
              action={
                <Button size="small" onClick={() => refetch()}>
                  重试
                </Button>
              }
            />
          )}
          <div
            style={{
              background: 'var(--wb-surface-subtle)',
              border: '1px solid var(--wb-border)',
              borderRadius: 'var(--wb-radius)',
              padding: '10px 12px',
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            <div
              className="wb-num"
              style={{
                display: 'flex',
                flexWrap: 'wrap',
                gap: '6px 18px',
                fontSize: 12,
                color: 'var(--wb-text-2)',
              }}
            >
              <span>
                日志文件：
                <strong style={{ color: 'var(--wb-text)', fontFamily: MONO_FONT }}>
                  {data.log_file_name || '—'}
                </strong>
              </span>
              <span>
                更新时间：
                <strong style={{ color: 'var(--wb-text)' }}>
                  {data.updated_at ? formatBJ(data.updated_at, 'datetime') : '—'}
                </strong>
              </span>
              <span>
                文件大小：
                <strong style={{ color: 'var(--wb-text)' }}>{formatBytes(data.file_size_bytes)}</strong>
              </span>
              <span>
                返回行数：
                <strong style={{ color: 'var(--wb-text)' }}>{data.line_count} 行</strong>
                {data.truncated ? '（已按尾部截断）' : ''}
              </span>
            </div>
            {data.file_path && (
              <div
                style={{
                  fontFamily: MONO_FONT,
                  fontSize: 11,
                  color: 'var(--wb-text-3)',
                  wordBreak: 'break-all',
                }}
              >
                服务器路径：{data.file_path}
              </div>
            )}
          </div>

          {data.message && (
            <Alert
              type={data.status === 'error' ? 'error' : data.status === 'missing' ? 'warning' : 'info'}
              showIcon
              style={{ fontSize: 12 }}
              message={data.message}
            />
          )}

          {runHistory.length > 0 && (
            <div>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  marginBottom: 8,
                }}
              >
                <Typography.Text strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
                  近 {runHistory.length} 次历史运行回执
                </Typography.Text>
                <span className="wb-num" style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
                  按最新时间倒序
                </span>
              </div>
              <Table<AutomationRunHistoryItem>
                className="wb-data-table"
                size="small"
                rowKey={(r, idx) => `${r.run_id || r.biz_date || 'run'}-${idx}`}
                dataSource={runHistory.slice(0, 10)}
                columns={historyColumns}
                pagination={false}
                scroll={{ x: 'max-content' }}
              />
            </div>
          )}

          <div>
            <div
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 8,
                marginBottom: 8,
                flexWrap: 'wrap',
              }}
            >
              <Typography.Text strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
                尾部运行日志（已自动脱敏凭据与敏感路径）
              </Typography.Text>
              <Button
                size="small"
                icon={<CopyOutlined />}
                disabled={lines.length === 0}
                onClick={handleCopyLogs}
              >
                复制日志内容
              </Button>
            </div>

            {lines.length === 0 ? (
              <EmptyState
                title={data.status === 'missing' ? '日志文件暂未生成' : '当前日志文件为空'}
                hint={
                  data.message ||
                  '请确认对应定时任务已完成至少一次调度，或检查服务端 HERMES_LOGS_DIR / WORKBENCH_LOGS_DIR 配置。'
                }
              />
            ) : (
              <pre
                className="wb-num"
                style={{
                  margin: 0,
                  padding: '12px 14px',
                  background: '#18191f',
                  color: '#f2f3f6',
                  border: '1px solid var(--wb-border)',
                  borderRadius: 'var(--wb-radius)',
                  fontFamily: MONO_FONT,
                  fontSize: 12,
                  lineHeight: 1.55,
                  maxHeight: 420,
                  overflow: 'auto',
                  whiteSpace: 'pre',
                }}
              >
                {logText}
              </pre>
            )}
          </div>
        </Space>
      )}
    </Drawer>
  )
}
