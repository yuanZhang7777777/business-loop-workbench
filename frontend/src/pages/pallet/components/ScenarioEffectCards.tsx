import React from 'react'
import { Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { EmptyState, StatusLight } from '../../../components/shared'
import type {
  RepriceScenario,
  RepriceScenarioMetric,
  RepriceScenarioSiteStat,
  RepriceScenarioTier,
} from '../../../types/pallet'
import { TrajectoryChart } from './TrajectoryChart'
import {
  formatCnyExact,
  formatPct,
  formatQty,
  formatSignedPct,
  formatSignedPp,
} from './palletFormatters'

export interface ScenarioEffectCardsProps {
  scenarios: RepriceScenario[]
  sourceMissingMessage?: string
}

const PENDING_FIELD_LABELS: Record<string, string> = {
  delta_profit_yuan: '利润增量(¥)',
  weighted_margin_post: '调后加权毛利率',
  sum_profit_post: '调后总利润(¥)',
  delta_weighted_margin_pp: '加权毛利率变化(pp)',
  profit_post: '调后利润额',
  margin_post: '调后毛利率',
}

function formatMetricValue(val: number | null | undefined, unit?: string): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  if (unit === 'pct') return `${val.toFixed(2)}%`
  if (unit === 'pp') return formatSignedPp(val, 2)
  if (unit === 'days') return `${val.toFixed(1)} 天`
  if (unit === 'cny') return formatCnyExact(val, 2)
  if (unit === 'qty') return formatQty(val)
  return val.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

/** §6.5 涨跌着色看业务好坏方向：日销/去化/毛利/留存上升为绿，周转天数上升为红 */
function getHeadlineColor(scenarioKey: string, val: number | null): string {
  if (val === null || !Number.isFinite(val)) return 'var(--wb-text-3)'
  if (scenarioKey === 'small_profit_raise') {
    // 销量留存率：≥80% 绿，60~80% 琥珀，<60% 红
    if (val >= 80) return 'var(--wb-success-fg)'
    if (val >= 60) return 'var(--wb-warning-fg)'
    return 'var(--wb-danger-fg)'
  }
  if (val > 0) return 'var(--wb-success-fg)'
  if (val < 0) return 'var(--wb-danger-fg)'
  return 'var(--wb-text)'
}

function getMetricDeltaColor(metricKey: string, diff: number): string {
  const lowerIsBetter = metricKey.includes('turnover') || metricKey.includes('days') || metricKey.includes('loss')
  if (diff === 0) return 'var(--wb-text-2)'
  const good = lowerIsBetter ? diff < 0 : diff > 0
  return good ? 'var(--wb-success-fg)' : 'var(--wb-danger-fg)'
}

const tierColumns: ColumnsType<RepriceScenarioTier> = [
  {
    title: '清仓档位',
    dataIndex: 'tier',
    key: 'tier',
    ellipsis: true,
    render: (t: string) => <span style={{ fontWeight: 500 }}>{t}</span>,
  },
  {
    title: 'SKU',
    dataIndex: 'sku_count',
    key: 'sku_count',
    align: 'right',
    width: 64,
    render: (v: number) => <span className="wb-num-right">{formatQty(v)}</span>,
  },
  {
    title: '成功链接',
    dataIndex: 'succeeded_links',
    key: 'succeeded_links',
    align: 'right',
    width: 82,
    render: (v: number) => <span className="wb-num-right">{formatQty(v)}</span>,
  },
  {
    title: '日销变化',
    dataIndex: 'delta_daily_pct',
    key: 'delta_daily_pct',
    align: 'right',
    width: 82,
    render: (v: number | null) => (
      <span
        className="wb-num-right"
        style={{
          fontWeight: 600,
          color:
            v === null
              ? 'var(--wb-text-3)'
              : v > 0
                ? 'var(--wb-success-fg)'
                : v < 0
                  ? 'var(--wb-danger-fg)'
                  : 'var(--wb-text)',
        }}
      >
        {formatSignedPct(v)}
      </span>
    ),
  },
]

const siteColumns: ColumnsType<RepriceScenarioSiteStat> = [
  {
    title: '站点',
    dataIndex: 'site',
    key: 'site',
    render: (s: string) => <span style={{ fontWeight: 500 }}>{s}</span>,
  },
  {
    title: 'SKU 数',
    dataIndex: 'sku_count',
    key: 'sku_count',
    align: 'right',
    width: 78,
    render: (v: number) => <span className="wb-num-right">{formatQty(v)}</span>,
  },
  {
    title: '日销变化',
    dataIndex: 'delta_daily_pct',
    key: 'delta_daily_pct',
    align: 'right',
    width: 92,
    render: (v: number | null) => (
      <span
        className="wb-num-right"
        style={{
          fontWeight: 600,
          color:
            v === null
              ? 'var(--wb-text-3)'
              : v > 0
                ? 'var(--wb-success-fg)'
                : v < 0
                  ? 'var(--wb-danger-fg)'
                  : 'var(--wb-text)',
        }}
      >
        {formatSignedPct(v)}
      </span>
    ),
  },
]

const ScenarioCard: React.FC<{ scenario: RepriceScenario }> = ({ scenario }) => {
  const headline = scenario.headline
  const effPct = headline?.effective_pct ?? null
  const ctrlPct = headline?.control_pct ?? null
  const deltaPp =
    effPct !== null && ctrlPct !== null && Number.isFinite(effPct) && Number.isFinite(ctrlPct)
      ? effPct - ctrlPct
      : null

  const isRetention = scenario.key === 'small_profit_raise'
  const headlineText = isRetention ? formatPct(effPct) : formatSignedPct(effPct)

  const renderMetricRow = (m: RepriceScenarioMetric) => {
    const isNullEff = m.effective === null || m.effective === undefined
    const diff =
      m.effective !== null &&
      m.effective !== undefined &&
      m.control !== null &&
      m.control !== undefined &&
      Number.isFinite(m.effective) &&
      Number.isFinite(m.control)
        ? m.effective - m.control
        : null

    return (
      <div
        key={m.key}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          padding: '5px 8px',
          borderRadius: 'var(--wb-radius-sm)',
          background: 'var(--wb-surface-subtle)',
          fontSize: 12,
        }}
      >
        <span style={{ color: 'var(--wb-text-2)' }}>{m.label}</span>
        <span className="wb-num" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          {isNullEff ? (
            <Tooltip title="该指标待下期周报数据回填，当前不以 0 替代">
              <span style={{ color: 'var(--wb-text-3)' }}>—（待下期周报回填）</span>
            </Tooltip>
          ) : (
            <strong style={{ color: 'var(--wb-text)' }}>{formatMetricValue(m.effective, m.unit)}</strong>
          )}
          {m.control !== null && m.control !== undefined && (
            <span style={{ color: 'var(--wb-text-2)', fontSize: 11 }}>
              对照 {formatMetricValue(m.control, m.unit)}
              {diff !== null && (
                <span style={{ marginLeft: 4, fontWeight: 600, color: getMetricDeltaColor(m.key, diff) }}>
                  ({diff > 0 ? '+' : ''}
                  {diff.toFixed(m.unit === 'days' ? 1 : 2)}
                  {m.unit === 'pct' ? 'pp' : m.unit === 'days' ? '天' : ''})
                </span>
              )}
            </span>
          )}
        </span>
      </div>
    )
  }

  return (
    <div
      className="wb-surface-card"
      style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '14px 16px' }}
    >
      {/* 卡片顶栏 */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8 }}>
        <div>
          <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>{scenario.label}</div>
          <div className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)', marginTop: 2 }}>
            {formatQty(scenario.sku_count)} SKU · 成功 {formatQty(scenario.succeeded_links)} 链
            {scenario.failed_links !== null && scenario.failed_links > 0
              ? ` · 失败 ${formatQty(scenario.failed_links)}`
              : ''}
          </div>
        </div>
        <Tag style={{ margin: 0, fontSize: 11 }} className="wb-num">
          均调价 {formatSignedPct(scenario.avg_price_change_pct)}
        </Tag>
      </div>

      {/* 生效组 vs 锁价对照组主结论块 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: ctrlPct !== null ? '1fr 1fr' : '1fr',
          gap: 8,
          padding: '10px 12px',
          background: 'var(--wb-surface-subtle)',
          border: '1px solid var(--wb-border)',
          borderRadius: 'var(--wb-radius)',
        }}
      >
        <div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>
            生效组 · {headline?.label || '核心效果'}
          </div>
          <div
            className="wb-num"
            style={{
              fontSize: 22,
              fontWeight: 600,
              color: getHeadlineColor(scenario.key, effPct),
              lineHeight: 1.3,
              marginTop: 2,
            }}
          >
            {headlineText}
          </div>
        </div>

        {ctrlPct !== null && (
          <div style={{ borderLeft: '1px solid var(--wb-border)', paddingLeft: 10 }}>
            <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>锁价对照组</div>
            <div
              className="wb-num"
              style={{
                fontSize: 18,
                fontWeight: 600,
                color: getHeadlineColor(scenario.key, ctrlPct),
                lineHeight: 1.35,
                marginTop: 2,
              }}
            >
              {isRetention ? formatPct(ctrlPct) : formatSignedPct(ctrlPct)}
            </div>
            {deltaPp !== null && (
              <div style={{ marginTop: 2 }}>
                <StatusLight
                  status={deltaPp >= 0 ? 'green' : 'red'}
                  text={`净优对照 ${formatSignedPp(deltaPp)}`}
                  compact
                />
              </div>
            )}
          </div>
        )}
      </div>

      {/* 指标行 */}
      {scenario.metrics && scenario.metrics.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
          {scenario.metrics.map(renderMetricRow)}
        </div>
      )}

      {/* 场景 1：T2~T5 四档紧凑表 */}
      {scenario.tiers && scenario.tiers.length > 0 && (
        <div>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text-2)', marginBottom: 4 }}>
            T2 ~ T5 分档效果
          </div>
          <Table<RepriceScenarioTier>
            rowKey="tier"
            size="small"
            pagination={false}
            dataSource={scenario.tiers}
            columns={tierColumns}
          />
        </div>
      )}

      {/* 场景 2：9 日轨迹 SVG 折线图 + 站点对比 */}
      {scenario.trajectory && scenario.trajectory.length > 0 && (
        <div>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text-2)', marginBottom: 4 }}>
            9 日下单量轨迹（调前基线 vs 调后）
          </div>
          <TrajectoryChart data={scenario.trajectory} />
        </div>
      )}

      {scenario.sites && scenario.sites.length > 0 && (
        <div>
          <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text-2)', marginBottom: 4 }}>
            站点效果对比
          </div>
          <Table<RepriceScenarioSiteStat>
            rowKey="site"
            size="small"
            pagination={false}
            dataSource={scenario.sites}
            columns={siteColumns}
          />
        </div>
      )}

      {/* 场景 3：null 利润字段「待下期周报回填」提示 */}
      {scenario.pending_fields && scenario.pending_fields.length > 0 && (
        <div
          style={{
            padding: '7px 10px',
            borderRadius: 'var(--wb-radius)',
            background: 'var(--wb-warning-bg)',
            border: '1px solid #fde68a',
            fontSize: 12,
            color: 'var(--wb-text-2)',
          }}
        >
          <strong style={{ color: 'var(--wb-warning-fg)' }}>待下期周报回填：</strong>
          {scenario.pending_fields
            .map((f) => PENDING_FIELD_LABELS[f] || f)
            .join('、')}{' '}
          当前为 <span className="wb-num">—</span>（周报产出后自动补齐，不按 0 展示）。
        </div>
      )}
    </div>
  )
}

export const ScenarioEffectCards: React.FC<ScenarioEffectCardsProps> = ({
  scenarios,
  sourceMissingMessage,
}) => {
  if (!scenarios || scenarios.length === 0) {
    return (
      <EmptyState
        title="三大调价场景追踪数据未就绪"
        hint={sourceMissingMessage || '数据源尚未产出最新效果追踪回执，请稍后刷新或在后台哨兵页检查。'}
      />
    )
  }

  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))',
        gap: 12,
        alignItems: 'start',
      }}
    >
      {scenarios.map((sc) => (
        <ScenarioCard key={sc.key} scenario={sc} />
      ))}
    </div>
  )
}
