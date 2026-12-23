import { useState } from 'react'
import { Button, Segmented } from 'antd'
import { COUNTRY_CN } from '../../../utils/format'
import { MetricBars } from '../../MetricBars'
import type { PreWarningTopTableProps } from './PreWarningTopTable'
import { formatCnyExact, formatQty } from './palletFormatters'
import './preWarningPriority.css'

type PriorityProps = Pick<PreWarningTopTableProps, 'rows' | 'isOperator' | 'onDispatchRows' | 'onFocusTask'>

export function PreWarningPriority({ rows, isOperator, onDispatchRows, onFocusTask }: PriorityProps) {
  const [order, setOrder] = useState<'amount' | 'days'>('amount')
  const [selected, setSelected] = useState<number>()
  if (!rows.length) return null

  // 服务端仅返回金额榜。稳定排序让同一天数的 SKU 仍按预估金额排列。
  const ranked = order === 'amount' ? rows : [...rows].sort((a, b) =>
    (a.days_to_threshold ?? Infinity) - (b.days_to_threshold ?? Infinity))
  const visible = ranked.slice(0, 5)
  const current = visible.find((row) => row.sku_record_id === selected) ?? visible[0]
  const activeTask = current.dispatched_item_id

  return (
    <section className="wb-priority" aria-label="30 天准计提预警">
      <div className="wb-priority-heading">
        <strong>30 天准计提预警</strong>
        <Segmented<'amount' | 'days'>
          size="small"
          aria-label="预警榜排序"
          value={order}
          options={[
            { value: 'amount', label: '金额优先' },
            { value: 'days', label: '临近门槛' },
          ]}
          onChange={(next) => {
            setOrder(next)
            setSelected(undefined)
          }}
        />
      </div>
      <MetricBars
        title={`仅在预估新增金额前 ${rows.length} 条中排序`}
        note={`展示 ${visible.length} 条 · 点选 SKU 查看明细`}
        color="var(--wb-warning-fill)"
        rows={visible.map((row) => ({
          key: row.sku_record_id,
          label: `${row.sku} · ${COUNTRY_CN[row.country] || row.country}`,
          value: row.projected_prov_amount_cny,
          formatted: formatCnyExact(row.projected_prov_amount_cny, 2),
          detail: (
            <span aria-current={row === current || undefined}>
              {Number.isFinite(row.days_to_threshold) ? `还剩 ${row.days_to_threshold} 天` : '天数待核实'}
            </span>
          ),
          onSelect: () => setSelected(row.sku_record_id),
        }))}
      />
      <div className="wb-priority-info" aria-live="polite">
        <div>
          {current === visible[0] && (
            <span className="wb-priority-reason">{order === 'days' ? '榜内最临近门槛' : '预估新增金额最高'}</span>
          )}
          <strong>{current.sku} · {COUNTRY_CN[current.country] || current.country}</strong>
          <span> · {current.shop_name || '店铺待核实'} · {current.operator_name || '未归属'}</span>
          <div className="wb-num">
            海外在库 {formatQty(current.overseas_onhand_qty)} 件 · 保留 {formatQty(current.retain_qty, 1)} 件
          </div>
        </div>
        {activeTask ? (
          <Button size="small" disabled={!onFocusTask} onClick={() => onFocusTask?.(activeTask)}>
            已在流转 #{activeTask}
          </Button>
        ) : (
          <Button size="small" onClick={() => onDispatchRows([current])}>
            {isOperator ? '加入待办' : '派单'}
          </Button>
        )}
      </div>
    </section>
  )
}
