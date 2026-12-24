import React from 'react'
import { ArrowDownOutlined, ArrowUpOutlined, SendOutlined, WarningOutlined } from '@ant-design/icons'
import { Button, Card, Space, Tag } from 'antd'
import { formatWan } from '../../../api/client'
import type { RiskRadar } from '../../../types/dashboard'
import type { DispatchDraft } from '../../../types/navigation'

interface RiskRadarSectionProps {
  riskRadar: RiskRadar
  isSupPlus: boolean
  onDispatch: (targets: DispatchDraft[]) => void
}

export const RiskRadarSection: React.FC<RiskRadarSectionProps> = ({ riskRadar, isSupPlus, onDispatch }) => {
  return (
    <div className="wb-radar-grid">
      <Card
        size="small"
        title={
          <Space size={6}>
            <WarningOutlined style={{ color: 'var(--wb-danger-fg)' }} />
            <span>重点风险 Top 6（较前 3 日恶化 &gt;2pp）</span>
          </Space>
        }
        extra={<span style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>点击直接发起整改流转</span>}
        styles={{ header: { background: 'var(--wb-danger-bg)', borderBottomColor: '#fecaca' } }}
      >
        {riskRadar.risks?.length ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {riskRadar.risks.map((rk) => (
              <div
                key={rk.key}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                  padding: '7px 10px',
                  borderRadius: 'var(--wb-radius)',
                  background: 'var(--wb-surface)',
                  border: '1px solid #fee2e2',
                }}
              >
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text)' }}>
                    {rk.supervisor_name} · {rk.platform} · {rk.country_zh}
                    <Tag color="red" style={{ marginLeft: 6, fontSize: 11 }}>
                      {rk.metric_label}
                    </Tag>
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--wb-text-2)', marginTop: 2 }} className="wb-num">
                    昨日 <strong style={{ color: 'var(--wb-danger-fg)' }}>{rk.current_pct}%</strong>（前3日{' '}
                    {rk.prev3_pct}%，<ArrowUpOutlined style={{ fontSize: 10 }} />{' '}
                    {rk.delta_pp > 0 ? `+${rk.delta_pp}` : rk.delta_pp}pp）· 核心店 {rk.top_shop}
                  </div>
                </div>
                <Button
                  size="small"
                  type="primary"
                  danger
                  ghost
                  style={{ flexShrink: 0 }}
                  icon={<SendOutlined />}
                  onClick={() =>
                    onDispatch([
                      {
                        assignee_name: rk.top_operator,
                        title: `【>2pp风险】核查 ${rk.top_shop} ${rk.metric_label}异动（昨日 ${rk.current_pct}% vs 前3日 ${rk.prev3_pct}%）`,
                        source_category: 'risk_alert',
                        shop_name: rk.top_shop,
                        country: rk.country,
                        platform: rk.platform,
                        baseline_metric_label: rk.metric_label,
                        baseline_metric_value: `${rk.current_pct}%`,
                        extra: { board: 'risk_radar', metric_key: rk.metric_key, supervisor: rk.supervisor_name },
                        data_page: 'perf.shops',
                        highlight_key: rk.top_shop,
                      },
                    ])
                  }
                >
                  {isSupPlus ? '发起整改' : '加待办'}
                </Button>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ padding: 18, textAlign: 'center', color: 'var(--wb-text-3)', fontSize: 12 }}>
            当前范围无超过 2pp 的费率或毛利恶化项
          </div>
        )}
      </Card>

      <Card
        size="small"
        title={
          <Space size={6}>
            <ArrowDownOutlined style={{ color: 'var(--wb-success-fg)' }} />
            <span>经营改善 Top 6（较前 3 日优化 &gt;2pp）</span>
          </Space>
        }
        extra={<span style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>口径同每日经营分析报告</span>}
        styles={{ header: { background: 'var(--wb-success-bg)', borderBottomColor: '#a7f3d0' } }}
      >
        {riskRadar.improvements?.length ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {riskRadar.improvements.map((im) => (
              <div
                key={im.key}
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  gap: 8,
                  padding: '7px 10px',
                  borderRadius: 'var(--wb-radius)',
                  background: 'var(--wb-surface)',
                  border: '1px solid #dcfce7',
                }}
              >
                <div style={{ minWidth: 0, flex: 1 }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text)' }}>
                    {im.supervisor_name} · {im.platform} · {im.country_zh}
                    <Tag color="green" style={{ marginLeft: 6, fontSize: 11 }}>
                      {im.metric_label}
                    </Tag>
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--wb-text-2)', marginTop: 2 }} className="wb-num">
                    昨日 <strong style={{ color: 'var(--wb-success-fg)' }}>{im.current_pct}%</strong>（前3日{' '}
                    {im.prev3_pct}%，变动 {im.delta_pp > 0 ? `+${im.delta_pp}` : im.delta_pp}pp）· 营收{' '}
                    {formatWan(im.revenue_cny)}
                  </div>
                </div>
                <Tag color="green" style={{ margin: 0, flexShrink: 0 }}>
                  正向改善
                </Tag>
              </div>
            ))}
          </div>
        ) : (
          <div style={{ padding: 18, textAlign: 'center', color: 'var(--wb-text-3)', fontSize: 12 }}>
            暂无超过 2pp 的显著改善切片
          </div>
        )}
      </Card>
    </div>
  )
}
