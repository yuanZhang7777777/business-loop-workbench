import React, { useEffect, useMemo, useState } from 'react'
import { BookOutlined, CloseOutlined, ExportOutlined, ReloadOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Space, Tabs } from 'antd'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { usePositioningUpdates } from '../../api/hooks/useAutomation'
import { useRepricingTracking } from '../../api/hooks/usePallet'
import {
  DispatchModal,
  ErrorState,
  PageHeader,
  PageSkeleton,
} from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { DispatchDraft, SnapshotSource } from '../../types/navigation'
import type {
  DailyBlankDetailKind,
  RepriceExceptionGroupBy,
  RepriceExceptionSkuItem,
  RepriceExceptionStatus,
} from '../../types/pallet'
import { BigGoods20dProgressPanel } from './components/BigGoods20dProgressPanel'
import { BigGoodsExecPanel } from './components/BigGoodsExecPanel'
import { MondayRepriceBatchesPanel } from './components/MondayRepriceBatchesPanel'
import { PositioningUpdatesPanel } from './components/PositioningUpdatesPanel'
import { RepriceExceptionTable } from './components/RepriceExceptionTable'
import { RepricingRulesDrawer } from './components/RepricingRulesDrawer'
import { ScenarioEffectCards } from './components/ScenarioEffectCards'

type RepricingTabKey = 'positioning' | 'reprice' | 'big_goods'

const VALID_EXCEPTION_STATUSES: RepriceExceptionStatus[] = ['open', 'failed', 'pending', 'not_entered']
const TAB_STORAGE_KEY = 'wb.repricing.tab.v1'

function loadStoredTab(): RepricingTabKey {
  try {
    const val = sessionStorage.getItem(TAB_STORAGE_KEY)
    if (val === 'positioning' || val === 'reprice' || val === 'big_goods') return val
  } catch {
    // ignore storage errors
  }
  return 'reprice'
}

export const RepricingTrackingPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  refreshTick = 0,
}) => {
  const { user } = useAuth()
  const { lockedSupervisor, focus, clearFocus } = useGlobalFilter()
  const queryClient = useQueryClient()

  const [activeTab, setActiveTab] = useState<RepricingTabKey>(() => loadStoredTab())

  // A1 每日补空筛选状态
  const [detailKind, setDetailKind] = useState<DailyBlankDetailKind>('backfill')
  const [blankGroup, setBlankGroup] = useState('')
  const [blankSearch, setBlankSearch] = useState('')
  const [blankPage, setBlankPage] = useState(1)
  const [blankPageSize, setBlankPageSize] = useState(20)

  // S2 失败兜底筛选状态
  const [rulesOpen, setRulesOpen] = useState(false)
  const [status, setStatus] = useState<RepriceExceptionStatus>('open')
  const [site, setSite] = useState('')
  const [reason, setReason] = useState('')
  const [search, setSearch] = useState('')
  const [groupBy, setGroupBy] = useState<RepriceExceptionGroupBy>('sku')
  const [focusFound, setFocusFound] = useState(true)

  const [dispatchOpen, setDispatchOpen] = useState(false)
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])

  const isOperator = user?.role === 'operator'
  const pageFocus = focus && focus.page === 'pallet.repricing' ? focus : null

  const { data, isLoading, isFetching, isError, error, refetch } = useRepricingTracking(refreshTick)
  const positioningQuery = usePositioningUpdates(
    {
      detail_kind: detailKind,
      group: blankGroup || undefined,
      search: blankSearch || undefined,
      page: blankPage,
      page_size: blankPageSize,
    },
    { refreshTick },
  )

  // 持久化当前页签
  const handleTabChange = (key: string) => {
    const next = key as RepricingTabKey
    setActiveTab(next)
    try {
      sessionStorage.setItem(TAB_STORAGE_KEY, next)
    } catch {
      // ignore storage errors
    }
  }

  // 从待办跳入时自动定位页签与异常筛选（若 hl 以 bg: 开头或带异常场景，自动切到 big_goods 页签）
  useEffect(() => {
    if (!pageFocus) return
    const isBigGoodsTarget =
      Boolean(pageFocus.highlight && pageFocus.highlight.startsWith('bg:')) ||
      Boolean(pageFocus.scene && VALID_EXCEPTION_STATUSES.includes(pageFocus.scene as RepriceExceptionStatus)) ||
      Boolean(pageFocus.search)
    if (isBigGoodsTarget) {
      setActiveTab('big_goods')
    }
    if (pageFocus.scene && VALID_EXCEPTION_STATUSES.includes(pageFocus.scene as RepriceExceptionStatus)) {
      setStatus(pageFocus.scene as RepriceExceptionStatus)
    }
    if (pageFocus.country) {
      setSite(pageFocus.country)
    }
    if (pageFocus.search) {
      setSearch(pageFocus.search)
    }
    setGroupBy('sku')
  }, [pageFocus?.nonce])

  const sourcesList: SnapshotSource[] = useMemo(() => {
    const list: SnapshotSource[] = []
    if (data?.sources?.reprice_tracking) list.push(data.sources.reprice_tracking)
    if (data?.sources?.big_goods_exec) list.push(data.sources.big_goods_exec)
    return list
  }, [data?.sources])

  const siteOptions = useMemo(() => {
    const sites = (data?.big_goods_exec?.site_stats || []).map((s) => s.site).filter(Boolean)
    return sites.length ? sites : ['PH', 'TH']
  }, [data?.big_goods_exec?.site_stats])

  const handleSelectReasonFromChart = (nextReason: string) => {
    setReason(nextReason)
    if (nextReason && status === 'pending') {
      setStatus('open')
    }
  }

  const handleResetExceptionFilters = () => {
    setStatus('open')
    setSite('')
    setReason('')
    setSearch('')
  }

  const handleDispatchItems = (items: RepriceExceptionSkuItem[]) => {
    const drafts: DispatchDraft[] = items.map((item) => {
      const issueLinks = (item.failed_links || 0) + (item.not_entered_links || 0)
      return {
        assignee_name: isOperator
          ? user?.display_name || item.operator_name
          : item.operator_name || item.supervisor_name || '',
        title: `调价失败兜底：${item.sku} (${item.site}) ${issueLinks || item.plan_links} 条异常`,
        source_category: 'reprice_failed',
        shop_name: item.shop_names?.[0] || '',
        sku: item.sku,
        country: item.site,
        platform: 'Shopee',
        ref_key: item.row_key,
        data_page: 'pallet.repricing',
        highlight_key: item.row_key,
        baseline_metric_label: '失败/未入库链接数',
        baseline_metric_value: `${issueLinks} 条（失败 ${item.failed_links} / 未入库 ${item.not_entered_links}）`,
        note: `计划 ${item.plan_links} 条，失败 ${item.failed_links} 条，未入库 ${item.not_entered_links} 条；主因：${item.top_reason || '见回执'}；处理建议：${item.suggestion || '核对后重新提交'}`,
        extra: {
          row_key: item.row_key,
          site: item.site,
          plan_links: item.plan_links,
          failed_links: item.failed_links,
          not_entered_links: item.not_entered_links,
          top_reason: item.top_reason,
          reasons: item.reasons,
          suggestion: item.suggestion,
        },
      }
    })
    setDispatchTargets(drafts)
    setDispatchOpen(true)
  }

  const handleDispatchDone = (itemIds: number[]) => {
    queryClient.invalidateQueries({ queryKey: ['pallet', 'repricing-exceptions'] })
    onTaskCreated?.(itemIds)
  }

  const handleRefreshAll = () => {
    refetch()
    positioningQuery.refetch()
    queryClient.invalidateQueries({ queryKey: ['pallet', 'repricing-exceptions'] })
    queryClient.invalidateQueries({ queryKey: ['automation', 'positioning-updates'] })
  }

  const posData = positioningQuery.data

  const tabItems = [
    {
      key: 'positioning',
      label: '定位修改与补空',
      children: (
        <PositioningUpdatesPanel
          data={posData}
          isLoading={positioningQuery.isLoading}
          isFetching={positioningQuery.isFetching}
          isError={positioningQuery.isError}
          error={positioningQuery.error}
          onRetry={() => positioningQuery.refetch()}
          detailKind={detailKind}
          group={blankGroup}
          search={blankSearch}
          page={blankPage}
          pageSize={blankPageSize}
          onDetailKindChange={(k) => {
            setDetailKind(k)
            setBlankPage(1)
          }}
          onGroupChange={(g) => {
            setBlankGroup(g)
            setBlankPage(1)
          }}
          onSearchChange={(q) => {
            setBlankSearch(q)
            setBlankPage(1)
          }}
          onPageChange={(p, ps) => {
            setBlankPage(p)
            setBlankPageSize(ps)
          }}
        />
      ),
    },
    {
      key: 'reprice',
      label: '调价与拉单效果',
      children: (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* A3 周一 Shopee 5 档拉单清仓 & T1 提价批次 */}
          <MondayRepriceBatchesPanel
            data={posData?.monday_reprice}
            source={posData?.sources?.monday_reprice}
            isLoading={positioningQuery.isLoading}
          />

          {/* S1 三场景对照效果追踪 */}
          {isLoading ? (
            <PageSkeleton variant="page" />
          ) : isError ? (
            <ErrorState error={error} onRetry={() => refetch()} title="三场景调价追踪数据加载失败" />
          ) : (
            <ScenarioEffectCards
              scenarios={data?.scenarios || []}
              sourceMissingMessage={data?.sources?.reprice_tracking?.message}
            />
          )}
        </div>
      ),
    },
    {
      key: 'big_goods',
      label: '大货清仓 20 天专项',
      children: (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* A4 大货清仓 20 天行动单日更与去化追踪 */}
          <BigGoods20dProgressPanel
            data={posData?.big_goods_20d}
            source={posData?.sources?.big_goods_20d}
            isLoading={positioningQuery.isLoading}
          />

          {/* S2 大货 20 天缺口降价执行回执 + 失败兜底清单 */}
          {isLoading ? (
            <PageSkeleton variant="page" />
          ) : isError ? (
            <ErrorState error={error} onRetry={() => refetch()} title="大货 20 天执行回执加载失败" />
          ) : (
            <>
              <BigGoodsExecPanel
                exec={data?.big_goods_exec || null}
                sourceMissingMessage={data?.sources?.big_goods_exec?.message}
                selectedReason={reason}
                selectedSite={site}
                onSelectReason={handleSelectReasonFromChart}
                onSelectSite={setSite}
              />

              <RepriceExceptionTable
                status={status}
                site={site}
                reason={reason}
                search={search}
                groupBy={groupBy}
                siteOptions={siteOptions}
                lockedSupervisor={lockedSupervisor}
                isOperator={isOperator}
                highlightKey={pageFocus?.highlight}
                focusSearch={pageFocus?.search}
                refreshTick={refreshTick}
                onStatusChange={setStatus}
                onSiteChange={setSite}
                onReasonChange={setReason}
                onSearchChange={setSearch}
                onGroupByChange={setGroupBy}
                onResetFilters={handleResetExceptionFilters}
                onDispatchItems={handleDispatchItems}
                onFocusTask={onFocusTask}
                onFocusMatchChange={setFocusFound}
              />
            </>
          )}
        </div>
      ),
    },
  ]

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <PageHeader
        title="定位与自动调价追踪"
        subtitle="每日补空与周五 V2 定位修改 · 周一 5 档拉单清仓与三场景对照 · 大货 20 天去化日更与失败兜底"
        sources={sourcesList}
        extra={
          <Space size={8} wrap>
            {data?.workbook_url && (
              <Button
                size="small"
                icon={<ExportOutlined />}
                href={data.workbook_url}
                target="_blank"
                rel="noopener noreferrer"
              >
                打开钉钉权威总表 ↗
              </Button>
            )}
            <Button size="small" icon={<BookOutlined />} onClick={() => setRulesOpen(true)}>
              规则速查
            </Button>
            <Button
              size="small"
              icon={<ReloadOutlined />}
              loading={(isFetching && !isLoading) || (positioningQuery.isFetching && !positioningQuery.isLoading)}
              onClick={handleRefreshAll}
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
              正在定位：{pageFocus.sourceTitle || pageFocus.search || pageFocus.highlight || '调价异常 SKU'}
            </strong>
            {!focusFound && activeTab === 'big_goods' && (
              <span style={{ marginLeft: 10, color: 'var(--wb-warning-fg)', fontWeight: 500 }}>
                目标已不在当前数据中（可能已处理）
              </span>
            )}
          </span>
          <Button
            size="small"
            icon={<CloseOutlined />}
            onClick={() => {
              handleResetExceptionFilters()
              clearFocus()
            }}
          >
            清除定位
          </Button>
        </div>
      )}

      <Tabs
        activeKey={activeTab}
        onChange={handleTabChange}
        items={tabItems}
        size="middle"
        style={{ marginTop: -4 }}
      />

      <RepricingRulesDrawer open={rulesOpen} onClose={() => setRulesOpen(false)} />

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="pallet.repricing"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </div>
  )
}

export default RepricingTrackingPage
