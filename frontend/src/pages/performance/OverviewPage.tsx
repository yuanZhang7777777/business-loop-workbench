import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { CloseCircleOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Segmented, Space, Tag, Tooltip } from 'antd'
import { useCockpitInsights, useCockpitSummary } from '../../api/hooks/useCockpit'
import { invalidateDashboardQueries, useDashboardOverview } from '../../api/hooks/useDashboard'
import { invalidateTasksQueries } from '../../api/hooks/useTasks'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { DispatchModal, FilterBar, PageHeader } from '../../components/shared'
import type { FilterBarProps } from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { CockpitGranularity, CockpitMeta, CockpitQueryParams } from '../../types/cockpit'
import type { DispatchDraft } from '../../types/navigation'
import { formatBJ } from '../../utils/format'
import { useShopDrill } from './cockpit/useShopDrill'
import { CockpitView } from './cockpit/CockpitView'
import {
  getCockpitFocusLabel,
  loadStoredOverviewView,
  parseCockpitFocus,
  saveStoredOverviewView,
  type OverviewViewMode,
} from './cockpit/cockpitFocus'
import { OverviewAlertBanner } from './components/OverviewAlertBanner'
import { RiskRadarView } from './components/RiskRadarView'
import './cockpit/cockpit.css'

const COCKPIT_HIDE_FIELDS: NonNullable<FilterBarProps['hideFields']> = [
  'days',
  'platform',
  'warehouse_type',
  'age_bucket',
  'accrual_only',
]

interface PreFocusSnapshot {
  view: OverviewViewMode
  date: string | undefined
  granularity: CockpitGranularity
  operator: string
}

const WAREHOUSE_STALE_HOURS = 30

function renderCockpitDataModeBadge(meta: CockpitMeta | undefined): React.ReactNode {
  if (!meta) return undefined
  if (meta.data_mode === 'synthetic') {
    return <span className="wb-synthetic-tag">演示数据 · 非真实业绩</span>
  }
  if (meta.data_mode !== 'warehouse') return <span className="wb-synthetic-tag">数据来源待核实</span>

  const info = meta.data_freshness
  const importedAt = info?.warehouse_imported_at
  const age = importedAt ? (Date.now() - Date.parse(importedAt)) / 3_600_000 : NaN
  const warning = !Number.isFinite(age) ? '入库时间待核实'
    : age > WAREHOUSE_STALE_HOURS ? `距入库已过 ${Math.round(age)} 小时`
    : !info.ready ? '关键数据源延迟'
    : info.noncritical_issue_count ? `${info.noncritical_issue_count} 项辅助数据源异常` : ''
  return (
    <Tooltip title={
      <div>
        <div>工作台按批次导入 Hermes 数仓数据，业务系统的变更会在后续同步后体现。</div>
        <div>工作台入库时间 {importedAt ? formatBJ(importedAt, 'datetime') : '待核实'}</div>
        <div>上游最近更新 {info?.latest_sync_at ? formatBJ(info.latest_sync_at, 'datetime') : '待核实'}</div>
        {!!info?.noncritical_issue_count && <div>辅助数据源存在异常，管理员可在后台查看同步详情。</div>}
      </div>
    }>
      <span tabIndex={0} className={`wb-warehouse-tag${warning ? ' is-stale' : ''}`}>
        <span className="wb-warehouse-dot" aria-hidden="true" />
        <span>数仓同步数据{warning && ` · ${warning}`}</span>
      </span>
    </Tooltip>
  )
}

export const OverviewPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  onFreshnessUpdate,
}) => {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const {
    navigate,
    getQueryParams,
    filters,
    setFilters,
    lockedSupervisor,
    supervisorLockedBySelf,
    lockSupervisor,
    focus,
    clearFocus,
  } = useGlobalFilter()

  const [viewMode, setViewMode] = useState<OverviewViewMode>(() => loadStoredOverviewView())
  // App 按身份和页面重新挂载，历史状态只恢复当前身份从店铺返回的那一页。
  const state = window.history.state
  const saved = state?.wbFilterOwner === `${user?.id}.${user?.role}` ? state.wbCockpit : undefined
  const [selectedDate, setSelectedDate] = useState<string | undefined>(saved?.date)
  const [granularity, setGranularity] = useState<CockpitGranularity>(saved?.granularity || 'day')
  const [selectedOperator, setSelectedOperator] = useState<string>(saved?.operator || '')
  const [scrollToRadarNonce, setScrollToRadarNonce] = useState<number>(0)

  const [dateOutOfRange, setDateOutOfRange] = useState<boolean>(false)
  const [cockpitFocusResult, setCockpitFocusResult] = useState<{
    nonce: number
    found: boolean
  } | null>(null)
  const savedBeforeFocusRef = useRef<PreFocusSnapshot | null>(null)

  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])
  const [dispatchOpen, setDispatchOpen] = useState<boolean>(false)

  const isSupPlus = Boolean(user?.can_dispatch)
  const isCockpitPersonalRole = user?.role === 'operator' || user?.data_scope?.level === 'self'
  const canLockSupervisor = Boolean(user && user.role !== 'operator' && !supervisorLockedBySelf)

  const isFocusedHere = focus?.page === 'perf.overview'
  const cockpitFocus = useMemo(
    () => (isFocusedHere ? parseCockpitFocus(focus?.highlight) : null),
    [isFocusedHere, focus?.highlight],
  )
  const radarFocusKey = isFocusedHere && !cockpitFocus ? focus.highlight || focus.search || '' : ''

  // 共用 overview 缓存（顶栏预警横幅 + 视图 B 风险雷达）
  const overviewQuery = useDashboardOverview()
  const overview = overviewQuery.data

  // 视图 A 接口（仅在视图 A 激活时请求）
  const cockpitParams: CockpitQueryParams = useMemo(
    () => ({
      date: selectedDate,
      granularity,
      operator: selectedOperator || undefined,
    }),
    [selectedDate, granularity, selectedOperator],
  )
  const summaryQuery = useCockpitSummary(cockpitParams, { enabled: viewMode === 'cockpit' })
  const insightsQuery = useCockpitInsights(cockpitParams, { enabled: viewMode === 'cockpit' })

  const openShop = useShopDrill(insightsQuery.data?.period, selectedOperator, insightsQuery.isPlaceholderData)

  const activeFreshness =
    viewMode === 'cockpit'
      ? summaryQuery.data?.meta.data_freshness ?? overview?.data_freshness
      : overview?.data_freshness ?? summaryQuery.data?.meta.data_freshness

  useEffect(() => {
    if (activeFreshness) {
      onFreshnessUpdate?.(activeFreshness)
    }
  }, [activeFreshness, onFreshnessUpdate])

  // 处理定位回跳（§2.3.1 ④）
  useEffect(() => {
    if (!isFocusedHere || !focus) return
    if (!savedBeforeFocusRef.current) {
      savedBeforeFocusRef.current = {
        view: viewMode,
        date: selectedDate,
        granularity,
        operator: selectedOperator,
      }
    }
    setDateOutOfRange(false)

    if (cockpitFocus) {
      setViewMode('cockpit')
      setGranularity('day')
      setSelectedOperator('')
      const opts = summaryQuery.data?.meta.date_options
      if (opts && opts.length > 0) {
        if (opts.includes(cockpitFocus.date)) {
          setSelectedDate(cockpitFocus.date)
          setDateOutOfRange(false)
        } else {
          setSelectedDate(undefined)
          setDateOutOfRange(true)
        }
      } else {
        setSelectedDate(cockpitFocus.date)
      }
    } else {
      setViewMode('radar')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isFocusedHere, focus?.nonce])

  // 当 date_options 晚于定位到达时，补做日期范围校验
  const dateOptions = summaryQuery.data?.meta.date_options
  useEffect(() => {
    if (!cockpitFocus || !dateOptions || dateOptions.length === 0) return
    if (dateOptions.includes(cockpitFocus.date)) {
      setDateOutOfRange(false)
    } else {
      setDateOutOfRange(true)
      setSelectedDate((cur) => (cur === cockpitFocus.date ? undefined : cur))
    }
  }, [cockpitFocus, dateOptions])

  // 非占位 summary 到达后，校验页内销售员与业务日是否仍在有效可选项内（避免清除定位恢复时被误清，也防孤儿值）
  useEffect(() => {
    if (viewMode !== 'cockpit' || isFocusedHere) return
    if (!summaryQuery.data || summaryQuery.isPlaceholderData || summaryQuery.isFetching) return
    const opOpts = summaryQuery.data.meta.operator_options || []
    if (selectedOperator && !opOpts.some((o) => o.name === selectedOperator)) {
      setSelectedOperator('')
    }
    const dOpts = summaryQuery.data.meta.date_options || []
    if (selectedDate && dOpts.length > 0 && !dOpts.includes(selectedDate)) {
      setSelectedDate(undefined)
    }
  }, [
    viewMode,
    isFocusedHere,
    summaryQuery.data,
    summaryQuery.isPlaceholderData,
    summaryQuery.isFetching,
    selectedOperator,
    selectedDate,
  ])

  // 若定位在外部被清除，恢复进入定位前的视图与页内筛选
  useEffect(() => {
    if (!isFocusedHere && savedBeforeFocusRef.current) {
      const prev = savedBeforeFocusRef.current
      savedBeforeFocusRef.current = null
      setViewMode(prev.view)
      setSelectedDate(prev.date)
      setGranularity(prev.granularity)
      setSelectedOperator(prev.operator)
      setDateOutOfRange(false)
      setCockpitFocusResult(null)
    }
  }, [isFocusedHere])

  const handleClearFocus = useCallback(() => {
    const prev = savedBeforeFocusRef.current
    savedBeforeFocusRef.current = null
    clearFocus()
    if (prev) {
      setViewMode(prev.view)
      setSelectedDate(prev.date)
      setGranularity(prev.granularity)
      setSelectedOperator(prev.operator)
    }
    setDateOutOfRange(false)
    setCockpitFocusResult(null)
  }, [clearFocus])

  const handleViewChange = useCallback((next: OverviewViewMode) => {
    setViewMode(next)
    saveStoredOverviewView(next)
  }, [])

  const handleGoRadar = useCallback(() => {
    setViewMode('radar')
    saveStoredOverviewView('radar')
    setScrollToRadarNonce((n) => n + 1)
  }, [])

  const currentFocusNonce = focus?.nonce
  const handleFocusResolved = useCallback(
    (found: boolean) => {
      if (currentFocusNonce === undefined) return
      setCockpitFocusResult({ nonce: currentFocusNonce, found })
    },
    [currentFocusNonce],
  )

  const openDispatch = useCallback((targets: DispatchDraft[]) => {
    if (!targets.length) return
    const cockpit = viewMode === 'cockpit'
    const scope = getQueryParams({ operator: cockpit ? selectedOperator : undefined })
    if (cockpit) {
      delete scope.warehouse_type
      delete scope.age_bucket
      delete scope.accrual_only
    }
    setDispatchTargets(targets.map(t => t.source_category === 'risk_alert'
      ? { ...t, extra: { date: overview?.risk_radar.biz_date, ...t.extra, filters: scope } } : t))
    setDispatchOpen(true)
  }, [viewMode, getQueryParams, selectedOperator, overview?.risk_radar.biz_date])

  const handleDispatchDone = useCallback(
    (itemIds: number[]) => {
      invalidateDashboardQueries(queryClient)
      invalidateTasksQueries(queryClient)
      onTaskCreated?.(itemIds)
    },
    [queryClient, onTaskCreated],
  )

  const filterBarOptions = useMemo(() => {
    if (overview?.filter_options) return overview.filter_options
    const meta = summaryQuery.data?.meta
    if (!meta) return undefined
    const supervisors = Array.from(
      new Set((meta.operator_options || []).map((o) => o.supervisor_name).filter(Boolean)),
    )
    return {
      supervisors,
      platforms: meta.platform_options,
    }
  }, [overview?.filter_options, summaryQuery.data?.meta])

  const radarFocusMatched =
    !radarFocusKey ||
    (overview?.supervisor_summary || []).some((s) =>
      s.supervisor_name.toLowerCase().includes(radarFocusKey.toLowerCase()),
    ) ||
    (overview?.team_leaderboard || []).some((l) =>
      `${l.operator_name} ${l.supervisor_name}`.toLowerCase().includes(radarFocusKey.toLowerCase()),
    )

  const isRadarSelfScope = overview?.data_scope?.level === 'self'

  const showNotFoundTag = cockpitFocus
    ? Boolean(
        focus &&
          !dateOutOfRange &&
          cockpitFocusResult?.nonce === focus.nonce &&
          !cockpitFocusResult.found,
      )
    : Boolean(overview && !overviewQuery.isError && !overviewQuery.isFetching && !radarFocusMatched)

  return (
    <div className="wb-cockpit-root">
      <PageHeader
        title="经营总览与风险雷达"
        freshness={activeFreshness}
        extra={
          viewMode === 'cockpit' ? (
            renderCockpitDataModeBadge(summaryQuery.data?.meta)
          ) : (
            <span style={{ fontSize: 12, color: 'var(--wb-text-3)' }} className="wb-num">
              口径：
              <strong style={{ color: 'var(--wb-text-2)' }}>{overview?.slice_label || '近7天'}</strong> · 业务日{' '}
              {overview?.biz_date || '-'}
            </span>
          )
        }
      />

      {/* 定位模式提示横幅（支持视图 A cockpit:* 与视图 B 存量定位） */}
      {isFocusedHere && focus && (
        <div className="wb-jump-banner">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: 1 }}>
            <Tag color="blue" style={{ margin: 0, fontWeight: 600 }}>
              正在定位
            </Tag>
            <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
              {focus.sourceTitle || (cockpitFocus ? getCockpitFocusLabel(cockpitFocus) : radarFocusKey) || '待办目标'}
            </strong>
            {cockpitFocus ? (
              <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }} className="wb-num">
                {getCockpitFocusLabel(cockpitFocus)}
              </span>
            ) : (
              radarFocusKey && (
                <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>关键词：{radarFocusKey}</span>
              )
            )}
            {dateOutOfRange && (
              <Tag color="gold" style={{ margin: 0 }}>
                目标日期已超出可选范围
              </Tag>
            )}
            {showNotFoundTag && (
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

      {/* 顶部常驻红线预警横幅（两视图共用，失败绝不阻塞视图 A） */}
      <OverviewAlertBanner
        overview={overview}
        isLoading={overviewQuery.isLoading}
        isError={overviewQuery.isError}
        onRetry={() => overviewQuery.refetch()}
        onGoRadar={handleGoRadar}
        onGoPalletHealth={() => navigate('pallet.health')}
      />

      {/* 双视图分段切换 */}
      <div className="wb-view-switch-row">
        <Segmented
          value={viewMode}
          onChange={(val) => handleViewChange(val as OverviewViewMode)}
          options={[
            { value: 'cockpit', label: '综合数据看板' },
            { value: 'radar', label: '风险雷达与毛利拖累' },
          ]}
        />
        <span style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>
          {viewMode === 'cockpit'
            ? '订单按下单日统计，发货按发货日统计'
            : '查看毛利拖累、异常店铺和团队表现'}
        </span>
      </div>

      {/* 统一全局筛选条（视图 A 隐藏时间窗/平台/仓库类型/品龄/12.2 计提；视图 B 全量展示） */}
      <FilterBar
        options={filterBarOptions}
        hideFields={viewMode === 'cockpit' ? COCKPIT_HIDE_FIELDS : undefined}
      />

      {viewMode === 'cockpit' ? (
        <CockpitView
          params={cockpitParams}
          activePlatform={filters.platform}
          onPlatformChange={(platform) => setFilters({ platform })}
          granularity={granularity}
          onGranularityChange={setGranularity}
          selectedDate={selectedDate}
          onDateChange={(d) => {
            setDateOutOfRange(false)
            setSelectedDate(d)
          }}
          selectedOperator={selectedOperator}
          onOperatorChange={setSelectedOperator}
          hideOperator={isCockpitPersonalRole}
          summary={summaryQuery.data}
          summaryLoading={summaryQuery.isLoading}
          summaryFetching={summaryQuery.isFetching}
          summaryError={summaryQuery.isError}
          summaryErrorObj={summaryQuery.error}
          onRetrySummary={() => summaryQuery.refetch()}
          insights={insightsQuery.data}
          insightsLoading={insightsQuery.isLoading}
          insightsFetching={insightsQuery.isFetching}
          insightsError={insightsQuery.isError}
          insightsErrorObj={insightsQuery.error}
          onRetryInsights={() => insightsQuery.refetch()}
          canDispatch={isSupPlus}
          canLockSupervisor={canLockSupervisor}
          lockedSupervisor={lockedSupervisor}
          cockpitFocus={cockpitFocus}
          focusNonce={focus?.nonce}
          onFocusResolved={handleFocusResolved}
          onNavigate={(page, params) => {
            if (page === 'perf.shops' && params?.q) openShop(params.q)
            else navigate(page, params)
          }}
          onLockSupervisor={lockSupervisor}
          onDispatch={openDispatch}
          onFocusTask={onFocusTask}
        />
      ) : (
        <RiskRadarView
          overview={overview}
          isLoading={overviewQuery.isLoading}
          isFetching={overviewQuery.isFetching}
          isError={overviewQuery.isError}
          error={overviewQuery.error}
          onRetry={() => overviewQuery.refetch()}
          isSupPlus={isSupPlus}
          isSelfScope={isRadarSelfScope}
          canLockSupervisor={canLockSupervisor}
          lockedSupervisor={lockedSupervisor}
          focusKey={radarFocusKey}
          scrollToRadarNonce={scrollToRadarNonce}
          onNavigate={navigate}
          onLockSupervisor={lockSupervisor}
          onDispatch={openDispatch}
        />
      )}

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="perf.overview"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </div>
  )
}

export default OverviewPage
