import React from 'react'
import { Tooltip } from 'antd'
import { formatWan } from '../../../api/client'
import { KpiCard, StatusLight } from '../../../components/shared'
import type { OverviewKpis, RiskRadar } from '../../../types/dashboard'
import type { PageKey, Tone } from '../../../types/navigation'
import { formatSignedPp } from '../../../utils/format'

interface OverviewKpiCardsProps {
  kpis: OverviewKpis
  riskRadar: RiskRadar
  onNavigate: (page: PageKey) => void
}

const PROV_STATUS_LABEL: Record<'green' | 'amber' | 'red' | 'gray', string> = {
  green: '双红线达标',
  amber: '临界预警',
  red: '月度计提超线',
  gray: '待核算',
}

export const OverviewKpiCards: React.FC<OverviewKpiCardsProps> = ({ kpis, riskRadar, onNavigate }) => {
  const clearancePace = kpis.clearance_time_progress_pct || 25
  const clearanceRate = kpis.clearance_rate_pct || 0
  const clearanceTone: Tone =
    clearanceRate >= clearancePace ? 'green' : clearanceRate >= clearancePace * 0.75 ? 'amber' : 'red'
  const clearanceLabel =
    clearanceTone === 'green' ? '进度达标' : clearanceTone === 'amber' ? '推进中' : '进度滞后'
  const clearanceColor =
    clearanceTone === 'green'
      ? 'var(--wb-success-fg)'
      : clearanceTone === 'amber'
        ? 'var(--wb-warning-fg)'
        : 'var(--wb-danger-fg)'

  const marginDelta = kpis.deadstock_delta_3d_pp || 0
  const marginTone: Tone = (kpis.deadstock_margin_pct || 0) < 6 ? 'red' : 'green'
  const spotTotal = (kpis.overseas_available_total || 0) + (kpis.public_pool_total || 0)
  const prov = kpis.pallet_provision
  const provTone: Tone = prov?.overall_status || 'blue'

  return (
    <div className="wb-kpi-grid">
      {/* 1. 全量发货营收 & 4 平台分布 */}
      <KpiCard
        title="全量发货营收"
        status="blue"
        meta={
          <span style={{ color: 'var(--wb-text-3)' }}>
            活跃 {kpis.active_shop_count || 0}/{kpis.total_shop_count || 0} 店
          </span>
        }
        value={
          <Tooltip title={`精确金额：¥${Math.round(kpis.revenue_cny || 0).toLocaleString('zh-CN')}`}>
            <span>{formatWan(kpis.revenue_cny || 0)}</span>
          </Tooltip>
        }
        sub={
          <div style={{ width: '100%' }}>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <span>{Number(kpis.order_cnt || 0).toLocaleString('zh-CN')} 单</span>
              <span>客单 ¥{kpis.aov_cny || 0}</span>
            </div>
            {kpis.platform_mix?.length > 0 && (
              <div style={{ display: 'flex', height: 4, borderRadius: 4, overflow: 'hidden', marginTop: 6, gap: 1 }}>
                {kpis.platform_mix.map((pm) => (
                  <Tooltip key={pm.platform} title={`${pm.platform}：${formatWan(pm.revenue_cny)}（${pm.pct}%）`}>
                    <div style={{ width: `${Math.max(4, pm.pct)}%`, background: pm.color }} />
                  </Tooltip>
                ))}
              </div>
            )}
          </div>
        }
        onClick={() => onNavigate('perf.shops')}
      />

      {/* 2. 双毛利率（死库前 / 上线） */}
      <KpiCard
        title="死库前 / 上线毛利率"
        status={marginTone}
        meta={
          <span
            className="wb-num"
            style={{
              color:
                marginDelta <= -2
                  ? 'var(--wb-danger-fg)'
                  : marginDelta >= 2
                    ? 'var(--wb-success-fg)'
                    : 'var(--wb-text-3)',
              fontWeight: Math.abs(marginDelta) >= 2 ? 600 : 400,
            }}
          >
            较3日 {formatSignedPp(marginDelta)}
          </span>
        }
        value={
          <span style={{ color: (kpis.deadstock_margin_pct || 0) < 6 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)' }}>
            {kpis.deadstock_margin_pct ?? 0}%
            <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--wb-text-2)', marginLeft: 6 }}>
              / {kpis.online_margin_pct ?? 0}%
            </span>
          </span>
        }
        sub={
          <>
            <span>正常盘 {kpis.normal_margin_pct ?? 0}%</span>
            <span>清仓盘 {kpis.clearance_margin_pct ?? 0}%</span>
          </>
        }
      />

      {/* 3. 费用率体检 */}
      <KpiCard
        title="关键费率体检"
        status={riskRadar.total_risk_count > 0 ? 'red' : 'green'}
        meta={
          <span
            style={{
              color: riskRadar.total_risk_count > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)',
              fontWeight: 600,
            }}
          >
            {riskRadar.total_risk_count > 0 ? `${riskRadar.total_risk_count} 项>2pp风险` : '全项平稳'}
          </span>
        }
        value={
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 10px', fontSize: 12, fontWeight: 500 }}>
            {(kpis.rate_health || []).slice(0, 4).map((rh) => (
              <div key={rh.key}>
                <span style={{ color: 'var(--wb-text-3)' }}>{rh.label.replace('率', '')} </span>
                <strong style={{ color: rh.is_risk ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>{rh.value_pct}%</strong>
              </div>
            ))}
          </div>
        }
        sub={
          <>
            <span>
              退款率{' '}
              <strong style={{ color: (kpis.refund_rate_pct || 0) >= 6 ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>
                {kpis.refund_rate_pct ?? 0}%
              </strong>
            </span>
            <span>营销率 {kpis.ad_rate_pct ?? 0}%</span>
          </>
        }
      />

      {/* 4. 正常品亏损异常 */}
      <KpiCard
        title="正常品亏损异常"
        status={(kpis.normal_loss_count || 0) > 0 ? 'red' : 'green'}
        meta={<span style={{ color: 'var(--wb-danger-fg)', fontWeight: 500 }}>点看拆因 →</span>}
        value={
          <span style={{ color: (kpis.normal_loss_cny || 0) > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>
            ¥{Math.round(kpis.normal_loss_cny || 0).toLocaleString('zh-CN')}
          </span>
        }
        sub={
          <>
            <span>须整改 {kpis.normal_loss_count || 0} 单</span>
            <span>占正常营收 {kpis.normal_loss_share_pct ?? 0}%</span>
          </>
        }
        onClick={() => onNavigate('loss.shipped')}
      />

      {/* 5. 全量在库货盘 & 月度计提（N3-03 升级，点击直达 pallet.health） */}
      <KpiCard
        title="全量在库货盘 & 月度计提"
        status={provTone}
        meta={
          prov ? (
            <StatusLight status={prov.overall_status} compact text={PROV_STATUS_LABEL[prov.overall_status]} />
          ) : (
            <span style={{ color: 'var(--wb-text-3)' }}>{(kpis.sku_count || 0).toLocaleString('zh-CN')} SKU</span>
          )
        }
        value={
          <Tooltip title={`总货值 ¥${Math.round(kpis.stock_value_cny || 0).toLocaleString('zh-CN')} · 点击查看货盘健康度总览`}>
            <span>
              {formatWan(kpis.stock_value_cny || 0)}
              {prov && (
                <span
                  style={{
                    fontSize: 12,
                    fontWeight: 600,
                    color: prov.prov_amount_cny > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)',
                    marginLeft: 6,
                  }}
                >
                  月度计提 {formatWan(prov.prov_amount_cny)}
                </span>
              )}
            </span>
          </Tooltip>
        }
        sub={
          prov ? (
            <>
              <span>现货 {spotTotal.toLocaleString('zh-CN')} 件</span>
              <span>
                计提/收入{' '}
                <strong
                  style={{
                    color:
                      prov.prov_to_revenue_pct !== null && prov.prov_to_revenue_pct > 2
                        ? 'var(--wb-danger-fg)'
                        : 'var(--wb-text)',
                  }}
                >
                  {prov.prov_to_revenue_pct !== null ? `${prov.prov_to_revenue_pct.toFixed(2)}%` : '—'}
                </strong>
                {' · '}计提/在库{' '}
                <strong
                  style={{
                    color:
                      prov.prov_to_stock_pct !== null && prov.prov_to_stock_pct > 15
                        ? 'var(--wb-danger-fg)'
                        : 'var(--wb-text)',
                  }}
                >
                  {prov.prov_to_stock_pct !== null ? `${prov.prov_to_stock_pct.toFixed(2)}%` : '—'}
                </strong>
              </span>
              <span>30天准计提 {formatWan(prov.pre_warning_amount_cny || 0)}</span>
            </>
          ) : (
            <>
              <span>现货 {spotTotal.toLocaleString('zh-CN')} 件</span>
              <span>12.2 计提名单 {formatWan(kpis.accrual_value_cny || 0)}</span>
            </>
          )
        }
        onClick={() => onNavigate('pallet.health')}
      />

      {/* 6. 清仓进度 & 刊登活跃 */}
      <KpiCard
        title="月清仓 & 刊登活跃"
        status={clearanceTone}
        meta={
          <span style={{ color: clearanceColor, fontWeight: 600 }}>
            {clearanceLabel}
          </span>
        }
        value={
          <span style={{ color: clearanceColor }}>
            {clearanceRate}%
            <span style={{ fontSize: 12, fontWeight: 500, color: 'var(--wb-text-3)', marginLeft: 5 }}>
              应达 {clearancePace}%
            </span>
          </span>
        }
        sub={
          <>
            <span>周刊登 {kpis.weekly_listing_rate_pct ?? 0}%</span>
            <span>7天利用率 {kpis.avg_utilization_7d_pct ?? 0}%</span>
            <span>零单店 {kpis.zero_order_7d_shop_count || 0} 家</span>
          </>
        }
        onClick={() => onNavigate('pallet.clearance')}
      />
    </div>
  )
}
