import React from 'react'
import { Tooltip } from 'antd'
import type { DataFreshnessInfo, SnapshotSource } from '../../types/navigation'
import { formatBJ } from '../../utils/format'

export interface SourceBadgeProps {
  source: SnapshotSource | DataFreshnessInfo
  compact?: boolean
}

function isSnapshotSource(s: SnapshotSource | DataFreshnessInfo): s is SnapshotSource {
  return 'key' in s && 'status' in s
}

function formatAgeLabel(ageHours: number | null): string {
  if (ageHours === null || !Number.isFinite(ageHours)) return ''
  if (ageHours < 1) return '刚刚'
  if (ageHours < 24) return `${Math.round(ageHours)} 小时前`
  return `${Math.floor(ageHours / 24)} 天前`
}

export const SourceBadge: React.FC<SourceBadgeProps> = ({ source, compact }) => {
  if (!isSnapshotSource(source)) {
    const dot = source.ready ? 'var(--wb-success-fill)' : 'var(--wb-warning-fill)'
    const fg = source.ready ? 'var(--wb-text-2)' : 'var(--wb-warning-fg)'
    const bg = source.ready ? 'var(--wb-surface-subtle)' : 'var(--wb-warning-bg)'
    const border = source.ready ? 'var(--wb-border)' : 'var(--wb-warning-border)'
    const updated = source.warehouse_imported_at || source.latest_sync_at
    const kind = source.warehouse_imported_at ? '入库' : '上游更新'
    const label = `数据截至 ${source.latest_date || '待核实'}${!compact && updated ? ` · ${kind} ${formatBJ(updated, 'short')}` : ''}${source.ready ? '' : ' · 同步延迟'}`

    return (
      <Tooltip
        title={source.ready
          ? `最新业务日 ${source.latest_date || '待核实'}，${kind}时间 ${updated ? formatBJ(updated, 'datetime') : '待核实'}（北京时间）`
          : `存在 ${source.issue_count} 项上游延迟`}
      >
        <span
          className="wb-num"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            padding: '2px 9px',
            borderRadius: 99,
            background: bg,
            border: `1px solid ${border}`,
            color: fg,
            fontSize: 12,
            maxWidth: '100%',
            whiteSpace: 'normal',
          }}
        >
          <span aria-hidden="true" style={{ width: 6, height: 6, borderRadius: '50%', background: dot, flexShrink: 0 }} />
          <span>{label}</span>
        </span>
      </Tooltip>
    )
  }

  const isFresh = source.status === 'fresh'
  const isStale = source.status === 'stale'
  const dot = isFresh
    ? 'var(--wb-success-fill)'
    : isStale
      ? 'var(--wb-warning-fill)'
      : 'var(--wb-danger-fill)'
  const fg = isFresh
    ? 'var(--wb-text-2)'
    : isStale
      ? 'var(--wb-warning-fg)'
      : 'var(--wb-danger-fg)'
  const bg = isFresh
    ? 'var(--wb-surface-subtle)'
    : isStale
      ? 'var(--wb-warning-bg)'
      : 'var(--wb-danger-bg)'
  const border = isFresh ? 'var(--wb-border)' : isStale ? 'var(--wb-warning-border)' : 'var(--wb-danger-border)'

  const asOf = source.data_as_of ? source.data_as_of.slice(5) : ''
  const ageTxt = formatAgeLabel(source.age_hours)
  let text = ''
  if (source.status === 'missing') {
    text = `${source.label} · 未就绪`
  } else if (source.status === 'error') {
    text = `${source.label} · 解析异常`
  } else if (isStale) {
    const overdueTxt = source.age_hours !== null ? `已过期 ${Math.round(source.age_hours)}h` : '已过期'
    text = compact ? `${asOf || source.label} · ${overdueTxt}` : `${source.label} · 截至 ${asOf || '-'}（${overdueTxt}）`
  } else {
    text = compact
      ? `截至 ${asOf || '-'}${ageTxt ? ` · ${ageTxt}` : ''}`
      : `${source.label} · 截至 ${asOf || '-'}${ageTxt ? ` · ${ageTxt}` : ''}`
  }

  const tooltipLines = [
    `数据源：${source.label}`,
    source.file_name ? `文件名：${source.file_name}` : null,
    source.file_path ? `路径：${source.file_path}` : null,
    source.generated_at ? `产出时间：${formatBJ(source.generated_at, 'datetime')}` : null,
    source.parsed_at ? `解析时间：${formatBJ(source.parsed_at, 'datetime')}` : null,
    source.message ? `说明：${source.message}` : null,
  ].filter(Boolean)

  return (
    <Tooltip title={<div style={{ whiteSpace: 'pre-line', fontSize: 12 }}>{tooltipLines.join('\n')}</div>}>
      <span
        className="wb-num"
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 6,
          padding: '2px 9px',
          borderRadius: 99,
          background: bg,
          border: `1px solid ${border}`,
          color: fg,
          fontSize: 12,
          whiteSpace: 'nowrap',
        }}
      >
        <span aria-hidden="true" style={{ width: 6, height: 6, borderRadius: '50%', background: dot, flexShrink: 0 }} />
        <span>{text}</span>
      </span>
    </Tooltip>
  )
}
