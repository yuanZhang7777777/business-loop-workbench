import { useServerSort } from '../../utils/tableSort'
import React, { useEffect, useMemo, useState } from 'react'
import { CloseCircleOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Input, Segmented, Space, Table, Tag, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { invalidateDashboardQueries, useDashboardLosses, useDashboardMeta } from '../../api/hooks/useDashboard'
import { invalidateTasksQueries } from '../../api/hooks/useTasks'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import {
  CopyText,
  DispatchModal,
  EmptyState,
  ErrorState,
  FilterBar,
  PageHeader,
  PageSkeleton,
  SceneChips,
} from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { LossOrderRow } from '../../types/dashboard'
import type { DispatchDraft } from '../../types/navigation'
import { COUNTRY_CN } from '../../utils/format'
import { MetricBars } from '../MetricBars'
import { ShippedAutoRepricePanel } from './components/ShippedAutoRepricePanel'

type ShippedLossViewMode = 'auto_reprice' | 'f01_orders'

const VIEW_STORAGE_KEY = 'wb.shippedLoss.view.v1'

const LOSS_BUCKETS = [
  { key: 'normal_loss', label: '正常品真亏损（须整改）' },
  { key: 'clearance_loss', label: '清仓淘汰放血（参考）' },
  { key: 'exempt_new', label: '60天新店新品免涨' },
  { key: 'all', label: '全部亏损单' },
]

const money = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' })

function loadStoredView(): ShippedLossViewMode {
  try {
    const val = sessionStorage.getItem(VIEW_STORAGE_KEY)
    if (val === 'auto_reprice' || val === 'f01_orders') return val
  } catch {
    // ignore storage errors
  }
  return 'auto_reprice'
}

export const ShippedLossPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  onFreshnessUpdate,
  refreshTick = 0,
}) => {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { focus, clearFocus, resetFilters, lockSupervisor, supervisorLockedBySelf, filters, lockedSupervisor } = useGlobalFilter()
  const isSupPlus = Boolean(user?.can_dispatch)
  const canLockSupervisor = Boolean(user && user.role !== 'operator' && !supervisorLockedBySelf)

  const [viewMode, setViewMode] = useState<ShippedLossViewMode>(() => loadStoredView())
  const [bucket, setBucket] = useState('normal_loss')
  const [searchInput, setSearchInput] = useState('')
  const [search, setSearch] = useState('')
  const sorting = useServerSort('gross_profit_cny')
  const [page, setPage] = useState(1)
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)
  const [autoRepriceFocusFound, setAutoRepriceFocusFound] = useState(true)

  const { data: meta } = useDashboardMeta()
  const { data, isLoading, isFetching, isError, error, refetch } = useDashboardLosses(
    bucket,
    search,
    page,
    15,
    viewMode === 'f01_orders',
    sorting.params,
  )

  useEffect(() => {
    if (meta?.data_freshness) onFreshnessUpdate?.(meta.data_freshness)
  }, [meta?.data_freshness, onFreshnessUpdate])

  useEffect(() => {
    if (searchInput === search) return
    const t = window.setTimeout(() => {
      setSearch(searchInput)
      setPage(1)
    }, 280)
    return () => window.clearTimeout(t)
  }, [searchInput, search])

  const filterResetKey = JSON.stringify({ filters, lockedSupervisor })
  useEffect(() => {
    setPage(1)
    setSelectedKeys([])
  }, [filterResetKey, user?.id])

  const handleViewChange = (next: ShippedLossViewMode) => {
    setSelectedKeys([])
    setViewMode(next)
    try {
      sessionStorage.setItem(VIEW_STORAGE_KEY, next)
    } catch {
      // ignore storage errors
    }
  }

  // 响应待办 / 浮窗定位模式：shipped_reprice: 落入 A6 日更视图；其余（含历史 F01 订单待办）落入 F01 三桶视图
  const isFocusedHere = focus?.page === 'loss.shipped'
  const isAutoRepriceFocus = Boolean(
    isFocusedHere && focus?.highlight && focus.highlight.startsWith('shipped_reprice:'),
  )

  useEffect(() => {
    if (!isFocusedHere || !focus) return
    setSelectedKeys([])
    if (focus.highlight && focus.highlight.startsWith('shipped_reprice:')) {
      setViewMode('auto_reprice')
      return
    }
    setViewMode('f01_orders')
    setBucket(focus.scene || 'all')
    const kw = focus.search || ''
    setSearchInput(kw)
    setSearch(kw)
    setPage(1)
  }, [isFocusedHere, focus?.nonce])

  const handleClearFocus = () => {
    setSearchInput('')
    setSearch('')
    setBucket('normal_loss')
    setPage(1)
    setSelectedKeys([])
    clearFocus()
  }

  const focusKey = isFocusedHere ? focus.highlight || focus.search || '' : ''
  const items = isError ? [] : data?.items || []
  const updating = searchInput !== search || isFetching || isLoading
  const selectedRows = items.filter((row) => !row.dispatched_item_id && selectedKeys.includes(row.id))
  const matchFocus = (r: LossOrderRow) => {
    if (!focusKey) return false
    const low = focusKey.toLowerCase()
    return (
      r.sku.toLowerCase().includes(low) ||
      r.shop_name.toLowerCase().includes(low) ||
      r.order_id.toLowerCase().includes(low)
    )
  }
  const f01FocusMatched = !focusKey || items.some(matchFocus)
  const focusMatched = viewMode === 'auto_reprice' ? autoRepriceFocusFound : f01FocusMatched

  const buildLossDraft = (r: LossOrderRow): DispatchDraft => ({
    assignee_name: r.operator_name,
    title: `订单复核：${r.sku}（${r.loss_driver}，明细毛利 ${money.format(r.gross_profit_cny)}）`,
    source_category: 'loss_order',
    shop_name: r.shop_name,
    sku: r.sku,
    country: r.country,
    platform: r.platform,
    baseline_metric_label: '明细毛利',
    baseline_metric_value: `¥${r.gross_profit_cny}`,
    loss_order_id: r.id,
    extra: { biz_date: r.biz_date },
    data_page: 'loss.shipped',
    highlight_key: r.order_id,
  })

  const openDispatch = (targets: DispatchDraft[]) => {
    if (updating || isError) return
    if (!targets.length) {
      message.warning('请先勾选至少一行明细')
      return
    }
    setDispatchTargets(targets)
    setDispatchOpen(true)
  }

  const handleDispatchDone = (itemIds: number[]) => {
    setSelectedKeys([])
    invalidateDashboardQueries(queryClient)
    invalidateTasksQueries(queryClient)
    onTaskCreated?.(itemIds)
  }

  const bucketOptions = useMemo(
    () =>
      LOSS_BUCKETS.map((b) => ({
        key: b.key,
        label: b.label,
        count: isError ? undefined : data?.bucket_counts?.[b.key],
      })),
    [data?.bucket_counts, isError],
  )

  const columns: ColumnsType<LossOrderRow> = [
    {
      title: '日期 / 订单号',
      ...sorting.column('biz_date'),
      width: 170,
      render: (_, r) => (
        <div className="wb-num" style={{ whiteSpace: 'nowrap', maxWidth: 154 }}>
          <strong>{r.biz_date}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}><CopyText text={r.order_id} /></div>
        </div>
      ),
    },
    {
      title: 'SKU / 店铺 / 责任人',
      ...sorting.column('sku'),
      width: 210,
      render: (_, r) => (
        <div style={{ maxWidth: 196 }}>
          <strong className="wb-num"><CopyText text={r.sku} /></strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
            {COUNTRY_CN[r.country] || r.country} · <CopyText text={r.shop_name} /> · {r.operator_name}
          </div>
        </div>
      ),
    },
    {
      title: '判定与调价建议',
      width: 148,
      render: (_, r) => (
        <Tag color={r.exempt_label === '建议提至3%' ? 'red' : 'default'} style={{ margin: 0 }}>
          {r.exempt_label === '建议提至3%' ? '建议调价至毛利≥3%' : r.exempt_label}
        </Tag>
      ),
    },
    {
      title: '亏损根因',
      dataIndex: 'loss_driver',
      width: 114,
      render: (v: string) => (
        <Tag color="orange" style={{ margin: 0 }}>
          {v}
        </Tag>
      ),
    },
    {
      title: '营收',
      ...sorting.column('revenue_cny'),
      dataIndex: 'revenue_cny',
      align: 'right',
      width: 84,
      render: (v: number) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          ¥{v}
        </span>
      ),
    },
    {
      title: '明细毛利',
      ...sorting.column('gross_profit_cny'),
      dataIndex: 'gross_profit_cny',
      align: 'right',
      width: 86,
      render: (v: number) => (
        <strong className="wb-num-right" style={{ color: v < 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)', whiteSpace: 'nowrap' }}>
          {money.format(v)}
        </strong>
      ),
    },
    {
      title: '广告 / 退款',
      ...sorting.column('ad_fee_cny'),
      align: 'right',
      width: 114,
      render: (_, r) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          广¥{r.ad_fee_cny}
          {r.refund_cny > 0 ? ` / 退¥${r.refund_cny}` : ''}
        </span>
      ),
    },
    {
      title: '整改流转',
      width: 112,
      fixed: 'right',
      render: (_, r) =>
        r.dispatched_item_id ? (
          <Button
            size="small"
            type="link"
            style={{ padding: 0, whiteSpace: 'nowrap' }}
            disabled={updating}
            onClick={() => onFocusTask?.(r.dispatched_item_id!)}
          >
            待办 #{r.dispatched_item_id} ↗
          </Button>
        ) : (
          <Button
            size="small"
            type="link"
            style={{ padding: 0, whiteSpace: 'nowrap' }}
            disabled={updating}
            onClick={() => openDispatch([buildLossDraft(r)])}
          >
            {isSupPlus ? '派单整改' : '加入我的待办'}
          </Button>
        ),
    },
  ]

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <PageHeader
        title="已发货亏损订单归因"
        subtitle="昨日已发货亏损自动调价日更（AIBP00704）· 已发货亏损三桶分流与逐单拆因（F01）"
        freshness={meta?.data_freshness}
      />

      {/* Mixpanel 双视图切换 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <Segmented
          value={viewMode}
          onChange={(v) => handleViewChange(v as ShippedLossViewMode)}
          options={[
            { value: 'auto_reprice', label: '昨日自动调价日更（AIBP00704）' },
            { value: 'f01_orders', label: '已发货亏损三桶归因（F01）' },
          ]}
        />
        <span style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>
          {viewMode === 'auto_reprice'
            ? '每日 09:25–14:25 自动复算与竹亭提价至 3%，活动锁价 SKU 可直接转整改待办'
            : '按可见明细合并同一订单的盈亏。跨分桶或主管的订单，小计不能直接相加。'}
        </span>
      </div>

      {isFocusedHere && (
        <div className="wb-jump-banner">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: 1 }}>
            <Tag color="blue" style={{ margin: 0, fontWeight: 600 }}>
              正在定位
            </Tag>
            <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
              {focus.sourceTitle || focusKey || '亏损订单目标'}
            </strong>
            {focusKey && <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>关键词：{focusKey}</span>}
            {!updating && !isError && !focusMatched && (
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

      {viewMode === 'auto_reprice' ? (
        <ShippedAutoRepricePanel
          onTaskCreated={onTaskCreated}
          onFocusTask={onFocusTask}
          refreshTick={refreshTick}
          highlightKey={isAutoRepriceFocus ? focus?.highlight : undefined}
          focusSearch={isAutoRepriceFocus ? focus?.search : undefined}
          onFocusMatchChange={setAutoRepriceFocusFound}
        />
      ) : (
        <>
          <FilterBar options={meta?.filter_options} />

          <div className="wb-section-card">
            <Space direction="vertical" size={12} style={{ width: '100%' }}>
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  flexWrap: 'wrap',
                  gap: 8,
                  alignItems: 'center',
                }}
              >
                <SceneChips
                  loading={isLoading}
                  options={bucketOptions}
                  value={bucket}
                  onChange={(v) => {
                    setBucket(v)
                    setPage(1)
                    setSelectedKeys([])
                  }}
                />
                <Space size={8} wrap>
                  {updating && !isLoading && <PageSkeleton variant="refresh" label="正在更新亏损明细" />}
                  <Input
                    size="small"
                    allowClear
                    prefix={<SearchOutlined />}
                    placeholder="搜订单号 / SKU / 店铺"
                    style={{ width: 205 }}
                    value={searchInput}
                    onChange={(e) => {
                      setSearchInput(e.target.value)
                      setSelectedKeys([])
                    }}
                  />
                  {isSupPlus && (
                    <Button
                      size="small"
                      type="primary"
                      icon={<SendOutlined />}
                      disabled={updating || isError || selectedRows.length === 0}
                      onClick={() => openDispatch(selectedRows.map(buildLossDraft))}
                    >
                      批量发起止损 ({selectedRows.length})
                    </Button>
                  )}
                </Space>
              </div>

              {data && !isError && (
                <div className="wb-num" style={{ fontSize: 13 }}>
                  当前筛选 {data.total.toLocaleString('zh-CN')} 行明细 · 涉及 {data.summary.total_orders?.toLocaleString('zh-CN')} 笔订单
                  {' · '}订单净亏损 <strong>{money.format(data.summary.total_loss_cny ?? 0)}</strong>
                </div>
              )}

              {/* 两组排行均取筛选后、分页前的后端汇总。跨团队订单不能按总亏损计算主管占比。 */}
              {data && !isError && data.total > 0 && (
                <div className="wb-metric-split">
                  <MetricBars
                    title="亏损原因 · 明细行数前 5"
                    note="当前筛选下的全部明细"
                    color="var(--wb-cat-1)"
                    rows={(data.summary.top_drivers || []).slice(0, 5).map(({ driver, count }) => ({
                      key: driver,
                      label: driver || '未标注原因',
                      value: count,
                      formatted: `${count?.toLocaleString('zh-CN')} 行`,
                    }))}
                  />
                  {isSupPlus && data.supervisor_ranking?.length > 1 && (
                    <MetricBars
                      title="主管订单净亏损额 · 前 6"
                      note={canLockSupervisor ? '点击主管筛选全站数据' : undefined}
                      color="var(--wb-danger-fill)"
                      rows={data.supervisor_ranking.slice(0, 6).map((row) => ({
                        key: row.supervisor_name,
                        label: row.supervisor_name || '未归属',
                        value: row.loss_cny,
                        formatted: money.format(row.loss_cny),
                        detail: Number.isFinite(row.order_count) ? `${row.order_count.toLocaleString('zh-CN')} 单` : undefined,
                        onSelect: canLockSupervisor && row.supervisor_name && !updating
                          ? () => lockSupervisor(row.supervisor_name) : undefined,
                      }))}
                    />
                  )}
                </div>
              )}

              {isLoading && !data ? (
                <PageSkeleton variant="table" rows={10} label="正在加载亏损明细"
                  columns={columns.map(({ title, width, align }) => ({ title: typeof title === 'function' ? undefined : title, width, align }))}
                />
              ) : isError ? (
                <ErrorState error={error} onRetry={() => refetch()} />
              ) : items.length === 0 ? (
                <EmptyState
                  title="当前条件下暂无亏损订单"
                  hint="尝试切换亏损分桶、扩大时间窗或重置筛选条件。"
                  action={
                    <Button
                      size="small"
                      onClick={() => {
                        setBucket('all')
                        setSearchInput('')
                        setSearch('')
                        setPage(1)
                        setSelectedKeys([])
                        resetFilters()
                      }}
                    >
                      重置全部筛选
                    </Button>
                  }
                />
              ) : (
                <Table
                  className="wb-data-table"
                  size="small"
                  rowKey="id"
                  aria-busy={updating}
                  dataSource={items}
                  columns={columns}
                  onChange={sorting.onChange(() => { setPage(1); setSelectedKeys([]) })}
                  rowClassName={(r) => (matchFocus(r) ? 'wb-row-focused' : '')}
                  rowSelection={isSupPlus ? {
                    selectedRowKeys: selectedRows.map((row) => row.id),
                    onChange: setSelectedKeys,
                    getCheckboxProps: (row) => ({ disabled: updating || Boolean(row.dispatched_item_id) }),
                  } : undefined}
                  pagination={{
                    current: page,
                    pageSize: 15,
                    total: data?.total ?? items.length,
                    showSizeChanger: false,
                    showTotal: (t) => `共 ${t.toLocaleString('zh-CN')} 行明细`,
                    onChange: (p) => {
                      setPage(p)
                      setSelectedKeys([])
                    },
                  }}
                  scroll={{ x: 'max-content' }}
                />
              )}
            </Space>
          </div>
        </>
      )}

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="loss.shipped"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </Space>
  )
}

export default ShippedLossPage
