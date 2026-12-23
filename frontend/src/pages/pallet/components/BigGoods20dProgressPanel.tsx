import React, { useMemo } from 'react'
import { ExportOutlined } from '@ant-design/icons'
import { Button, Space, Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  EmptyState,
  KpiCard,
  PageSkeleton,
  SourceBadge,
  StatusLight,
} from '../../../components/shared'
import type { SnapshotSource } from '../../../types/navigation'
import type { BigGoods20dHistoryRow, BigGoods20dSummary } from '../../../types/pallet'
import { formatBJ } from '../../../utils/format'
import { formatCnyExact, formatCnyKpi, formatPct, formatQty } from './palletFormatters'

export interface BigGoods20dProgressPanelProps {
  data?: BigGoods20dSummary | null
  source?: SnapshotSource
  isLoading?: boolean
}

function formatSignedDeltaQty(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const prefix = val > 0 ? '+' : ''
  return `${prefix}${Math.round(val).toLocaleString('zh-CN')}`
}

function formatSignedDeltaCny(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const prefix = val > 0 ? '+' : ''
  return `${prefix}${formatCnyExact(val, 0)}`
}

export const BigGoods20dProgressPanel: React.FC<BigGoods20dProgressPanelProps> = ({
  data,
  source,
  isLoading = false,
}) => {
  const sortedHistory = useMemo(() => {
    const list = data?.history || []
    return [...list].sort((a, b) => (b.date || '').localeCompare(a.date || ''))
  }, [data?.history])

  if (isLoading && !data) {
    return <PageSkeleton variant="kpi" />
  }

  const win = data?.window || null
  const diff = data?.diff || null
  const hasDayIndex = win?.day_index !== null && win?.day_index !== undefined && Number.isFinite(win.day_index)
  const dayIndex = hasDayIndex ? (win!.day_index as number) : 0
  const totalDays = win?.total_days && win.total_days > 0 ? win.total_days : 20
  const progressPct = hasDayIndex ? Math.max(0, Math.min(100, (dayIndex / totalDays) * 100)) : 0

  const skuRowCount = diff?.sku_row_count ?? null
  const zeroInvCount = diff?.zero_inv_count ?? null
  const gapGt0Count = diff?.gap_gt0_count ?? null
  const zeroRate =
    skuRowCount && skuRowCount > 0 && zeroInvCount !== null
      ? (zeroInvCount / skuRowCount) * 100
      : null
  const gapRate =
    skuRowCount && skuRowCount > 0 && gapGt0Count !== null
      ? (gapGt0Count / skuRowCount) * 100
      : null

  const invValueDelta = diff?.inv_value_delta ?? null
  const invTotalDelta = diff?.inv_total_delta ?? null

  const historyColumns: ColumnsType<BigGoods20dHistoryRow> = [
    {
      title: '同步日期',
      dataIndex: 'date',
      key: 'date',
      width: 112,
      render: (d: string) => <span className="wb-num" style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>{d || '—'}</span>,
    },
    {
      title: '行动进度',
      dataIndex: 'day_index',
      key: 'day_index',
      align: 'right',
      width: 96,
      render: (d: number | null) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {d !== null && d !== undefined ? `第 ${d} / ${totalDays} 天` : '—'}
        </span>
      ),
    },
    {
      title: '在库货值',
      dataIndex: 'inv_value_after',
      key: 'inv_value_after',
      align: 'right',
      width: 126,
      render: (v: number | null) => (
        <span className="wb-num-right" style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
          {formatCnyExact(v, 0)}
        </span>
      ),
    },
    {
      title: '货值日变动',
      dataIndex: 'inv_value_delta',
      key: 'inv_value_delta',
      align: 'right',
      width: 124,
      render: (v: number | null) => {
        if (v === null || v === undefined || !Number.isFinite(v)) {
          return <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>—</span>
        }
        // 清仓货值下降为好（绿），上升为恶化（红）
        const cls = v < 0 ? 'wb-pill wb-pill-good' : v > 0 ? 'wb-pill wb-pill-bad' : 'wb-pill wb-pill-neutral'
        return (
          <div style={{ textAlign: 'right' }}>
            <span className={cls}>{formatSignedDeltaCny(v)}</span>
          </div>
        )
      },
    },
    {
      title: '已清零 SKU',
      dataIndex: 'zero_inv_count',
      key: 'zero_inv_count',
      align: 'right',
      width: 102,
      render: (v: number | null) => (
        <span className="wb-num-right" style={{ color: 'var(--wb-success-fg)', fontWeight: 600, whiteSpace: 'nowrap' }}>
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '仍有缺口 SKU',
      dataIndex: 'gap_gt0_count',
      key: 'gap_gt0_count',
      align: 'right',
      width: 110,
      render: (v: number | null) => (
        <span
          className="wb-num-right"
          style={{
            color: (v ?? 0) > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-2)',
            fontWeight: 600,
            whiteSpace: 'nowrap',
          }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '加权周转 (PLM)',
      dataIndex: 'weighted_turnover_plm_after',
      key: 'weighted_turnover_plm_after',
      align: 'right',
      width: 120,
      render: (v: number | null) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {v !== null && v !== undefined && Number.isFinite(v) ? `${v.toFixed(1)} 天` : '—'}
        </span>
      ),
    },
  ]

  return (
    <div className="wb-surface-card" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
            A4 · 大货清仓 20 天行动单日更与去化进度
          </span>
          <Tag style={{ margin: 0, fontSize: 11 }}>每日 09:38 / 10:25 / 12:15</Tag>
          {data?.run_at && (
            <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
              最近同步 {formatBJ(data.run_at, 'short')}
            </span>
          )}
        </div>
        <Space size={8} wrap>
          {source && <SourceBadge source={source} compact />}
          {data?.workbook_url && (
            <Button
              size="small"
              type="primary"
              icon={<ExportOutlined />}
              href={data.workbook_url}
              target="_blank"
              rel="noopener noreferrer"
            >
              钉钉 20 天行动表 ↗
            </Button>
          )}
        </Space>
      </div>

      {!data || (source?.status === 'missing' && !diff && sortedHistory.length === 0) ? (
        <EmptyState
          title="大货清仓 20 天行动单日更数据未就绪"
          hint={source?.message || '尚未读取到最新 sync_receipt_*.json 日更回执。'}
        />
      ) : (
        <>
          {/* 第 N / 20 天进度条 */}
          <div
            style={{
              padding: '10px 12px',
              borderRadius: 'var(--wb-radius)',
              background: 'var(--wb-surface-subtle)',
              border: '1px solid var(--wb-border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: 8,
              }}
            >
              <Space size={8} wrap>
                <strong className="wb-num" style={{ fontSize: 14, color: 'var(--wb-text)' }}>
                  {hasDayIndex ? `第 ${dayIndex} / ${totalDays} 天` : `共 ${totalDays} 天窗口`}
                </strong>
                <span className="wb-pill wb-pill-primary">{hasDayIndex ? `${progressPct.toFixed(0)}%` : '待启动'}</span>
                {win?.start_date && win?.end_date && (
                  <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                    窗口：{win.start_date} ~ {win.end_date}
                  </span>
                )}
              </Space>
              <StatusLight
                status={win?.active ? 'green' : 'gray'}
                text={win?.active ? '20 天行动窗口进行中' : data.status || '窗口已结束'}
                compact
              />
            </div>

            <div
              style={{
                height: 8,
                borderRadius: 99,
                background: 'var(--wb-divider)',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${progressPct}%`,
                  height: '100%',
                  background: 'var(--wb-primary)',
                  borderRadius: 99,
                }}
              />
            </div>

            {data.note_text && (
              <div style={{ fontSize: 12, color: 'var(--wb-text-2)', lineHeight: 1.5 }}>
                {data.note_text}
              </div>
            )}
          </div>

          {/* 4 张紧凑 KPI 卡 */}
          <div className="wb-kpi-auto-grid">
            <KpiCard
              title="清仓在册 SKU"
              meta="行动单全量"
              value={formatQty(skuRowCount)}
              status="blue"
              sub={
                <span>
                  现货库存 {formatQty(diff?.inv_total_after)} 件
                  {invTotalDelta !== null && (
                    <span
                      style={{
                        marginLeft: 6,
                        fontWeight: 600,
                        color:
                          invTotalDelta < 0
                            ? 'var(--wb-success-fg)'
                            : invTotalDelta > 0
                              ? 'var(--wb-danger-fg)'
                              : 'var(--wb-text-2)',
                      }}
                    >
                      ({formatSignedDeltaQty(invTotalDelta)})
                    </span>
                  )}
                </span>
              }
            />
            <KpiCard
              title="已清零 SKU"
              meta={zeroRate !== null ? `占比 ${formatPct(zeroRate, 1)}` : undefined}
              value={formatQty(zeroInvCount)}
              status="green"
              sub={<span>在库件数已降至 0</span>}
            />
            <KpiCard
              title="仍有缺口 SKU"
              meta={gapRate !== null ? `占比 ${formatPct(gapRate, 1)}` : undefined}
              value={formatQty(gapGt0Count)}
              status={(gapGt0Count ?? 0) > 0 ? 'amber' : 'green'}
              sub={<span>需结合下方回执持续跟进</span>}
            />
            <KpiCard
              title="在库货值与日变动"
              meta="下降为去化改善"
              value={
                <Tooltip title={`精确在库货值：${formatCnyExact(diff?.inv_value_after, 0)}（同步前 ${formatCnyExact(diff?.inv_value_before, 0)}）`}>
                  <span>{formatCnyKpi(diff?.inv_value_after)}</span>
                </Tooltip>
              }
              status={
                invValueDelta === null
                  ? 'gray'
                  : invValueDelta < 0
                    ? 'green'
                    : invValueDelta > 0
                      ? 'red'
                      : 'gray'
              }
              sub={
                <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                  <div>
                    <span
                      className={
                        invValueDelta === null
                          ? 'wb-pill wb-pill-neutral'
                          : invValueDelta < 0
                            ? 'wb-pill wb-pill-good'
                            : invValueDelta > 0
                              ? 'wb-pill wb-pill-bad'
                              : 'wb-pill wb-pill-neutral'
                      }
                    >
                      日变动 {formatSignedDeltaCny(invValueDelta)}
                    </span>
                  </div>
                  <span style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
                    加权周转 PLM{' '}
                    {diff?.weighted_turnover_plm_before !== null && diff?.weighted_turnover_plm_before !== undefined
                      ? diff.weighted_turnover_plm_before.toFixed(1)
                      : '—'}
                    {' → '}
                    {diff?.weighted_turnover_plm_after !== null && diff?.weighted_turnover_plm_after !== undefined
                      ? diff.weighted_turnover_plm_after.toFixed(1)
                      : '—'}
                    天
                    {diff?.weighted_turnover_b01_after !== null && diff?.weighted_turnover_b01_after !== undefined
                      ? ` · B01 ${diff.weighted_turnover_b01_before?.toFixed(1) ?? '—'} → ${diff.weighted_turnover_b01_after.toFixed(1)}天`
                      : ''}
                  </span>
                </div>
              }
            />
          </div>

          {/* 每日同步历史紧凑对比表 */}
          {sortedHistory.length > 0 && (
            <div>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-text)', marginBottom: 6 }}>
                每日同步去化历史趋势（共 {sortedHistory.length} 日）
              </div>
              <Table<BigGoods20dHistoryRow>
                className="wb-data-table"
                rowKey={(r) => `${r.date}-${r.day_index ?? ''}`}
                size="small"
                pagination={sortedHistory.length > 10 ? { pageSize: 10, showSizeChanger: false } : false}
                dataSource={sortedHistory}
                columns={historyColumns}
                scroll={{ x: 'max-content' }}
              />
            </div>
          )}
        </>
      )}
    </div>
  )
}
