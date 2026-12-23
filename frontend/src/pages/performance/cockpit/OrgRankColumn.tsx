import React, { useState } from 'react'
import { Tooltip } from 'antd'
import type { OrgRow } from '../../../types/cockpit'
import { RevenueBar } from './RevenueBar'
import { formatCnyExact, formatCnyShort, formatCount, formatPct } from './cockpitFormat'

interface OrgRankColumnProps {
  departments: OrgRow[]
  groups: OrgRow[]
  salespeople: OrgRow[]
  canLockSupervisor: boolean
  lockedSupervisor: string | null
  onLockSupervisor: (name: string) => void
  onSelectOperator: (name: string) => void
}

export const OrgRankColumn: React.FC<OrgRankColumnProps> = ({
  departments,
  groups,
  salespeople,
  canLockSupervisor,
  lockedSupervisor,
  onLockSupervisor,
  onSelectOperator,
}) => {
  const [salesExpanded, setSalesExpanded] = useState(false)
  const visibleSales = salesExpanded ? salespeople.slice(0, 20) : salespeople.slice(0, 10)

  return (
    <div className="wb-rank-col">
      {/* 部门数据 */}
      <div className="wb-sub-card">
        <div className="wb-sub-header">
          <span className="wb-sub-title">部门数据</span>
          <span className="wb-sub-hint">按收入降序</span>
        </div>
        {departments.length > 0 ? (
          <table className="wb-rank-table">
            <thead>
              <tr>
                <th>部门</th>
                <th>收入</th>
                <th>一毛率</th>
                <th>订单</th>
              </tr>
            </thead>
            <tbody>
              {departments.map((d) => (
                <tr key={d.name}>
                  <td>
                    <Tooltip title={`${d.name} · 真实一毛 ${formatCnyExact(d.real_profit_cny)}`}>
                      <span className="wb-rank-primary">{d.name}</span>
                    </Tooltip>
                  </td>
                  <td>
                    {formatCnyShort(d.revenue_cny)}
                    <RevenueBar value={d.revenue_cny} rows={departments} />
                  </td>
                  <td
                    style={{
                      color:
                        d.real_margin_pct === null
                          ? 'var(--wb-text-3)'
                          : d.real_margin_pct < 0
                            ? 'var(--wb-danger-fg)'
                            : 'var(--wb-success-fg)',
                      fontWeight: 500,
                    }}
                  >
                    {formatPct(d.real_margin_pct, 1)}
                  </td>
                  <td>{formatCount(d.order_cnt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="wb-inline-empty">暂无部门数据</div>
        )}
      </div>

      {/* 小组(主管)数据：点击锁定全局主管上下文 */}
      <div className="wb-sub-card">
        <div className="wb-sub-header">
          <span className="wb-sub-title">小组(主管)数据</span>
          {canLockSupervisor && <span className="wb-sub-hint">点行锁主管</span>}
        </div>
        {groups.length > 0 ? (
          <table className="wb-rank-table">
            <thead>
              <tr>
                <th>主管</th>
                <th>收入</th>
                <th>一毛率</th>
                <th>订单</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => {
                const isLocked = lockedSupervisor === g.name
                return (
                  <tr
                    key={g.name}
                    className={canLockSupervisor ? 'is-clickable' : undefined}
                    onClick={() => {
                      if (canLockSupervisor) onLockSupervisor(g.name)
                    }}
                  >
                    <td>
                      <Tooltip
                        title={
                          canLockSupervisor
                            ? `点击锁定全局主管「${g.name}」· 真实一毛 ${formatCnyExact(g.real_profit_cny)}`
                            : `${g.name} · 真实一毛 ${formatCnyExact(g.real_profit_cny)}`
                        }
                      >
                        <span style={{ fontWeight: 500, color: 'var(--wb-primary)' }}>
                          {g.name}
                          {isLocked && <span className="wb-locked-pill">已锁定</span>}
                        </span>
                      </Tooltip>
                    </td>
                    <td>
                      {formatCnyShort(g.revenue_cny)}
                      <RevenueBar value={g.revenue_cny} rows={groups} />
                    </td>
                    <td
                      style={{
                        color:
                          g.real_margin_pct === null
                            ? 'var(--wb-text-3)'
                            : g.real_margin_pct < 0
                              ? 'var(--wb-danger-fg)'
                              : 'var(--wb-success-fg)',
                        fontWeight: 500,
                      }}
                    >
                      {formatPct(g.real_margin_pct, 1)}
                    </td>
                    <td>{formatCount(g.order_cnt)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : (
          <div className="wb-inline-empty">暂无小组数据</div>
        )}
      </div>

      {/* 销售员排行 TOP20：点行填入工具条销售员 */}
      <div className="wb-sub-card">
        <div className="wb-sub-header">
          <span className="wb-sub-title">销售员排行 TOP20</span>
          <span className="wb-sub-hint">点行看个人</span>
        </div>
        {visibleSales.length > 0 ? (
          <>
            <table className="wb-rank-table">
              <thead>
                <tr>
                  <th>销售员</th>
                  <th>收入</th>
                  <th>一毛率</th>
                  <th>订单</th>
                </tr>
              </thead>
              <tbody>
                {visibleSales.map((s, idx) => (
                  <tr
                    key={s.name}
                    className="is-clickable"
                    onClick={() => onSelectOperator(s.name)}
                  >
                    <td>
                      <div className="wb-rank-name-wrap">
                        <span className={`wb-rank-idx ${idx < 3 ? 'top3' : ''}`}>{idx + 1}</span>
                        <div className="wb-rank-text">
                          <Tooltip
                            title={`点击切换至「${s.name}」个人视角 · 真实一毛 ${formatCnyExact(s.real_profit_cny)}`}
                          >
                            <span className="wb-rank-primary" style={{ color: 'var(--wb-primary)' }}>
                              {s.name}
                            </span>
                          </Tooltip>
                          {s.supervisor_name && (
                            <span className="wb-rank-secondary">{s.supervisor_name}</span>
                          )}
                        </div>
                      </div>
                    </td>
                    <td>
                      {formatCnyShort(s.revenue_cny)}
                      <RevenueBar value={s.revenue_cny} rows={salespeople} />
                    </td>
                    <td
                      style={{
                        color:
                          s.real_margin_pct === null
                            ? 'var(--wb-text-3)'
                            : s.real_margin_pct < 0
                              ? 'var(--wb-danger-fg)'
                              : 'var(--wb-success-fg)',
                        fontWeight: 500,
                      }}
                    >
                      {formatPct(s.real_margin_pct, 1)}
                    </td>
                    <td>{formatCount(s.order_cnt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {salespeople.length > 10 && (
              <div className="wb-sub-footer">
                <button
                  type="button"
                  className="wb-expand-btn"
                  onClick={() => setSalesExpanded((v) => !v)}
                >
                  {salesExpanded ? '收起至 Top 10' : `展开全部（共 ${Math.min(salespeople.length, 20)} 人）`}
                </button>
              </div>
            )}
          </>
        ) : (
          <div className="wb-inline-empty">暂无销售员数据</div>
        )}
      </div>
    </div>
  )
}
