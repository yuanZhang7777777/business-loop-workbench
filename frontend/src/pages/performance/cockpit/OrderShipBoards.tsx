import React, { useMemo } from 'react'
import { Space, Spin } from 'antd'
import { EmptyState, ErrorState, PageSkeleton } from '../../../components/shared'
import type { CockpitSummary, OrderRow, ShipmentRow } from '../../../types/cockpit'
import { MetricMatrix, type MetricCellSpec } from './MetricMatrix'

interface OrderShipBoardsProps {
  summary?: CockpitSummary
  isLoading: boolean
  isFetching: boolean
  isError: boolean
  error: unknown
  onRetry: () => void
}

export const OrderShipBoards: React.FC<OrderShipBoardsProps> = ({
  summary,
  isLoading,
  isFetching,
  isError,
  error,
  onRetry,
}) => {
  const rules = summary?.meta.rules || {
    loss_order_share_redline_pct: 8.0,
    loss_amount_share_redline_pct: 0.8,
    watch_ratio: 0.8,
    noise_min_revenue_cny: 100.0,
  }

  const orderColumns = useMemo<MetricCellSpec<OrderRow>[]>(
    () => [
      {
        key: 'order_cnt',
        title: '订单数',
        kind: 'count',
        getMetric: (r) => r.order_cnt,
      },
      {
        key: 'order_amount_cny',
        title: '订单金额(¥)',
        kind: 'cny',
        getMetric: (r) => r.order_amount_cny,
      },
      {
        key: 'revised_profit_cny',
        title: '修正毛利(¥)',
        kind: 'cny',
        getMetric: (r) => r.revised_profit_cny,
      },
      {
        key: 'revised_margin_pct',
        title: '毛利率',
        titleTooltip: '修正毛利 / 订单金额',
        kind: 'pct',
        getMetric: (r) => r.revised_margin_pct,
      },
      {
        key: 'avg_order_value_cny',
        title: '客单价(¥)',
        titleTooltip: '订单金额 / 订单数',
        kind: 'aov',
        getMetric: (r) => r.avg_order_value_cny,
      },
      {
        key: 'loss_order_cnt',
        title: '亏损订单数',
        titleTooltip: `亏损订单占比 = 亏损订单数 / 订单数，红线 ${rules.loss_order_share_redline_pct}%`,
        kind: 'count',
        wide: true,
        getMetric: (r) => r.loss_order_cnt,
        getRedline: (r) => ({
          shareMetric: r.loss_order_share_pct,
          status: r.loss_order_status,
          redlinePct: rules.loss_order_share_redline_pct,
          watchRatio: rules.watch_ratio,
        }),
      },
      {
        key: 'loss_amount_cny',
        title: '亏损金额(¥)',
        titleTooltip: `亏损金额占比 = |亏损金额| / 订单金额，红线 ${rules.loss_amount_share_redline_pct}%`,
        kind: 'cny',
        wide: true,
        getMetric: (r) => r.loss_amount_cny,
        getRedline: (r) => ({
          shareMetric: r.loss_amount_share_pct,
          status: r.loss_amount_status,
          redlinePct: rules.loss_amount_share_redline_pct,
          watchRatio: rules.watch_ratio,
        }),
      },
    ],
    [rules.loss_order_share_redline_pct, rules.loss_amount_share_redline_pct, rules.watch_ratio],
  )

  const shipmentColumns = useMemo<MetricCellSpec<ShipmentRow>[]>(
    () => [
      {
        key: 'revenue_cny',
        title: '总收入(¥)',
        kind: 'cny',
        getMetric: (r) => r.revenue_cny,
      },
      {
        key: 'order_cnt',
        title: '订单量',
        kind: 'count',
        getMetric: (r) => r.order_cnt,
      },
      {
        key: 'gross_profit_cny',
        title: '一次毛利(¥)',
        titleTooltip: '发货修正毛利',
        kind: 'cny',
        getMetric: (r) => r.gross_profit_cny,
      },
      {
        key: 'gross_margin_pct',
        title: '一次毛利率',
        titleTooltip: '一次毛利 / 总收入',
        kind: 'pct',
        getMetric: (r) => r.gross_margin_pct,
      },
      {
        key: 'ad_spend_cny',
        title: '广告消耗(¥)',
        titleTooltip: '发货日产品广告消耗（人民币口径）',
        kind: 'cny',
        getMetric: (r) => r.ad_spend_cny,
      },
      {
        key: 'real_profit_cny',
        title: '真实一毛(¥)',
        titleTooltip: '死库前毛利（扣除广告消耗后）',
        kind: 'cny',
        getMetric: (r) => r.real_profit_cny,
      },
      {
        key: 'real_margin_pct',
        title: '真实一毛率',
        titleTooltip: '真实一毛 / 总收入',
        kind: 'pct',
        getMetric: (r) => r.real_margin_pct,
      },
    ],
    [],
  )

  if (isLoading && !summary) {
    return (
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        <PageSkeleton variant="table" />
        <PageSkeleton variant="table" />
      </Space>
    )
  }

  if (isError && !summary) {
    return <ErrorState title="订单与发货指标加载失败" error={error} onRetry={onRetry} />
  }

  if (!summary) {
    return (
      <EmptyState
        title="暂无订单与发货数据"
        hint="请尝试切换日期或放宽平台、主管、站点等筛选条件。"
      />
    )
  }

  const orderRows = summary.orders?.rows || []
  const shipRows = summary.shipments?.rows || []
  const ordersAllEmpty =
    orderRows.length === 0 || orderRows.every((r) => r.order_cnt.value === null && r.order_amount_cny.value === null)
  const shipsAllEmpty =
    shipRows.length === 0 || shipRows.every((r) => r.revenue_cny.value === null && r.order_cnt.value === null)

  return (
    <Spin spinning={isFetching}>
      <Space direction="vertical" size={12} style={{ width: '100%' }}>
        {/* 板块 1：订单数据 */}
        <section className="wb-board-card" aria-label="订单数据">
          <div className="wb-board-header">
            <div className="wb-board-title-group">
              <h2 className="wb-board-title">订单数据</h2>
              <span className="wb-basis-tag">
                {summary.orders?.basis_label || '下单日口径 · O01 + 发货亏损率'}
              </span>
            </div>
            <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>
              全量 = 海外仓 + 直发仓 · 统计期 {summary.period.label}
            </span>
          </div>
          <div className="wb-board-body">
            {ordersAllEmpty ? (
              <EmptyState
                title="当前筛选条件下暂无订单数据"
                hint="请尝试切换其他业务日或放宽平台、站点、销售员筛选。"
              />
            ) : (
              <MetricMatrix rows={orderRows} columns={orderColumns} period={summary.period} />
            )}
          </div>
        </section>

        {/* 板块 2：发货数据 */}
        <section className="wb-board-card" aria-label="发货数据">
          <div className="wb-board-header">
            <div className="wb-board-title-group">
              <h2 className="wb-board-title">发货数据</h2>
              <span className="wb-basis-tag">
                {summary.shipments?.basis_label || '发货日口径 · F01 · 人民币 ¥'}
              </span>
            </div>
            <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>
              全量 = 海外仓 + 直发仓 · 统计期 {summary.period.label}
            </span>
          </div>
          <div className="wb-board-body">
            {shipsAllEmpty ? (
              <EmptyState
                title="当前筛选条件下暂无发货数据"
                hint="请尝试切换其他业务日或放宽平台、站点、销售员筛选。"
              />
            ) : (
              <MetricMatrix rows={shipRows} columns={shipmentColumns} period={summary.period} />
            )}
          </div>
        </section>
      </Space>
    </Spin>
  )
}
