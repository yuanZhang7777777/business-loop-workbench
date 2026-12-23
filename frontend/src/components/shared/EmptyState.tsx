import React from 'react'
import { InboxOutlined } from '@ant-design/icons'

export interface EmptyStateProps {
  title: string
  hint?: string
  action?: React.ReactNode
}

export const EmptyState: React.FC<EmptyStateProps> = ({ title, hint, action }) => {
  return (
    <div
      style={{
        background: 'var(--wb-surface)',
        border: '1px solid var(--wb-border)',
        borderRadius: 'var(--wb-radius-lg)',
        padding: '32px 20px',
        textAlign: 'center',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        gap: 8,
      }}
    >
      <InboxOutlined style={{ fontSize: 28, color: 'var(--wb-text-3)' }} />
      <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>{title}</div>
      {hint && (
        <div style={{ fontSize: 12, color: 'var(--wb-text-2)', maxWidth: 460, lineHeight: 1.6 }}>
          {hint}
        </div>
      )}
      {action && <div style={{ marginTop: 6 }}>{action}</div>}
    </div>
  )
}
