import { type useServerSort, byNumber, byText } from '../../../utils/tableSort'
import React, { useEffect, useState } from 'react'
import { ExportOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { Button, Input, Select, Space, Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import {
  CopyText,
  EmptyState,
  ErrorState,
  KpiCard,
  PageSkeleton,
  SceneChips,
  SourceBadge,
  StatusLight,
} from '../../../components/shared'
import type {
  DailyBlankDetailItem,
  DailyBlankDetailKind,
  DailyBlankGroupStat,
  PositioningUpdatesResponse,
  WeeklyPositioningGroupStat,
} from '../../../types/pallet'
import { formatBJ } from '../../../utils/format'
import { formatPct, formatQty } from './palletFormatters'

export interface PositioningUpdatesPanelProps {
  data?: (PositioningUpdatesResponse & { sorting: ReturnType<typeof useServerSort> }) | null
  isLoading: boolean
  isFetching: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  detailKind: DailyBlankDetailKind
  group: string
  search: string
  page: number
  pageSize: number
  onDetailKindChange: (kind: DailyBlankDetailKind) => void
  onGroupChange: (group: string) => void
  onSearchChange: (search: string) => void
  onPageChange: (page: number, pageSize: number) => void
}

const GROUP_OPTIONS = [
  { value: '集团一部', label: '集团一部' },
  { value: '集团八部', label: '集团八部' },
]

export const PositioningUpdatesPanel: React.FC<PositioningUpdatesPanelProps> = ({
  data,
  isLoading,
  isFetching,
  isError,
  error,
  onRetry,
  detailKind,
  group,
  search,
  page,
  pageSize,
  onDetailKindChange,
  onGroupChange,
  onSearchChange,
  onPageChange,
}) => {
  const [draftSearch, setDraftSearch] = useState(search)

  useEffect(() => {
    setDraftSearch(search)
  }, [search])

  if (isLoading && !data) {
    return <PageSkeleton variant="page" />
  }
  if (isError && !data) {
    return <ErrorState error={error} onRetry={onRetry} title="定位补空与周五定位修改数据加载失败" />
  }

  const dailySource = data?.sources?.daily_blank
  const weeklySource = data?.sources?.weekly_positioning
  const daily = data?.daily_blank || null
  const weekly = data?.weekly_positioning || null

  const totals = daily?.totals || {}
  const plannedIds = totals.planned_ids ?? 0
  const verifiedIds = totals.verified_ids ?? 0
  const mismatchedCount = totals.mismatched_count ?? 0
  const outsideChangedCount = totals.outside_changed_count ?? 0
  const remainingNullRows = totals.remaining_null_rows ?? 0
  const ledgerSyncIds = totals.ledger_sync_ids ?? 0
  const totalAnomaly = mismatchedCount + outsideChangedCount
  const verifyRate = plannedIds > 0 ? (verifiedIds / plannedIds) * 100 : null

  const detailCounts = daily?.details?.counts || {}
  const detailChips = [
    { key: 'backfill', label: '本次补空原ID明细', count: detailCounts.backfill ?? verifiedIds },
    { key: 'ledger_sync', label: '本次台账同步明细', count: detailCounts.ledger_sync ?? ledgerSyncIds },
    { key: 'skipped', label: '按规则暂跳过与挂起', count: detailCounts.skipped ?? remainingNullRows },
  ]

  const dailyGroups = daily?.groups || []
  const detailItems = (daily?.details?.items || []).map((it, idx) => ({
    ...it,
    row_key: it.row_key || `${detailKind}-${page}-${idx}-${it.sku}-${it.country}`,
  }))
  const detailTotal = daily?.details?.total ?? 0

  const groupColumns: ColumnsType<DailyBlankGroupStat> = [
    {
      title: '集团',
      sorter: byText(r => r.group),
      dataIndex: 'group',
      key: 'group',
      width: 112,
      render: (g: string) => {
        const active = group === g
        return (
          <Button
            size="small"
            type={active ? 'primary' : 'link'}
            style={{ padding: active ? '0 8px' : 0, height: 22, fontWeight: 600 }}
            onClick={() => onGroupChange(active ? '' : g)}
          >
            {g || '—'}
          </Button>
        )
      },
    },
    {
      title: '小货计划',
      sorter: byNumber(r => r.small_planned),
      dataIndex: 'small_planned',
      key: 'small_planned',
      align: 'right',
      width: 92,
      render: (v: number) => <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatQty(v)}</span>,
    },
    {
      title: '小货已核验',
      sorter: byNumber(r => r.small_verified),
      dataIndex: 'small_verified',
      key: 'small_verified',
      align: 'right',
      width: 96,
      render: (v: number, r) => (
        <span
          className="wb-num-right"
          style={{
            whiteSpace: 'nowrap',
            fontWeight: 600,
            color: v === r.small_planned ? 'var(--wb-success-fg)' : 'var(--wb-warning-fg)',
          }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '大货计划',
      sorter: byNumber(r => r.big_planned),
      dataIndex: 'big_planned',
      key: 'big_planned',
      align: 'right',
      width: 92,
      render: (v: number) => <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatQty(v)}</span>,
    },
    {
      title: '大货已核验',
      sorter: byNumber(r => r.big_verified),
      dataIndex: 'big_verified',
      key: 'big_verified',
      align: 'right',
      width: 96,
      render: (v: number, r) => (
        <span
          className="wb-num-right"
          style={{
            whiteSpace: 'nowrap',
            fontWeight: 600,
            color: v === r.big_planned ? 'var(--wb-success-fg)' : 'var(--wb-warning-fg)',
          }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '台账同步',
      sorter: byNumber(r => r.ledger_sync_planned),
      dataIndex: 'ledger_sync_planned',
      key: 'ledger_sync_planned',
      align: 'right',
      width: 88,
      render: (v: number) => <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatQty(v)}</span>,
    },
    {
      title: '剩余空定位',
      sorter: byNumber(r => r.remaining_null),
      dataIndex: 'remaining_null',
      key: 'remaining_null',
      align: 'right',
      width: 96,
      render: (v: number) => (
        <span
          className="wb-num-right"
          style={{ whiteSpace: 'nowrap', color: v > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-2)' }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '停用跳过',
      sorter: byNumber(r => r.skipped_inactive),
      dataIndex: 'skipped_inactive',
      key: 'skipped_inactive',
      align: 'right',
      width: 88,
      render: (v: number) => <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatQty(v)}</span>,
    },
    {
      title: '原因摘要',
      dataIndex: 'by_reason',
      key: 'by_reason',
      width: 240,
      render: (map?: Record<string, number>) => {
        const entries = Object.entries(map || {}).filter(([, c]) => c > 0)
        if (entries.length === 0) return <span style={{ color: 'var(--wb-text-3)' }}>—</span>
        return (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {entries.slice(0, 4).map(([k, c]) => (
              <span key={k} className="wb-pill wb-pill-neutral">
                {k}: {formatQty(c)}
              </span>
            ))}
          </div>
        )
      },
    },
  ]

  const detailColumns: ColumnsType<DailyBlankDetailItem> = [
    {
      title: '集团',
      dataIndex: 'group',
      key: 'group',
      width: 88,
      render: (v: string) => <span style={{ whiteSpace: 'nowrap', fontWeight: 500 }}>{v || '—'}</span>,
    },
    {
      title: '大小货',
      dataIndex: 'goods_type',
      key: 'goods_type',
      width: 86,
      render: (v: string) => <span style={{ whiteSpace: 'nowrap' }}>{v || '—'}</span>,
    },
    {
      title: '国家',
      dataIndex: 'country',
      key: 'country',
      width: 78,
      render: (v: string) => <span style={{ whiteSpace: 'nowrap' }}>{v || '—'}</span>,
    },
    {
      title: 'SKU',
      dataIndex: 'sku',
      key: 'sku',
      width: 142,
      render: (v: string, r) => (
        <div style={{ maxWidth: 126 }}>
          <div className="wb-num" style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            <CopyText text={v} />
          </div>
          {r.main_sku && (
            <div className="wb-num" style={{ fontSize: 11, color: 'var(--wb-text-3)', whiteSpace: 'nowrap' }}>
              <CopyText text={r.main_sku}>主SKU {r.main_sku}</CopyText>
            </div>
          )}
        </div>
      ),
    },
    {
      title: '平台',
      dataIndex: 'platform',
      key: 'platform',
      width: 84,
      render: (v: string) => <span style={{ whiteSpace: 'nowrap' }}>{v || '—'}</span>,
    },
    {
      title: '负责人',
      dataIndex: 'operator_name',
      key: 'operator_name',
      width: 108,
      render: (v: string, r) => (
        <div style={{ whiteSpace: 'nowrap' }}>
          <div style={{ fontWeight: 500 }}>{v || '—'}</div>
          {r.supervisor_name && (
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>主管：{r.supervisor_name}</div>
          )}
        </div>
      ),
    },
    {
      title: '日单销',
      dataIndex: 'daily_sales',
      key: 'daily_sales',
      align: 'right',
      width: 82,
      render: (v: number | null) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {v !== null && v !== undefined && Number.isFinite(v) ? v.toFixed(2) : '—'}
        </span>
      ),
    },
    {
      title: '定位变更',
      key: 'new_position',
      width: 168,
      render: (_, r) => (
        <Space size={4} style={{ whiteSpace: 'nowrap' }}>
          <span className="wb-pill wb-pill-neutral">{r.old_position || '空定位'}</span>
          <span style={{ color: 'var(--wb-text-3)' }}>→</span>
          <span className={r.new_position ? 'wb-pill wb-pill-primary' : 'wb-pill wb-pill-warn'}>
            {r.new_position || '维持空'}
          </span>
        </Space>
      ),
    },
    {
      title: '规则来源',
      dataIndex: 'rule_source',
      key: 'rule_source',
      width: 180,
      ellipsis: true,
      render: (v: string) =>
        v ? (
          <Tooltip title={v}>
            <span style={{ color: 'var(--wb-text-2)' }}>{v}</span>
          </Tooltip>
        ) : (
          '—'
        ),
    },
    {
      title: '备注',
      dataIndex: 'note',
      key: 'note',
      width: 180,
      ellipsis: true,
      render: (v?: string) =>
        v ? (
          <Tooltip title={v}>
            <span style={{ color: 'var(--wb-text-2)' }}>{v}</span>
          </Tooltip>
        ) : (
          '—'
        ),
    },
  ]

  const renderWeeklyGroupCard = (g: WeeklyPositioningGroupStat) => {
    const anomalies = (g.mismatched_count || 0) + (g.outside_changed_count || 0)
    const verifyPct = g.expected_orig_ids > 0 ? (g.verified_orig_ids / g.expected_orig_ids) * 100 : null
    return (
      <div
        key={g.group}
        style={{
          border: '1px solid var(--wb-border)',
          borderRadius: 'var(--wb-radius)',
          padding: '12px 14px',
          background: 'var(--wb-surface-subtle)',
          display: 'flex',
          flexDirection: 'column',
          gap: 10,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <strong style={{ fontSize: 13.5, color: 'var(--wb-text)' }}>{g.group}</strong>
          <StatusLight
            status={anomalies === 0 ? 'green' : 'red'}
            text={anomalies === 0 ? '0 误差核验通过' : `存在 ${anomalies} 项异常`}
            compact
          />
        </div>

        <div
          className="wb-num"
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
            gap: '8px 10px',
            fontSize: 12,
          }}
        >
          <div>
            <div style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>选定 / 受理 4-key</div>
            <div style={{ fontWeight: 600, color: 'var(--wb-text)', marginTop: 2 }}>
              {formatQty(g.accepted_4keys)} / {formatQty(g.selected_4keys)}
            </div>
          </div>
          <div>
            <div style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>驳回 4-key</div>
            <div
              style={{
                fontWeight: 600,
                color: g.rejected_4keys > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text)',
                marginTop: 2,
              }}
            >
              {formatQty(g.rejected_4keys)}
            </div>
          </div>
          <div>
            <div style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>PLM 硬锁淘汰保护</div>
            <div style={{ fontWeight: 600, color: 'var(--wb-primary)', marginTop: 2 }}>
              {formatQty(g.plm_hard_locked_ids)} 条
            </div>
          </div>
          <div>
            <div style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>核验原 ID / 预期</div>
            <div style={{ fontWeight: 600, color: 'var(--wb-success-fg)', marginTop: 2 }}>
              {formatQty(g.verified_orig_ids)} / {formatQty(g.expected_orig_ids)}
              {verifyPct !== null ? ` (${formatPct(verifyPct, 1)})` : ''}
            </div>
          </div>
          <div>
            <div style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>核验误差</div>
            <div
              style={{
                fontWeight: 600,
                color: g.mismatched_count > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)',
                marginTop: 2,
              }}
            >
              {formatQty(g.mismatched_count)}
            </div>
          </div>
          <div>
            <div style={{ color: 'var(--wb-text-3)', fontSize: 11 }}>范围外误改</div>
            <div
              style={{
                fontWeight: 600,
                color: g.outside_changed_count > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)',
                marginTop: 2,
              }}
            >
              {formatQty(g.outside_changed_count)}
            </div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* A1 每日定位补空与淘汰台账同步 */}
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
              A1 · 每日产品定位补空与淘汰台账同步
            </span>
            <Tag style={{ margin: 0, fontSize: 11 }}>每日 06:50 / 07:20</Tag>
            {daily?.run_date && (
              <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                运行日 {daily.run_date}
                {daily.completed_at ? ` · 完成于 ${formatBJ(daily.completed_at, 'short')}` : ''}
                {daily.weekly_reference_period ? ` · 参考周报期 ${daily.weekly_reference_period}` : ''}
              </span>
            )}
          </div>
          <Space size={8} wrap>
            {dailySource && <SourceBadge source={dailySource} compact />}
            {daily && (
              <StatusLight
                status={totalAnomaly === 0 ? 'green' : 'red'}
                text={totalAnomaly === 0 ? '0 误差核验通过' : `核验异常 ${totalAnomaly} 条`}
                compact
              />
            )}
          </Space>
        </div>

        {!daily || (dailySource?.status === 'missing' && dailyGroups.length === 0 && detailItems.length === 0) ? (
          <EmptyState
            title="每日定位补空回执未就绪"
            hint={dailySource?.message || '尚未读取到今日 06:50 / 07:20 V2 定位补空回执文件。'}
          />
        ) : (
          <>
            <div className="wb-kpi-auto-grid">
              <KpiCard
                title="本次已核验补空 ID"
                meta={verifyRate !== null ? `核验率 ${formatPct(verifyRate, 1)}` : undefined}
                value={formatQty(verifiedIds)}
                status={verifiedIds >= plannedIds ? 'green' : 'amber'}
                sub={<span>计划补空 {formatQty(plannedIds)} 条原 ID</span>}
              />
              <KpiCard
                title="误差与范围外误改"
                meta="红线 = 0"
                value={formatQty(totalAnomaly)}
                status={totalAnomaly === 0 ? 'green' : 'red'}
                sub={
                  <span>
                    核验误差 {formatQty(mismatchedCount)} · 范围外误改 {formatQty(outsideChangedCount)}
                  </span>
                }
              />
              <KpiCard
                title="淘汰台账启用键"
                meta="在线台账联动"
                value={formatQty(daily.ledger_active_keys)}
                status="blue"
                sub={<span>本次台账同步 ID：{formatQty(ledgerSyncIds)}</span>}
              />
              <KpiCard
                title="剩余空定位审计"
                meta="待审/暂跳过"
                value={formatQty(remainingNullRows)}
                status={remainingNullRows > 0 ? 'amber' : 'green'}
                sub={<span>包含停用链接与规则挂起项</span>}
              />
            </div>

            {/* 一部 / 八部分组核验表 */}
            {dailyGroups.length > 0 && (
              <div>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 6,
                    gap: 8,
                    flexWrap: 'wrap',
                  }}
                >
                  <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-text)' }}>
                    一部 / 八部分组核验汇总
                  </span>
                  <span style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
                    点击集团名称可快速筛选下方明细表
                  </span>
                </div>
                <Table<DailyBlankGroupStat>
                  className="wb-data-table"
                  rowKey="group"
                  size="small"
                  pagination={false}
                  dataSource={dailyGroups}
                  columns={groupColumns}
                  scroll={{ x: 'max-content' }}
                />
              </div>
            )}

            {/* 3 场景切换胶囊 + 明细分页宽表 */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 8,
                }}
              >
                <SceneChips
                  options={detailChips}
                  value={detailKind}
                  onChange={(k) => onDetailKindChange(k as DailyBlankDetailKind)}
                />
                <Space size={8} wrap>
                  <Select
                    size="small"
                    allowClear
                    placeholder="全部集团"
                    value={group || undefined}
                    onChange={(v) => onGroupChange(v || '')}
                    style={{ width: 116 }}
                    options={GROUP_OPTIONS}
                  />
                  <Input
                    size="small"
                    allowClear
                    prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
                    placeholder="搜 SKU / 负责人 / 规则"
                    value={draftSearch}
                    onChange={(e) => {
                      setDraftSearch(e.target.value)
                      if (!e.target.value) onSearchChange('')
                    }}
                    onPressEnter={() => onSearchChange(draftSearch.trim())}
                    style={{ width: 200 }}
                  />
                  <Button size="small" onClick={() => onSearchChange(draftSearch.trim())}>
                    查询
                  </Button>
                  {(group || search) && (
                    <Button
                      size="small"
                      icon={<ReloadOutlined />}
                      onClick={() => {
                        onGroupChange('')
                        onSearchChange('')
                      }}
                    >
                      重置
                    </Button>
                  )}
                </Space>
              </div>

              {detailItems.length === 0 ? (
                <EmptyState
                  title="当前场景下暂无定位补空明细"
                  hint="可切换上方明细场景胶囊或放宽集团与关键词筛选条件。"
                />
              ) : (
                <Table<DailyBlankDetailItem>
                  className="wb-data-table"
                  rowKey="row_key"
                  size="small"
                  loading={isFetching && !isLoading}
                  dataSource={detailItems}
                  columns={data?.sorting.columns(detailColumns)}
                  onChange={data?.sorting.onChange(() => onPageChange(1, pageSize))}
                  scroll={{ x: 'max-content' }}
                  pagination={{
                    current: page,
                    pageSize,
                    total: detailTotal,
                    showSizeChanger: true,
                    pageSizeOptions: [10, 20, 50, 100],
                    showTotal: (t) => `共 ${t} 条明细`,
                    onChange: (p, ps) => onPageChange(p, ps),
                  }}
                />
              )}
            </div>
          </>
        )}
      </div>

      {/* A2 每周五全公司 V2 定位修改 */}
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
              A2 · 每周五全公司 V2 定位修改
            </span>
            <Tag style={{ margin: 0, fontSize: 11 }}>周五 09:30 / 15:30 / 18:00</Tag>
            {weekly?.period && (
              <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                最新周报期 <strong>{weekly.period}</strong>
                {weekly.completed_at ? ` · 完成于 ${formatBJ(weekly.completed_at, 'short')}` : ''}
              </span>
            )}
          </div>
          <Space size={8} wrap>
            {weeklySource && <SourceBadge source={weeklySource} compact />}
            {weekly?.r0_sheet?.alidocs_url && (
              <Button
                size="small"
                type="primary"
                icon={<ExportOutlined />}
                href={weekly.r0_sheet.alidocs_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                R0 待销售确认在线表 ↗
                {weekly.r0_sheet.row_count !== undefined
                  ? `（${formatQty(weekly.r0_sheet.row_count)} 行）`
                  : ''}
              </Button>
            )}
          </Space>
        </div>

        {!weekly || (weeklySource?.status === 'missing' && !(weekly.groups || []).length) ? (
          <EmptyState
            title="周五全公司 V2 定位修改回执未就绪"
            hint={weeklySource?.message || '尚未读取到最新一期周五定位修改回执（pos_done_*.json）。'}
          />
        ) : (
          <>
            {weekly.r0_sheet && (weekly.r0_sheet.online_name || weekly.r0_sheet.row_count !== undefined) && (
              <div
                className="wb-num"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 8,
                  padding: '8px 12px',
                  borderRadius: 'var(--wb-radius)',
                  background: 'var(--wb-primary-bg)',
                  border: '1px solid var(--wb-primary-border)',
                  fontSize: 12,
                  color: 'var(--wb-text-2)',
                }}
              >
                <span>
                  R0 待销售确认表：
                  <strong style={{ color: 'var(--wb-text)', marginLeft: 4 }}>
                    {weekly.r0_sheet.online_name || '每周 R0 确认单'}
                  </strong>
                </span>
                <span>
                  待确认 <strong>{formatQty(weekly.r0_sheet.row_count)}</strong> 行 · 已发钉钉私聊提醒{' '}
                  <strong>{formatQty(weekly.r0_sheet.dm_sent_count)}</strong> 人次
                </span>
              </div>
            )}

            {(weekly.groups || []).length === 0 ? (
              <EmptyState title="暂无分组核验记录" hint="回执中未包含一部 / 八部分组核验数据。" />
            ) : (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))',
                  gap: 12,
                }}
              >
                {(weekly.groups || []).map(renderWeeklyGroupCard)}
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
