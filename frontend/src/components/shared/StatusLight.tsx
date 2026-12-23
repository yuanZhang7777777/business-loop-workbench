import React from 'react'

export type LightStatus = 'green' | 'amber' | 'red' | 'gray'

export interface StatusLightProps {
  status: LightStatus
  text: string
  compact?: boolean
}

const STYLE_MAP: Record<LightStatus, { dot: string; fg: string; bg: string }> = {
  green: {
    dot: 'var(--wb-success-fill)',
    fg: 'var(--wb-success-fg)',
    bg: 'var(--wb-success-bg)',
  },
  amber: {
    dot: 'var(--wb-warning-fill)',
    fg: 'var(--wb-warning-fg)',
    bg: 'var(--wb-warning-bg)',
  },
  red: {
    dot: 'var(--wb-danger-fill)',
    fg: 'var(--wb-danger-fg)',
    bg: 'var(--wb-danger-bg)',
  },
  gray: {
    dot: 'var(--wb-gray-fill)',
    fg: 'var(--wb-gray-fg)',
    bg: 'var(--wb-gray-bg)',
  },
}

export const StatusLight: React.FC<StatusLightProps> = ({ status, text, compact }) => {
  const s = STYLE_MAP[status] || STYLE_MAP.gray
  return (
    <span
      className="wb-num"
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 6,
        padding: compact ? '2px 7px' : '3px 9px',
        borderRadius: 'var(--wb-radius-sm)',
        background: s.bg,
        color: s.fg,
        fontSize: 12,
        fontWeight: 600,
        lineHeight: 1.35,
        whiteSpace: 'nowrap',
      }}
    >
      <span
        aria-hidden="true"
        style={{
          width: 6,
          height: 6,
          borderRadius: '50%',
          background: s.dot,
          flexShrink: 0,
        }}
      />
      <span>{text}</span>
    </span>
  )
}
