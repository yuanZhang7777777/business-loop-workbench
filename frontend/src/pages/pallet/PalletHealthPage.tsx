import React, { useEffect, useMemo, useState } from 'react'
import { CloseOutlined, ReloadOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Space, Spin } from 'antd'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { usePalletHealth } from '../../api/hooks/usePallet'
import {
  DispatchModal,
  EmptyState,
  ErrorState,
  FilterBar,
  HealthStackBar,
  PageHeader,
  PageSkeleton,
} from '../../components/shared'
import type { FilterBarOptions } from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { DispatchDraft } from '../../types/navigation'
import type { PalletOperatorHealthRow, PalletTeamHealthRow, PreWarningSkuRow } from '../../types/pallet'
import { COUNTRY_CN } from '../../utils/format'
import { HealthOverviewStrip } from './components/HealthOverviewStrip'
import { PreWarningPriority } from './components/PreWarningPriority'
import { PreWarningTopTable } from './components/PreWarningTopTable'
import { ProvisionRulePopover } from './components/ProvisionRulePopover'
import { TeamTrafficLightTable } from './components/TeamTrafficLightTable'
import { formatCnyExact, formatPct } from './components/palletFormatters'

const HEALTH_BUCKET_SCENE_MAP: Record<string, string> = {
  provision: 'prov_accrued',
  slow_warning: 'prov_pre_warning',
  new_le60: 'health_new_le60',
  healthy: 'health_healthy',
}

export const PalletHealthPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  onFreshnessUpdate,
  refreshTick = 0,
}) => {
  const { user } = useAuth()
  const {
    navigate,
    lockedSupervisor,
    supervisorLockedBySelf,
    lockSupervisor,
    focus,
    clearFocus,
  } = useGlobalFilter()
  const queryClient = useQueryClient()

  const { data, isLoading, isFetching, isError, error, refetch } = usePalletHealth({
    preTop: 20,
    refreshTick,
  })

  const [knownSupervisors, setKnownSupervisors] = useState<string[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])

  const isOperator = user?.role === 'operator'
  const pageFocus = focus && focus.page === 'pallet.health' ? focus : null

  useEffect(() => {
    if (data?.data_freshness && onFreshnessUpdate) {
      onFreshnessUpdate(data.data_freshness)
    }
  }, [data?.data_freshness, onFreshnessUpdate])

  useEffect(() => {
    const incoming =
      data?.filter_options?.supervisors?.length
        ? data.filter_options.supervisors
        : (data?.teams || []).map((t) => t.supervisor_name).filter(Boolean)
    if (incoming.length > 0) {
      setKnownSupervisors((prev) => {
        const merged = Array.from(new Set([...prev, ...incoming]))
        return merged.length === prev.length ? prev : merged
      })
    }
  }, [data?.filter_options?.supervisors, data?.teams])

  const filterOptions: FilterBarOptions = useMemo(
    () => ({
      supervisors: knownSupervisors,
      departments: data?.filter_options?.departments,
      platforms: data?.filter_options?.platforms,
      countries: data?.filter_options?.countries,
      goods_tiers: data?.filter_options?.goods_tiers,
      warehouse_types: data?.filter_options?.warehouse_types,
    }),
    [knownSupervisors, data?.filter_options],
  )

  const focusFound = useMemo(() => {
    if (!pageFocus || !data) return true
    const hl = pageFocus.highlight || ''
    const q = (pageFocus.search || '').trim().toLowerCase()
    const inTeams = (data.teams || []).some(
      (t) => (hl && t.supervisor_name === hl) || (q && t.supervisor_name.toLowerCase().includes(q)),
    )
    const inPre = (data.pre_warning_top || []).some(
      (r) =>
        (hl &&
          (`pallet_prov:${r.sku}:${r.country}` === hl ||
            `pallet_pre:${r.sku}:${r.country}` === hl ||
            `${r.sku}:${r.country}` === hl ||
            r.sku === hl)) ||
        (q && r.sku.toLowerCase() === q),
    )
    // 一线运营账号权限内不展示团队表（teams=[]），团队级跳转不做缺失误报
    if (isOperator && !inPre && (data.teams || []).length === 0) {
      return true
    }
    return inTeams || inPre
  }, [pageFocus, data, isOperator])

  const handleSegmentClick = (bucketKey: string) => {
    const scene = HEALTH_BUCKET_SCENE_MAP[bucketKey] || 'all'
    navigate('pallet.skus', { scene })
  }

  const handleDispatchTeam = (team: PalletTeamHealthRow) => {
    const bizDate = data?.biz_date || ''
    const draft: DispatchDraft = {
      assignee_name: team.supervisor_name,
      title: `月度计提滞后督办：${team.supervisor_name}团队（月度计提 ${formatCnyExact(team.prov_amount_cny)}）`,
      source_category: 'pallet_accrual',
      ref_key: `pallet_team:${bizDate}:${team.supervisor_name}`,
      data_page: 'pallet.health',
      highlight_key: team.supervisor_name,
      baseline_metric_label: '团队月度计提金额',
      baseline_metric_value: `${formatCnyExact(team.prov_amount_cny)}（月度计提/收入 ${formatPct(team.prov_to_revenue_pct)}）`,
      note: `月度计提 ${formatCnyExact(team.prov_amount_cny, 2)}（${team.prov_sku_count} 款），月度计提/近30天收入 ${formatPct(team.prov_to_revenue_pct)}，月度计提/海外在库 ${formatPct(team.prov_to_stock_pct)}，30天准计提预估 ${formatCnyExact(team.pre_warning_amount_cny, 2)}，请督促团队推进滞销清理与动销提升。`,
      extra: {
        biz_date: bizDate,
        supervisor_name: team.supervisor_name,
        prov_amount_cny: team.prov_amount_cny,
        prov_to_revenue_pct: team.prov_to_revenue_pct,
        prov_to_stock_pct: team.prov_to_stock_pct,
      },
    }
    setDispatchTargets([draft])
    setDispatchOpen(true)
  }

  const handleDispatchOperator = (team: PalletTeamHealthRow, op: PalletOperatorHealthRow) => {
    const bizDate = data?.biz_date || ''
    const draft: DispatchDraft = {
      assignee_name: op.operator_name,
      title: `月度计提督办：${op.operator_name}（月度计提 ${formatCnyExact(op.prov_amount_cny)}）`,
      source_category: 'pallet_accrual',
      ref_key: `pallet_op:${bizDate}:${op.operator_name}`,
      data_page: 'pallet.skus',
      highlight_key: op.operator_name,
      baseline_metric_label: '个人月度计提金额',
      baseline_metric_value: formatCnyExact(op.prov_amount_cny),
      note: `所属主管：${team.supervisor_name}；月度计提 ${formatCnyExact(op.prov_amount_cny, 2)}（${op.prov_sku_count} 款），30天准计提预估 ${formatCnyExact(op.pre_warning_amount_cny, 2)}，请优先制定清仓与提销计划。`,
      extra: {
        biz_date: bizDate,
        supervisor_name: team.supervisor_name,
        operator_name: op.operator_name,
        scene: 'prov_accrued',
      },
    }
    setDispatchTargets([draft])
    setDispatchOpen(true)
  }

  const handleDispatchPreWarningRows = (rows: PreWarningSkuRow[]) => {
    const drafts: DispatchDraft[] = rows.map((r) => ({
      assignee_name: isOperator ? user?.display_name || r.operator_name : r.operator_name || r.supervisor_name || '',
      title: `30天准计提预警：${r.sku} (${COUNTRY_CN[r.country] || r.country}) 还剩 ${r.days_to_threshold} 天`,
      source_category: 'pallet_accrual',
      shop_name: r.shop_name,
      sku: r.sku,
      country: r.country,
      sku_record_id: r.sku_record_id,
      ref_key: `pallet_prov:${r.sku}:${r.country}`,
      data_page: 'pallet.skus',
      highlight_key: r.sku,
      baseline_metric_label: '预估新增月度计提',
      baseline_metric_value: formatCnyExact(r.projected_prov_amount_cny, 2),
      note: `上架 ${r.listing_days} 天（距60天门槛还剩 ${r.days_to_threshold} 天），单销 ${r.daily_sales.toFixed(2)}，海外在库 ${r.overseas_onhand_qty} 件，保留 ${r.retain_qty.toFixed(1)} 件（${r.retain_days}天档），请抓紧提销或降价去化。`,
      extra: {
        sku: r.sku,
        country: r.country,
        listing_days: r.listing_days,
        days_to_threshold: r.days_to_threshold,
        projected_prov_amount_cny: r.projected_prov_amount_cny,
      },
    }))
    setDispatchTargets(drafts)
    setDispatchOpen(true)
  }

  const handleDispatchDone = (itemIds: number[]) => {
    queryClient.invalidateQueries({ queryKey: ['pallet', 'health'] })
    onTaskCreated?.(itemIds)
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <PageHeader
        title="货盘健康度总览"
        subtitle={data?.biz_date ? `数据基准日 ${data.biz_date} · 月度计提（12/11 新规）双红线监测` : '月度计提（12/11 新规）双红线监测'}
        freshness={data?.data_freshness}
        extra={
          <Space size={8}>
            <ProvisionRulePopover rule={data?.rule} />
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
              正在定位：{pageFocus.sourceTitle || pageFocus.search || pageFocus.highlight || '指定目标'}
            </strong>
            {!isLoading && !focusFound && (
              <span style={{ marginLeft: 10, color: 'var(--wb-warning-fg)', fontWeight: 500 }}>
                目标已不在当前数据中（可能已处理）
              </span>
            )}
          </span>
          <Button size="small" icon={<CloseOutlined />} onClick={clearFocus}>
            清除定位
          </Button>
        </div>
      )}

      <FilterBar
        showDays={false}
        options={filterOptions}
        extra={
          <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
            月度收入分母固定近 {data?.rule?.revenue_window_days ?? 30} 天
          </span>
        }
      />

      {isLoading ? (
        <PageSkeleton variant="page" />
      ) : isError ? (
        <ErrorState error={error} onRetry={() => refetch()} title="货盘健康度数据加载失败" />
      ) : !data ? (
        <EmptyState title="暂无货盘健康度数据" hint="请稍后刷新或联系管理员检查数仓同步状态。" />
      ) : (
        <Spin spinning={isFetching} tip="更新中...">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {/* ① 红线达标总览条 */}
            <HealthOverviewStrip
              summary={data.summary}
              rule={data.rule}
              onJumpAccrued={() => navigate('pallet.skus', { scene: 'prov_accrued' })}
              onJumpPreWarning={() => navigate('pallet.skus', { scene: 'prov_pre_warning' })}
            />

            {/* ② 货值构成与当前筛选下的准计提预警榜 */}
            <div className="wb-surface-card wb-metric-split">
              <figure className="wb-metric-bars">
                <figcaption>
                  <strong>四色资产健康结构</strong>
                  <span>按货值占比 · 点击色块查看 SKU 明细</span>
                </figcaption>
                {data.health_structure.length > 0 ? (
                  <HealthStackBar segments={data.health_structure} onSegmentClick={handleSegmentClick} />
                ) : (
                  <EmptyState title="当前筛选下暂无资产结构数据" />
                )}
              </figure>
              <PreWarningPriority
                rows={data.pre_warning_top || []}
                isOperator={isOperator}
                onDispatchRows={handleDispatchPreWarningRows}
                onFocusTask={onFocusTask}
              />
            </div>

            {/* ③ 团队红绿灯排行表（运营角色自动隐藏） */}
            {!isOperator && (
              <TeamTrafficLightTable
                teams={data.teams || []}
                rule={data.rule}
                lockedSupervisor={lockedSupervisor}
                supervisorLockedBySelf={supervisorLockedBySelf}
                highlightKey={pageFocus?.highlight || pageFocus?.search}
                onDrillSupervisor={lockSupervisor}
                onDispatchTeam={handleDispatchTeam}
                onDispatchOperator={handleDispatchOperator}
              />
            )}

            {/* ④ 30 天准计提 Top 20 宽表 */}
            <PreWarningTopTable
              rows={data.pre_warning_top || []}
              isOperator={isOperator}
              highlightKey={pageFocus?.highlight}
              searchHint={pageFocus?.search}
              onDispatchRows={handleDispatchPreWarningRows}
              onFocusTask={onFocusTask}
              onViewAllPreWarning={() => navigate('pallet.skus', { scene: 'prov_pre_warning' })}
            />
          </div>
        </Spin>
      )}

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="pallet.health"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </div>
  )
}

export default PalletHealthPage
