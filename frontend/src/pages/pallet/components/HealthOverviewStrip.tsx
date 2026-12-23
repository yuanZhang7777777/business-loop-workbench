import React from 'react'
import { Tooltip } from 'antd'
import { KpiCard, RedLineProgress, StatusLight } from '../../../components/shared'
import type { PalletHealthSummary, ProvisionRuleInfo } from '../../../types/pallet'
import {
  formatCnyExact,
  formatCnyKpi,
  formatQty,
  formatTurnoverDays,
  getLightStatusText,
} from './palletFormatters'

export interface HealthOverviewStripProps {
  summary: PalletHealthSummary
  rule: ProvisionRuleInfo
  onJumpPreWarning: () => void
  onJumpAccrued: () => void
}

export const HealthOverviewStrip: React.FC<HealthOverviewStripProps> = ({
  summary,
  rule,
  onJumpPreWarning,
  onJumpAccrued,
}) => {
  const revLimit = rule.targets?.prov_to_revenue_max_pct ?? 2.0
  const stockLimit = rule.targets?.prov_to_stock_max_pct ?? 15.0
  const watchRatio = rule.targets?.watch_ratio ?? 0.8
  const revDays = rule.revenue_window_days ?? 30

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {/* 第一行：双红线进度卡（5 秒早会扫视核心结论） */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
          gap: 12,
        }}
      >
        <div className="wb-surface-card" style={{ padding: '14px 16px' }}>
          <RedLineProgress
            label={`目标 1：月度计提 / 近${revDays}天收入`}
            valuePct={summary.prov_to_revenue_pct}
            limitPct={revLimit}
            watchRatio={watchRatio}
            status={summary.revenue_target_status}
            extraNote={`近${revDays}天收入 ${formatCnyKpi(summary.revenue_30d_cny)}`}
          />
        </div>

        <div className="wb-surface-card" style={{ padding: '14px 16px' }}>
          <RedLineProgress
            label="目标 2：月度计提 / 海外在库金额"
            valuePct={summary.prov_to_stock_pct}
            limitPct={stockLimit}
            watchRatio={watchRatio}
            status={summary.stock_target_status}
            extraNote={`海外在库 ${formatCnyKpi(summary.overseas_onhand_value_cny)}`}
          />
        </div>
      </div>

      {/* 第二行：关键金额与周转 KPI 卡 */}
      <div className="wb-kpi-auto-grid">
        <KpiCard
          title="本月预估月度计提"
          status={summary.overall_status}
          meta={<StatusLight status={summary.overall_status} text={getLightStatusText(summary.overall_status)} compact />}
          value={
            <Tooltip title={`精确金额：${formatCnyExact(summary.prov_amount_cny, 2)}（点击查看本月月度计提款明细）`}>
              <span>{formatCnyKpi(summary.prov_amount_cny)}</span>
            </Tooltip>
          }
          sub={
            <>
              <span>涉及 {formatQty(summary.prov_sku_count)} 款 SKU</span>
              <span style={{ color: 'var(--wb-primary)' }}>查看月度计提款</span>
            </>
          }
          onClick={onJumpAccrued}
        />

        <KpiCard
          title="30天准计提"
          status={summary.pre_warning_amount_cny > 0 ? 'amber' : 'green'}
          meta={
            <StatusLight
              status={summary.pre_warning_amount_cny > 0 ? 'amber' : 'green'}
              text={summary.pre_warning_sku_count > 0 ? '即将跨线' : '暂无预警'}
              compact
            />
          }
          value={
            <Tooltip title={`30 天内跨过 60 天门槛上限预估：${formatCnyExact(summary.pre_warning_amount_cny, 2)}`}>
              <span>{formatCnyKpi(summary.pre_warning_amount_cny)}</span>
            </Tooltip>
          }
          sub={
            <>
              <span>{formatQty(summary.pre_warning_sku_count)} 款 SKU（上架 31–60 天）</span>
              <span style={{ color: 'var(--wb-primary)' }}>筛查明细</span>
            </>
          }
          onClick={onJumpPreWarning}
        />

        <KpiCard
          title="全盘在库货值"
          status="blue"
          value={
            <Tooltip
              title={`全盘货值：${formatCnyExact(summary.total_stock_value_cny, 2)}；其中海外在库：${formatCnyExact(summary.overseas_onhand_value_cny, 2)}`}
            >
              <span>{formatCnyKpi(summary.total_stock_value_cny)}</span>
            </Tooltip>
          }
          sub={
            <>
              <span>海外在库 {formatCnyKpi(summary.overseas_onhand_value_cny)}</span>
              <span>在册 {formatQty(summary.sku_count)} SKU</span>
            </>
          }
        />

        <KpiCard
          title="在库周转 / 总周转"
          status={
            summary.onhand_turnover_days === null
              ? 'gray'
              : summary.onhand_turnover_days > 150
                ? 'red'
                : summary.onhand_turnover_days > 90
                  ? 'amber'
                  : 'green'
          }
          value={
            <Tooltip title="在库周转 = 海外在库件数 / 日单销；总周转含在途库存；零动销显示 —（零动销）">
              <span>{formatTurnoverDays(summary.onhand_turnover_days)}</span>
            </Tooltip>
          }
          sub={
            <>
              <span>总周转（含在途）：{formatTurnoverDays(summary.total_turnover_days)}</span>
            </>
          }
        />
      </div>
    </div>
  )
}
