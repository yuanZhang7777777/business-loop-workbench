import React, { useEffect, useRef, useState } from 'react'
import { SendOutlined } from '@ant-design/icons'
import { Button, Tag, Tooltip } from 'antd'
import type {
  CockpitFocus,
  CockpitGranularity,
  CockpitInsights,
  CockpitLayout,
  RankSort,
  ShopRankRow,
} from '../../../types/cockpit'
import type { DispatchDraft, PageKey } from '../../../types/navigation'
import { CountryDonut } from './CountryDonut'
import { OrgRankColumn } from './OrgRankColumn'
import { RevenueBar } from './RevenueBar'
import { formatCnyExact, formatCnyShort, formatCount, formatPct } from './cockpitFormat'

interface RankColumnsProps {
  insights: CockpitInsights
  layout: CockpitLayout
  granularity: CockpitGranularity
  canDispatch: boolean
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  shopLossFocus: CockpitFocus | null
  focusNonce?: number
  insightsFetching: boolean
  onShopLossFocusResolved: (found: boolean) => void
  onNavigate: (page: PageKey, params?: Record<string, string>) => void
  onLockSupervisor: (name: string) => void
  onSelectOperator: (name: string) => void
  onDispatch: (drafts: DispatchDraft[]) => void
  onFocusTask?: (taskId: number) => void
}

const SORT_OPTIONS: { key: RankSort; label: string }[] = [
  { key: 'revenue', label: '收入' },
  { key: 'real_profit', label: '真实一毛' },
  { key: 'real_margin', label: '一毛率' },
]

function SortTabs({ value, onChange }: { value: RankSort; onChange: (v: RankSort) => void }) {
  return (
    <div className="wb-sort-tabs" role="tablist">
      {SORT_OPTIONS.map((opt) => (
        <button
          key={opt.key}
          type="button"
          role="tab"
          aria-selected={value === opt.key}
          className={`wb-sort-tab ${value === opt.key ? 'active' : ''}`.trim()}
          onClick={() => onChange(opt.key)}
        >
          {opt.label}
        </button>
      ))}
    </div>
  )
}

export const RankColumns: React.FC<RankColumnsProps> = ({
  insights,
  layout,
  granularity,
  canDispatch,
  canLockSupervisor,
  lockedSupervisor,
  shopLossFocus,
  focusNonce,
  insightsFetching,
  onShopLossFocusResolved,
  onNavigate,
  onLockSupervisor,
  onSelectOperator,
  onDispatch,
  onFocusTask,
}) => {
  const [shopSort, setShopSort] = useState<RankSort>('revenue')
  const [skuSort, setSkuSort] = useState<RankSort>('revenue')
  const [shopExpanded, setShopExpanded] = useState(false)
  const [skuExpanded, setSkuExpanded] = useState(false)

  const lossRowRefs = useRef<Record<string, HTMLTableRowElement | null>>({})
  const reportedSigRef = useRef<string | null>(null)
  const scrolledSigRef = useRef<string | null>(null)

  const anchorDate = insights.period.anchor_date
  const showOrgCol = insights.org !== null && layout.columns !== 3
  const shopRows = insights.shops.ranking[shopSort] || []
  const visibleShops = shopExpanded ? shopRows.slice(0, 20) : shopRows.slice(0, 10)
  const lossRows = insights.shops.loss_top || []

  const skuRows = insights.products.ranking[skuSort] || []
  const visibleSkus = skuExpanded ? skuRows.slice(0, 20) : skuRows.slice(0, 10)
  const categoryRows = insights.products.category_top || []

  const extremes = insights.countries.margin_extremes
  const org = insights.org

  const isLossRowFocused = (r: ShopRankRow): boolean => {
    if (!shopLossFocus) return false
    if (anchorDate !== shopLossFocus.date) return false
    return Boolean(r.row_key) && r.row_key === shopLossFocus.raw
  }

  // 处理 shop_loss 定位滚动与回报命中状态（仅当锚点日期对齐、且每个 focusNonce 只滚动/回报一次）
  useEffect(() => {
    if (!shopLossFocus) {
      reportedSigRef.current = null
      scrolledSigRef.current = null
      return
    }
    if (insightsFetching || anchorDate !== shopLossFocus.date) return

    const matched = lossRows.find((r) => isLossRowFocused(r))
    const sig = `${focusNonce ?? 0}|${shopLossFocus.raw}|${anchorDate}`
    if (!matched) {
      if (reportedSigRef.current !== `${sig}|miss`) {
        reportedSigRef.current = `${sig}|miss`
        onShopLossFocusResolved(false)
      }
      return
    }
    if (reportedSigRef.current !== `${sig}|hit`) {
      reportedSigRef.current = `${sig}|hit`
      onShopLossFocusResolved(true)
    }
    if (scrolledSigRef.current !== sig) {
      scrolledSigRef.current = sig
      const rowId = matched.row_key || matched.shop_name
      const timer = window.setTimeout(() => {
        lossRowRefs.current[rowId]?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      }, 80)
      return () => window.clearTimeout(timer)
    }
    return undefined
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shopLossFocus?.raw, shopLossFocus?.date, focusNonce, anchorDate, lossRows, insightsFetching])

  const handleDispatchLossShop = (r: ShopRankRow) => {
    const refKey = r.row_key || `cockpit:shop_loss:${anchorDate}:${r.shop_name}`
    onDispatch([
      {
        assignee_name: r.owner_name,
        title: `【店铺亏损】核查 ${r.shop_name} 真实一毛亏损（${formatCnyExact(r.real_profit_cny)}）`,
        source_category: 'risk_alert',
        shop_name: r.shop_name,
        country: r.country,
        platform: r.platform,
        baseline_metric_label: '真实一毛',
        baseline_metric_value: formatCnyExact(r.real_profit_cny),
        ref_key: refKey,
        data_page: 'perf.overview',
        highlight_key: refKey,
        extra: {
          board: 'shop_loss',
          date: anchorDate,
          granularity,
          site: r.country,
        },
      },
    ])
  }

  return (
    <div className={`wb-rank-grid ${showOrgCol ? 'cols-4' : 'cols-3'}`}>
      {/* Col 1：店铺排行 + 需关注 · 亏损 TOP5 */}
      <div className="wb-rank-col">
        <div className="wb-sub-card">
          <div className="wb-sub-header">
            <span className="wb-sub-title">店铺排行</span>
            <SortTabs value={shopSort} onChange={setShopSort} />
          </div>
          {visibleShops.length > 0 ? (
            <>
              <div className="wb-rank-table-wrap">
                <table className="wb-rank-table">
                  <colgroup>
                    <col />
                    <col style={{ width: 74 }} />
                    <col style={{ width: 72 }} />
                    <col style={{ width: 52 }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>店铺</th>
                      <th>收入</th>
                      <th>毛利</th>
                      <th>订单</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleShops.map((r, idx) => (
                      <tr key={`${r.shop_name}-${idx}`}>
                        <td>
                          <div className="wb-rank-name-wrap">
                            <span className={`wb-rank-idx ${idx < 3 ? 'top3' : ''}`}>{idx + 1}</span>
                            <div className="wb-rank-text">
                              <Tooltip
                                title={`${r.shop_name} · ${r.platform}/${r.country} · 运营 ${r.owner_name}（点击查看店铺经营页）`}
                              >
                                <button
                                  type="button"
                                  className="wb-rank-primary-link"
                                  onClick={() => onNavigate('perf.shops', { q: r.shop_name })}
                                >
                                  {r.shop_name}
                                </button>
                              </Tooltip>
                              <span className="wb-rank-secondary">
                                {r.owner_name} · {r.platform}/{r.country}
                              </span>
                            </div>
                          </div>
                        </td>
                        <td>
                          <Tooltip title={`收入：${formatCnyExact(r.revenue_cny)}`}>
                            <span>{formatCnyShort(r.revenue_cny)}</span>
                          </Tooltip>
                          <RevenueBar value={r.revenue_cny} rows={shopRows} />
                        </td>
                        <td>
                          <Tooltip
                            title={`真实一毛：${formatCnyExact(r.real_profit_cny)} · 一毛率：${formatPct(r.real_margin_pct)}`}
                          >
                            <div>
                              <div
                                style={{
                                  fontWeight: 600,
                                  color:
                                    r.real_profit_cny < 0
                                      ? 'var(--wb-danger-fg)'
                                      : 'var(--wb-success-fg)',
                                }}
                              >
                                {formatCnyShort(r.real_profit_cny)}
                              </div>
                              <div style={{ fontSize: 10.5, color: 'var(--wb-text-3)' }}>
                                {formatPct(r.real_margin_pct, 1)}
                              </div>
                            </div>
                          </Tooltip>
                        </td>
                        <td>{formatCount(r.order_cnt)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {shopRows.length > 10 && (
                <div className="wb-sub-footer">
                  <button
                    type="button"
                    className="wb-expand-btn"
                    onClick={() => setShopExpanded((v) => !v)}
                  >
                    {shopExpanded ? '收起至 Top 10' : `展开全部（共 ${Math.min(shopRows.length, 20)} 店）`}
                  </button>
                </div>
              )}
            </>
          ) : (
            <div className="wb-inline-empty">当前范围暂无店铺排行数据</div>
          )}
        </div>

        {/* 需关注 · 亏损 TOP5 */}
        <div className="wb-sub-card">
          <div className="wb-sub-header">
            <span className="wb-sub-title" style={{ color: 'var(--wb-danger-fg)' }}>
              需关注 · 亏损 TOP5
            </span>
            <span className="wb-sub-hint">按真实一毛升序</span>
          </div>
          {lossRows.length > 0 ? (
            <div className="wb-rank-table-wrap">
              <table className="wb-rank-table">
                <colgroup>
                  <col />
                  <col style={{ width: 76 }} />
                  <col style={{ width: 84 }} />
                </colgroup>
                <thead>
                  <tr>
                    <th>店铺</th>
                    <th>真实一毛</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {lossRows.map((r, idx) => {
                    const rowId = r.row_key || r.shop_name
                    const focused = isLossRowFocused(r)
                    return (
                      <tr
                        key={rowId}
                        ref={(el) => {
                          lossRowRefs.current[rowId] = el
                        }}
                        className={focused ? 'wb-cockpit-row-focused' : undefined}
                      >
                        <td>
                          <div className="wb-rank-name-wrap">
                            <span className="wb-rank-idx loss">{idx + 1}</span>
                            <div className="wb-rank-text">
                              <Tooltip
                                title={`${r.shop_name} · ${r.platform}/${r.country} · 运营 ${r.owner_name} · 收入 ${formatCnyExact(r.revenue_cny)}`}
                              >
                                <button
                                  type="button"
                                  className="wb-rank-primary-link"
                                  onClick={() => onNavigate('perf.shops', { q: r.shop_name })}
                                >
                                  {r.shop_name}
                                </button>
                              </Tooltip>
                              <span className="wb-rank-secondary">
                                {r.owner_name} · 收入 {formatCnyShort(r.revenue_cny)}
                              </span>
                            </div>
                          </div>
                        </td>
                        <td>
                          <Tooltip
                            title={`真实一毛：${formatCnyExact(r.real_profit_cny)} · 一毛率：${formatPct(r.real_margin_pct)}`}
                          >
                            <strong style={{ color: 'var(--wb-danger-fg)', whiteSpace: 'nowrap' }}>
                              {formatCnyShort(r.real_profit_cny)}
                            </strong>
                          </Tooltip>
                        </td>
                        <td style={{ whiteSpace: 'nowrap' }}>
                          {r.dispatched_item_id ? (
                            <Tag
                              color="blue"
                              style={{
                                margin: 0,
                                fontSize: 11,
                                padding: '0 4px',
                                cursor: onFocusTask ? 'pointer' : 'default',
                              }}
                              onClick={() => r.dispatched_item_id && onFocusTask?.(r.dispatched_item_id)}
                            >
                              已在流转 #{r.dispatched_item_id}
                            </Tag>
                          ) : r.multiple_operators ? (
                            <span>请先选销售员</span>
                          ) : (
                            <Button
                              size="small"
                              type="primary"
                              danger
                              ghost
                              icon={<SendOutlined />}
                              style={{ fontSize: 11, padding: '0 6px', height: 22 }}
                              onClick={() => handleDispatchLossShop(r)}
                            >
                              {canDispatch ? '派单' : '加待办'}
                            </Button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="wb-inline-empty">当前筛选范围内暂无真实一毛亏损店铺</div>
          )}
        </div>
      </div>

      {/* Col 2：产品排行 + 类目排行 TOP5 */}
      <div className="wb-rank-col">
        <div className="wb-sub-card">
          <div className="wb-sub-header">
            <span className="wb-sub-title">产品排行</span>
            <SortTabs value={skuSort} onChange={setSkuSort} />
          </div>
          {visibleSkus.length > 0 ? (
            <>
              <div className="wb-rank-table-wrap">
                <table className="wb-rank-table">
                  <colgroup>
                    <col />
                    <col style={{ width: 56 }} />
                    <col style={{ width: 84 }} />
                  </colgroup>
                  <thead>
                    <tr>
                      <th>SKU / 品名</th>
                      <th>件数</th>
                      <th>{skuSort === 'real_profit' ? '真实一毛' : skuSort === 'real_margin' ? '一毛率' : '收入'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleSkus.map((r, idx) => (
                      <tr key={`${r.sku}-${idx}`}>
                        <td>
                          <div className="wb-rank-name-wrap">
                            <span className={`wb-rank-idx ${idx < 3 ? 'top3' : ''}`}>{idx + 1}</span>
                            <div className="wb-rank-text">
                              <Tooltip
                                title={`${r.sku} · ${r.product_name} · 类目 ${r.category_l1} · 主店 ${r.main_shop_name} (${r.owner_name})`}
                              >
                                <span className="wb-rank-primary">{r.sku}</span>
                              </Tooltip>
                              <span className="wb-rank-secondary">{r.product_name}</span>
                            </div>
                          </div>
                        </td>
                        <td>{formatCount(r.shipped_qty)}</td>
                        <td>
                          <Tooltip
                            title={`收入 ${formatCnyExact(r.revenue_cny)} · 真实一毛 ${formatCnyExact(r.real_profit_cny)} · 一毛率 ${formatPct(r.real_margin_pct)}`}
                          >
                            <div>
                              {skuSort === 'real_profit' ? (
                                <strong
                                  style={{
                                    color:
                                      r.real_profit_cny < 0
                                        ? 'var(--wb-danger-fg)'
                                        : 'var(--wb-success-fg)',
                                  }}
                                >
                                  {formatCnyShort(r.real_profit_cny)}
                                </strong>
                              ) : skuSort === 'real_margin' ? (
                                <strong
                                  style={{
                                    color:
                                      r.real_margin_pct === null
                                        ? 'var(--wb-text-3)'
                                        : r.real_margin_pct < 0
                                          ? 'var(--wb-danger-fg)'
                                          : 'var(--wb-success-fg)',
                                  }}
                                >
                                  {formatPct(r.real_margin_pct, 1)}
                                </strong>
                              ) : (
                                <>
                                  <strong>{formatCnyShort(r.revenue_cny)}</strong>
                                  <RevenueBar value={r.revenue_cny} rows={skuRows} />
                                </>
                              )}
                              {skuSort !== 'revenue' && (
                                <div style={{ fontSize: 10.5, color: 'var(--wb-text-3)' }}>
                                  收入 {formatCnyShort(r.revenue_cny)}
                                </div>
                              )}
                            </div>
                          </Tooltip>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {skuRows.length > 10 && (
                <div className="wb-sub-footer">
                  <button
                    type="button"
                    className="wb-expand-btn"
                    onClick={() => setSkuExpanded((v) => !v)}
                  >
                    {skuExpanded ? '收起至 Top 10' : `展开全部（共 ${Math.min(skuRows.length, 20)} 款）`}
                  </button>
                </div>
              )}
            </>
          ) : (
            <div className="wb-inline-empty">当前范围暂无产品排行数据</div>
          )}
        </div>

        {/* 类目排行 TOP5 */}
        <div className="wb-sub-card">
          <div className="wb-sub-header">
            <span className="wb-sub-title">类目排行 TOP5</span>
            <span className="wb-sub-hint">一级类目</span>
          </div>
          {categoryRows.length > 0 ? (
            <div className="wb-rank-table-wrap">
              <table className="wb-rank-table">
                <colgroup>
                  <col />
                  <col style={{ width: 76 }} />
                  <col style={{ width: 54 }} />
                  <col style={{ width: 60 }} />
                </colgroup>
                <thead>
                  <tr>
                    <th>类目</th>
                    <th>收入</th>
                    <th>占比</th>
                    <th>一毛率</th>
                  </tr>
                </thead>
                <tbody>
                  {categoryRows.map((c, idx) => (
                    <tr key={c.category_l1}>
                      <td>
                        <div className="wb-rank-name-wrap">
                          <span className={`wb-rank-idx ${idx < 3 ? 'top3' : ''}`}>{idx + 1}</span>
                          <div className="wb-rank-text">
                            <span className="wb-rank-primary">{c.category_l1}</span>
                            <span className="wb-rank-secondary">{formatCount(c.shipped_qty)} 件</span>
                          </div>
                        </div>
                      </td>
                      <td>
                        {formatCnyShort(c.revenue_cny)}
                        <RevenueBar value={c.revenue_cny} rows={categoryRows} />
                      </td>
                      <td>{formatPct(c.share_pct, 1)}</td>
                      <td
                        style={{
                          color:
                            c.real_margin_pct === null
                              ? 'var(--wb-text-3)'
                              : c.real_margin_pct < 0
                                ? 'var(--wb-danger-fg)'
                                : 'var(--wb-success-fg)',
                          fontWeight: 500,
                        }}
                      >
                        {formatPct(c.real_margin_pct, 1)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="wb-inline-empty">暂无类目数据</div>
          )}
        </div>
      </div>

      {/* Col 3：国家占比 + 真实一毛率极值 */}
      <div className="wb-rank-col">
        <div className="wb-sub-card">
          <div className="wb-sub-header">
            <span className="wb-sub-title">国家占比</span>
            <span className="wb-sub-hint">发货收入口径</span>
          </div>
          <CountryDonut items={insights.countries.items || []} />
        </div>

        <div className="wb-sub-card">
          <div className="wb-sub-header">
            <span className="wb-sub-title">真实一毛率极值</span>
            <span className="wb-basis-tag">
              收入&gt;¥{Math.round(extremes?.min_revenue_cny || 100)}
            </span>
          </div>

          <div className="wb-extreme-band top">Top 3 最高一毛率</div>
          {extremes?.top?.length ? (
            <div className="wb-rank-table-wrap">
              <table className="wb-rank-table">
                <colgroup>
                  <col />
                  <col style={{ width: 66 }} />
                  <col style={{ width: 74 }} />
                </colgroup>
                <thead>
                  <tr>
                    <th>店铺</th>
                    <th>一毛率</th>
                    <th>收入</th>
                  </tr>
                </thead>
                <tbody>
                  {extremes.top.map((r) => (
                    <tr key={`top-${r.shop_name}`}>
                      <td>
                        <Tooltip title={`${r.shop_name} · ${r.owner_name} · ${r.platform}/${r.country}`}>
                          <button
                            type="button"
                            className="wb-rank-primary-link"
                            onClick={() => onNavigate('perf.shops', { q: r.shop_name })}
                          >
                            {r.shop_name}
                          </button>
                        </Tooltip>
                      </td>
                      <td>
                        <strong style={{ color: 'var(--wb-success-fg)' }}>
                          {formatPct(r.real_margin_pct, 1)}
                        </strong>
                      </td>
                      <td>{formatCnyShort(r.revenue_cny)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="wb-inline-empty">暂无满足收入&gt;¥100条件的店铺</div>
          )}

          <div className="wb-extreme-band bottom">Bottom 3 最低一毛率</div>
          {extremes?.bottom?.length ? (
            <div className="wb-rank-table-wrap">
              <table className="wb-rank-table">
                <colgroup>
                  <col />
                  <col style={{ width: 66 }} />
                  <col style={{ width: 74 }} />
                </colgroup>
                <thead>
                  <tr>
                    <th>店铺</th>
                    <th>一毛率</th>
                    <th>收入</th>
                  </tr>
                </thead>
                <tbody>
                  {extremes.bottom.map((r) => (
                    <tr key={`bot-${r.shop_name}`}>
                      <td>
                        <Tooltip title={`${r.shop_name} · ${r.owner_name} · ${r.platform}/${r.country}`}>
                          <button
                            type="button"
                            className="wb-rank-primary-link"
                            onClick={() => onNavigate('perf.shops', { q: r.shop_name })}
                          >
                            {r.shop_name}
                          </button>
                        </Tooltip>
                      </td>
                      <td>
                        <strong style={{ color: 'var(--wb-danger-fg)' }}>
                          {formatPct(r.real_margin_pct, 1)}
                        </strong>
                      </td>
                      <td>{formatCnyShort(r.revenue_cny)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="wb-inline-empty">暂无低毛利极值店铺</div>
          )}
        </div>
      </div>

      {/* Col 4：部门 / 小组(主管) / 销售员排行（仅管理层/主管且未锁定单销售员时渲染） */}
      {showOrgCol && org && (
        <OrgRankColumn
          departments={org.departments || []}
          groups={org.groups || []}
          salespeople={org.salespeople || []}
          canLockSupervisor={canLockSupervisor}
          lockedSupervisor={lockedSupervisor}
          onLockSupervisor={onLockSupervisor}
          onSelectOperator={onSelectOperator}
        />
      )}
    </div>
  )
}
