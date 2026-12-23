import { useServerSort, byNumber, byText } from '../../../utils/tableSort'
import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { CloseCircleOutlined, ReloadOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Input, Select, Space, Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useShippedAutomation, useShippedAutomationItems } from '../../../api/hooks/useAutomation'
import { invalidateTasksQueries } from '../../../api/hooks/useTasks'
import {
  CopyText,
  DispatchModal,
  EmptyState,
  ErrorState,
  KpiCard,
  PageSkeleton,
  SceneChips,
  SourceBadge,
  StatusLight,
} from '../../../components/shared'
import { useAuth } from '../../../context/AuthContext'
import { useGlobalFilter } from '../../../context/GlobalFilterContext'
import type {
  ShippedAutomationDateOption,
  ShippedAutomationItem,
  ShippedAutomationItemKind,
  ShippedOwnerSummaryRow,
} from '../../../types/losses'
import type { DispatchDraft } from '../../../types/navigation'
import { formatBJ } from '../../../utils/format'
import { formatInt, formatSignedCny } from './lossesFormatters'

export interface ShippedAutoRepricePanelProps {
  onTaskCreated?: (itemIds: number[]) => void
  onFocusTask?: (taskId: number) => void
  refreshTick?: number
  highlightKey?: string
  focusSearch?: string
  onFocusMatchChange?: (found: boolean) => void
}

function normalizeDateOption(opt: ShippedAutomationDateOption): { value: string; label: string } {
  if (typeof opt === 'string') return { value: opt, label: opt }
  const extra: string[] = []
  if (opt.failed_manual_count != null) extra.push(`待人工 ${formatInt(opt.failed_manual_count)}`)
  else if (opt.total_combinations != null) extra.push(`扫描 ${formatInt(opt.total_combinations)}`)
  const base = opt.label || opt.ship_date
  return { value: opt.ship_date, label: extra.length ? `${base}（${extra.join(' · ')}）` : base }
}

function resolveRowKey(row: ShippedAutomationItem, fallbackDate: string): string {
  if (row.row_key) return row.row_key
  return `shipped_reprice:${row.ship_date || fallbackDate || 'latest'}:${row.shop_name || ''}:${row.sku || ''}`
}

function resolveRecalcNotLoss(
  wb?: Record<string, number | null | undefined> | null,
  evalCounts?: Record<string, number | null | undefined> | null,
): number | null {
  const direct = wb?.recalc_not_loss_count ?? wb?.no_reprice_needed_count
  if (direct != null) return direct
  if (!evalCounts) return null
  for (const [k, v] of Object.entries(evalCounts)) {
    if (v == null || !Number.isFinite(v)) continue
    const ks = k.toLowerCase()
    if (ks.includes('不亏') || ks.includes('无需调价') || ks === 'recalc_not_loss' || ks === 'not_loss') {
      return v
    }
  }
  return null
}

function renderOwnerProblem(r: ShippedOwnerSummaryRow): React.ReactNode {
  const text = r.problem_type || r.top_problem
  if (text) return <span className="wb-pill wb-pill-warn">{text}</span>
  if (Array.isArray(r.problem_types) && r.problem_types.length) return <span>{r.problem_types.join(' / ')}</span>
  if (r.problem_types && typeof r.problem_types === 'object') {
    const entries = Object.entries(r.problem_types)
    if (entries.length) {
      return (
        <Space size={4} wrap>
          {entries.slice(0, 2).map(([k, c]) => (
            <span key={k} className="wb-pill wb-pill-warn">{k} ({c})</span>
          ))}
        </Space>
      )
    }
  }
  return <span style={{ color: 'var(--wb-text-3)' }}>—</span>
}

export const ShippedAutoRepricePanel: React.FC<ShippedAutoRepricePanelProps> = ({
  onTaskCreated,
  onFocusTask,
  refreshTick = 0,
  highlightKey,
  focusSearch,
  onFocusMatchChange,
}) => {
  const { user } = useAuth()
  const { lockedSupervisor, filters } = useGlobalFilter()
  const queryClient = useQueryClient()
  const isOperator = user?.role === 'operator'

  const [selectedShipDate, setSelectedShipDate] = useState<string | undefined>(undefined)
  const [kind, setItemKind] = useState<ShippedAutomationItemKind>('failed')
  const [ownerFilter, setOwnerFilter] = useState('')
  const [problemType, setProblemType] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [search, setSearch] = useState('')
  const sorting = useServerSort()
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])

  const setKind = (next: ShippedAutomationItemKind) => {
    if (next === kind) return
    if (next !== 'failed' && ['problem_type', 'howto'].includes(sorting.field)) sorting.choose()
    setPage(1)
    setItemKind(next)
  }

  // 待办回跳 shipped_reprice:<ship_date>:<shop>:<sku> 自动切换日期并定位
  useEffect(() => {
    if (!highlightKey && !focusSearch) return
    if (highlightKey?.startsWith('shipped_reprice:')) {
      const parts = highlightKey.split(':')
      if (parts[1]) setSelectedShipDate(parts[1])
      setKind('failed')
      setOwnerFilter('')
      setProblemType('')
      const kw = focusSearch || parts[3] || parts[2] || ''
      setSearchInput(kw)
      setSearch(kw)
      setPage(1)
    } else if (focusSearch) {
      setSearchInput(focusSearch)
      setSearch(focusSearch)
      setPage(1)
    }
  }, [highlightKey, focusSearch])

  useEffect(() => {
    setPage(1)
    setSelectedKeys([])
  }, [selectedShipDate, kind, ownerFilter, problemType, search, lockedSupervisor, filters.supervisor])

  const summaryQuery = useShippedAutomation({ ship_date: selectedShipDate }, { refreshTick })
  const summaryPending = summaryQuery.isLoading || summaryQuery.isPlaceholderData
  const current = summaryPending || summaryQuery.isError ? null : summaryQuery.data?.current
  const activeShipDate = selectedShipDate || current?.ship_date || undefined

  const itemsQuery = useShippedAutomationItems(
    {
      ship_date: activeShipDate,
      kind,
      owner: ownerFilter || undefined,
      problem_type: problemType || undefined,
      search: search || undefined,
      page,
      page_size: pageSize,
      ...sorting.params,
    },
    { enabled: Boolean(activeShipDate) && !summaryQuery.isError, refreshTick },
  )

  const dateOptions = useMemo(
    () => (summaryQuery.data?.date_options || []).map(normalizeDateOption),
    [summaryQuery.data?.date_options],
  )
  const detailPending = itemsQuery.isLoading || itemsQuery.isPlaceholderData
  const detail = detailPending || itemsQuery.isError ? undefined : itemsQuery.data
  const dateMismatch = Boolean((current?.ship_date && current.ship_date !== activeShipDate) ||
    (detail?.ship_date && detail.ship_date !== activeShipDate))
  const searchDirty = searchInput.trim() !== search
  const refreshing = (summaryQuery.isFetching && !summaryPending) || (itemsQuery.isFetching && !detailPending)
  const updating = !current || !activeShipDate || !detail || dateMismatch || refreshing || searchDirty
  const items = detail?.items || []
  const problemOptions = detail?.problem_type_options || []
  const wb = current?.workbook_summary || null
  const ownerSummary = current?.owner_summary || []

  const recalcNotLoss = resolveRecalcNotLoss(wb, current?.eval_counts)
  const autoRaised = wb?.auto_raised_count ?? null
  const alreadyGe3 = wb?.already_ge3_count ?? null
  const succeededTotal =
    wb?.succeeded_total_count ??
    (autoRaised != null || alreadyGe3 != null ? (autoRaised ?? 0) + (alreadyGe3 ?? 0) : null)
  const exemptCount = wb?.exempt_loss_count ?? null
  const failedManualCount = wb?.failed_manual_count ?? null
  const dedupUnshipped = wb?.dedup_unshipped_count ?? null
  const counts = detail?.counts || {}
  const manualStatus = failedManualCount == null ? 'gray' : failedManualCount > 0 ? 'red' : 'green'

  const kindOptions = useMemo(
    () => [
      { key: 'failed', label: '需人工改价(活动锁价等)', count: counts.failed ?? failedManualCount ?? undefined },
      { key: 'auto_ok', label: '已自动达标3%(免操作)', count: counts.auto_ok ?? succeededTotal ?? undefined },
      { key: 'exempt', label: '规则免涨留档', count: counts.exempt ?? exemptCount ?? undefined },
    ],
    [counts.auto_ok, counts.exempt, counts.failed, exemptCount, failedManualCount, succeededTotal],
  )

  useEffect(() => {
    if (!onFocusMatchChange) return
    if (!highlightKey && !focusSearch) return onFocusMatchChange(true)
    if (updating) return
    const q = (focusSearch || '').trim().toLowerCase()
    const matched = items.some((it) => {
      const rk = resolveRowKey(it, activeShipDate || '')
      return (highlightKey && rk === highlightKey) || (q && (it.sku.toLowerCase().includes(q) || it.shop_name.toLowerCase().includes(q)))
    })
    onFocusMatchChange(matched)
  }, [activeShipDate, focusSearch, highlightKey, items, updating, onFocusMatchChange])

  const selectedRows = useMemo(() => {
    const keySet = new Set(selectedKeys.map(String))
    return items.filter((it) => keySet.has(resolveRowKey(it, activeShipDate || '')) && !it.dispatched_item_id)
  }, [activeShipDate, items, selectedKeys])

  const openDispatch = useCallback((rows: ShippedAutomationItem[]) => {
    if (updating || kind !== 'failed' || !rows.length || rows.some(r => r.dispatched_item_id)) return
    const d = activeShipDate || ''
    const drafts: DispatchDraft[] = rows.map((row) => {
      const rk = resolveRowKey(row, d)
      const lossVal = row.recalc_profit_cny ?? row.orig_profit_cny
      return {
        assignee_name: isOperator ? user?.display_name || row.owner_name : row.owner_name || row.supervisor_name || '',
        title: `已发货亏损人工改价：${row.sku}（${row.shop_name}）`,
        source_category: 'reprice_failed',
        shop_name: row.shop_name,
        sku: row.sku,
        country: row.country || row.site || '',
        platform: row.platform || '',
        ref_key: rk,
        data_page: 'loss.shipped',
        highlight_key: rk,
        baseline_metric_label: '重算毛利 / 订单数',
        baseline_metric_value: `${formatSignedCny(lossVal)} / ${formatInt(row.order_cnt)} 单`,
        note: [
          d ? `发货日 ${d}` : '',
          row.problem_type ? `问题：${row.problem_type}` : '',
          row.reason_detail ? `详情：${row.reason_detail}` : '',
          row.howto ? `处理建议：${row.howto}` : '',
        ].filter(Boolean).join('；'),
        extra: {
          row_key: rk, ship_date: d, shop_name: row.shop_name, sku: row.sku,
          fulfillment: row.fulfillment, order_cnt: row.order_cnt,
          orig_profit_cny: row.orig_profit_cny, recalc_profit_cny: row.recalc_profit_cny,
          problem_type: row.problem_type, howto: row.howto,
        },
      }
    })
    setDispatchTargets(drafts)
    setDispatchOpen(true)
  }, [activeShipDate, isOperator, kind, updating, user?.display_name])

  const handleDispatchDone = (itemIds: number[]) => {
    setSelectedKeys([])
    queryClient.invalidateQueries({ queryKey: ['automation', 'shipped-automation-items'] })
    queryClient.invalidateQueries({ queryKey: ['automation', 'shipped-automation'] })
    invalidateTasksQueries(queryClient)
    onTaskCreated?.(itemIds)
  }

  const ownerColumns: ColumnsType<ShippedOwnerSummaryRow> = [
    {
      title: '负责人',
      sorter: byText(r => r.owner_name),
      dataIndex: 'owner_name',
      key: 'owner_name',
      width: 138,
      render: (name: string, r) => {
        const active = ownerFilter === name
        return (
          <div style={{ whiteSpace: 'nowrap' }}>
            <Button
              size="small"
              type={active ? 'primary' : 'link'}
              style={{ padding: active ? '0 8px' : 0, height: 22, fontWeight: 600 }}
              onClick={() => {
                setOwnerFilter(active ? '' : name)
                setKind('failed')
              }}
            >
              {name || '未匹配'}
            </Button>
            {r.owner_match === 'unmatched' && (
              <Tag color="warning" style={{ marginLeft: 4, fontSize: 10, lineHeight: '16px' }}>待补别名</Tag>
            )}
            {r.supervisor_name && (
              <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>主管：{r.supervisor_name}</div>
            )}
          </div>
        )
      },
    },
    {
      title: '集团',
      sorter: byText(r => r.group),
      dataIndex: 'group',
      key: 'group',
      width: 86,
      render: (g?: string) => <span style={{ whiteSpace: 'nowrap', color: 'var(--wb-text-2)' }}>{g || '—'}</span>,
    },
    {
      title: '需人工改价 SKU',
      sorter: byNumber(r => r.sku_count ?? r.failed_count ?? r.manual_count ?? r.combo_count),
      key: 'sku_count',
      align: 'right',
      width: 118,
      render: (_, r) => {
        const cnt = r.sku_count ?? r.failed_count ?? r.manual_count ?? r.combo_count ?? 0
        return (
          <span className="wb-num-right" style={{ fontWeight: 700, color: cnt > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            {formatInt(cnt)}
          </span>
        )
      },
    },
    {
      title: '涉及亏损单数',
      sorter: byNumber(r => r.order_cnt ?? r.order_count ?? r.total_orders),
      key: 'order_cnt',
      align: 'right',
      width: 102,
      render: (_, r) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {formatInt(r.order_cnt ?? r.order_count ?? r.total_orders)}
        </span>
      ),
    },
    {
      title: '重算亏损合计(¥)',
      sorter: byNumber(r => r.recalc_loss_cny ?? r.recalc_profit_cny ?? r.loss_cny ?? r.est_loss_cny ?? r.orig_profit_cny),
      key: 'recalc_loss_cny',
      align: 'right',
      width: 126,
      render: (_, r) => {
        const val = r.recalc_loss_cny ?? r.recalc_profit_cny ?? r.loss_cny ?? r.est_loss_cny ?? r.orig_profit_cny
        return (
          <span className="wb-num-right" style={{ fontWeight: 600, color: (val ?? 0) < 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            {formatSignedCny(val)}
          </span>
        )
      },
    },
    {
      title: '主要问题类型',
      sorter: byText(r => r.problem_type || r.top_problem),
      key: 'problem_type',
      width: 210,
      render: (_, r) => renderOwnerProblem(r),
    },
  ]

  const itemColumns: ColumnsType<ShippedAutomationItem> = useMemo(() => {
    const base: ColumnsType<ShippedAutomationItem> = [
      {
        title: '店铺 / SKU',
        key: 'sku',
        width: 204,
        render: (_, r) => (
          <div style={{ minWidth: 0, maxWidth: 188 }}>
            <div className="wb-num" style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}><CopyText text={r.sku} /></div>
            <div style={{ fontSize: 11, color: 'var(--wb-text-2)', display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
              <CopyText text={r.shop_name} />
              {r.fulfillment && <span className="wb-pill wb-pill-neutral">{r.fulfillment}</span>}
            </div>
          </div>
        ),
      },
      {
        title: '负责人',
        dataIndex: 'owner_name',
        key: 'owner_name',
        width: 112,
        render: (name: string, r) => (
          <div style={{ whiteSpace: 'nowrap' }}>
            <div style={{ fontWeight: 500 }}>
              {name || '未匹配'}
              {r.owner_match === 'unmatched' && (
                <Tag color="warning" style={{ marginLeft: 4, fontSize: 10, lineHeight: '16px' }}>待补别名</Tag>
              )}
            </div>
            {r.supervisor_name && <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>主管：{r.supervisor_name}</div>}
          </div>
        ),
      },
      {
        title: '订单 / 件数',
        key: 'order_cnt',
        align: 'right',
        width: 96,
        render: (_, r) => (
          <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
            {formatInt(r.order_cnt)} 单 / {formatInt(r.qty)} 件
          </span>
        ),
      },
      {
        title: '营收(¥)',
        dataIndex: 'revenue_cny',
        key: 'revenue_cny',
        align: 'right',
        width: 88,
        render: (v?: number | null) => <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatSignedCny(v)}</span>,
      },
      {
        title: '原一次毛利',
        dataIndex: 'orig_profit_cny',
        key: 'orig_profit_cny',
        align: 'right',
        width: 90,
        render: (v?: number | null) => (
          <span className="wb-num-right" style={{ color: (v ?? 0) < 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            {formatSignedCny(v)}
          </span>
        ),
      },
      {
        title: '重算一毛',
        dataIndex: 'recalc_profit_cny',
        key: 'recalc_profit_cny',
        align: 'right',
        width: 90,
        render: (v?: number | null) => (
          <span className="wb-num-right" style={{ fontWeight: 600, color: (v ?? 0) < 0 ? 'var(--wb-danger-fg)' : (v ?? 0) > 0 ? 'var(--wb-success-fg)' : 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            {formatSignedCny(v)}
          </span>
        ),
      },
    ]

    if (kind === 'failed') {
      base.push(
        {
          title: '问题类型与详情',
          key: 'problem_type',
          width: 210,
          render: (_, r) => (
            <div style={{ maxWidth: 202 }}>
              <span className="wb-pill wb-pill-bad">{r.problem_type || '待人工核查'}</span>
              {r.reason_detail && (
                <Tooltip title={r.reason_detail}>
                  <div style={{ fontSize: 11, color: 'var(--wb-text-2)', marginTop: 2, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {r.reason_detail}
                  </div>
                </Tooltip>
              )}
            </div>
          ),
        },
        {
          title: '处理建议',
          dataIndex: 'howto',
          key: 'howto',
          width: 185,
          ellipsis: true,
          render: (v?: string) => (v ? <Tooltip title={v}><span style={{ color: 'var(--wb-text-2)', fontSize: 12 }}>{v}</span></Tooltip> : '—'),
        },
        {
          title: '整改流转',
          dataIndex: 'dispatched_item_id',
          key: 'dispatched_item_id',
          width: 112,
          render: (id: number | null | undefined, r) =>
            id ? (
              <Button size="small" type="link" disabled={updating} style={{ padding: 0, height: 'auto', fontWeight: 600, whiteSpace: 'nowrap' }} onClick={() => onFocusTask?.(id)}>
                已在流转 #{id}
              </Button>
            ) : (
              <Button size="small" type="link" disabled={updating} style={{ padding: 0, height: 'auto', whiteSpace: 'nowrap' }} onClick={() => openDispatch([r])}>
                {isOperator ? '加入我的待办' : '派单整改'}
              </Button>
            ),
        },
      )
    } else if (kind === 'auto_ok') {
      base.push({
        title: '自动处置与策略编号',
        key: 'auto_result',
        width: 260,
        render: (_, r) => (
          <div>
            <Space size={4} wrap>
              <span className="wb-pill wb-pill-good">{r.action_result || r.problem_type || '已达标 ≥3%'}</span>
              {r.howto && <span className="wb-pill wb-pill-neutral">策略 {r.howto}</span>}
            </Space>
            {r.reason_detail && <div style={{ fontSize: 11, color: 'var(--wb-text-2)', marginTop: 2 }}>{r.reason_detail}</div>}
          </div>
        ),
      })
    } else {
      base.push({
        title: '免涨依据与留档说明',
        key: 'exempt_reason',
        width: 260,
        render: (_, r) => (
          <div>
            <span className="wb-pill wb-pill-neutral">{r.exempt_reason || r.problem_type || '规则免涨'}</span>
            {r.reason_detail && <div style={{ fontSize: 11, color: 'var(--wb-text-2)', marginTop: 2 }}>{r.reason_detail}</div>}
          </div>
        ),
      })
    }
    return base
  }, [isOperator, kind, onFocusTask, openDispatch, updating])

  const isRowFocused = (r: ShippedAutomationItem) => {
    const rk = resolveRowKey(r, activeShipDate || '')
    if (highlightKey && rk === highlightKey) return true
    const low = (focusSearch || '').trim().toLowerCase()
    return Boolean(low && (r.sku.toLowerCase() === low || r.shop_name.toLowerCase().includes(low)))
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="wb-surface-card" style={{ padding: '10px 14px', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
        <Space size={8} wrap>
          <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-text)' }}>发货日：</span>
          {dateOptions.length > 0 ? (
            <Select size="small" value={activeShipDate} onChange={setSelectedShipDate} style={{ minWidth: 196 }} aria-label="选择已发货亏损日更日期" options={dateOptions} />
          ) : (
            <span className="wb-num" style={{ fontSize: 12.5, color: 'var(--wb-text-2)' }}>{activeShipDate || '最新发货日'}</span>
          )}
          {current && summaryQuery.data?.source && <SourceBadge source={summaryQuery.data.source} compact />}
          {current?.completed_at && (
            <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>完成于 {formatBJ(current.completed_at, 'short')}</span>
          )}
          {lockedSupervisor && <span className="wb-pill wb-pill-primary">已锁定主管：{lockedSupervisor}</span>}
          {refreshing && <PageSkeleton variant="refresh" label="正在更新调价日更" />}
        </Space>
        <Button
          size="small"
          icon={<ReloadOutlined />}
          disabled={summaryQuery.isFetching || itemsQuery.isFetching}
          onClick={() => {
            summaryQuery.refetch()
            if (activeShipDate) itemsQuery.refetch()
          }}
        >
          刷新日更
        </Button>
      </div>

      {summaryPending ? (
        <PageSkeleton variant="page" />
      ) : summaryQuery.isError ? (
        <ErrorState error={summaryQuery.error} onRetry={() => summaryQuery.refetch()} title="已发货亏损自动调价日更加载失败" />
      ) : dateMismatch ? (
        <ErrorState error="发货日与所选日期不一致，为避免误派单已暂停显示。" onRetry={() => { summaryQuery.refetch(); itemsQuery.refetch() }} />
      ) : !current ? (
        <EmptyState
          title="昨日已发货亏损自动调价日更数据未就绪"
          hint={summaryQuery.data?.source?.message || '尚未检测到 AIBP00704 已发货亏损自动调价日更回执（每日 09:25–14:25 自动补跑）。'}
        />
      ) : (
        <>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(196px, 1fr))', gap: 12 }}>
            <KpiCard
              title="扫描组合"
              meta="当日整份回执"
              value={formatInt(current.total_combinations)}
              status="blue"
              sub={<span>发货日 {current.ship_date}{dedupUnshipped != null ? ` · 去重未发 ${formatInt(dedupUnshipped)}` : ''}</span>}
            />
            <KpiCard
              title="重算不亏"
              meta="无需调价"
              value={formatInt(recalcNotLoss)}
              status="gray"
              sub={<span>按最新成本与汇率重算已不亏损</span>}
            />
            <KpiCard
              title="自动达标 3%"
              meta="看明细"
              value={formatInt(succeededTotal)}
              status="green"
              onClick={() => setKind('auto_ok')}
              sub={<span>竹亭提价 {formatInt(autoRaised)} · 已≥3%放行 {formatInt(alreadyGe3)}</span>}
            />
            <KpiCard
              title="规则免涨留档"
              meta="看明细"
              value={formatInt(exemptCount)}
              status="gray"
              onClick={() => setKind('exempt')}
              sub={<span>清仓淘汰 + 60 天新店新品</span>}
            />
            <KpiCard
              title="待人工改价"
              meta="看明细"
              value={formatInt(failedManualCount)}
              status={manualStatus}
              onClick={() => setKind('failed')}
              sub={
                <StatusLight
                  status={manualStatus}
                  text={failedManualCount == null ? '暂无人工改价统计' : failedManualCount > 0 ? '红线告警 · 需人工介入' : '当日已全部自动闭环'}
                  compact
                />
              }
            />
          </div>

          {!isOperator && ownerSummary.length > 0 && (
            <div className="wb-surface-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
                <div>
                  <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>按负责人汇总 · 需人工改价排行</span>
                  <span style={{ fontSize: 12, color: 'var(--wb-text-3)', marginLeft: 8 }}>点击负责人快速筛选下方明细表</span>
                </div>
                {ownerFilter && (
                  <Button size="small" type="link" icon={<CloseCircleOutlined />} style={{ padding: 0, height: 'auto' }} onClick={() => setOwnerFilter('')}>
                    清除负责人筛选（{ownerFilter}）
                  </Button>
                )}
              </div>
              <Table<ShippedOwnerSummaryRow>
                className="wb-data-table"
                rowKey={(r) => `${r.group || ''}-${r.owner_name}-${r.problem_type || r.top_problem || 'all'}`}
                size="small"
                dataSource={ownerSummary}
                columns={ownerColumns}
                scroll={{ x: 'max-content' }}
                pagination={ownerSummary.length > 10 ? { pageSize: 10, showSizeChanger: false } : false}
              />
            </div>
          )}

          <div className="wb-surface-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <SceneChips loading={detailPending} options={kindOptions} value={kind} onChange={(k) => setKind(k as ShippedAutomationItemKind)} />
              {kind === 'failed' && (
                <Button size="small" type="primary" icon={<SendOutlined />} disabled={updating || selectedRows.length === 0} onClick={() => openDispatch(selectedRows)}>
                  {isOperator ? '加入我的待办' : '批量派单整改'}{selectedRows.length > 0 ? `（${selectedRows.length}）` : ''}
                </Button>
              )}
            </div>

            <div style={{ color: 'var(--wb-text-2)', fontSize: 12 }}>
              上方指标统计整份回执。分类数量按你的可见范围统计，主管、负责人和搜索条件会进一步筛选明细。
            </div>
            <Space size={8} wrap>
              {ownerFilter && (
                <Tag closable color="purple" style={{ margin: 0 }} onClose={() => setOwnerFilter('')}>负责人：{ownerFilter}</Tag>
              )}
              {problemOptions.length > 0 && (
                <Select
                  size="small"
                  allowClear
                  showSearch
                  placeholder="全部问题类型"
                  value={problemType || undefined}
                  onChange={(v) => setProblemType(v || '')}
                  style={{ width: 200 }}
                  options={problemOptions.map((p) => ({ value: p, label: p }))}
                />
              )}
              <Input
                size="small"
                allowClear
                prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
                placeholder="搜 SKU / 店铺 / 负责人 / 原因"
                value={searchInput}
                onChange={(e) => {
                  setSearchInput(e.target.value)
                  setSelectedKeys([])
                  if (!e.target.value) setSearch('')
                }}
                onPressEnter={() => setSearch(searchInput.trim())}
                style={{ width: 220 }}
              />
              <Button size="small" onClick={() => setSearch(searchInput.trim())}>查询</Button>
              {searchDirty && <span style={{ color: 'var(--wb-text-2)' }}>按回车或点击查询后可派单</span>}
              {(ownerFilter || problemType || search) && (
                <Button
                  size="small"
                  icon={<ReloadOutlined />}
                  onClick={() => {
                    setOwnerFilter('')
                    setProblemType('')
                    setSearchInput('')
                    setSearch('')
                  }}
                >
                  重置
                </Button>
              )}
            </Space>

            {detailPending ? (
              <PageSkeleton variant="table" label="正在加载调价明细" rows={10}
                columns={itemColumns.map(({ title, width, align }) => ({ title: typeof title === 'function' ? undefined : title, width, align }))}
              />
            ) : itemsQuery.isError ? (
              <ErrorState error={itemsQuery.error} onRetry={() => itemsQuery.refetch()} title="自动调价日更明细加载失败" />
            ) : items.length === 0 ? (
              <EmptyState title="当前分类下暂无自动调价明细" hint="可切换上方分类胶囊、发货日期或清空搜索条件后重试。" />
            ) : (
              <Table<ShippedAutomationItem>
                className="wb-data-table"
                rowKey={(r) => resolveRowKey(r, activeShipDate || '')}
                size="small"
                aria-busy={refreshing}
                dataSource={items}
                columns={sorting.columns(itemColumns, ['dispatched_item_id', 'auto_result', 'exempt_reason'])}
                onChange={sorting.onChange(() => { setPage(1); setSelectedKeys([]) })}
                scroll={{ x: 'max-content' }}
                rowClassName={(r) => (isRowFocused(r) ? 'wb-row-focused' : '')}
                rowSelection={
                  kind === 'failed'
                    ? {
                        selectedRowKeys: selectedRows.map(row => resolveRowKey(row, activeShipDate || '')),
                        onChange: (keys) => setSelectedKeys(keys),
                        getCheckboxProps: (r) => ({
                          disabled: updating || Boolean(r.dispatched_item_id),
                          title: r.dispatched_item_id ? `已在流转 #${r.dispatched_item_id}` : undefined,
                        }),
                      }
                    : undefined
                }
                pagination={{
                  current: page,
                  pageSize,
                  total: itemsQuery.data?.total ?? 0,
                  showSizeChanger: true,
                  pageSizeOptions: [10, 20, 50, 100],
                  showTotal: (t) => `共 ${t} 条店铺×SKU 记录`,
                  onChange: (p, ps) => {
                    setSelectedKeys([])
                    setPage(p)
                    setPageSize(ps)
                  },
                }}
              />
            )}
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
    </div>
  )
}
