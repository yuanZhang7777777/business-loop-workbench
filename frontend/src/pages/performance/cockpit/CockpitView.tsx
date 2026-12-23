import React, { useMemo } from 'react'
import type {
  CockpitFocus,
  CockpitGranularity,
  CockpitInsights,
  CockpitLayout,
  CockpitQueryParams,
  CockpitSummary,
} from '../../../types/cockpit'
import type { DispatchDraft, PageKey } from '../../../types/navigation'
import { CockpitToolbar } from './CockpitToolbar'
import { OverviewVisuals } from './OverviewVisuals'
import { OrderShipBoards } from './OrderShipBoards'
import { TrendRankBoard } from './TrendRankBoard'
import { CockpitLowerBoards } from './lower/LowerBoards'

interface CockpitViewProps {
  params: CockpitQueryParams
  activePlatform: string
  onPlatformChange: (platform: string) => void
  granularity: CockpitGranularity
  onGranularityChange: (g: CockpitGranularity) => void
  selectedDate?: string
  onDateChange: (date: string) => void
  selectedOperator: string
  onOperatorChange: (op: string) => void
  hideOperator: boolean
  summary?: CockpitSummary
  summaryLoading: boolean
  summaryFetching: boolean
  summaryError: boolean
  summaryErrorObj: unknown
  onRetrySummary: () => void
  insights?: CockpitInsights
  insightsLoading: boolean
  insightsFetching: boolean
  insightsError: boolean
  insightsErrorObj: unknown
  onRetryInsights: () => void
  canDispatch: boolean
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  cockpitFocus: CockpitFocus | null
  focusNonce?: number
  onFocusResolved: (found: boolean) => void
  onNavigate: (page: PageKey, params?: Record<string, string>) => void
  onLockSupervisor: (name: string) => void
  onDispatch: (drafts: DispatchDraft[]) => void
  onFocusTask?: (taskId: number) => void
}

export const CockpitView: React.FC<CockpitViewProps> = ({
  params,
  activePlatform,
  onPlatformChange,
  granularity,
  onGranularityChange,
  selectedDate,
  onDateChange,
  selectedOperator,
  onOperatorChange,
  hideOperator,
  summary,
  summaryLoading,
  summaryFetching,
  summaryError,
  summaryErrorObj,
  onRetrySummary,
  insights,
  insightsLoading,
  insightsFetching,
  insightsError,
  insightsErrorObj,
  onRetryInsights,
  canDispatch,
  canLockSupervisor,
  lockedSupervisor,
  cockpitFocus,
  focusNonce,
  onFocusResolved,
  onNavigate,
  onLockSupervisor,
  onDispatch,
  onFocusTask,
}) => {
  const effectiveLayout: CockpitLayout = useMemo(() => {
    if (summary?.meta.layout) return summary.meta.layout
    const isPersonal = hideOperator || Boolean(selectedOperator)
    return {
      columns: isPersonal ? 3 : 4,
      org_column_visible: !isPersonal,
      is_personal: isPersonal,
      scope_label: selectedOperator ? `个人视图：${selectedOperator}` : '',
      focus_operator: selectedOperator || null,
    }
  }, [summary?.meta.layout, hideOperator, selectedOperator])

  const shopLossFocus = cockpitFocus?.kind === 'shop_loss' ? cockpitFocus : null
  const lowerFocus =
    cockpitFocus && cockpitFocus.kind !== 'shop_loss' ? cockpitFocus : null

  return (
    <div className="wb-cockpit-root">
      {/* 视图 A 内吸顶快捷工具条 */}
      <CockpitToolbar
        platformOptions={summary?.meta.platform_options}
        activePlatform={activePlatform}
        onPlatformChange={onPlatformChange}
        granularity={granularity}
        onGranularityChange={onGranularityChange}
        dateOptions={summary?.meta.date_options}
        selectedDate={selectedDate}
        latestDate={summary?.meta.biz_date_latest}
        onDateChange={onDateChange}
        operatorOptions={summary?.meta.operator_options}
        selectedOperator={selectedOperator}
        onOperatorChange={onOperatorChange}
        hideOperator={hideOperator}
        periodLabel={summary?.period.label}
        layout={summary?.meta.layout}
        isFetching={summaryFetching || insightsFetching}
        summaryLoading={summaryLoading}
        summaryError={summaryError}
      />

      <OverviewVisuals
        insights={insights}
        isLoading={insightsLoading}
        isFetching={insightsFetching}
        isError={insightsError}
        error={insightsErrorObj}
        onRetry={onRetryInsights}
        onNavigate={onNavigate}
      />

      {/* 板块 1 订单数据 & 板块 2 发货数据 */}
      <OrderShipBoards
        summary={summary}
        isLoading={summaryLoading}
        isFetching={summaryFetching}
        isError={summaryError}
        error={summaryErrorObj}
        onRetry={onRetrySummary}
      />

      {/* 板块 3 近 7 天双轴趋势图 + 四列/三列多维榜单 */}
      <TrendRankBoard
        insights={insights}
        layout={effectiveLayout}
        granularity={granularity}
        isLoading={insightsLoading}
        isFetching={insightsFetching}
        isError={insightsError}
        error={insightsErrorObj}
        onRetry={onRetryInsights}
        canDispatch={canDispatch}
        canLockSupervisor={canLockSupervisor}
        lockedSupervisor={lockedSupervisor}
        shopLossFocus={shopLossFocus}
        focusNonce={focusNonce}
        onShopLossFocusResolved={onFocusResolved}
        onNavigate={onNavigate}
        onLockSupervisor={onLockSupervisor}
        onSelectOperator={(op) => onOperatorChange(op)}
        onDispatch={onDispatch}
        onFocusTask={onFocusTask}
      />

      {/* 板块 4–6 下层容器（由 M4-FE-B 实现，按 §5.20 契约挂载） */}
      <CockpitLowerBoards
        params={params}
        layout={effectiveLayout}
        canDispatch={canDispatch}
        focus={lowerFocus}
        focusNonce={focusNonce}
        onDispatch={onDispatch}
        onFocusResolved={onFocusResolved}
      />
    </div>
  )
}
