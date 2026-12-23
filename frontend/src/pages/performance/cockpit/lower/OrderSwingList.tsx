import React from 'react'
import { FallOutlined, RiseOutlined, SendOutlined } from '@ant-design/icons'
import { Button, Tooltip } from 'antd'
import type {
  CockpitHeatmap,
  CockpitPeriod,
  OrderSwingRow,
} from '../../../../types/cockpit'
import type { DispatchDraft } from '../../../../types/navigation'
import { COUNTRY_CN } from '../../../../utils/format'
import {
  formatCount,
  formatSignedCount,
  formatSignedPct,
  getDispatchActionLabel,
} from './lowerFormat'

export interface OrderSwingListProps {
  orderSwings: CockpitHeatmap['order_swings']
  period: CockpitPeriod
  canDispatch: boolean
  focusedRowKey: string | null
  registerRowRef: (rowKey: string, el: HTMLTableRowElement | null) => void
  onOpenShop: (shopName: string) => void
  onDispatch: (drafts: DispatchDraft[]) => void
}

type SwingKind = 'surge' | 'drop'

export const OrderSwingList: React.FC<OrderSwingListProps> = ({
  orderSwings,
  period,
  canDispatch,
  focusedRowKey,
  registerRowRef,
  onOpenShop,
  onDispatch,
}) => {
  const actionLabel = getDispatchActionLabel(canDispatch)

  const handleDispatch = (kind: SwingKind, row: OrderSwingRow) => {
    const board = kind === 'surge' ? 'order_surge' : 'order_drop'
    const prefix = kind === 'surge' ? '跟进订单激增店铺' : '排查订单骤减店铺'
    const pctText = row.delta_pct === null ? '—' : formatSignedPct(row.delta_pct)
    const draft: DispatchDraft = {
      source_category: 'risk_alert',
      assignee_name: row.owner_name,
      title: `${prefix} ${row.shop_name}（当期 ${formatCount(row.current_orders)} 单，较基准 ${pctText}）`,
      shop_name: row.shop_name,
      country: row.country,
      platform: row.platform,
      note: `${orderSwings.basis_label}，当期 ${formatCount(row.current_orders)} 单，${orderSwings.baseline_label} ${formatCount(row.baseline_orders, 1)} 单，变化 ${formatSignedCount(row.delta, 1)} 单（${pctText}）`,
      ref_key: row.row_key,
      data_page: 'perf.overview',
      highlight_key: row.row_key,
      baseline_metric_label: '订单数',
      baseline_metric_value: `${formatCount(row.current_orders)}（基准 ${formatCount(row.baseline_orders, 1)}）`,
      extra: {
        board,
        date: period.anchor_date,
        granularity: period.granularity,
      },
    }
    onDispatch([draft])
  }

  const renderCard = (kind: SwingKind, rows: OrderSwingRow[]) => {
    const isSurge = kind === 'surge'
    const title = isSurge ? '订单激增 TOP5' : '订单骤减 TOP5'
    const valueColor = isSurge ? 'var(--wb-success-fg)' : 'var(--wb-danger-fg)'

    return (
      <div className="cockpit-swing-card">
        <div className="cockpit-swing-head">
          <div className="cockpit-swing-title">
            <span
              className={
                isSurge ? 'cockpit-swing-tag-surge' : 'cockpit-swing-tag-drop'
              }
            >
              {isSurge ? <RiseOutlined /> : <FallOutlined />}
              <span>{isSurge ? '激增' : '骤减'}</span>
            </span>
            <span>{title}</span>
          </div>
          <span
            className="wb-num"
            style={{ fontSize: 11, color: 'var(--wb-text-3)' }}
          >
            对比：{orderSwings.baseline_label}
          </span>
        </div>

        {rows.length === 0 ? (
          <div
            style={{
              padding: '20px 12px',
              textAlign: 'center',
              fontSize: 12,
              color: 'var(--wb-text-2)',
              border: '1px solid var(--wb-border)',
              borderRadius: 'var(--wb-radius)',
              background: 'var(--wb-surface-subtle)',
            }}
          >
            {isSurge
              ? `当期暂无满足 ≥ ${orderSwings.min_orders} 单门槛的订单激增店铺`
              : `当期暂无满足 ≥ ${orderSwings.min_orders} 单门槛的订单骤减店铺`}
          </div>
        ) : (
          <div className="cockpit-lower-table-wrap">
            <table className="cockpit-lower-table">
              <thead>
                <tr>
                  <th className="sticky-col" style={{ minWidth: 164 }}>
                    店铺（负责人）
                  </th>
                  <th className="num" style={{ minWidth: 68 }}>
                    当期订单
                  </th>
                  <th className="num" style={{ minWidth: 68 }}>
                    基准均值
                  </th>
                  <th className="num" style={{ minWidth: 66 }}>
                    变化量
                  </th>
                  <th className="num" style={{ minWidth: 74 }}>
                    变化率
                  </th>
                  <th className="center" style={{ minWidth: 96 }}>
                    操作
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const isFocused = focusedRowKey === row.row_key
                  const countryLabel = COUNTRY_CN[row.country] || row.country
                  return (
                    <tr
                      key={row.row_key}
                      ref={(el) => registerRowRef(row.row_key, el)}
                      className={isFocused ? 'cockpit-row-focused' : undefined}
                      data-focused={isFocused ? 'true' : undefined}
                    >
                      <td className="sticky-col">
                        <div>
                          <button
                            type="button"
                            className="cockpit-shop-link"
                            onClick={() => onOpenShop(row.shop_name)}
                          >
                            {row.shop_name}
                          </button>
                        </div>
                        <div className="cockpit-sku-sub">
                          <span>
                            {row.platform} · {countryLabel} ·{' '}
                            {row.owner_name || '未分配'}
                          </span>
                        </div>
                      </td>
                      <td className="num" style={{ fontWeight: 600 }}>
                        {formatCount(row.current_orders)}
                      </td>
                      <td className="num" style={{ color: 'var(--wb-text-2)' }}>
                        {formatCount(row.baseline_orders, 1)}
                      </td>
                      <td className="num" style={{ color: valueColor, fontWeight: 600 }}>
                        {formatSignedCount(row.delta, 1)}
                      </td>
                      <td className="num" style={{ color: valueColor, fontWeight: 600 }}>
                        {row.delta_pct === null ? (
                          <Tooltip title="基准均值为 0，无法计算变化率">
                            <span style={{ color: 'var(--wb-text-2)', cursor: 'help' }}>
                              —
                            </span>
                          </Tooltip>
                        ) : (
                          formatSignedPct(row.delta_pct)
                        )}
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
                            style={{ padding: '0 4px', fontSize: 12 }}
                            onClick={() => handleDispatch(kind, row)}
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
      </div>
    )
  }

  return (
    <div className="cockpit-swing-block">
      <div className="cockpit-lower-header">
        <div className="cockpit-lower-title-group">
          <h4 className="cockpit-lower-title" style={{ fontSize: 13 }}>
            订单异动 TOP5（激增 / 骤减）
          </h4>
        </div>
        <div className="cockpit-lower-meta">
          <span className="cockpit-lower-pill">{orderSwings.basis_label}</span>
          <span className="cockpit-lower-pill">
            基准：{orderSwings.baseline_label}
          </span>
          <span className="cockpit-lower-pill wb-num">
            门槛 ≥ {orderSwings.min_orders} 单
          </span>
        </div>
      </div>

      <div className="cockpit-swing-grid">
        {renderCard('surge', orderSwings.surge)}
        {renderCard('drop', orderSwings.drop)}
      </div>
    </div>
  )
}
