import React from 'react'
import { StatusLight } from './StatusLight'

export interface ProvisioningBadgeProps {
  provAmount: number
  preWarning: boolean
  preAmount?: number
  daysToThreshold?: number | null
}

export const ProvisioningBadge: React.FC<ProvisioningBadgeProps> = ({
  provAmount,
  preWarning,
  preAmount = 0,
  daysToThreshold,
}) => {
  if (provAmount > 0) {
    return (
      <StatusLight
        status="red"
        compact
        text={`月度计提 ¥${Math.round(provAmount).toLocaleString('zh-CN')}`}
      />
    )
  }
  if (preWarning) {
    const dayStr =
      daysToThreshold !== undefined && daysToThreshold !== null ? ` · 还剩 ${daysToThreshold} 天` : ''
    const amtStr = preAmount > 0 ? ` ¥${Math.round(preAmount).toLocaleString('zh-CN')}` : ''
    return <StatusLight status="amber" compact text={`准计提${amtStr}${dayStr}`} />
  }
  return <span style={{ color: 'var(--wb-text-3)', fontSize: 12 }}>—</span>
}
