import React from 'react'
import { ReloadOutlined, WarningOutlined } from '@ant-design/icons'
import { Button } from 'antd'

export interface ErrorStateProps {
  error: unknown
  onRetry?: () => void
  title?: string
}

export const ErrorState: React.FC<ErrorStateProps> = ({ error, onRetry, title = '数据加载失败' }) => {
  const msg =
    error instanceof Error
      ? error.message
      : typeof error === 'string' && error.trim()
        ? error
        : '服务暂时不可用，请稍后重试'

  return (
    <div
      style={{
        background: 'var(--wb-danger-bg)',
        border: '1px solid #fecaca',
        borderRadius: 'var(--wb-radius-lg)',
        padding: '20px 24px',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 16,
        flexWrap: 'wrap',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10 }}>
        <WarningOutlined style={{ fontSize: 18, color: 'var(--wb-danger-fg)', marginTop: 2 }} />
        <div>
          <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-danger-fg)' }}>{title}</div>
          <div style={{ fontSize: 12, color: 'var(--wb-text-2)', marginTop: 2 }}>{msg}</div>
        </div>
      </div>
      {onRetry && (
        <Button size="small" icon={<ReloadOutlined />} onClick={onRetry}>
          重试
        </Button>
      )}
    </div>
  )
}
