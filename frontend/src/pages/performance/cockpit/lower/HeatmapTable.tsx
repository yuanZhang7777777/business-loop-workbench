import React, { useMemo, useState } from 'react'
import { DownOutlined, UpOutlined } from '@ant-design/icons'
import { Button, Tooltip } from 'antd'
import type { HeatCell, HeatGroup, HeatRow } from '../../../../types/cockpit'
import {
  formatHeatCellValue,
  formatHeatDodDelta,
  formatHeatExactValue,
  formatShortDate,
  formatSignedPct,
  getHeatCellAppearance,
  getToneAccentColor,
} from './lowerFormat'

const DEFAULT_VISIBLE_ROWS = 5

export interface HeatmapTableProps {
  group: HeatGroup
  dates: string[]
  onOpenShop?: (shopName: string) => void
}

const LEGEND_LEVELS: Record<HeatGroup['tone'], string[]> = {
  green: ['var(--wb-divider)', 'var(--wb-heat-g1-bg)', 'var(--wb-heat-g2-bg)', 'var(--wb-heat-g3-bg)', 'var(--wb-heat-g4-bg)'],
  red: ['var(--wb-success-bg)', 'var(--wb-divider)', 'var(--wb-heat-r1-bg)', 'var(--wb-heat-r2-bg)', 'var(--wb-heat-r3-bg)', 'var(--wb-heat-r4-bg)'],
  blue: ['var(--wb-divider)', 'var(--wb-heat-b1-bg)', 'var(--wb-heat-b2-bg)', 'var(--wb-heat-b3-bg)', 'var(--wb-heat-b4-bg)'],
  amber: ['var(--wb-divider)', 'var(--wb-heat-a1-bg)', 'var(--wb-heat-a2-bg)', 'var(--wb-heat-a3-bg)', 'var(--wb-heat-a4-bg)'],
}

export const HeatmapTable: React.FC<HeatmapTableProps> = ({
  group,
  dates,
  onOpenShop,
}) => {
  const [expanded, setExpanded] = useState(false)

  const visibleRows = useMemo(() => {
    if (expanded) return group.rows
    return group.rows.slice(0, DEFAULT_VISIBLE_ROWS)
  }, [group.rows, expanded])

  const canExpand = group.rows.length > DEFAULT_VISIBLE_ROWS
  const isShopGroup = group.key !== 'prod'
  const isLossGroup = group.key === 'loss'
  const accentColor = getToneAccentColor(group.tone)
  const legendSwatches = LEGEND_LEVELS[group.tone]

  const renderCellTooltip = (row: HeatRow, date: string, cell: HeatCell | undefined) => {
    if (!cell || cell.value === null) {
      return (
        <div style={{ fontSize: 12, lineHeight: 1.5 }}>
          <div style={{ fontWeight: 600 }}>{row.name}</div>
          <div>日期：{date}</div>
          <div>数值：当日无数据</div>
        </div>
      )
    }

    const isPositiveInLoss = isLossGroup && (cell.polarity === 'pos' || cell.value > 0)
    return (
      <div style={{ fontSize: 12, lineHeight: 1.55 }} className="wb-num">
        <div style={{ fontWeight: 600 }}>{row.name}</div>
        <div>日期：{cell.date}</div>
        <div>
          数值：<strong>{formatHeatExactValue(cell.value, group.unit)}</strong>
          {isPositiveInLoss && '（当日正盈利）'}
        </div>
        <div>
          较前一日：{formatHeatDodDelta(cell.dod_delta, group.unit)}（环比{' '}
          {formatSignedPct(cell.dod_pct)}）
        </div>
      </div>
    )
  }

  return (
    <div className="cockpit-heat-card">
      <div className="cockpit-heat-card-head">
        <div className="cockpit-heat-card-title">
          <span
            className="cockpit-heat-tone-dot"
            style={{ background: accentColor }}
            aria-hidden="true"
          />
          <span>{group.label}</span>
          <span
            className="wb-num"
            style={{ fontSize: 11, fontWeight: 400, color: 'var(--wb-text-3)' }}
          >
            共 {group.total_rows.toLocaleString('zh-CN')} 项
          </span>
        </div>

        <div className="cockpit-heat-legend" aria-label="热力色阶图例">
          <span>{isLossGroup ? '盈利/无亏' : '低'}</span>
          {legendSwatches.map((bg, idx) => (
            <span
              key={`${group.key}-sw-${idx}`}
              className="cockpit-heat-swatch"
              style={{ background: bg }}
            />
          ))}
          <span>{isLossGroup ? '重亏' : '高'}</span>
        </div>
      </div>

      {group.rows.length === 0 ? (
        <div
          style={{
            padding: '24px 12px',
            textAlign: 'center',
            fontSize: 12,
            color: 'var(--wb-text-2)',
            border: '1px solid var(--wb-border)',
            borderRadius: 'var(--wb-radius)',
            background: 'var(--wb-surface-subtle)',
          }}
        >
          {isLossGroup ? '近 7 天暂无亏损店铺' : '近 7 天暂无热力数据'}
        </div>
      ) : (
        <div className="cockpit-heat-scroll">
          <table className="cockpit-heat-table">
            <thead>
              <tr>
                <th>{isShopGroup ? '店铺（负责人）' : '产品 SKU（品名）'}</th>
                <th style={{ minWidth: 78, borderRight: '1px solid var(--wb-border)' }}>
                  <Tooltip
                    title={
                      isLossGroup
                        ? '仅累计近 7 天中真实一毛为负的亏损额'
                        : '近 7 天合计值'
                    }
                  >
                    <span style={{ cursor: 'help' }}>
                      {isLossGroup ? '7日亏合计' : '7日合计'}
                    </span>
                  </Tooltip>
                </th>
                {dates.map((d, idx) => (
                  <th key={d} style={{ minWidth: 68 }}>
                    <span
                      className="wb-num"
                      style={{
                        color: idx === 0 ? 'var(--wb-text)' : 'var(--wb-text-2)',
                        fontWeight: idx === 0 ? 700 : 600,
                      }}
                    >
                      {formatShortDate(d)}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((row) => {
                const cellByDate = new Map<string, HeatCell>()
                row.cells.forEach((c) => cellByDate.set(c.date, c))

                return (
                  <tr key={row.key}>
                    <td>
                      <Tooltip
                        title={`${row.name}${row.sub_label ? ` · ${row.sub_label}` : ''}${row.supervisor_name ? `（主管：${row.supervisor_name}）` : ''}`}
                      >
                        <div>
                          {isShopGroup && onOpenShop ? (
                            <button
                              type="button"
                              className="cockpit-shop-link cockpit-heat-name"
                              onClick={() => onOpenShop(row.name)}
                            >
                              {row.name}
                            </button>
                          ) : (
                            <span className="cockpit-heat-name wb-num">{row.name}</span>
                          )}
                          <span className="cockpit-heat-sub">
                            {row.sub_label || row.owner_name || '—'}
                          </span>
                        </div>
                      </Tooltip>
                    </td>

                    <td
                      className="cockpit-heat-sum"
                      style={{
                        color:
                          isLossGroup && row.sum_7d !== null && row.sum_7d < 0
                            ? 'var(--wb-danger-fg)'
                            : 'var(--wb-text)',
                      }}
                    >
                      <Tooltip title={formatHeatExactValue(row.sum_7d, group.unit)}>
                        <span>{formatHeatCellValue(row.sum_7d, group.unit)}</span>
                      </Tooltip>
                    </td>

                    {dates.map((d) => {
                      const cell = cellByDate.get(d)
                      const appearance = getHeatCellAppearance(
                        group.key,
                        group.tone,
                        cell,
                      )
                      return (
                        <td key={d} className="cockpit-heat-cell-td">
                          <Tooltip
                            title={renderCellTooltip(row, d, cell)}
                            mouseEnterDelay={0.12}
                          >
                            <span
                              className="cockpit-heat-cell-box"
                              style={{
                                background: appearance.background,
                                color: appearance.color,
                                fontWeight: appearance.fontWeight,
                              }}
                            >
                              {formatHeatCellValue(cell?.value ?? null, group.unit)}
                            </span>
                          </Tooltip>
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="cockpit-heat-footer">
        <span className="wb-num">
          展示前 {visibleRows.length} / {group.rows.length} 项
          {group.total_rows > group.rows.length
            ? `（总计 ${group.total_rows.toLocaleString('zh-CN')} 项）`
            : ''}
        </span>
        {canExpand && (
          <Button
            size="small"
            type="link"
            style={{ padding: 0, fontSize: 12, height: 'auto' }}
            icon={expanded ? <UpOutlined /> : <DownOutlined />}
            onClick={() => setExpanded((prev) => !prev)}
          >
            {expanded ? '收起至前 5' : `展开全部（${group.rows.length}）`}
          </Button>
        )}
      </div>
    </div>
  )
}
