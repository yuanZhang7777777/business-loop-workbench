import React, { useMemo } from 'react'
import { DownOutlined, RightOutlined } from '@ant-design/icons'
import { Tooltip } from 'antd'
import type {
  CockpitFinanceMonthly,
  FinanceColumnKey,
  FinanceNode,
} from '../../../../types/cockpit'
import { formatCnyExact, formatCnyFinance, formatPct } from './lowerFormat'

export interface FinanceTreeTableProps {
  columns: CockpitFinanceMonthly['columns']
  roots: FinanceNode[]
  expandedKeys: Set<string>
  onToggleKey: (key: string) => void
}

interface FlatTreeRow {
  node: FinanceNode
  hasChildren: boolean
  isExpanded: boolean
  isTotalRoot: boolean
}

const WIDE_COLUMNS = new Set<string>([
  'revenue_cny',
  'gross_profit_cny',
  'real_profit_cny',
])

const PROFIT_COLUMNS = new Set<string>(['gross_profit_cny', 'real_profit_cny'])

function flattenVisibleNodes(
  nodes: FinanceNode[],
  expandedKeys: Set<string>,
  out: FlatTreeRow[] = [],
): FlatTreeRow[] {
  for (const node of nodes) {
    const hasChildren = Array.isArray(node.children) && node.children.length > 0
    const isExpanded = hasChildren && expandedKeys.has(node.key)
    out.push({
      node,
      hasChildren,
      isExpanded,
      isTotalRoot: node.level === 0 && node.key === 'total',
    })
    if (isExpanded) {
      flattenVisibleNodes(node.children, expandedKeys, out)
    }
  }
  return out
}

function getPctBasisTip(
  pctBasis: 'root_revenue' | 'row_revenue' | null,
): string {
  if (pctBasis === 'root_revenue') return '上行：金额 (¥)；下行：占汇总总收入比例'
  if (pctBasis === 'row_revenue') return '上行：金额 (¥)；下行：占本行总收入比例'
  return '真实一毛 / 本行总收入'
}

function getMarginColor(val: number | null): string {
  if (val === null) return 'var(--wb-text-2)'
  if (val < 0) return 'var(--wb-danger-fg)'
  if (val < 5) return 'var(--wb-warning-fg)'
  return 'var(--wb-success-fg)'
}

export const FinanceTreeTable: React.FC<FinanceTreeTableProps> = ({
  columns,
  roots,
  expandedKeys,
  onToggleKey,
}) => {
  const flatRows = useMemo(
    () => flattenVisibleNodes(roots, expandedKeys),
    [roots, expandedKeys],
  )

  const getColClassName = (key: string): string | undefined => {
    if (key === 'real_margin_pct') return 'finance-col-margin'
    if (WIDE_COLUMNS.has(key)) return 'finance-col-wide'
    return undefined
  }

  return (
    <div className="cockpit-finance-scroll">
      <table className="cockpit-finance-table">
        <thead>
          <tr>
            <th className="finance-dim-col">维度 / 仓别 / 站点</th>
            {columns.map((col) => (
              <th key={col.key} className={getColClassName(col.key)}>
                <Tooltip title={getPctBasisTip(col.pct_basis)}>
                  <span style={{ cursor: 'help' }}>{col.label}</span>
                </Tooltip>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {flatRows.map(({ node, hasChildren, isExpanded, isTotalRoot }) => {
            const rowClasses = [
              `is-level-${node.level}`,
              isTotalRoot ? 'is-total-root' : '',
            ]
              .filter(Boolean)
              .join(' ')

            const labelWeight =
              node.level === 0 ? 600 : node.level === 1 ? 500 : 400
            const labelColor =
              node.level === 2 ? 'var(--wb-text-2)' : 'var(--wb-text)'
            const labelSize =
              node.level === 0 ? 13 : node.level === 1 ? 12.5 : 12

            return (
              <tr key={node.key} className={rowClasses}>
                <td
                  className="finance-dim-col"
                  style={{
                    paddingLeft: 12 + node.level * 16,
                    cursor: hasChildren ? 'pointer' : 'default',
                  }}
                  onClick={hasChildren ? () => onToggleKey(node.key) : undefined}
                >
                  <div className="cockpit-finance-dim-cell">
                    {hasChildren ? (
                      <button
                        type="button"
                        className="cockpit-tree-toggle"
                        aria-label={`${isExpanded ? '收起' : '展开'} ${node.label}`}
                        aria-expanded={isExpanded}
                        onClick={(e) => {
                          e.stopPropagation()
                          onToggleKey(node.key)
                        }}
                      >
                        {isExpanded ? <DownOutlined /> : <RightOutlined />}
                      </button>
                    ) : (
                      <span className="cockpit-tree-leaf-dot" aria-hidden="true">
                        ·
                      </span>
                    )}
                    <span
                      style={{
                        fontWeight: labelWeight,
                        color: labelColor,
                        fontSize: labelSize,
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {node.label}
                    </span>
                  </div>
                </td>

                {columns.map((col) => {
                  const colClass = getColClassName(col.key)

                  if (col.key === 'real_margin_pct') {
                    const marginVal = node.real_margin_pct
                    return (
                      <td key={col.key} className={colClass}>
                        {marginVal === null ? (
                          <Tooltip title="总收入为 0，无法计算真实一毛率">
                            <span
                              className="cockpit-finance-margin"
                              style={{ color: 'var(--wb-text-2)', cursor: 'help' }}
                            >
                              —
                            </span>
                          </Tooltip>
                        ) : (
                          <span
                            className="cockpit-finance-margin"
                            style={{ color: getMarginColor(marginVal) }}
                          >
                            {formatPct(marginVal)}
                          </span>
                        )}
                      </td>
                    )
                  }

                  const cell = node.cells[col.key as FinanceColumnKey]
                  const amount = cell?.amount ?? null
                  const pct = cell?.pct ?? null
                  const isNegProfit =
                    PROFIT_COLUMNS.has(col.key) && amount !== null && amount < 0

                  return (
                    <td key={col.key} className={colClass}>
                      <div
                        className="cockpit-finance-amount"
                        style={{
                          fontWeight: isTotalRoot || node.level === 0 ? 600 : 500,
                          color:
                            amount === null
                              ? 'var(--wb-text-2)'
                              : isNegProfit
                                ? 'var(--wb-danger-fg)'
                                : 'var(--wb-text)',
                        }}
                      >
                        {amount === null ? (
                          <Tooltip title="当期无数据">
                            <span style={{ cursor: 'help' }}>—</span>
                          </Tooltip>
                        ) : (
                          <Tooltip title={`精确金额：${formatCnyExact(amount)}`}>
                            <span>{formatCnyFinance(amount)}</span>
                          </Tooltip>
                        )}
                      </div>
                      <div className="cockpit-finance-pct">
                        {pct === null ? (
                          <Tooltip title="分母为 0，无法计算占比">
                            <span style={{ cursor: 'help' }}>—</span>
                          </Tooltip>
                        ) : (
                          formatPct(pct)
                        )}
                      </div>
                    </td>
                  )
                })}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
