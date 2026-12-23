import { Skeleton, Tooltip } from 'antd'
import { EmptyState, ErrorState } from '../../../components/shared'
import type { CockpitInsights, CountryShareRow } from '../../../types/cockpit'
import type { PageKey } from '../../../types/navigation'
import { canChartCountries } from './CountryDonut'
import { DualAxisTrendChart } from './DualAxisTrendChart'
import { formatCnyExact, formatPct } from './cockpitFormat'
import './overviewVisuals.css'

interface OverviewVisualsProps {
  insights?: CockpitInsights
  isLoading: boolean
  isFetching: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
  onNavigate: (page: PageKey, params?: Record<string, string>) => void
}

function RevenueMix({ items }: { items: CountryShareRow[] }) {
  if (!items.length) return <p className="wb-visual-note">该统计期暂无国家收入数据</p>

  const canStack = canChartCountries(items)
  return (
    <>
      {canStack && (
        <div className="wb-mix-track" aria-hidden="true">
          {items.map((row, i) => (
            <span
              key={row.country}
              title={`${row.label || row.country} · ${formatPct(row.share_pct)}`}
              style={{
                flex: `${row.revenue_cny} 1 0`,
                background: i < 3 ? `var(--wb-cat-${i + 1})` : 'var(--wb-border-hover)',
              }}
            />
          ))}
        </div>
      )}
      <div className="wb-mix-key">
        {items.slice(0, 3).map((row, i) => (
          <Tooltip key={row.country} title={`${row.label || row.country} · ${formatCnyExact(row.revenue_cny)} · ${formatPct(row.share_pct)}`}>
            <span>
              {canStack && <i style={{ background: `var(--wb-cat-${i + 1})` }} />}
              {row.label || row.country}
              <strong>{canStack ? formatPct(row.share_pct, 1) : formatCnyExact(row.revenue_cny)}</strong>
            </span>
          </Tooltip>
        ))}
        {items.length > 3 && (
          <Tooltip title={items.slice(3).map((row) => (
            <div key={row.country}>{row.label || row.country} · {formatCnyExact(row.revenue_cny)} · {formatPct(row.share_pct)}</div>
          ))}>
            <span tabIndex={0}>
              {canStack && <i style={{ background: 'var(--wb-border-hover)' }} />}
              其余 {items.length - 3} 国
            </span>
          </Tooltip>
        )}
      </div>
    </>
  )
}

function ShopLossBreakdown({ shops, onNavigate }: {
  shops: CockpitInsights['shops']
  onNavigate: OverviewVisualsProps['onNavigate']
}) {
  // 服务端按统计期内真实一毛升序返回至多 5 家。分母只含这份榜单，不代表全盘。
  const losses = shops.loss_top.filter((shop) =>
    Number.isFinite(shop.real_profit_cny) && shop.real_profit_cny < 0,
  )
  const first = losses[0]
  if (!first) {
    return (
      <>
        <h2 className="wb-board-title">亏损店铺</h2>
        <p className="wb-visual-note">{shops.ranking.revenue.length
          ? '该统计期内没有真实一毛为负的店铺'
          : '该统计期暂无店铺发货数据'}</p>
      </>
    )
  }

  const totalCents = losses.reduce((sum, shop) => sum + Math.round(-shop.real_profit_cny * 100), 0)
  return (
    <>
      <div className="wb-visual-heading">
        <h2 className="wb-board-title">亏损最多的店铺</h2>
        <span>真实一毛 · 占上榜 {losses.length} 家亏损总额</span>
      </div>
      {losses.map((shop) => {
        const share = totalCents ? Math.round(-shop.real_profit_cny * 100) / totalCents * 100 : null
        const pct = share !== null && share > 0 && share < 0.05 ? '<0.1%'
          : share !== null && share < 100 && share >= 99.95 ? '>99.9%' : formatPct(share, 1)
        const owner = shop.owner_name || '待确认'
        return (
          <div key={shop.shop_name}>
            <button
              type="button"
              className="wb-loss-shop"
              aria-label={`查看 ${shop.shop_name} 的店铺经营，真实一毛 ${formatCnyExact(shop.real_profit_cny)}，占榜内亏损 ${pct}`}
              title={`查看店铺经营 · ${shop.shop_name} · 运营 ${owner} · 发货收入 ${formatCnyExact(shop.revenue_cny)} · 真实一毛率 ${formatPct(shop.real_margin_pct)}`}
              onClick={() => onNavigate('perf.shops', { q: shop.shop_name })}
            >
              <span className="wb-loss-name">{shop.shop_name}</span>
              <span className="wb-loss-track" aria-hidden="true"><i style={{ width: `${share ?? 0}%` }} /></span>
              <span>{pct}</span>
              <strong>{formatCnyExact(shop.real_profit_cny)}</strong>
            </button>
            {shop === first && (
              <div className="wb-loss-owner">
                <span>运营 {owner}</span>
                <span>真实一毛率 {formatPct(shop.real_margin_pct)}</span>
                {shop.dispatched_item_id && <span>已在流转 #{shop.dispatched_item_id}</span>}
              </div>
            )}
          </div>
        )
      })}
    </>
  )
}

export function OverviewVisuals({
  insights, isLoading, isFetching, isError, error, onRetry, onNavigate,
}: OverviewVisualsProps) {
  if (!insights) {
    if (isLoading) {
      return (
        <div className="wb-visual-grid" aria-busy="true" aria-label="加载发货趋势与经营分布">
          {[0, 1].map((i) => (
            <div key={i} className="wb-board-card wb-visual-card"><Skeleton paragraph={{ rows: 4 }} /></div>
          ))}
        </div>
      )
    }
    return (
      <div className="wb-board-card wb-visual-card">
        {isError
          ? <ErrorState title="发货趋势与经营分布加载失败" error={error} onRetry={onRetry} />
          : <EmptyState title="暂无经营趋势" hint="请尝试其他业务日或筛选条件。" />}
      </div>
    )
  }

  const countries = insights.countries.items
  return (
    <div className="wb-visual-grid" aria-busy={isFetching}>
      <section className="wb-board-card wb-visual-card" aria-label="近 7 天发货趋势">
        <div className="wb-visual-heading">
          <h2 className="wb-board-title">近 7 天发货趋势</h2>
          <span>{insights.trend.basis_label || '发货日口径 · F01'}</span>
        </div>
        <DualAxisTrendChart trend={insights.trend} />
      </section>
      <section className="wb-board-card wb-visual-card" aria-label="国家收入与亏损店铺">
        <div className="wb-visual-heading">
          <h2 className="wb-board-title">各国发货收入</h2>
          <span>{insights.period.label}</span>
        </div>
        <RevenueMix items={countries} />
        <div className="wb-visual-losses">
          <ShopLossBreakdown shops={insights.shops} onNavigate={onNavigate} />
        </div>
      </section>
    </div>
  )
}
