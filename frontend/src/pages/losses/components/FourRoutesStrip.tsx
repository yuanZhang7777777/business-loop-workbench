import React from 'react'
import { KpiCard, StatusLight } from '../../../components/shared'
import type { UnshippedRouteItem } from '../../../types/losses'
import { formatInt } from './lossesFormatters'

export interface FourRoutesStripProps {
  routes: UnshippedRouteItem[]
  totalOrders: number
}

function numStat(stats: Record<string, number | null | undefined> | undefined, key: string): number | null {
  const v = stats?.[key]
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

export const FourRoutesStrip: React.FC<FourRoutesStripProps> = ({ routes, totalOrders }) => {
  const byKey = new Map(routes.map((r) => [r.key, r]))

  const zhuting = byKey.get('zhuting_raise')
  const ops = byKey.get('ops_transfer')
  const erp = byKey.get('erp_release')
  const manual = byKey.get('manual_handoff')

  // 1. 竹亭 3% 自动提价
  const zSuccess = numStat(zhuting?.stats, 'success')
  const zFailed = numStat(zhuting?.stats, 'failed')
  const zPending = numStat(zhuting?.stats, 'pending')
  const zCand = numStat(zhuting?.stats, 'candidates')
  const zOk = numStat(zhuting?.stats, 'already_ok')
  const zPairs = numStat(zhuting?.stats, 'submitted_pairs')

  // 2. OPS 同仓自动调拨
  const oPlanned = numStat(ops?.stats, 'planned')
  const oSucceeded = numStat(ops?.stats, 'succeeded')
  const oFailed = numStat(ops?.stats, 'failed')
  const oSkipped = numStat(ops?.stats, 'skipped_already')
  const opsFailEntries = Object.entries(ops?.failed_reasons || {})
  const topOpsFail = opsFailEntries.length > 0 ? opsFailEntries.sort((a, b) => b[1] - a[1])[0] : null

  // 3. ERP 自动解禁 / 转物流
  const eTotal = numStat(erp?.stats, 'executed_total')
  const eGroups = (erp?.by_group || [])
    .map((g) => {
      const cnt = g.executed_overseas_loss ?? g.executed_total ?? null
      return `${g.group} ${formatInt(cnt)}`
    })
    .filter(Boolean)

  // 4. 转人工处置
  const mVoidOrders = numStat(manual?.stats, 'void_orders')
  const mVoidShops = numStat(manual?.stats, 'void_shops')
  const mExcOrders = numStat(manual?.stats, 'exception_orders')
  const mCrossRows = numStat(manual?.stats, 'cross_dept_transfer_rows')
  const mTotal =
    mVoidOrders !== null || mExcOrders !== null
      ? (mVoidOrders || 0) + (mExcOrders || 0)
      : null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div
        className="wb-num"
        style={{ fontSize: 12, color: 'var(--wb-text-2)', display: 'flex', alignItems: 'center', gap: 10 }}
      >
        <span>
          本班扫描总单量 <strong style={{ color: 'var(--wb-text)' }}>{formatInt(totalOrders)}</strong> 单 → 4 路分流战果
        </span>
      </div>

      <div className="wb-kpi-auto-grid">
        {/* 路 1：竹亭 3% 自动提价 */}
        <KpiCard
          title={zhuting?.label || '竹亭 3% 自动提价'}
          status={zFailed && zFailed > 0 ? 'amber' : 'green'}
          meta={
            <StatusLight
              status={zFailed && zFailed > 0 ? 'amber' : 'green'}
              text={zFailed && zFailed > 0 ? `失败 ${formatInt(zFailed)}` : '执行正常'}
              compact
            />
          }
          value={zSuccess !== null ? `${formatInt(zSuccess)} 成功` : '—'}
          sub={
            <>
              <span>候选 {formatInt(zCand)}</span>
              <span>已≥3%放行 {formatInt(zOk)}</span>
              <span>提交 {formatInt(zPairs)} 对</span>
              <span>处理中 {formatInt(zPending)}</span>
            </>
          }
        />

        {/* 路 2：OPS 同仓自动调拨 */}
        <KpiCard
          title={ops?.label || 'OPS 同仓自动调拨'}
          status={oFailed && oFailed > 0 ? 'amber' : 'green'}
          meta={
            <StatusLight
              status={oFailed && oFailed > 0 ? 'amber' : 'green'}
              text={oFailed && oFailed > 0 ? `失败 ${formatInt(oFailed)}` : '全部成功'}
              compact
            />
          }
          value={
            oSucceeded !== null
              ? `${formatInt(oSucceeded)} / ${formatInt(oPlanned)}`
              : '—'
          }
          sub={
            <>
              {topOpsFail && (
                <span style={{ color: 'var(--wb-warning-fg)' }}>
                  主因：{topOpsFail[0]} ({formatInt(topOpsFail[1])})
                </span>
              )}
              <span>已达标跳过 {formatInt(oSkipped)}</span>
            </>
          }
        />

        {/* 路 3：ERP 自动解禁 */}
        <KpiCard
          title={!erp?.label || erp.label.includes('解禁') ? 'ERP 自动解禁' : erp.label}
          status="blue"
          meta={<StatusLight status="green" text="自动执行" compact />}
          value={eTotal !== null ? `${formatInt(eTotal)} 单` : '—'}
          sub={
            <>
              <span>解禁并转物流</span>
              {eGroups.length > 0 && <span>{eGroups.join(' · ')}</span>}
            </>
          }
        />

        {/* 路 4：转人工处置 */}
        <KpiCard
          title={manual?.label || '转人工处置'}
          status={mTotal && mTotal > 0 ? 'red' : 'green'}
          meta={
            <StatusLight
              status={mTotal && mTotal > 0 ? 'red' : 'green'}
              text={mTotal && mTotal > 0 ? '待人工闭环' : '已清零'}
              compact
            />
          }
          value={mTotal !== null ? `${formatInt(mTotal)} 单` : '—'}
          sub={
            <>
              <span>
                重亏待作废 <strong style={{ color: 'var(--wb-danger-fg)' }}>{formatInt(mVoidOrders)}</strong> 单（
                {formatInt(mVoidShops)} 店）
              </span>
              <span>异常跟进 {formatInt(mExcOrders)} 单</span>
              <span>跨部调拨 {formatInt(mCrossRows)} 行</span>
            </>
          }
        />
      </div>
    </div>
  )
}
