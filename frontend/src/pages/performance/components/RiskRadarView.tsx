import React, { useEffect, useRef } from 'react'
import { Card, Space, Spin } from 'antd'
import { formatWan } from '../../../api/client'
import { DualMarginTrendChart, HorizontalBarList } from '../../../components/MiniCharts'
import { ErrorState, PageSkeleton } from '../../../components/shared'
import type { OverviewResponse } from '../../../types/dashboard'
import type { DispatchDraft, PageKey } from '../../../types/navigation'
import { MarginDragCard } from './MarginDragCard'
import { OverviewKpiCards } from './OverviewKpiCards'
import { OverviewTablesSection } from './OverviewTablesSection'
import { RiskRadarSection } from './RiskRadarSection'

interface RiskRadarViewProps {
  overview?: OverviewResponse
  isLoading: boolean
  isFetching: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  isSupPlus: boolean
  isSelfScope: boolean
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  focusKey: string
  scrollToRadarNonce: number
  onNavigate: (page: PageKey) => void
  onLockSupervisor: (name: string) => void
  onDispatch: (targets: DispatchDraft[]) => void
}

export const RiskRadarView: React.FC<RiskRadarViewProps> = ({
  overview,
  isLoading,
  isFetching,
  isError,
  error,
  onRetry,
  isSupPlus,
  isSelfScope,
  canLockSupervisor,
  lockedSupervisor,
  focusKey,
  scrollToRadarNonce,
  onNavigate,
  onLockSupervisor,
  onDispatch,
}) => {
  const radarRef = useRef<HTMLDivElement | null>(null)
  const consumedScrollNonceRef = useRef<number>(0)

  useEffect(() => {
    if (!scrollToRadarNonce || !overview) return
    if (consumedScrollNonceRef.current === scrollToRadarNonce) return
    consumedScrollNonceRef.current = scrollToRadarNonce
    const timer = window.setTimeout(() => {
      radarRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 60)
    return () => window.clearTimeout(timer)
  }, [scrollToRadarNonce, overview])

  if (isLoading && !overview) {
    return <PageSkeleton variant="page" />
  }

  if (isError && !overview) {
    return <ErrorState error={error} onRetry={onRetry} />
  }

  const kpis = overview?.kpis
  const riskRadar = overview?.risk_radar || {
    risks: [],
    improvements: [],
    total_risk_count: 0,
    total_improvement_count: 0,
    rule_note: '',
  }

  return (
    <Spin spinning={isFetching}>
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        {kpis && <OverviewKpiCards kpis={kpis} riskRadar={riskRadar} onNavigate={onNavigate} />}

        {/* 毛利异动绝对 ¥ 拖累排行 Top 10 */}
        <MarginDragCard
          ranking={overview?.margin_drag_ranking}
          canLockSupervisor={canLockSupervisor}
          lockedSupervisor={lockedSupervisor}
          isSupPlus={isSupPlus}
          onLockSupervisor={onLockSupervisor}
          onDispatch={onDispatch}
        />

        {/* >2pp 自动异动雷达 */}
        <div ref={radarRef} style={{ scrollMarginTop: 72 }}>
          <RiskRadarSection riskRadar={riskRadar} isSupPlus={isSupPlus} onDispatch={onDispatch} />
        </div>

        {/* 双毛利走势 + 上架周期 & 大小货结构 */}
        <div className="wb-overview-split">
          <Card size="small" title="日发货营收、死库前/上线双毛利与营销费率走势">
            <DualMarginTrendChart data={overview?.daily_trend || []} />
          </Card>
          <Card size="small" title="上架周期分布 & 大小货结构（开发部门口径）">
            <HorizontalBarList
              items={(overview?.stock_age_buckets || []).map((b) => ({
                label: b.label,
                color: b.color,
                valueText: formatWan(b.stock_value_cny),
                metaText: `${b.sku_count} SKU · ${b.pct}%`,
                pct: b.pct,
              }))}
            />
            <div style={{ borderTop: '1px solid var(--wb-divider)', marginTop: 12, paddingTop: 10 }}>
              <HorizontalBarList
                items={(overview?.goods_tier_buckets || []).map((g) => ({
                  label: g.tier,
                  color: g.color,
                  valueText: formatWan(g.revenue_cny),
                  metaText: `死库前毛利 ${g.margin_pct}% · 货值 ${formatWan(g.stock_value_cny)}`,
                  pct: kpis?.revenue_cny ? (g.revenue_cny / kpis.revenue_cny) * 100 : 0,
                }))}
              />
            </div>
          </Card>
        </div>

        {/* 主管汇总 & 运营龙虎榜 */}
        <OverviewTablesSection
          isSupPlus={isSupPlus}
          isSelfScope={isSelfScope}
          canLockSupervisor={canLockSupervisor}
          lockedSupervisor={lockedSupervisor}
          supervisorSummary={overview?.supervisor_summary || []}
          teamLeaderboard={overview?.team_leaderboard || []}
          focusKey={focusKey}
          onLockSupervisor={onLockSupervisor}
        />
      </Space>
    </Spin>
  )
}
