import { useServerSort, byNumber, byText } from '../../utils/tableSort'
import React, { useEffect, useState } from 'react'
import { CloseCircleOutlined, LinkOutlined, SearchOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Input, Select, Space, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { formatBJ } from '../../utils/format'
import { formatWan } from '../../api/client'
import { invalidateDashboardQueries, useDashboardClearance, useDashboardMeta } from '../../api/hooks/useDashboard'
import { invalidateTasksQueries } from '../../api/hooks/useTasks'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { JitiDepletionChart } from '../../components/MiniCharts'
import {
  CopyText,
  DispatchModal,
  EmptyState,
  ErrorState,
  FilterBar,
  PageHeader,
  PageSkeleton,
} from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { ClearanceLedgerEntry, ClearanceProgressRow } from '../../types/dashboard'
import type { DispatchDraft } from '../../types/navigation'

export const ClearancePage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFreshnessUpdate,
}) => {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { focus, setFocus, clearFocus, getQueryParams } = useGlobalFilter()
  const isSupPlus = Boolean(user?.can_dispatch)

  const [ledgerStatus, setLedgerStatus] = useState('all')
  const [ledgerSearchInput, setLedgerSearchInput] = useState('')
  const [ledgerSearch, setLedgerSearch] = useState('')
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)

  const { data: meta } = useDashboardMeta()
  const sorting = useServerSort('entry_date', 'desc')
  const ledgerKey = JSON.stringify([getQueryParams(), ledgerStatus, ledgerSearch, sorting.params, focus?.nonce])
  const [cursor, setCursor] = useState({ key: ledgerKey, page: 1 })
  const { data, isFetching, isPlaceholderData, isError, error, refetch } =
    useDashboardClearance(ledgerStatus, ledgerSearch, cursor.key === ledgerKey ? cursor.page : 1, sorting.params)
  const ledger = data?.ledger
  const loadingRows = isPlaceholderData || ledgerSearchInput !== ledgerSearch
  const hasSnapshot = ledger?.state === 'ready' || ledger?.state === 'stale'
  const busy = isFetching || loadingRows || isError
  useEffect(() => {
    setCursor({ key: ledgerKey, page: 1 })
  }, [ledgerKey])

  useEffect(() => {
    if (meta?.data_freshness) onFreshnessUpdate?.(meta.data_freshness)
  }, [meta?.data_freshness, onFreshnessUpdate])

  useEffect(() => {
    const t = window.setTimeout(() => setLedgerSearch(ledgerSearchInput), 280)
    return () => window.clearTimeout(t)
  }, [ledgerSearchInput])

  // 响应待办定位跳转
  const isFocusedHere = focus?.page === 'pallet.clearance'
  useEffect(() => {
    if (!isFocusedHere || !focus) return
    setLedgerStatus('all')
    const kw = focus.search || ''
    setLedgerSearchInput(kw)
    setLedgerSearch(kw)
  }, [isFocusedHere, focus?.nonce])

  const handleClearFocus = () => {
    setLedgerSearchInput('')
    setLedgerSearch('')
    clearFocus()
  }

  const focusKey = isFocusedHere ? focus.highlight || focus.search || '' : ''
  const matchFocusText = (txt: string) =>
    Boolean(focusKey && txt.toLowerCase().includes(focusKey.toLowerCase()))

  const progressItems = data?.progress_items || []
  const ledgerItems = data?.ledger?.items || []
  const focusMatched =
    !focusKey ||
    progressItems.some((r) => matchFocusText(`${r.operator_name} ${r.supervisor_name}`)) ||
    ledgerItems.some((r) => matchFocusText(`${r.sku} ${r.creator_name}`))

  const openDispatch = (targets: DispatchDraft[]) => {
    if (busy || !targets.length) return
    setDispatchTargets(targets)
    setDispatchOpen(true)
  }

  const handleDispatchDone = (itemIds: number[]) => {
    invalidateDashboardQueries(queryClient)
    invalidateTasksQueries(queryClient)
    onTaskCreated?.(itemIds)
  }

  const progressCols: ColumnsType<ClearanceProgressRow> = [
    {
      title: '运营 / 主管 / 大小货',
      sorter: byText(r => r.operator_name),
      width: 180,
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
      title: '本月清仓目标',
      sorter: byNumber(r => r.target_value_cny),
      dataIndex: 'target_value_cny',
      align: 'right',
      width: 108,
      render: (v: number) => <span className="wb-num-right">{formatWan(v)}</span>,
    },
    {
      title: '已消耗货值',
      sorter: byNumber(r => r.consumed_value_cny),
      dataIndex: 'consumed_value_cny',
      align: 'right',
      width: 108,
      render: (v: number) => <strong className="wb-num-right">{formatWan(v)}</strong>,
    },
    {
      title: '清仓销售额',
      sorter: byNumber(r => r.clearance_sales_cny),
      dataIndex: 'clearance_sales_cny',
      align: 'right',
      width: 108,
      render: (v: number) => <span className="wb-num-right">{formatWan(v)}</span>,
    },
    {
      title: '达成率（对比时间进度）',
      sorter: byNumber(r => r.rate_pct),
      width: 150,
      align: 'right',
      render: (_, r) => (
        <span className="wb-num-right">
          <strong
            style={{
              color:
                r.band === '进度达标'
                  ? 'var(--wb-success-fg)'
                  : r.band === '进度滞后'
                    ? 'var(--wb-danger-fg)'
                    : 'var(--wb-warning-fg)',
            }}
          >
            {r.rate_pct}%
          </strong>
          <span style={{ fontSize: 11, color: 'var(--wb-text-3)', marginLeft: 4 }}>
            ({r.gap_to_pace_pp >= 0 ? `+${r.gap_to_pace_pp}` : r.gap_to_pace_pp}pp)
          </span>
        </span>
      ),
    },
    {
      title: '12.2 计提名单货值 / 零销款',
      sorter: byNumber(r => r.accrual_stock_value_cny),
      align: 'right',
      width: 165,
      render: (_, r) => (
        <span className="wb-num-right">
          {formatWan(r.accrual_stock_value_cny)} / {r.zero_sales_accrual_count}款
        </span>
      ),
    },
    {
      title: '状态 / 督办',
      sorter: byText(r => r.band),
      width: 122,
      render: (_, r) => (
        <Space size={6}>
          <Tag color={r.band === '进度达标' ? 'green' : r.band === '进度滞后' ? 'red' : 'blue'} style={{ margin: 0 }}>
            {r.band}
          </Tag>
          {isSupPlus && r.band === '进度滞后' && (
            <Button
              size="small"
              type="link"
              style={{ padding: 0, fontSize: 12 }}
              disabled={busy}
              onClick={() =>
                openDispatch([
                  {
                    assignee_name: r.operator_name,
                    title: `清仓滞后督办：${r.operator_name} 本月达成 ${r.rate_pct}%（应达 ${data?.time_progress_pct ?? '—'}%）`,
                    source_category: 'clearance_lag',
                    baseline_metric_label: '本月清仓进度',
                    baseline_metric_value: `${r.rate_pct}%`,
                    data_page: 'pallet.clearance',
                    highlight_key: r.operator_name,
                  },
                ])
              }
            >
              督办
            </Button>
          )}
        </Space>
      ),
    },
  ]

  const ledgerCols: ColumnsType<ClearanceLedgerEntry> = [
    { title: '录入日期', dataIndex: 'entry_date', width: 112, render: (v) => <span className="wb-num">{v}</span> },
    { title: '子SKU', dataIndex: 'sku', width: 138, fixed: 'left', render: (v) => <strong><CopyText text={v} /></strong> },
    { title: '国家', dataIndex: 'country', width: 78 },
    {
      title: '定位',
      dataIndex: 'positioning',
      width: 82,
      render: (v) => <Tag color={v === '淘汰款' ? 'red' : 'orange'}>{v}</Tag>,
    },
    { title: '锁定平台', dataIndex: 'lock_platform', width: 145 },
    {
      title: '状态',
      dataIndex: 'status',
      width: 74,
      render: (v) => <Tag color={v === '启用' ? 'green' : 'default'}>{v}</Tag>,
    },
    { title: '原因', dataIndex: 'reason' },
    { title: '创建人', dataIndex: 'creator_name', width: 98 },
    {
      title: '操作',
      width: 86,
      render: (_, r) => (
        <Button
          size="small"
          type="link"
          style={{ padding: 0 }}
          disabled={busy}
          onClick={() =>
            setFocus({
              page: 'pallet.skus',
              search: r.sku,
              scene: 'all',
              country: r.country_code || undefined,
              highlight: r.sku,
              sourceTitle: `淘汰清仓台账查库存：${r.sku}`,
            })
          }
        >
          查库存 ↗
        </Button>
      ),
    },
  ]

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <PageHeader
        title="清仓与淘汰专项"
        subtitle="大小货淘汰盘对比 · 12.2 计提名单（4,229 SKU）15 日去化 · 月清仓目标动态督办"
        freshness={meta?.data_freshness}
      />

      {isFocusedHere && (
        <div className="wb-jump-banner">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: 1 }}>
            <Tag color="blue" style={{ margin: 0, fontWeight: 600 }}>
              正在定位
            </Tag>
            <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
              {focus.sourceTitle || focusKey || '清仓目标'}
            </strong>
            {focusKey && <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>关键词：{focusKey}</span>}
            {data && !busy && !focusMatched && (
              <Tag color="orange" style={{ margin: 0 }}>
                目标已不在当前数据中（可能已处理）
              </Tag>
            )}
          </div>
          <Button size="small" icon={<CloseCircleOutlined />} onClick={handleClearFocus}>
            清除定位
          </Button>
        </div>
      )}

      <FilterBar options={meta?.filter_options} showPallet={false} showDays={false} />

      {isError && <ErrorState error={error} onRetry={() => refetch()} />}
      {!data && !isError && (
        <PageSkeleton columns={['运营 / 主管', '本月清仓目标', '已消耗货值', '清仓销售额', '达成率', '计提名单货值', '状态']} rows={10} />
      )}
      {data && ledger && (
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          {isFetching && !loadingRows && <PageSkeleton variant="refresh" label="正在更新清仓数据…" />}
          {/* 大货 / 深圳小货 / 纯小货 淘汰清仓盘对比 */}
          <div className="wb-kpi-auto-grid">
            {(data?.tier_comparison || []).map((tc) => (
              <Card
                size="small"
                key={tc.goods_tier}
                style={{ borderTop: `2px solid ${tc.color}`, borderRadius: 'var(--wb-radius-lg)' }}
              >
                <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text-2)', marginBottom: 4 }}>
                  {tc.label}
                </div>
                <div style={{ fontSize: 20, fontWeight: 600, color: 'var(--wb-text)' }} className="wb-num">
                  {formatWan(tc.stock_value_cny)}
                  <span style={{ fontSize: 12, fontWeight: 400, color: 'var(--wb-text-3)', marginLeft: 6 }}>
                    {tc.sku_count} SKU
                  </span>
                </div>
                <div style={{ fontSize: 12, color: 'var(--wb-text-2)', marginTop: 4 }} className="wb-num">
                  现货 {tc.spot_qty.toLocaleString('zh-CN')} 件 · 本月已消 {formatWan(tc.consumed_value_cny)} / 目标{' '}
                  {formatWan(tc.target_value_cny)} ({tc.rate_pct}%)
                </div>
              </Card>
            ))}
          </div>

          {/* 12.2 计提名单（4,229 SKU）近 15 日去化走势 */}
          <Card size="small">
            <JitiDepletionChart data={data?.jiti_trend || []} />
          </Card>

          {/* 44 运营 / 6 主管本月清仓目标动态进度表 */}
          <Card
            size="small"
            title={`本月清仓目标动态进度（当月时间进度应达 ${data?.time_progress_pct ?? '—'}%，消耗 = 商品成本 + 头程运费）`}
          >
            {progressItems.length > 0 ? (
              <Table
                className="wb-data-table"
                size="small"
                rowKey="id"
                dataSource={progressItems}
                columns={progressCols}
                rowClassName={(r) => (matchFocusText(`${r.operator_name} ${r.supervisor_name}`) ? 'wb-row-focused' : '')}
                pagination={{ pageSize: 10, showSizeChanger: false }}
                scroll={{ x: 920 }}
              />
            ) : (
              <EmptyState title="当前筛选范围暂无清仓目标记录" hint="请放宽主管、部门或站点筛选条件后重试。" />
            )}
          </Card>

          <Card size="small" className="wb-clearance-ledger">
            <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <Space wrap>
                <strong>淘汰清仓台账</strong>
                {hasSnapshot && (
                  <span className="wb-num" style={{ color: 'var(--wb-text-2)', fontSize: 12 }}>
                    当前货盘 {ledger.total.toLocaleString('zh-CN')} 条 · 启用 {ledger.active_count.toLocaleString('zh-CN')} 条
                  </span>
                )}
              </Space>
              <Button size="small" type="primary" icon={<LinkOutlined />} href={ledger.dingtalk_sheet_url}
                target="_blank" rel="noopener noreferrer">打开钉钉原表 ↗</Button>
            </div>
            <div style={{ color: 'var(--wb-text-2)', fontSize: 12, margin: '6px 0 10px' }}>
              {hasSnapshot && <>只读快照 · {formatBJ(ledger.captured_at)}（北京时间） · 仅显示子 SKU 和国家均匹配的记录。 </>}
              请在原表中选择「淘汰清仓台账」页签，修改以钉钉权限为准。
            </div>
            {ledger.state !== 'ready' && (
              <Alert showIcon type="warning" style={{ marginBottom: 10 }}
                message={ledger.state === 'stale' ? '快照已超过 30 小时，最新状态请查看钉钉原表。'
                  : ledger.state === 'missing' ? '暂未获取台账快照，请直接查看钉钉原表。'
                    : '台账快照未通过校验，已停止展示。请查看钉钉原表。'}
                action={<Button size="small" disabled={isFetching} onClick={() => refetch()}>重新读取</Button>} />
            )}
            {hasSnapshot && <>
              <Space size={8} wrap style={{ marginBottom: 10 }}>
                <Select
                  size="small"
                  style={{ width: 96 }}
                  value={ledgerStatus}
                  aria-label="台账状态"
                  onChange={setLedgerStatus}
                  options={[
                    { value: 'all', label: '全部状态' },
                    { value: '启用', label: '仅启用' },
                    { value: '停用', label: '仅停用' },
                  ]}
                />
                <Input
                  size="small"
                  allowClear
                  prefix={<SearchOutlined />}
                  aria-label="搜索台账"
                  placeholder="搜子 SKU / 创建人 / 原因"
                  style={{ width: 210 }}
                  value={ledgerSearchInput}
                  onChange={(e) => setLedgerSearchInput(e.target.value)}
                />
                {!loadingRows && <span style={{ fontSize: 12 }}>匹配 {ledger.matched.toLocaleString('zh-CN')} 条</span>}
              </Space>
            {loadingRows ? (
              <PageSkeleton variant="table" rows={8} label="正在查询台账"
                columns={['录入日期', '子SKU', '国家', '定位', '锁定平台', '状态', '原因', '创建人', '操作']} />
            ) : ledgerItems.length > 0 ? (
              <Table
                className="wb-data-table"
                size="small"
                rowKey="id"
                dataSource={ledgerItems}
                columns={sorting.columns(ledgerCols, ['reason'])}
                onChange={sorting.onChange(() => setCursor({ key: ledgerKey, page: 1 }))}
                rowClassName={(r) => (matchFocusText(`${r.sku} ${r.creator_name}`) ? 'wb-row-focused' : '')}
                pagination={{
                  current: ledger.page, pageSize: ledger.page_size, total: ledger.matched, showSizeChanger: false,
                  onChange: (page) => setCursor({ key: ledgerKey, page }),
                }}
                scroll={{ x: 920 }}
              />
            ) : (
              <EmptyState title="当前范围没有匹配的台账记录" hint="请检查货盘筛选、台账状态或搜索词。可在钉钉原表核对完整名单。" />
            )}
            </>}
          </Card>
        </Space>
      )}

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="pallet.clearance"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </Space>
  )
}

export default ClearancePage
