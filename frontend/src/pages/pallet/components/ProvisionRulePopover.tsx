import React from 'react'
import { InfoCircleOutlined } from '@ant-design/icons'
import { Button, Popover } from 'antd'
import type { ProvisionRuleInfo } from '../../../types/pallet'

export interface ProvisionRulePopoverProps {
  rule?: ProvisionRuleInfo
}

export const ProvisionRulePopover: React.FC<ProvisionRulePopoverProps> = ({ rule }) => {
  const threshold = rule?.threshold_listing_days ?? 60
  const preWin = rule?.pre_warning_window?.length === 2 ? rule.pre_warning_window : [31, 60]
  const tiers = rule?.tiers?.length
    ? rule.tiers
    : [
        { label: '单销 < 0.3', retain_days: 90 },
        { label: '0.3 ≤ 单销 ≤ 1', retain_days: 150 },
        { label: '单销 > 1', retain_days: 300 },
      ]
  const revLimit = rule?.targets?.prov_to_revenue_max_pct ?? 2.0
  const stockLimit = rule?.targets?.prov_to_stock_max_pct ?? 15.0
  const watchRatioPct = Math.round((rule?.targets?.watch_ratio ?? 0.8) * 100)
  const revDays = rule?.revenue_window_days ?? 30

  const content = (
    <div style={{ maxWidth: 420, fontSize: 12, color: 'var(--wb-text)', lineHeight: 1.65 }}>
      <div style={{ fontWeight: 600, marginBottom: 6 }}>
        月度死库计提（12/11 新规 · {rule?.version || 'mgr-2026-12-11'}）
      </div>
      <ul style={{ margin: '0 0 8px 0', paddingLeft: 16, color: 'var(--wb-text-2)' }}>
        <li>
          <strong style={{ color: 'var(--wb-text)' }}>起算门槛：</strong>仅统计海外仓在库（不含在途、不含国内仓）且最近上架天数 &gt; {threshold} 天的 SKU。
        </li>
        <li>
          <strong style={{ color: 'var(--wb-text)' }}>三档保留天数：</strong>
          {tiers.map((t) => `${t.label} 保留 ${t.retain_days} 天`).join('；')}。超储件数 = max(0, 海外在库 − 单销 × 保留天数)。
        </li>
        <li>
          <strong style={{ color: 'var(--wb-text)' }}>双红线目标：</strong>
          月度计提 / 近 {revDays} 天收入 ≤ {revLimit}%；月度计提 / 海外在库金额 ≤ {stockLimit}%（达红线 {watchRatioPct}% 进入临界预警）。
        </li>
        <li>
          <strong style={{ color: 'var(--wb-text)' }}>30 天准计提预警：</strong>
          海外仓上架 {preWin[0]}–{preWin[1]} 天且当前海外在库已超过保留件数的 SKU（按当前单销上限估算）。
        </li>
      </ul>
      <div
        style={{
          padding: '6px 8px',
          borderRadius: 'var(--wb-radius-sm)',
          background: 'var(--wb-warning-bg)',
          border: '1px solid #fde68a',
          color: 'var(--wb-text-2)',
          fontSize: 11,
        }}
      >
        口径区分：本页展示「月度计提（12/11 新规）」，与清仓专项里的历史「12.2 计提名单 (4,229)」为两套独立口径。
      </div>
    </div>
  )

  return (
    <Popover content={content} title="月度死库计提口径说明" trigger="click" placement="bottomRight">
      <Button size="small" icon={<InfoCircleOutlined />}>
        口径说明
      </Button>
    </Popover>
  )
}
