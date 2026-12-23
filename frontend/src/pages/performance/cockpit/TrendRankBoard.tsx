import React from 'react'
import { Spin } from 'antd'
import { EmptyState, ErrorState, PageSkeleton } from '../../../components/shared'
import type {
  CockpitFocus,
  CockpitGranularity,
  CockpitInsights,
  CockpitLayout,
} from '../../../types/cockpit'
import type { DispatchDraft, PageKey } from '../../../types/navigation'
import { RankColumns } from './RankColumns'

interface TrendRankBoardProps {
  insights?: CockpitInsights
  layout: CockpitLayout
  granularity: CockpitGranularity
  isLoading: boolean
  isFetching: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  canDispatch: boolean
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  shopLossFocus: CockpitFocus | null
  focusNonce?: number
  onShopLossFocusResolved: (found: boolean) => void
  onNavigate: (page: PageKey, params?: Record<string, string>) => void
  onLockSupervisor: (name: string) => void
  onSelectOperator: (name: string) => void
  onDispatch: (drafts: DispatchDraft[]) => void
  onFocusTask?: (taskId: number) => void
}

export const TrendRankBoard: React.FC<TrendRankBoardProps> = ({
  insights,
  layout,
  granularity,
  isLoading,
  isFetching,
  isError,
  error,
  onRetry,
  canDispatch,
  canLockSupervisor,
  lockedSupervisor,
  shopLossFocus,
  focusNonce,
  onShopLossFocusResolved,
  onNavigate,
  onLockSupervisor,
  onSelectOperator,
  onDispatch,
  onFocusTask,
}) => {
  if (isLoading && !insights) {
    return <PageSkeleton variant="page" />
  }

  if (isError && !insights) {
    return <ErrorState title="多维榜单加载失败" error={error} onRetry={onRetry} />
  }

  if (!insights) {
    return (
      <EmptyState
        title="暂无榜单数据"
        hint="请尝试切换业务日或放宽筛选条件。"
      />
    )
  }

  const colCount = insights.org !== null && layout.columns !== 3 ? 4 : 3

  return (
    <Spin spinning={isFetching}>
      <section className="wb-board-card wb-rank-board" aria-label="多维榜单">
        <div className="wb-board-header">
          <div className="wb-board-title-group">
            <h2 className="wb-board-title">多维榜单</h2>
            <span className="wb-basis-tag">发货日口径 · F01</span>
          </div>
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>
            榜单统计期 {insights.period.label} · {colCount} 列视图
          </span>
        </div>

        <div className="wb-board-body">
          <RankColumns
            insights={insights}
            layout={layout}
            granularity={granularity}
            canDispatch={canDispatch}
            canLockSupervisor={canLockSupervisor}
            lockedSupervisor={lockedSupervisor}
            shopLossFocus={shopLossFocus}
            focusNonce={focusNonce}
            insightsFetching={isFetching}
            onShopLossFocusResolved={onShopLossFocusResolved}
            onNavigate={onNavigate}
            onLockSupervisor={onLockSupervisor}
            onSelectOperator={onSelectOperator}
            onDispatch={onDispatch}
            onFocusTask={onFocusTask}
          />
        </div>
      </section>
    </Spin>
  )
}
