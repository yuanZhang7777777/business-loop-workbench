import React from 'react'
import { CloseCircleOutlined } from '@ant-design/icons'
import { Button, Table, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { EmptyState, StatusLight } from '../../../components/shared'
import type { BigGoodsExecReasonStat, BigGoodsExecSiteStat, BigGoodsExecSummary } from '../../../types/pallet'
import { formatPct, formatQty } from './palletFormatters'

export interface BigGoodsExecPanelProps {
  exec: BigGoodsExecSummary | null
  sourceMissingMessage?: string
  selectedReason: string
  selectedSite: string
  onSelectReason: (reason: string) => void
  onSelectSite: (site: string) => void
}

const REASON_STATUS_META: Record<string, { label: string; tone: 'red' | 'amber' | 'gray' }> = {
  failed: { label: '失败', tone: 'red' },
  not_entered: { label: '未入库', tone: 'amber' },
  pending: { label: '调价中', tone: 'gray' },
}

export const BigGoodsExecPanel: React.FC<BigGoodsExecPanelProps> = ({
  exec,
  sourceMissingMessage,
  selectedReason,
  selectedSite,
  onSelectReason,
  onSelectSite,
}) => {
  if (!exec || exec.plan_total === null) {
    return (
      <EmptyState
        title="大货 20 天缺口降价执行回执未就绪"
        hint={sourceMissingMessage || '尚未读取到竹亭最终执行回执明细，请稍后重试。'}
      />
    )
  }

  const rawCounts = exec.status_counts || { success: null, failed: null, pending: null, not_entered: null }
  const counts = {
    success: rawCounts.success ?? 0,
    failed: rawCounts.failed ?? 0,
    pending: rawCounts.pending ?? 0,
    not_entered: rawCounts.not_entered ?? 0,
  }
  const total = Math.max(exec.plan_total || 0, counts.success + counts.failed + counts.pending + counts.not_entered, 1)
  const successRate = (counts.success / total) * 100

  const funnelSegments = [
    { key: 'success', label: '调价成功', count: counts.success, color: 'var(--wb-success-fill)' },
    { key: 'failed', label: '调价失败', count: counts.failed, color: 'var(--wb-danger-fill)' },
    { key: 'not_entered', label: '未入库/拦截', count: counts.not_entered, color: 'var(--wb-warning-fill)' },
    { key: 'pending', label: '调价中', count: counts.pending, color: 'var(--wb-info-fill)' },
  ]

  const siteColumns: ColumnsType<BigGoodsExecSiteStat> = [
    {
      title: '站点',
      dataIndex: 'site',
      key: 'site',
      width: 72,
      render: (s: string) => {
        const active = selectedSite === s
        return (
          <Button
            size="small"
            type={active ? 'primary' : 'link'}
            style={{ padding: active ? '0 8px' : 0, height: 22 }}
            onClick={() => onSelectSite(active ? '' : s)}
          >
            {s}
          </Button>
        )
      },
    },
    {
      title: '计划',
      dataIndex: 'total',
      key: 'total',
      align: 'right',
      render: (v: number) => <span className="wb-num-right">{formatQty(v)}</span>,
    },
    {
      title: '成功',
      dataIndex: 'success',
      key: 'success',
      align: 'right',
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: 'var(--wb-success-fg)', fontWeight: 600 }}>
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '成功率',
      key: 'rate',
      align: 'right',
      render: (_: unknown, r) => (
        <span className="wb-num-right">{r.total > 0 ? formatPct((r.success / r.total) * 100, 1) : '—'}</span>
      ),
    },
    {
      title: '失败',
      dataIndex: 'failed',
      key: 'failed',
      align: 'right',
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)' }}>
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '调价中',
      dataIndex: 'pending',
      key: 'pending',
      align: 'right',
      render: (v: number) => <span className="wb-num-right">{formatQty(v)}</span>,
    },
    {
      title: '未入库',
      dataIndex: 'not_entered',
      key: 'not_entered',
      align: 'right',
      render: (v: number) => (
        <span className="wb-num-right" style={{ color: v > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-2)' }}>
          {formatQty(v)}
        </span>
      ),
    },
  ]

  const reasons: BigGoodsExecReasonStat[] = [...(exec.reasons || [])].sort((a, b) => b.count - a.count)
  const maxReasonCount = Math.max(...reasons.map((r) => r.count), 1)
  const totalIssueCount = Math.max(reasons.reduce((acc, r) => acc + r.count, 0), 1)

  return (
    <div className="wb-surface-card" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* 标题与状态漏斗摘要 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <div>
          <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
            大货 20 天缺口降价 · 竹亭最终执行回执
          </span>
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)', marginLeft: 10 }}>
            计划 {formatQty(exec.plan_total)} 条 · 涉及 {formatQty(exec.sku_total)} SKU（成功命中{' '}
            {formatQty(exec.sku_with_success)} SKU）
          </span>
        </div>
        <StatusLight
          status={successRate >= 80 ? 'green' : successRate >= 60 ? 'amber' : 'red'}
          text={`执行成功率 ${successRate.toFixed(1)}%`}
          compact
        />
      </div>

      {/* 状态漏斗进度条 + 5 项明细计数 */}
      <div>
        <div
          style={{
            display: 'flex',
            height: 12,
            borderRadius: 'var(--wb-radius-sm)',
            overflow: 'hidden',
            background: 'var(--wb-divider)',
            gap: 1,
            marginBottom: 8,
          }}
        >
          {funnelSegments.map((seg) => {
            const pct = (seg.count / total) * 100
            if (pct <= 0) return null
            return (
              <Tooltip key={seg.key} title={`${seg.label}：${formatQty(seg.count)} 条（${pct.toFixed(1)}%）`}>
                <div
                  style={{
                    width: `${pct}%`,
                    minWidth: 4,
                    background: seg.color,
                    height: '100%',
                  }}
                />
              </Tooltip>
            )
          })}
        </div>

        <div
          className="wb-num"
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: '6px 18px',
            fontSize: 12,
            color: 'var(--wb-text-2)',
          }}
        >
          <span>
            计划总计 <strong style={{ color: 'var(--wb-text)' }}>{formatQty(exec.plan_total)}</strong>
          </span>
          {funnelSegments.map((seg) => (
            <span key={seg.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              <span
                aria-hidden="true"
                style={{ width: 8, height: 8, borderRadius: 2, background: seg.color, flexShrink: 0 }}
              />
              <span>{seg.label}</span>
              <strong style={{ color: 'var(--wb-text)' }}>{formatQty(seg.count)}</strong>
              <span>({((seg.count / total) * 100).toFixed(1)}%)</span>
            </span>
          ))}
        </div>
      </div>

      {/* 左右分栏：站点对比 + 失败原因归类横向条形图 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))',
          gap: 14,
          alignItems: 'start',
        }}
      >
        {/* 站点对比 */}
        <div>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 6,
            }}
          >
            <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-text)' }}>
              PH / TH 站点执行对比
            </span>
            <span style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>点击站点可联动筛选下方清单</span>
          </div>
          <Table<BigGoodsExecSiteStat>
            rowKey="site"
            size="small"
            pagination={false}
            dataSource={exec.site_stats || []}
            columns={siteColumns}
          />
        </div>

        {/* 失败/拦截原因归类横向条形图 */}
        <div>
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 6,
              marginBottom: 6,
            }}
          >
            <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-text)' }}>
              失败 / 未入库原因归类（点击直筛下方清单）
            </span>
            {selectedReason && (
              <Button
                size="small"
                type="link"
                icon={<CloseCircleOutlined />}
                style={{ padding: 0, height: 'auto' }}
                onClick={() => onSelectReason('')}
              >
                清除原因筛选
              </Button>
            )}
          </div>

          {reasons.length === 0 ? (
            <div style={{ fontSize: 12, color: 'var(--wb-text-3)', padding: '12px 0' }}>
              本批次无失败或拦截原因记录
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {reasons.map((item) => {
                const isActive = selectedReason === item.reason
                const meta = REASON_STATUS_META[item.status] || REASON_STATUS_META.failed
                const barWidthPct = Math.max(3, (item.count / maxReasonCount) * 100)
                const sharePct = (item.count / totalIssueCount) * 100
                const barColor =
                  item.status === 'not_entered'
                    ? 'var(--wb-warning-fill)'
                    : item.status === 'pending'
                      ? 'var(--wb-info-fill)'
                      : 'var(--wb-danger-fill)'

                return (
                  <button
                    key={`${item.status}-${item.reason}`}
                    type="button"
                    onClick={() => onSelectReason(isActive ? '' : item.reason)}
                    style={{
                      textAlign: 'left',
                      width: '100%',
                      padding: '7px 10px',
                      borderRadius: 'var(--wb-radius)',
                      border: `1px solid ${isActive ? 'var(--wb-primary)' : 'var(--wb-border)'}`,
                      background: isActive ? 'var(--wb-primary-bg)' : 'var(--wb-surface-subtle)',
                      cursor: 'pointer',
                      transition: 'border-color 120ms ease, background-color 120ms ease',
                    }}
                  >
                    <div
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        marginBottom: 4,
                      }}
                    >
                      <span
                        style={{
                          fontSize: 12,
                          fontWeight: 600,
                          color: 'var(--wb-text)',
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 6,
                        }}
                      >
                        <StatusLight status={meta.tone} text={meta.label} compact />
                        <span>{item.reason}</span>
                      </span>
                      <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text)', fontWeight: 600 }}>
                        {formatQty(item.count)} 条
                        <span style={{ color: 'var(--wb-text-2)', fontWeight: 400, marginLeft: 4 }}>
                          ({sharePct.toFixed(1)}%)
                        </span>
                      </span>
                    </div>

                    <div
                      style={{
                        height: 6,
                        borderRadius: 'var(--wb-radius-sm)',
                        background: 'var(--wb-divider)',
                        overflow: 'hidden',
                        marginBottom: item.suggestion ? 4 : 0,
                      }}
                    >
                      <div
                        style={{
                          width: `${barWidthPct}%`,
                          height: '100%',
                          background: barColor,
                          borderRadius: 'var(--wb-radius-sm)',
                        }}
                      />
                    </div>

                    {item.suggestion && (
                      <div style={{ fontSize: 11, color: 'var(--wb-text-2)', lineHeight: 1.5 }}>
                        处理建议：{item.suggestion}
                      </div>
                    )}
                  </button>
                )
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
