import React from 'react'
import './pageSkeleton.css'

export interface SceneChipOption {
  key: string
  label: string
  count?: number
}

export interface SceneChipsProps {
  options: SceneChipOption[]
  value: string
  onChange: (key: string) => void
  loading?: boolean
}

export const SceneChips: React.FC<SceneChipsProps> = ({ options, value, onChange, loading = false }) => {
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
      {options.map((opt) => {
        const active = opt.key === value
        return (
          <button
            key={opt.key}
            type="button"
            aria-pressed={active}
            onClick={() => onChange(opt.key)}
            className="wb-num"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
              padding: '4px 10px',
              borderRadius: 'var(--wb-radius)',
              border: `1px solid ${active ? 'var(--wb-primary-border)' : 'var(--wb-border)'}`,
              background: active ? 'var(--wb-primary-bg)' : 'var(--wb-surface)',
              color: active ? 'var(--wb-primary)' : 'var(--wb-text-2)',
              fontSize: 12,
              fontWeight: active ? 600 : 500,
              cursor: 'pointer',
              transition: 'border-color 120ms ease, background-color 120ms ease, color 120ms ease',
            }}
          >
            <span>{opt.label}</span>
            {loading ? <span className="wb-sk-count" aria-hidden="true" /> : opt.count !== undefined && (
              <span
                style={{
                  fontSize: 11,
                  padding: '0 5px',
                  borderRadius: 99,
                  background: active ? 'rgba(92, 76, 230, 0.14)' : 'var(--wb-gray-bg)',
                  color: active ? 'var(--wb-primary)' : 'var(--wb-text-3)',
                  fontWeight: 600,
                }}
              >
                {opt.count.toLocaleString('zh-CN')}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
