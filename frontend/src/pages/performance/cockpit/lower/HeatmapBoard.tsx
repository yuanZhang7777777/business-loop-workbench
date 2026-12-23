import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useCockpitHeatmap } from '../../../../api/hooks/useCockpit'
import { EmptyState, ErrorState, PageSkeleton, SceneChips } from '../../../../components/shared'
import { useShopDrill } from '../useShopDrill'
import type {
  CockpitFocus,
  CockpitLayout,
  CockpitQueryParams,
  HeatGroup,
  HeatGroupKey,
} from '../../../../types/cockpit'
import type { DispatchDraft } from '../../../../types/navigation'
import { HeatmapTable } from './HeatmapTable'
import { formatShortDate } from './lowerFormat'
import { OrderSwingList } from './OrderSwingList'

export interface HeatmapBoardProps {
  params: CockpitQueryParams
  layout: CockpitLayout
  canDispatch: boolean
  focus: CockpitFocus | null
  focusNonce?: number
  onDispatch: (drafts: DispatchDraft[]) => void
  onFocusResolved: (found: boolean) => void
}

type GroupFilter = 'all' | HeatGroupKey

export const HeatmapBoard: React.FC<HeatmapBoardProps> = ({
  params,
  canDispatch,
  focus,
  focusNonce,
  onDispatch,
  onFocusResolved,
}) => {
  const {
    data: response,
    isLoading,
    isFetching,
    isPlaceholderData,
    isError,
    error,
    refetch,
  } = useCockpitHeatmap(params)
  const data = isPlaceholderData || isError ? undefined : response
  const handleOpenShop = useShopDrill(data?.period, params.operator, isFetching || isPlaceholderData)

  const [selectedGroup, setSelectedGroup] = useState<GroupFilter>('all')
  const [focusedRowKey, setFocusedRowKey] = useState<string | null>(null)
  const rowRefs = useRef<Map<string, HTMLTableRowElement>>(new Map())
  const resolvedFocusSigRef = useRef<string | null>(null)
  const scrolledFocusSigRef = useRef<string | null>(null)
  const sectionRef = useRef<HTMLElement | null>(null)

  const registerRowRef = useCallback(
    (rowKey: string, el: HTMLTableRowElement | null) => {
      if (el) {
        rowRefs.current.set(rowKey, el)
      } else {
        rowRefs.current.delete(rowKey)
      }
    },
    [],
  )

  // 定位回跳联动：order_surge / order_drop（仅锚点日期对齐、非错误且每个 focusNonce 只滚动一次）
  useEffect(() => {
    if (!focus || (focus.kind !== 'order_surge' && focus.kind !== 'order_drop')) {
      setFocusedRowKey(null)
      resolvedFocusSigRef.current = null
      scrolledFocusSigRef.current = null
      return
    }

    if (isError && !data) {
      return
    }

    if (isLoading || isPlaceholderData || isFetching || !data) {
      return
    }

    if (data.period.anchor_date !== focus.date) {
      return
    }

    const list =
      focus.kind === 'order_surge'
        ? data.order_swings.surge
        : data.order_swings.drop
    const matched = list.find((row) => row.row_key === focus.raw)

    const sig = `${focusNonce ?? 0}|${focus.raw}|${data.period.anchor_date}`
    if (matched) {
      setFocusedRowKey(matched.row_key)
      if (resolvedFocusSigRef.current !== `${sig}|hit`) {
        resolvedFocusSigRef.current = `${sig}|hit`
        onFocusResolved(true)
      }
    } else {
      setFocusedRowKey(null)
      if (resolvedFocusSigRef.current !== `${sig}|miss`) {
        resolvedFocusSigRef.current = `${sig}|miss`
        onFocusResolved(false)
      }
    }
  }, [
    focus,
    focusNonce,
    data,
    isLoading,
    isFetching,
    isPlaceholderData,
    isError,
    onFocusResolved,
  ])

  useEffect(() => {
    if (!focusedRowKey || !focus) return
    const scrollSig = `${focusNonce ?? 0}|${focus.raw}|${focusedRowKey}`
    if (scrolledFocusSigRef.current === scrollSig) return
    scrolledFocusSigRef.current = scrollSig
    const rafId = window.requestAnimationFrame(() => {
      const tr = rowRefs.current.get(focusedRowKey)
      if (tr) {
        tr.scrollIntoView({ behavior: 'smooth', block: 'center' })
      } else {
        sectionRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
      }
    })
    return () => window.cancelAnimationFrame(rafId)
  }, [focusedRowKey, focus, focusNonce])

  const groups: HeatGroup[] = data?.groups ?? []
  const groupChipOptions = useMemo(
    () => [
      { key: 'all', label: '全部 4 组', count: groups.length },
      ...groups.map((g) => ({
        key: g.key,
        label: g.label,
        count: g.total_rows,
      })),
    ],
    [groups],
  )

  const visibleGroups = useMemo(() => {
    if (selectedGroup === 'all') return groups
    return groups.filter((g) => g.key === selectedGroup)
  }, [groups, selectedGroup])

  const dateRangeLabel = useMemo(() => {
    const dates = data?.dates ?? []
    if (!dates.length) return ''
    const newest = formatShortDate(dates[0])
    const oldest = formatShortDate(dates[dates.length - 1])
    return `${newest} → ${oldest}（倒序 7 日）`
  }, [data?.dates])

  const hasAnyContent =
    groups.some((g) => g.rows.length > 0) ||
    (data?.order_swings.surge.length ?? 0) > 0 ||
    (data?.order_swings.drop.length ?? 0) > 0

  return (
    <section
      ref={sectionRef}
      className="cockpit-lower-section"
      aria-label="店铺与产品近 7 天热力排行及订单异动"
    >
      <div className="cockpit-lower-header">
        <div className="cockpit-lower-title-group">
          <h3 className="cockpit-lower-title">
            店铺 & 产品近 7 天热力排行 + 订单异动 TOP5
          </h3>
          {dateRangeLabel && (
            <span className="cockpit-lower-pill wb-num">{dateRangeLabel}</span>
          )}
          {isFetching && data && <PageSkeleton variant="refresh" label="正在更新热力排行" />}
        </div>

        <div className="cockpit-lower-meta">
          {data?.basis_label && (
            <span className="cockpit-lower-pill">{data.basis_label}</span>
          )}
          <span className="cockpit-lower-pill">
            LOSS 仅真实亏损标红，盈利日浅绿展示
          </span>
        </div>
      </div>

      {isLoading || isPlaceholderData ? (
        <PageSkeleton variant="table" label="正在加载近 7 天热力排行" rows={8}
          columns={['店铺 / 产品', {}, {}, {}, {}, {}, {}, {}]}
        />
      ) : isError ? (
        <ErrorState
          error={error}
          onRetry={() => refetch()}
          title="热力排行与订单异动加载失败"
        />
      ) : !data || !hasAnyContent ? (
        <EmptyState
          title="近 7 天暂无热力排行与订单异动数据"
          hint="当前权限与筛选条件下暂无店铺发货或订单记录，请调整平台、站点或日期筛选。"
        />
      ) : (
        <>
          {groups.length > 0 && (
            <>
              <SceneChips
                options={groupChipOptions}
                value={selectedGroup}
                onChange={(k) => setSelectedGroup(k as GroupFilter)}
              />

              <div
                className={`cockpit-heat-grid${selectedGroup !== 'all' ? ' single' : ''}`}
              >
                {visibleGroups.map((group) => (
                  <HeatmapTable
                    key={group.key}
                    group={group}
                    dates={data.dates}
                    onOpenShop={handleOpenShop}
                  />
                ))}
              </div>
            </>
          )}

          {isFetching ? (
            <PageSkeleton variant="table" label="正在更新订单异动" rows={5}
              columns={['店铺', '订单数', '变化', '操作']}
            />
          ) : (
            <OrderSwingList
              orderSwings={data.order_swings}
              period={data.period}
              canDispatch={canDispatch}
              focusedRowKey={focusedRowKey}
              registerRowRef={registerRowRef}
              onOpenShop={handleOpenShop}
              onDispatch={onDispatch}
            />
          )}
        </>
      )}
    </section>
  )
}
