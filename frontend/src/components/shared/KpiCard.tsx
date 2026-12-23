import React from 'react'
import type { Tone } from '../../types/navigation'

export interface KpiCardProps {
  title: string
  meta?: React.ReactNode
  value: React.ReactNode
  sub?: React.ReactNode
  status?: Tone
  onClick?: () => void
  className?: string
  style?: React.CSSProperties
}

const STATUS_DOT: Record<Tone, string> = {
  green: 'var(--wb-success-fill)',
  amber: 'var(--wb-warning-fill)',
  red: 'var(--wb-danger-fill)',
  blue: 'var(--wb-primary)',
  gray: 'var(--wb-gray-fill)',
}

export const KpiCard: React.FC<KpiCardProps> = ({
  title,
  meta,
  value,
  sub,
  status,
  onClick,
  className = '',
  style,
}) => {
  const [hovered, setHovered] = React.useState(false)
  const borderColor = hovered && onClick ? 'var(--wb-border-hover)' : 'var(--wb-border)'

  return (
    <div
      role={onClick ? 'button' : undefined}
      tabIndex={onClick ? 0 : undefined}
      onClick={onClick}
      onKeyDown={
        onClick
          ? (e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault()
                onClick()
              }
            }
          : undefined
      }
      onMouseEnter={() => setHovered(true)}
      onMouseLeave={() => setHovered(false)}
      className={className}
      style={{
        background: hovered && onClick ? 'var(--wb-surface-subtle)' : 'var(--wb-surface)',
        border: `1px solid ${borderColor}`,
        borderRadius: 'var(--wb-radius-lg)',
        padding: '14px 16px',
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'space-between',
        minHeight: 108,
        cursor: onClick ? 'pointer' : 'default',
        transition: 'border-color 120ms ease, background-color 120ms ease',
        ...style,
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginBottom: 8,
        }}
      >
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            fontSize: 13,
            color: 'var(--wb-text-2)',
            fontWeight: 500,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
          }}
        >
          {status && (
            <span
              aria-hidden="true"
              style={{
                width: 7,
                height: 7,
                borderRadius: '50%',
                background: STATUS_DOT[status],
                flexShrink: 0,
              }}
            />
          )}
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{title}</span>
        </span>
        {meta && <span style={{ flexShrink: 0, fontSize: 11.5, color: 'var(--wb-text-3)' }}>{meta}</span>}
      </div>

      <div
        className="wb-num"
        style={{
          fontSize: 24,
          fontWeight: 700,
          lineHeight: 1.2,
          color: 'var(--wb-text)',
          letterSpacing: '-0.4px',
        }}
      >
        {value}
      </div>

      {sub && (
        <div
          className="wb-num"
          style={{
            marginTop: 8,
            fontSize: 12,
            color: 'var(--wb-text-2)',
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: '4px 10px',
          }}
        >
          {sub}
        </div>
      )}
    </div>
  )
}
