import React, { useEffect, useMemo, useState } from 'react'
import { CloseOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Input, Select, Space, Spin } from 'antd'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { useUnshippedAutomation } from '../../api/hooks/useAutomation'
import {
  DispatchModal,
  EmptyState,
  ErrorState,
  PageHeader,
  PageSkeleton,
  StatusLight,
} from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { DispatchDraft } from '../../types/navigation'
import type { UnshippedExceptionOwnerRow, UnshippedVoidShopRow } from '../../types/losses'
import { AutoReceiptCollapse } from './components/AutoReceiptCollapse'
import { ExceptionOwnersTable } from './components/ExceptionOwnersTable'
import { FourRoutesStrip } from './components/FourRoutesStrip'
import { UnshippedOrderDrawer } from './components/UnshippedOrderDrawer'
import type { UnshippedOrderDrawerTarget } from './components/UnshippedOrderDrawer'
import { VoidShopsTable } from './components/VoidShopsTable'
import { formatInt, formatSignedCny } from './components/lossesFormatters'

export const UnshippedAutomationPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  refreshTick = 0,
}) => {
  const { user } = useAuth()
  const { lockedSupervisor, focus, clearFocus } = useGlobalFilter()
  const queryClient = useQueryClient()

  const [selectedRunDay, setSelectedRunDay] = useState<string | undefined>(undefined)
  const [selectedShift, setSelectedShift] = useState<string | undefined>(undefined)
  const [searchText, setSearchText] = useState('')

  const [drawerOpen, setDrawerOpen] = useState(false)
  const [drawerTarget, setDrawerTarget] = useState<UnshippedOrderDrawerTarget | null>(null)

  const [dispatchOpen, setDispatchOpen] = useState(false)
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])

  const isOperator = user?.role === 'operator'
  const canDispatchVoid = Boolean(user && user.role !== 'operator')
  const pageFocus = focus && focus.page === 'loss.unshipped' ? focus : null

  // 从待办跳入时自动切换班次并带入搜索词
  useEffect(() => {
    if (!pageFocus) return
    if (pageFocus.runDay) setSelectedRunDay(pageFocus.runDay)
    if (pageFocus.shift) setSelectedShift(pageFocus.shift)
    if (pageFocus.search) setSearchText(pageFocus.search)
  }, [pageFocus?.nonce])

  const { data, isLoading, isFetching, isError, error, refetch } = useUnshippedAutomation(
    { run_day: selectedRunDay, shift: selectedShift },
    refreshTick,
  )

  const current = data?.current || null
  const shiftOptions = (data?.shift_options || []).slice(0, 14)

  const activeShiftValue = useMemo(() => {
    if (selectedRunDay && selectedShift) return `${selectedRunDay}|${selectedShift}`
    if (current) return `${current.run_day}|${current.shift_key}`
    if (shiftOptions.length > 0) return `${shiftOptions[0].run_day}|${shiftOptions[0].shift_key}`
    return undefined
  }, [current, selectedRunDay, selectedShift, shiftOptions])

  const handleShiftSelect = (val: string) => {
    const [day, shift] = val.split('|')
    setSelectedRunDay(day || undefined)
    setSelectedShift(shift || undefined)
  }

  const normalizedQuery = searchText.trim().toLowerCase()

  const filteredVoidShops = useMemo(() => {
    const list = current?.void_shops || []
    if (!normalizedQuery) return list
    return list.filter(
      (r) =>
        r.shop_name.toLowerCase().includes(normalizedQuery) ||
        r.owner_name.toLowerCase().includes(normalizedQuery) ||
        r.decider_name.toLowerCase().includes(normalizedQuery) ||
        r.group.toLowerCase().includes(normalizedQuery),
    )
  }, [current?.void_shops, normalizedQuery])

  const filteredExceptionOwners = useMemo(() => {
    const list = current?.exception_owners || []
    if (!normalizedQuery) return list
    return list.filter(
      (r) =>
        r.owner_name.toLowerCase().includes(normalizedQuery) ||
        r.problem_type.toLowerCase().includes(normalizedQuery) ||
        r.group.toLowerCase().includes(normalizedQuery),
    )
  }, [current?.exception_owners, normalizedQuery])

  const focusFound = useMemo(() => {
    if (!pageFocus || !current) return true
    const hl = pageFocus.highlight || ''
    const q = (pageFocus.search || '').trim().toLowerCase()
    const inVoid = (current.void_shops || []).some(
      (r) => (hl && r.row_key === hl) || (q && r.shop_name.toLowerCase().includes(q)),
    )
    const inExc = (current.exception_owners || []).some(
      (r) =>
        (hl && r.row_key === hl) ||
        (q && (r.owner_name.toLowerCase().includes(q) || r.problem_type.toLowerCase().includes(q))),
    )
    return inVoid || inExc
  }, [current, pageFocus])

  const handleViewVoidOrders = (row: UnshippedVoidShopRow) => {
    setDrawerTarget({
      kind: 'void',
      title: `重亏待作废明细 · ${row.shop_name}`,
      subtitle: `${row.group} · 店铺负责人：${row.owner_name || '未匹配'} · 待决策 ${row.pending_orders} 单 · 合计预估亏损 ${formatSignedCny(row.est_loss_cny)}`,
      shop: row.shop_name,
    })
    setDrawerOpen(true)
  }

  const handleViewExceptionOrders = (row: UnshippedExceptionOwnerRow) => {
    setDrawerTarget({
      kind: 'exception',
      title: `异常人工跟进明细 · ${row.owner_name}`,
      subtitle: `${row.group} · ${row.problem_type} · 待处理 ${row.pending_orders} 单`,
      owner: row.owner_name,
      problem_type: row.problem_type,
      howto: row.howto,
    })
    setDrawerOpen(true)
  }

  const handleDispatchVoidRows = (rows: UnshippedVoidShopRow[]) => {
    const runDay = current?.run_day || ''
    const shiftKey = current?.shift_key || ''
    const shiftLabel = current?.shift_label || shiftKey
    const drafts: DispatchDraft[] = rows.map((r) => ({
      assignee_name: r.decider_name || r.owner_name || user?.display_name || '',
      title: `未发货重亏待确认作废：${r.shop_name} (${r.pending_orders}单)`,
      source_category: 'unshipped_loss',
      shop_name: r.shop_name,
      ref_key: r.row_key,
      data_page: 'loss.unshipped',
      highlight_key: r.row_key,
      baseline_metric_label: '重亏待作废单数 / 预估亏损',
      baseline_metric_value: `${r.pending_orders} 单 / ${formatSignedCny(r.est_loss_cny)}`,
      note: `班次 ${runDay} ${shiftLabel}；店铺负责人：${r.owner_name || '未匹配'}（可在派单弹窗改派给店铺负责人）；禁发 ${r.blocked_orders} / 直发 ${r.direct_orders} / 海外仓 ${r.overseas_orders}；${r.guidance || '请核实亏损订单并在 ERP 标作废'}`,
      extra: {
        run_day: runDay,
        shift: shiftKey,
        shift_key: shiftKey,
        kind: 'void',
        shop_name: r.shop_name,
        owner_name: r.owner_name,
        decider_name: r.decider_name,
        pending_orders: r.pending_orders,
        est_loss_cny: r.est_loss_cny,
      },
    }))
    setDispatchTargets(drafts)
    setDispatchOpen(true)
  }

  const handleDispatchExceptionRows = (rows: UnshippedExceptionOwnerRow[]) => {
    const runDay = current?.run_day || ''
    const shiftKey = current?.shift_key || ''
    const shiftLabel = current?.shift_label || shiftKey
    const drafts: DispatchDraft[] = rows.map((r) => ({
      assignee_name: isOperator ? user?.display_name || r.owner_name : r.owner_name || '',
      title: `未发货异常跟进：${r.owner_name} · ${r.problem_type} (${r.pending_orders}单)`,
      source_category: 'unshipped_loss',
      ref_key: r.row_key,
      data_page: 'loss.unshipped',
      highlight_key: r.row_key,
      baseline_metric_label: '异常待处理单数',
      baseline_metric_value: `${r.pending_orders} 单`,
      note: `班次 ${runDay} ${shiftLabel}；问题类型：${r.problem_type}；怎么处理：${r.howto || '见 02 表订单明细'}`,
      extra: {
        run_day: runDay,
        shift: shiftKey,
        shift_key: shiftKey,
        kind: 'exception',
        owner_name: r.owner_name,
        problem_type: r.problem_type,
        pending_orders: r.pending_orders,
      },
    }))
    setDispatchTargets(drafts)
    setDispatchOpen(true)
  }

  const handleDispatchDone = (itemIds: number[]) => {
    queryClient.invalidateQueries({ queryKey: ['losses', 'unshipped-automation'] })
    onTaskCreated?.(itemIds)
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <PageHeader
        title="未发货亏损与缺货自动化"
        subtitle="AIBP00704 每日两班 4 路分流战报 · 重亏待作废与异常人工跟进闭环"
        sources={data?.source ? [data.source] : undefined}
        extra={
          <Space size={8} wrap>
            {shiftOptions.length > 0 && (
              <Select
                size="small"
                value={activeShiftValue}
                onChange={handleShiftSelect}
                style={{ minWidth: 230 }}
                aria-label="选择班次"
                options={shiftOptions.map((opt) => ({
                  value: `${opt.run_day}|${opt.shift_key}`,
                  label: `${opt.run_day} ${opt.shift_label}（${formatInt(opt.total_orders)} 单）`,
                }))}
              />
            )}
            {current && (
              <StatusLight
                status={current.applied ? 'green' : 'amber'}
                text={current.applied ? '本班已自动执行' : '试跑预览'}
                compact
              />
            )}
            <Button
              size="small"
              icon={<ReloadOutlined />}
              loading={isFetching && !isLoading}
              onClick={() => refetch()}
            >
              刷新
            </Button>
          </Space>
        }
      />

      {pageFocus && (
        <div
          style={{
            background: 'var(--wb-primary-bg)',
            border: '1px solid var(--wb-primary-border)',
            borderLeft: '3px solid var(--wb-primary)',
            borderRadius: 'var(--wb-radius-lg)',
            padding: '8px 12px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: 8,
            fontSize: 12,
          }}
        >
          <span style={{ color: 'var(--wb-text-2)' }}>
            <strong style={{ color: 'var(--wb-primary)' }}>
              正在定位：{pageFocus.sourceTitle || pageFocus.search || pageFocus.highlight || '未发货异常项'}
            </strong>
            {pageFocus.runDay && (
              <span className="wb-num" style={{ marginLeft: 8 }}>
                班次日期 {pageFocus.runDay}
              </span>
            )}
            {!isLoading && !focusFound && (
              <span style={{ marginLeft: 10, color: 'var(--wb-warning-fg)', fontWeight: 500 }}>
                目标已不在当前数据中（可能已处理）
              </span>
            )}
          </span>
          <Button
            size="small"
            icon={<CloseOutlined />}
            onClick={() => {
              setSearchText('')
              clearFocus()
            }}
          >
            清除定位
          </Button>
        </div>
      )}

      {/* 局部检索与主管锁定提示栏 */}
      <div
        className="wb-surface-card"
        style={{
          padding: '10px 14px',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <Space size={8} wrap>
          <Input
            size="small"
            allowClear
            prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
            placeholder="快筛店铺 / 负责人 / 主管 / 问题类型"
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            style={{ width: 250 }}
          />
          {lockedSupervisor && (
            <span style={{ fontSize: 12, color: 'var(--wb-primary)', fontWeight: 500 }}>
              已按全局锁定主管「{lockedSupervisor}」自动过滤
            </span>
          )}
        </Space>
        <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
          同一天午间/晚班重复出现项自动按「日期 + 店铺 / 通知对象×问题类型」去重
        </span>
      </div>

      {isLoading ? (
        <PageSkeleton variant="page" />
      ) : isError ? (
        <ErrorState error={error} onRetry={() => refetch()} title="未发货自动化数据加载失败" />
      ) : !current ? (
        <EmptyState
          title="未发货亏损与缺货自动化数据未就绪"
          hint={
            data?.source?.message ||
            '尚未检测到最新 AIBP00704 班次交付包（预计每日 14:00 午间班 / 17:00 晚班产出）。'
          }
        />
      ) : (
        <Spin spinning={isFetching} tip="切换班次中...">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {/* ① 本班 4 路分流战果条 */}
            <FourRoutesStrip routes={current.routes || []} totalOrders={current.total_orders || 0} />

            {/* ② 重亏待主管确认作废表（01 表按店铺集中度） */}
            <VoidShopsTable
              rows={filteredVoidShops}
              canDispatch={canDispatchVoid}
              highlightKey={pageFocus?.highlight}
              focusSearch={pageFocus?.search}
              onViewOrders={handleViewVoidOrders}
              onDispatchRows={handleDispatchVoidRows}
              onFocusTask={onFocusTask}
            />

            {/* ③ 异常需人工跟进表（02 表按负责人汇总） */}
            <ExceptionOwnersTable
              rows={filteredExceptionOwners}
              isOperator={isOperator}
              currentUserId={user?.id}
              currentUserName={user?.display_name}
              highlightKey={pageFocus?.highlight}
              focusSearch={pageFocus?.search}
              onViewOrders={handleViewExceptionOrders}
              onDispatchRows={handleDispatchExceptionRows}
              onFocusTask={onFocusTask}
            />

            {/* ④ 本班自动执行回执（03 表，默认折叠按需加载） */}
            <AutoReceiptCollapse
              runDay={current.run_day}
              shift={current.shift_key}
              refreshTick={refreshTick}
            />
          </div>
        </Spin>
      )}

      <UnshippedOrderDrawer
        open={drawerOpen}
        runDay={current?.run_day}
        shift={current?.shift_key}
        target={drawerTarget}
        refreshTick={refreshTick}
        onClose={() => setDrawerOpen(false)}
      />

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="loss.unshipped"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </div>
  )
}

export default UnshippedAutomationPage
