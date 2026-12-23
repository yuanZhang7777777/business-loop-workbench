import React from 'react'
import './pageSkeleton.css'

type SkeletonColumn = {
  title?: React.ReactNode
  width?: number | string
  align?: React.CSSProperties['textAlign']
}

export interface PageSkeletonProps {
  variant?: 'page' | 'kpi' | 'table' | 'refresh'
  columns?: readonly (string | SkeletonColumn)[]
  rows?: number
  showHeader?: boolean
  label?: string
}

const defaults: SkeletonColumn[] = [{ width: 160 }, {}, {}, {}, {}, {}]

export const PageSkeleton: React.FC<PageSkeletonProps> = ({
  variant = 'page', columns, rows = 6, showHeader = true, label,
}) => {
  if (variant === 'refresh') {
    return (
      <span className="wb-sk-refresh" role="status">
        <span className="wb-sk-block" aria-hidden="true" />
        {label || '正在更新…'}
      </span>
    )
  }

  const cells: readonly SkeletonColumn[] = columns?.length
    ? columns.map((c) => typeof c === 'string' ? { title: c } : c)
    : defaults

  return (
    <div className="wb-sk" role="status" aria-label={label || '正在加载数据'}>
      {variant !== 'table' && (
        <div className="wb-kpi-auto-grid" aria-hidden="true">
          {[1, 2, 3, 4].map((i) => (
            <div className="wb-surface-card wb-sk-card" key={i}>
              <span className="wb-sk-block" />
              <span className="wb-sk-block" />
              <span className="wb-sk-block" />
            </div>
          ))}
        </div>
      )}
      {variant !== 'kpi' && (
        <div className="wb-sk-scroll" aria-hidden="true">
          <table className="wb-sk-table" style={{ minWidth: showHeader && columns ? cells.length * 72 : undefined }}>
            <colgroup>
              {cells.map((c, i) => <col key={i} style={{ width: c.width }} />)}
            </colgroup>
            {showHeader && (
              <thead><tr>
                {cells.map((c, i) => (
                  <th key={i} style={{ textAlign: c.align || 'left' }}>
                    {c.title ?? <span className="wb-sk-block" />}
                  </th>
                ))}
              </tr></thead>
            )}
            <tbody>
              {Array.from({ length: rows }, (_, row) => (
                <tr key={row} className="wb-sk-row">
                  {cells.map((c, i) => (
                    <td key={i} style={{ textAlign: c.align || 'left' }}>
                      <span className="wb-sk-block" />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
