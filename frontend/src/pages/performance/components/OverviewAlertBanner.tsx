import React from 'react'
import { ReloadOutlined } from '@ant-design/icons'
import { formatWan } from '../../../api/client'
import { StatusLight } from '../../../components/shared'
import type { OverviewResponse } from '../../../types/dashboard'

interface OverviewAlertBannerProps {
  overview?: OverviewResponse
  isLoading: boolean
  isError: boolean
  onRetry: () => void
  onGoRadar: () => void
  onGoPalletHealth: () => void
}

const PROV_STATUS_TEXT: Record<'green' | 'amber' | 'red' | 'gray', string> = {
  green: '双红线达标',
  amber: '临界预警',
  red: '红线超线',
  gray: '待核算',
}

export const OverviewAlertBanner: React.FC<OverviewAlertBannerProps> = ({
  overview,
  isLoading,
  isError,
  onRetry,
  onGoRadar,
  onGoPalletHealth,
}) => {
  if (isError && !overview) {
    return (
      <div className="wb-alert-banner tone-amber" role="status">
        <div className="wb-alert-banner-main">
          <StatusLight status="amber" compact text="红线数据暂不可用" />
          <span className="wb-alert-banner-muted">总览红线摘要拉取失败，不影响综合数据看板使用</span>
        </div>
        <div className="wb-alert-banner-actions">
          <button type="button" className="wb-alert-link-btn" onClick={onRetry}>
            <ReloadOutlined />
            <span>重试</span>
          </button>
          <button type="button" className="wb-alert-link-btn" onClick={onGoPalletHealth}>
            货盘健康度 ↗
          </button>
        </div>
      </div>
    )
  }

  if (isLoading && !overview) {
    return (
      <div className="wb-alert-banner" role="status">
        <div className="wb-alert-banner-main">
          <StatusLight status="gray" compact text="红线体检加载中" />
          <span className="wb-alert-banner-muted">正在拉取 &gt;2pp 风险与月度死库计提双红线状态…</span>
        </div>
        <div className="wb-alert-banner-actions">
          <button type="button" className="wb-alert-link-btn" onClick={onGoRadar}>
            查看风险雷达
          </button>
          <button type="button" className="wb-alert-link-btn" onClick={onGoPalletHealth}>
            货盘健康度 ↗
          </button>
        </div>
      </div>
    )
  }

  const riskCount = overview?.risk_radar?.total_risk_count ?? 0
  const prov = overview?.kpis?.pallet_provision
  const provStatus = prov?.overall_status ?? 'gray'
  const allPass = riskCount === 0 && provStatus === 'green'

  const revPct = prov?.prov_to_revenue_pct
  const stockPct = prov?.prov_to_stock_pct
  const revPctText = revPct !== null && revPct !== undefined ? `${revPct.toFixed(2)}%` : '—'
  const stockPctText = stockPct !== null && stockPct !== undefined ? `${stockPct.toFixed(2)}%` : '—'

  const toneClass = allPass
    ? 'tone-green'
    : provStatus === 'red' || riskCount > 0
      ? 'tone-red'
      : provStatus === 'amber'
        ? 'tone-amber'
        : ''

  return (
    <div className={`wb-alert-banner ${toneClass}`.trim()} role="region" aria-label="红线预警摘要">
      <div className="wb-alert-banner-main wb-num">
        {allPass && prov ? (
          <>
            <StatusLight status="green" compact text="红线全部达标" />
            <span className="wb-alert-banner-muted">
              活跃 &gt;2pp 风险 0 项 · 月度死库计提 {formatWan(prov.prov_amount_cny)}（计提/收入 {revPctText} ·
              计提/在库 {stockPctText}）
            </span>
          </>
        ) : (
          <>
            <span>
              活跃 &gt;2pp 风险{' '}
              <strong
                style={{
                  color: riskCount > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)',
                }}
              >
                {riskCount} 项
              </strong>
            </span>
            <span className="wb-alert-banner-sep" aria-hidden="true">
              |
            </span>
            {prov ? (
              <>
                <span>
                  月度死库计提 <strong>{formatWan(prov.prov_amount_cny)}</strong>
                </span>
                <span>
                  计提/收入 <strong>{revPctText}</strong>
                  <span className="wb-alert-banner-muted">（红线 2%）</span>
                </span>
                <span>
                  计提/在库 <strong>{stockPctText}</strong>
                  <span className="wb-alert-banner-muted">（红线 15%）</span>
                </span>
                <StatusLight status={prov.overall_status} compact text={PROV_STATUS_TEXT[prov.overall_status]} />
              </>
            ) : (
              <>
                <span className="wb-alert-banner-muted">月度死库计提</span>
                <StatusLight status="gray" compact text="待核算" />
              </>
            )}
          </>
        )}
      </div>

      <div className="wb-alert-banner-actions">
        <button type="button" className="wb-alert-link-btn" onClick={onGoRadar}>
          查看风险雷达
        </button>
        <button type="button" className="wb-alert-link-btn" onClick={onGoPalletHealth}>
          货盘健康度 ↗
        </button>
      </div>
    </div>
  )
}
