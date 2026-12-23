import React from 'react'
import type { DataFreshnessInfo, SnapshotSource } from '../../types/navigation'
import { SourceBadge } from './SourceBadge'

export interface PageHeaderProps {
  title: string
  subtitle?: string
  extra?: React.ReactNode
  sources?: SnapshotSource[]
  freshness?: DataFreshnessInfo | null
}

export const PageHeader: React.FC<PageHeaderProps> = ({ title, subtitle, extra, sources, freshness }) => {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'flex-end',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: '8px 16px',
        marginBottom: 14,
      }}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '6px 10px' }}>
          <h1
            style={{
              margin: 0,
              fontSize: 20,
              fontWeight: 700,
              color: 'var(--wb-text)',
              letterSpacing: '-0.3px',
              lineHeight: 1.3,
            }}
          >
            {title}
          </h1>
          {freshness && <SourceBadge source={freshness} />}
          {sources && sources.map((src) => <SourceBadge key={src.key} source={src} />)}
        </div>
        {subtitle && (
          <div style={{ fontSize: 12.5, color: 'var(--wb-text-3)', lineHeight: 1.4 }}>
            {subtitle}
          </div>
        )}
      </div>
      {extra && <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>{extra}</div>}
    </div>
  )
}
