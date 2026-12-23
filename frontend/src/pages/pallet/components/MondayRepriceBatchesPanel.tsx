import React from 'react'
import { ExportOutlined } from '@ant-design/icons'
import { Button, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  EmptyState,
  KpiCard,
  PageSkeleton,
  SourceBadge,
  StatusLight,
} from '../../../components/shared'
import type { SnapshotSource } from '../../../types/navigation'
import type { MondayRepriceBatchItem, MondayRepriceSummary } from '../../../types/pallet'
import { formatBJ } from '../../../utils/format'
import { formatQty } from './palletFormatters'

export interface MondayRepriceBatchesPanelProps {
  data?: MondayRepriceSummary | null
  source?: SnapshotSource
  isLoading?: boolean
}

const TIER_KEYS = ['1', '2', '3', '4', '5'] as const
const TIER_LABELS: Record<string, string> = {
  '1': 'T1 提价',
  '2': 'T2 ×0.97',
  '3': 'T3 ×0.95',
  '4': 'T4 ×0.90',
  '5': 'T5 ×0.85',
}

function getTierCount(counts: Record<string, number> | undefined, tier: string): number {
  if (!counts) return 0
  return counts[tier] ?? counts[`T${tier}`] ?? counts[`t${tier}`] ?? 0
}

export const MondayRepriceBatchesPanel: React.FC<MondayRepriceBatchesPanelProps> = ({
  data,
  source,
  isLoading = false,
}) => {
  if (isLoading && !data) {
    return <PageSkeleton variant="kpi" />
  }

  const batches = data?.batches || []
  const tierTotals = data?.tier_totals || {}
  const isCompleted = data?.status === 'completed' || data?.status === 'applied' || data?.status === 'success'

  const columns: ColumnsType<MondayRepriceBatchItem> = [
    {
      title: '账号',
      dataIndex: 'account',
      key: 'account',
      width: 112,
      render: (v: string, r) => (
        <span style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>
          {v || r.bkey || '—'}
        </span>
      ),
    },
    {
      title: '站点',
      dataIndex: 'site',
      key: 'site',
      width: 96,
      render: (s: string, r) => (
        <span style={{ whiteSpace: 'nowrap' }}>
          {r.country ? `${r.country} (${s})` : s || '—'}
        </span>
      ),
    },
    {
      title: '竹亭策略 ID',
      dataIndex: 'strategy_id',
      key: 'strategy_id',
      width: 158,
      render: (id: string | null) => (
        <span className="wb-num" style={{ color: 'var(--wb-text-2)', whiteSpace: 'nowrap' }}>
          {id || '—'}
        </span>
      ),
    },
    {
      title: '覆盖干净店',
      dataIndex: 'clean_shop_count',
      key: 'clean_shop_count',
      align: 'right',
      width: 96,
      render: (v: number) => (
        <span className="wb-num-right" style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '占用跳过店',
      dataIndex: 'skipped_occupied_count',
      key: 'skipped_occupied_count',
      align: 'right',
      width: 96,
      render: (v: number) => (
        <span
          className="wb-num-right"
          style={{
            whiteSpace: 'nowrap',
            color: v > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-3)',
          }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: 'T1 提价 SKU',
      dataIndex: 't1_sku_count',
      key: 't1_sku_count',
      align: 'right',
      width: 96,
      render: (v: number, r) => {
        const count = v || getTierCount(r.tier_counts, '1')
        return (
          <span
            className="wb-num-right"
            style={{ fontWeight: 600, color: 'var(--wb-primary)', whiteSpace: 'nowrap' }}
          >
            {formatQty(count)}
          </span>
        )
      },
    },
    {
      title: 'T2 档',
      key: 't2',
      align: 'right',
      width: 72,
      render: (_, r) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {formatQty(getTierCount(r.tier_counts, '2'))}
        </span>
      ),
    },
    {
      title: 'T3 档',
      key: 't3',
      align: 'right',
      width: 72,
      render: (_, r) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {formatQty(getTierCount(r.tier_counts, '3'))}
        </span>
      ),
    },
    {
      title: 'T4 档',
      key: 't4',
      align: 'right',
      width: 72,
      render: (_, r) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {formatQty(getTierCount(r.tier_counts, '4'))}
        </span>
      ),
    },
    {
      title: 'T5 档',
      key: 't5',
      align: 'right',
      width: 72,
      render: (_, r) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {formatQty(getTierCount(r.tier_counts, '5'))}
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
            A3 · 每周一 Shopee 5 档拉单清仓 & T1 提价批次
          </span>
          <Tag style={{ margin: 0, fontSize: 11 }}>周一 10:00 / 11:00</Tag>
          {data?.period && (
            <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
              执行期 <strong>{data.period}</strong>
              {data.completed_at ? ` · 完成于 ${formatBJ(data.completed_at, 'short')}` : ''}
            </span>
          )}
        </div>
        <Space size={8} wrap>
          {source && <SourceBadge source={source} compact />}
          {data?.online_sheet_url && (
            <Button
              size="small"
              icon={<ExportOutlined />}
              href={data.online_sheet_url}
              target="_blank"
              rel="noopener noreferrer"
            >
              打开在线钉钉总表 ↗
            </Button>
          )}
        </Space>
      </div>

      {!data || (source?.status === 'missing' && batches.length === 0) ? (
        <EmptyState
          title="周一 Shopee 5 档调价批次数据未就绪"
          hint={source?.message || '尚未读取到最新一期周一调价回执（reprice_done_*.json）。'}
        />
      ) : (
        <>
          <div className="wb-kpi-auto-grid">
            <KpiCard
              title="最新执行周期"
              value={data.period || '—'}
              status={isCompleted ? 'green' : 'amber'}
              sub={
                <StatusLight
                  status={isCompleted ? 'green' : 'amber'}
                  text={isCompleted ? '已提交执行' : data.status || '处理中'}
                  compact
                />
              }
            />
            <KpiCard
              title="清仓 SKU 行数"
              meta="T2~T5 拉单清仓"
              value={formatQty(data.clearance_sku_rows)}
              status="blue"
              sub={<span>进入周一清仓调价计划行</span>}
            />
            <KpiCard
              title="T1 利润款提价 SKU"
              meta="目标毛利 8%"
              value={formatQty(data.total_t1_skus)}
              status="green"
              sub={<span>各账号站点 T1 档位合计</span>}
            />
            <KpiCard
              title="提交批次与覆盖店铺"
              meta="按账号 × 站点"
              value={`${formatQty(data.batch_count)} 批`}
              status="gray"
              sub={<span>覆盖干净店铺 {formatQty(data.total_shops)} 家</span>}
            />
          </div>

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 6,
              padding: '7px 10px',
              background: 'var(--wb-surface-subtle)',
              borderRadius: 'var(--wb-radius)',
              border: '1px solid var(--wb-divider)',
              fontSize: 12,
            }}
          >
            <span style={{ color: 'var(--wb-text-2)', fontWeight: 500, marginRight: 4 }}>
              全站点 T1–T5 档位分布：
            </span>
            {TIER_KEYS.map((tier) => (
              <span
                key={tier}
                className={tier === '1' ? 'wb-pill wb-pill-primary' : 'wb-pill wb-pill-neutral'}
              >
                {TIER_LABELS[tier]} · {formatQty(getTierCount(tierTotals, tier))} SKU
              </span>
            ))}
          </div>

          {batches.length === 0 ? (
            <EmptyState title="本期暂无批次提交明细" hint="回执中未记录按账号/站点拆分的提交批次。" />
          ) : (
            <Table<MondayRepriceBatchItem>
              className="wb-data-table"
              rowKey={(r) => r.bkey || `${r.account}-${r.site}-${r.strategy_id || ''}`}
              size="small"
              pagination={false}
              dataSource={batches}
              columns={columns}
              scroll={{ x: 'max-content' }}
            />
          )}
        </>
      )}
    </div>
  )
}
