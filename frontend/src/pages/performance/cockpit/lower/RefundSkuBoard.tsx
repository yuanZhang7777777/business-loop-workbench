import React, { useEffect, useMemo, useRef, useState } from 'react'
import { SendOutlined } from '@ant-design/icons'
import { Button, Tooltip } from 'antd'
import { useCockpitRefundSkus } from '../../../../api/hooks/useCockpit'
import { EmptyState, ErrorState, PageSkeleton, SceneChips } from '../../../../components/shared'
import { useShopDrill } from '../useShopDrill'
import type {
  CockpitFocus,
  CockpitLayout,
  CockpitQueryParams,
  RefundSkuRow,
} from '../../../../types/cockpit'
import type { DispatchDraft } from '../../../../types/navigation'
import { COUNTRY_CN } from '../../../../utils/format'
import {
  formatCnyExact,
  formatCount,
  formatPct,
  getDispatchActionLabel,
} from './lowerFormat'

export interface RefundSkuBoardProps {
  params: CockpitQueryParams
  layout: CockpitLayout
  canDispatch: boolean
  focus: CockpitFocus | null
  focusNonce?: number
  onDispatch: (drafts: DispatchDraft[]) => void
  onFocusResolved: (found: boolean) => void
}

export const RefundSkuBoard: React.FC<RefundSkuBoardProps> = ({
  params,
  layout,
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
  } = useCockpitRefundSkus(params)
  const data = isPlaceholderData || isError ? undefined : response
  const handleOpenShop = useShopDrill(data?.period, params.operator, isFetching || isPlaceholderData)

  const [activeSite, setActiveSite] = useState<string>('ALL')
  const [focusedRowKey, setFocusedRowKey] = useState<string | null>(null)
  const rowRefs = useRef<Map<string, HTMLTableRowElement>>(new Map())
  const resolvedFocusSigRef = useRef<string | null>(null)
  const appliedSiteFocusSigRef = useRef<string | null>(null)
  const scrolledFocusSigRef = useRef<string | null>(null)
  const prevSiteBeforeFocusRef = useRef<string | null>(null)
  const sectionRef = useRef<HTMLElement | null>(null)

  const sites = data?.sites ?? []
  const siteOptions = useMemo(
    () =>
      sites.map((s) => ({
        key: s.key,
        label: s.label,
        count: s.sku_count,
      })),
    [sites],
  )

  // 当筛选导致站点列表变更且当前选中站点失效时，自动回落到 ALL 或首个可用站点
  useEffect(() => {
    if (!sites.length) return
    if (!sites.some((s) => s.key === activeSite)) {
      const fallback = sites.some((s) => s.key === 'ALL') ? 'ALL' : sites[0].key
      setActiveSite(fallback)
    }
  }, [sites, activeSite])

  // 定位回跳联动：每个 focus(raw+nonce) 只切一次站点并保留原站点供清除定位后恢复；仅锚点日期一致且非错误时上报命中
  useEffect(() => {
    if (!focus || focus.kind !== 'sku_refund') {
      setFocusedRowKey(null)
      resolvedFocusSigRef.current = null
      appliedSiteFocusSigRef.current = null
      scrolledFocusSigRef.current = null
      if (prevSiteBeforeFocusRef.current !== null) {
        setActiveSite(prevSiteBeforeFocusRef.current)
        prevSiteBeforeFocusRef.current = null
      }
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

    const desiredSite = focus.site || 'ALL'
    const resolvedSite = sites.some((s) => s.key === desiredSite)
      ? desiredSite
      : sites.some((s) => s.key === 'ALL')
        ? 'ALL'
        : sites[0]?.key || 'ALL'

    const focusKeySig = `${focusNonce ?? 0}|${focus.raw}`
    if (appliedSiteFocusSigRef.current !== focusKeySig) {
      if (prevSiteBeforeFocusRef.current === null) {
        prevSiteBeforeFocusRef.current = activeSite
      }
      appliedSiteFocusSigRef.current = focusKeySig
      setActiveSite(resolvedSite)
    }

    const list = data.items_by_site[resolvedSite] ?? []
    const matched = list.find(
      (row) => row.row_key === focus.raw || row.sku === focus.key,
    )

    const sig = `${focusKeySig}|${data.period.anchor_date}|${resolvedSite}`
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
    sites,
    activeSite,
    isLoading,
    isFetching,
    isPlaceholderData,
    isError,
    onFocusResolved,
  ])

  // 每个 focusNonce 只滚动一次，避免刷新/派单后把视口拉回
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
  }, [focusedRowKey, focus, focusNonce, activeSite])

  const activeRows: RefundSkuRow[] = useMemo(() => {
    if (!data) return []
    return data.items_by_site[activeSite] ?? []
  }, [data, activeSite])

  const isPersonalView = data?.layout.is_personal ?? layout.is_personal
  const viewLabel = data?.layout.label || layout.scope_label
  const actionLabel = getDispatchActionLabel(canDispatch)

  const handleDispatchRow = (row: RefundSkuRow) => {
    if (!data || isFetching || row.dispatched_item_id) return
    const rateDisplay =
      row.refund_rate_pct === null
        ? '无发货收入（纯退款）'
        : formatPct(row.refund_rate_pct)
    const draft: DispatchDraft = {
      source_category: 'risk_alert',
      assignee_name: row.main_shop.owner_name,
      title: `核查高退款子 SKU ${row.sku}（${row.product_name || '未命名'} · 退款率 ${rateDisplay}）`,
      shop_name: row.main_shop.shop_name,
      sku: row.sku,
      country: row.main_shop.country,
      platform: row.main_shop.platform,
      note: `退款额 ${formatCnyExact(row.refund_cny)}，发货收入 ${formatCnyExact(row.revenue_cny)}，涉及 ${row.shop_count} 家店铺（主店 ${row.main_shop.shop_name}）`,
      ref_key: row.row_key,
      data_page: 'perf.overview',
      highlight_key: row.row_key,
      baseline_metric_label: row.refund_rate_pct === null ? '退款金额' : '退款率',
      baseline_metric_value:
        row.refund_rate_pct === null
          ? `纯退款 ${formatCnyExact(row.refund_cny)}`
          : formatPct(row.refund_rate_pct),
      extra: {
        board: 'sku_refund',
        date: data.period.anchor_date,
        granularity: data.period.granularity,
        site: activeSite,
      },
    }
    onDispatch([draft])
  }

  const renderRateCell = (rate: number | null) => {
    if (rate === null) {
      return (
        <Tooltip title="当期无发货收入">
          <span style={{ color: 'var(--wb-text-2)', cursor: 'help' }}>—</span>
        </Tooltip>
      )
    }
    const color =
      rate >= 10
        ? 'var(--wb-danger-fg)'
        : rate >= 5
          ? 'var(--wb-warning-fg)'
          : 'var(--wb-text)'
    return (
      <span style={{ color, fontWeight: rate >= 5 ? 600 : 500 }}>
        {formatPct(rate)}
      </span>
    )
  }

  return (
    <section
      ref={sectionRef}
      className="cockpit-lower-section"
      aria-label="高退款子 SKU"
    >
      <div className="cockpit-lower-header">
        <div className="cockpit-lower-title-group">
          <h3 className="cockpit-lower-title">高退款子 SKU</h3>
          {data?.period.label && (
            <span className="cockpit-lower-pill wb-num">{data.period.label}</span>
          )}
          {isFetching && data && <PageSkeleton variant="refresh" label="正在更新退款排行" />}
        </div>

        <div className="cockpit-lower-meta">
          {data?.basis_label && (
            <span className="cockpit-lower-pill">{data.basis_label}</span>
          )}
          {viewLabel && (
            <span
              className={`cockpit-lower-pill${isPersonalView ? ' cockpit-lower-pill-primary' : ''}`}
            >
              {viewLabel}
            </span>
          )}
          {data && (
            <span className="cockpit-lower-pill wb-num">
              发货收入 ≥ ¥{Math.round(data.min_revenue_cny).toLocaleString('zh-CN')}
            </span>
          )}
        </div>
      </div>

      {isLoading || isPlaceholderData ? (
        <PageSkeleton variant="table" label="正在加载退款排行"
          columns={['子 SKU', '退款率', '退款额 (¥)', '发货收入 (¥)', '涉及主要店铺', '操作']}
        />
      ) : isError ? (
        <ErrorState
          error={error}
          onRetry={() => refetch()}
          title="高退款子 SKU 加载失败"
        />
      ) : (
        <>
          {siteOptions.length > 0 && (
            <SceneChips
              options={siteOptions}
              value={activeSite}
              onChange={setActiveSite}
            />
          )}

          {activeRows.length === 0 ? (
            <EmptyState
              title="当前筛选下暂无高退款子 SKU"
              hint="所选周期、站点或权限范围内没有满足噪点门槛的退款子 SKU，可切换站点胶囊或调整筛选条件。"
            />
          ) : (
            <div className="cockpit-lower-table-wrap cockpit-refund-scroll">
              <table className="cockpit-lower-table">
                <thead>
                  <tr>
                    <th className="sticky-col" style={{ minWidth: 230 }}>
                      子 SKU（品名 / 一级类目）
                    </th>
                    <th className="num" style={{ minWidth: 92 }}>
                      退款率
                    </th>
                    <th className="num" style={{ minWidth: 112 }}>
                      退款额 (¥)
                    </th>
                    <th className="num" style={{ minWidth: 116 }}>
                      发货收入 (¥)
                    </th>
                    <th style={{ minWidth: 220 }}>
                      涉及主要店铺（负责人 / 店铺数）
                    </th>
                    <th className="center" style={{ minWidth: 112 }}>
                      操作
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {activeRows.map((row) => {
                    const isFocused = focusedRowKey === row.row_key
                    const countryLabel =
                      COUNTRY_CN[row.main_shop.country] || row.main_shop.country
                    return (
                      <tr
                        key={row.row_key}
                        ref={(el) => {
                          if (el) {
                            rowRefs.current.set(row.row_key, el)
                          } else {
                            rowRefs.current.delete(row.row_key)
                          }
                        }}
                        className={isFocused ? 'cockpit-row-focused' : undefined}
                        data-focused={isFocused ? 'true' : undefined}
                      >
                        <td className="sticky-col">
                          <div className="cockpit-sku-main wb-num">{row.sku}</div>
                          <div className="cockpit-sku-sub">
                            <span>{row.product_name || '未命名商品'}</span>
                            {row.category_l1 && (
                              <span style={{ color: 'var(--wb-text-2)' }}>
                                · {row.category_l1}
                              </span>
                            )}
                            <span className="wb-num" style={{ color: 'var(--wb-text-2)' }}>
                              · 发 {formatCount(row.shipped_qty)} 件
                            </span>
                          </div>
                        </td>
                        <td className="num">{renderRateCell(row.refund_rate_pct)}</td>
                        <td
                          className="num"
                          style={{ color: 'var(--wb-danger-fg)', fontWeight: 600 }}
                        >
                          {formatCnyExact(row.refund_cny)}
                        </td>
                        <td
                          className="num"
                          style={{
                            color:
                              row.revenue_cny === 0
                                ? 'var(--wb-text-2)'
                                : 'var(--wb-text)',
                          }}
                        >
                          {formatCnyExact(row.revenue_cny)}
                        </td>
                        <td>
                          <div>
                            <button
                              type="button"
                              className="cockpit-shop-link"
                              disabled={isFetching}
                              onClick={() =>
                                handleOpenShop(row.main_shop.shop_name)
                              }
                            >
                              {row.main_shop.shop_name}
                            </button>
                          </div>
                          <div className="cockpit-sku-sub">
                            <span>
                              {row.main_shop.platform} · {countryLabel} ·{' '}
                              {row.main_shop.owner_name || '未分配'}
                            </span>
                            <span className="wb-num" style={{ color: 'var(--wb-text-2)' }}>
                              · 共 {formatCount(row.shop_count)} 店
                            </span>
                          </div>
                        </td>
                        <td className="center">
                          {row.dispatched_item_id !== null &&
                          row.dispatched_item_id !== undefined ? (
                            <span
                              className="cockpit-dispatched-badge"
                              aria-disabled="true"
                            >
                              已在流转 #{row.dispatched_item_id}
                            </span>
                          ) : (
                            <Button
                              size="small"
                              type="link"
                              icon={<SendOutlined />}
                              disabled={isFetching}
                              style={{ padding: '0 4px', fontSize: 12 }}
                              onClick={() => handleDispatchRow(row)}
                            >
                              {actionLabel}
                            </Button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  )
}
