import React, { useMemo, useState } from 'react'
import { CloudUploadOutlined, LinkOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Card, Popconfirm, Space, Spin, Table, Tooltip, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { EmptyState, ErrorState, PageSkeleton, StatusLight } from '../../../components/shared'
import type { LightStatus } from '../../../components/shared'
import type {
  WarehouseCoverageRange,
  WarehouseImportResponse,
  WarehouseReconcileDay,
  WarehouseReconciliation,
  WarehouseSyncHealth,
} from '../../../types/dashboard'
import { formatBJ } from '../../../utils/format'

const IMPORT_TIMEOUT_MS = 240_000
const IMPORT_CONFIRM_DESC =
  '将用 latest_bundle.jsonl.gz 原子替换 10 张经营分析表，账号 / 待办 / 审计不受影响；对账不通过会自动回滚。预计 1–2 分钟。'

const CORE_METRIC_DEFS: readonly [string, string][] = [
  ['revenue_cny', '总收入'], ['refund_cny', '退款2'], ['cost_cny', '商品成本'],
  ['platform_fee_cny', '平台费用'], ['marketing_fee_cny', '总营销费'], ['product_ad_fee_cny', '产品广告费'],
  ['first_leg_fee_cny', '头程运费'], ['deadstock_profit_cny', '死库前毛利'], ['gross_profit_cny', '修正毛利'],
]

const TABLE_LABEL_LIST: readonly [string, string][] = [
  ['shipment_daily_metrics', '发货日度指标'], ['order_daily_metrics', '订单日度指标'],
  ['sku_daily_sale_metrics', 'SKU 日销售明细'], ['finance_monthly_metrics', '月度财报明细'],
  ['loss_order_details', '亏损订单明细'], ['sku_pallet_records', 'SKU 货盘快照'],
  ['clearance_target_progress', '清仓目标进度'], ['jiti_daily_trends', '12.2 计提趋势'],
  ['shop_listing_metrics', '店铺刊登与动销'], ['upstream_health', '上游批次健康'],
]

const S: Record<string, React.CSSProperties> = {
  summaryBar: { display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px 14px', padding: '10px 12px', background: 'var(--wb-surface-subtle)', border: '1px solid var(--wb-border)', borderRadius: 'var(--wb-radius)' },
  modePill: { padding: '2px 8px', borderRadius: 'var(--wb-radius-sm)', background: 'var(--wb-surface)', border: '1px solid var(--wb-border)', color: 'var(--wb-text)', fontSize: 12, fontWeight: 600 },
  syntheticPill: { padding: '2px 8px', borderRadius: 'var(--wb-radius-sm)', background: 'var(--wb-gray-bg)', border: '1px solid var(--wb-border)', color: 'var(--wb-gray-fg)', fontSize: 12, fontWeight: 600 },
  bundlePill: { display: 'inline-flex', alignItems: 'center', gap: 4, padding: '1px 7px', borderRadius: 'var(--wb-radius-sm)', background: 'var(--wb-surface)', border: '1px solid var(--wb-border)', fontSize: 12, color: 'var(--wb-text-2)', cursor: 'default' },
  dangerBox: { background: 'var(--wb-danger-bg)', border: '1px solid var(--wb-danger-border)', borderRadius: 'var(--wb-radius-lg)', padding: '10px 12px', display: 'flex', flexDirection: 'column', gap: 10 },
  dangerLine: { background: 'var(--wb-danger-bg)', border: '1px solid var(--wb-danger-border)', borderRadius: 'var(--wb-radius)', padding: '8px 12px', fontSize: 12 },
  panel: { border: '1px solid var(--wb-border)', borderRadius: 'var(--wb-radius)', padding: '10px 12px', background: 'var(--wb-surface)', display: 'flex', flexDirection: 'column', gap: 10 },
  splitGrid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: 12 },
  tableGrid: { display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '6px 12px', fontSize: 12 },
  ownerGrid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(96px, 1fr))', gap: 6 },
  rowBetween: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 },
  kvRow: { display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8, borderBottom: '1px solid var(--wb-divider)', paddingBottom: 4 },
  tblCell: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, padding: '5px 8px', borderRadius: 'var(--wb-radius-sm)', background: 'var(--wb-surface-subtle)', border: '1px solid var(--wb-divider)' },
  ownerCard: { padding: '6px 8px', borderRadius: 'var(--wb-radius-sm)', background: 'var(--wb-surface-subtle)', border: '1px solid var(--wb-border)', textAlign: 'left', width: '100%' },
  emptyNotice: { padding: '12px 14px', background: 'var(--wb-surface-subtle)', border: '1px solid var(--wb-border)', borderRadius: 'var(--wb-radius)', fontSize: 12, color: 'var(--wb-text-2)' },
}

export interface WarehouseSyncCardProps {
  warehouseSync?: WarehouseSyncHealth
  loading?: boolean
  error?: string | null
  onRetry?: () => void
  onImported: () => void | Promise<void>
  onGoErpTab?: () => void
}

interface ImportFailureState {
  status: number
  message: string
  reconciliation: WarehouseReconciliation | null
}

const fmtMoney2 = (val: number | null | undefined): string => {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return `${val < 0 ? '-' : ''}¥${Math.abs(val).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

const fmtBytes = (bytes: number | null | undefined): string => {
  if (!bytes || !Number.isFinite(bytes) || bytes <= 0) return '0 B'
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${Math.round(bytes)} B`
}

const fmtRange = (r?: WarehouseCoverageRange, unit = '天'): string => {
  if (!r || (!r.start && !r.end)) return '—'
  const cnt = r.days ?? r.count
  return `${r.start || '—'} ~ ${r.end || '—'}${cnt !== undefined && cnt !== null ? `（${cnt} ${unit}）` : ''}`
}

const fmtMonths = (months?: string[]): string => {
  if (!months?.length) return '—'
  return months.length <= 2 ? months.join('、') : `${months[0]} ~ ${months[months.length - 1]}（${months.length} 个月）`
}

function resolveSyncLight(ws: WarehouseSyncHealth): { status: LightStatus; text: string } {
  if (ws.status === 'fresh') return { status: 'green', text: '已同步' }
  if (ws.status === 'stale') {
    const hrs = ws.age_hours !== null && Number.isFinite(ws.age_hours) ? ` ${Math.round(ws.age_hours)} 小时` : ''
    return { status: 'amber', text: `已过期${hrs}` }
  }
  return ws.status === 'error' ? { status: 'red', text: '最近一次导入失败' } : { status: 'gray', text: '未同步' }
}

function resolveReconLight(recon?: WarehouseReconciliation): { status: LightStatus; text: string } {
  const days = recon?.days || []
  if (days.length === 0) {
    return recon?.status === 'fail' ? { status: 'red', text: '对账超差' } : { status: 'gray', text: '暂无对账记录' }
  }
  const passCnt = days.filter((d) => d.status === 'pass').length
  return recon?.status === 'pass' && passCnt === days.length
    ? { status: 'green', text: `${passCnt}/${days.length} 天达标` }
    : { status: 'red', text: `超差（${passCnt}/${days.length} 天达标）` }
}

const ReconcileTable: React.FC<{ reconciliation: WarehouseReconciliation }> = ({ reconciliation }) => {
  const tol = Number.isFinite(reconciliation.tolerance_cny) ? reconciliation.tolerance_cny : 0.01
  const sortedDays = useMemo(
    () => [...(reconciliation.days || [])].sort((a, b) => b.biz_date.localeCompare(a.biz_date)),
    [reconciliation.days],
  )

  const columns: ColumnsType<WarehouseReconcileDay> = useMemo(() => {
    const labels = new Map<string, string>()
    for (const day of sortedDays) {
      for (const m of day.metrics || []) if (m.key && m.label && !labels.has(m.key)) labels.set(m.key, m.label)
    }
    const metricCols: ColumnsType<WarehouseReconcileDay> = CORE_METRIC_DEFS.map(([key, fallbackLabel]) => ({
      title: labels.get(key) || fallbackLabel,
      key,
      align: 'right',
      width: 112,
      onCell: (row) => {
        const m = (row.metrics || []).find((x) => x.key === key)
        return m && !m.pass ? { style: { background: 'var(--wb-danger-bg)', color: 'var(--wb-danger-fg)', fontWeight: 600 } } : {}
      },
      render: (_, row) => {
        const m = (row.metrics || []).find((x) => x.key === key)
        if (!m) return <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>—</span>
        const tip = [
          `${m.label || fallbackLabel}（${row.biz_date}）`,
          `权威基准：${m.benchmark_cny !== null ? fmtMoney2(m.benchmark_cny) : '无基准（仅库包比对）'}`,
          `数仓包：${fmtMoney2(m.bundle_cny)}`,
          `工作台库：${fmtMoney2(m.db_cny)}`,
          `最大差额：${fmtMoney2(m.diff_cny)}（容差 ≤ ¥${tol.toFixed(2)}）`,
        ].join('\n')
        return (
          <Tooltip title={<div className="wb-num" style={{ whiteSpace: 'pre-line', fontSize: 12 }}>{tip}</div>}>
            <div className="wb-num-right" style={{ lineHeight: 1.35, whiteSpace: 'nowrap' }}>
              <div>{fmtMoney2(m.db_cny ?? m.bundle_cny)}</div>
              {!m.pass && <div style={{ fontSize: 11, color: 'var(--wb-danger-fg)' }}>超差 ¥{Math.abs(m.diff_cny).toFixed(2)}</div>}
            </div>
          </Tooltip>
        )
      },
    }))

    return [
      {
        title: '业务日', dataIndex: 'biz_date', key: 'biz_date', fixed: 'left', width: 116,
        render: (val: string, row) => (
          <div className="wb-num" style={{ whiteSpace: 'nowrap', lineHeight: 1.35 }}>
            <div style={{ fontWeight: 600, color: 'var(--wb-text)' }}>{val}</div>
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>{row.has_benchmark ? '含权威基准' : '仅库包比对'}</div>
          </div>
        ),
      },
      ...metricCols,
      {
        title: '最大误差', dataIndex: 'max_abs_diff_cny', key: 'max_abs_diff_cny', align: 'right', width: 92,
        render: (val: number, row) => (
          <span className="wb-num-right" style={{ whiteSpace: 'nowrap', fontWeight: row.status !== 'pass' ? 600 : 500, color: row.status !== 'pass' ? 'var(--wb-danger-fg)' : 'var(--wb-text)' }}>
            {fmtMoney2(val)}
          </span>
        ),
      },
      {
        title: '结论', dataIndex: 'status', key: 'status', width: 84,
        render: (st: string) => <StatusLight status={st === 'pass' ? 'green' : 'red'} compact text={st === 'pass' ? '达标' : '超差'} />,
      },
    ]
  }, [sortedDays, tol])

  if (sortedDays.length === 0) {
    return <div style={S.emptyNotice}>暂无财务对账明细记录（容差阈值 ≤ ¥{tol.toFixed(2)}）。</div>
  }
  return (
    <Table
      className="wb-data-table" size="small" rowKey="biz_date" dataSource={sortedDays}
      columns={columns} pagination={false} scroll={{ x: 'max-content' }}
    />
  )
}

export const WarehouseSyncCard: React.FC<WarehouseSyncCardProps> = ({
  warehouseSync, loading, error, onRetry, onImported, onGoErpTab,
}) => {
  const queryClient = useQueryClient()
  const [importing, setImporting] = useState(false)
  const [importFailure, setImportFailure] = useState<ImportFailureState | null>(null)

  const handleImportBundle = async () => {
    setImporting(true)
    setImportFailure(null)
    const controller = new AbortController()
    const timer = window.setTimeout(() => controller.abort(), IMPORT_TIMEOUT_MS)

    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' }

      const resp = await fetch('/api/admin/warehouse/import-bundle', {
        method: 'POST', headers, credentials: 'include',
        body: JSON.stringify({ dry_run: false }), signal: controller.signal,
      })

      let payload: any = null
      try { payload = await resp.json() } catch { payload = null }

      if (resp.ok) {
        const res = payload as WarehouseImportResponse
        const secs = Number.isFinite(res?.duration_ms) ? `（耗时 ${(res.duration_ms / 1000).toFixed(1)}s）` : ''
        message.success(`数仓包导入成功${secs}，财务对账全部达标`)
        queryClient.invalidateQueries()
        await onImported()
        return
      }

      if (resp.status === 401) {
        window.dispatchEvent(new Event('wb:unauthorized'))
        message.error('登录会话已过期，请重新登录')
        return
      }

      const detail = payload?.detail
      const isObj = Boolean(detail && typeof detail === 'object' && !Array.isArray(detail))
      const failedRecon = isObj && detail.reconciliation ? (detail.reconciliation as WarehouseReconciliation) : null
      let errMsg = isObj && typeof detail.message === 'string'
        ? detail.message.trim()
        : typeof detail === 'string' ? detail.trim() : ''

      if (!errMsg) {
        const fallback: Record<number, string> = {
          403: '仅系统管理员可执行数仓包导入',
          404: '未找到待导入的数仓包文件',
          409: '已有数仓包导入任务正在执行，请稍后再试',
          413: '数仓包体积超出限制，已拒绝导入',
          422: '数仓包校验或财务对账未通过，已自动回滚',
        }
        errMsg = fallback[resp.status] || `导入失败（HTTP ${resp.status}）`
      }

      setImportFailure({ status: resp.status, message: errMsg, reconciliation: failedRecon })
      message.error(errMsg)
      if (resp.status === 422) await onImported()
    } catch (err: any) {
      const isAbort = err?.name === 'AbortError'
      const msg = isAbort ? '导入请求超时（超过 240 秒），请稍后刷新查看后端同步状态' : err?.message || '数仓包导入请求异常'
      setImportFailure({ status: isAbort ? 408 : 0, message: msg, reconciliation: null })
      message.error(msg)
    } finally {
      window.clearTimeout(timer)
      setImporting(false)
    }
  }

  if (loading && !warehouseSync && !error) {
    return <Card size="small" title="Hermes 真数仓同步与对账"><PageSkeleton variant="table" /></Card>
  }
  if (error && !warehouseSync) {
    return (
      <Card size="small" title="Hermes 真数仓同步与对账">
        <ErrorState title="Hermes 真数仓同步状态加载失败" error={error} onRetry={onRetry} />
      </Card>
    )
  }

  const importAction = warehouseSync?.can_import === true ? (
    <Popconfirm
      title="确认重新导入 Hermes 真数仓包？" description={IMPORT_CONFIRM_DESC}
      okText="确认导入" cancelText="取消" placement="bottomRight"
      overlayStyle={{ maxWidth: 380 }} onConfirm={handleImportBundle}
    >
      <Button size="small" type="primary" icon={<CloudUploadOutlined />} loading={importing} disabled={importing}>
        重新导入数仓包
      </Button>
    </Popconfirm>
  ) : null

  const renderBundleMeta = (ws: WarehouseSyncHealth) => {
    const b = ws.bundle
    if (!b?.file_name) return null
    const tip = [
      `文件名：${b.file_name}`,
      b.file_path ? `文件路径：${b.file_path}` : null,
      `文件状态：${b.exists ? `已就绪（${fmtBytes(b.size_bytes)}）` : '未检测到文件'}`,
      b.sha256 ? `SHA256：${b.sha256.slice(0, 16)}…` : null,
      ws.extracted_at ? `抽数时间：${formatBJ(ws.extracted_at, 'datetime')}` : null,
      ws.schema_version ? `协议版本：${ws.schema_version}` : null,
    ].filter(Boolean).join('\n')
    return (
      <Tooltip title={<div className="wb-num" style={{ whiteSpace: 'pre-line', fontSize: 12 }}>{tip}</div>}>
        <span className="wb-num" style={S.bundlePill}>
          <span>{b.file_name}</span>
          {b.exists && b.size_bytes > 0 && <span style={{ color: 'var(--wb-text-3)' }}>({fmtBytes(b.size_bytes)})</span>}
        </span>
      </Tooltip>
    )
  }

  const isWarehouse = warehouseSync?.mode === 'warehouse'
  const syncLight = warehouseSync ? resolveSyncLight(warehouseSync) : { status: 'gray' as LightStatus, text: '未同步' }
  const reconLight = resolveReconLight(warehouseSync?.reconciliation)
  const cov = warehouseSync?.coverage || {}
  const counts = warehouseSync?.table_counts || {}
  const owner = warehouseSync?.owner_match || {}
  const totalRows = TABLE_LABEL_LIST.reduce((acc, [k]) => acc + (Number(counts[k]) || 0), 0)
  const tol = Number.isFinite(warehouseSync?.reconciliation?.tolerance_cny) ? warehouseSync!.reconciliation.tolerance_cny : 0.01

  const emptyHint = warehouseSync?.bundle?.exists
    ? warehouseSync.can_import
      ? '已检测到待导入的 latest_bundle.jsonl.gz，可点击右上角「重新导入数仓包」执行原子导入并切换为 Hermes 真数仓。'
      : '已检测到数仓包文件，请由系统管理员执行首次数仓包导入。'
    : '尚未检测到待导入的 latest_bundle.jsonl.gz 文件；完成 Hermes 抽数并落盘后，可由系统管理员导入。'

  const coverageItems: readonly [string, string][] = [
    ['发货日 (F01)', fmtRange(cov.shipment, '天')],
    ['下单日 (O01)', fmtRange(cov.order, '天')],
    ['SKU 日明细', fmtRange(cov.sku_daily, '天')],
    ['亏损订单', fmtRange(cov.loss_orders, '天')],
    ['月度财报', fmtMonths(cov.finance_months)],
    ['货盘快照日', cov.pallet_snapshot_date || '—'],
    ['12.2 计提趋势', fmtRange(cov.jiti, '日')],
  ]

  const ownerCards: { label: string; value: number; tone?: string; clickable?: boolean }[] = [
    { label: '总销售员', value: Number(owner.distinct_salespersons) || 0 },
    { label: '已匹配在职', value: Number(owner.matched) || 0, tone: 'var(--wb-success-fg)' },
    { label: '未匹配', value: Number(owner.unmatched) || 0, tone: (Number(owner.unmatched) || 0) > 0 ? 'var(--wb-warning-fg)' : undefined, clickable: true },
    { label: '已离职拦截', value: Number(owner.departed) || 0, tone: (Number(owner.departed) || 0) > 0 ? 'var(--wb-danger-fg)' : undefined, clickable: true },
    { label: '待处理异常店铺', value: Number(owner.open_anomalies) || 0, tone: (Number(owner.open_anomalies) || 0) > 0 ? 'var(--wb-danger-fg)' : undefined, clickable: true },
  ]

  return (
    <Card size="small" title="Hermes 真数仓同步与对账" extra={importAction}>
      <Spin spinning={importing} tip="正在原子导入并执行 9 项财务对账，预计 1–2 分钟…">
        <Space direction="vertical" size={14} style={{ width: '100%' }}>
          {/* ① 结论行 */}
          {warehouseSync && (
            <div style={S.summaryBar}>
              <Space size={8} wrap>
                <span style={isWarehouse ? S.modePill : S.syntheticPill}>
                  {isWarehouse ? 'Hermes 真数仓' : '本地高仿真'}
                </span>
                <StatusLight status={syncLight.status} text={syncLight.text} compact />
                {isWarehouse && <StatusLight status={reconLight.status} text={`对账：${reconLight.text}`} compact />}
                {renderBundleMeta(warehouseSync)}
              </Space>
              {isWarehouse && (
                <Space size={14} wrap className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                  <span>最近同步：<strong style={{ color: 'var(--wb-text)' }}>{formatBJ(warehouseSync.synced_at, 'datetime')}</strong></span>
                  <span>数据截至：<strong style={{ color: 'var(--wb-text)' }}>{warehouseSync.data_as_of || '—'}</strong></span>
                  {warehouseSync.age_hours !== null && Number.isFinite(warehouseSync.age_hours) && (
                    <span style={{ color: 'var(--wb-text-3)' }}>已历时 {warehouseSync.age_hours.toFixed(1)}h / 阈值 {warehouseSync.stale_after_hours}h</span>
                  )}
                </Space>
              )}
            </div>
          )}

          {warehouseSync?.last_error && !importFailure && (
            <div style={S.dangerLine}>
              <strong style={{ color: 'var(--wb-danger-fg)' }}>最近一次导入失败（已保留上一次成功数据）：</strong>
              <span style={{ color: 'var(--wb-text-2)' }}>{warehouseSync.last_error}</span>
            </div>
          )}

          {importFailure && (
            <div style={S.dangerBox}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12 }}>
                <div>
                  <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--wb-danger-fg)' }}>
                    {importFailure.status === 422 ? '本次数仓包校验或财务对账未通过（已整单回滚，旧数据未受影响）' : '本次数仓包导入未成功'}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--wb-text-2)', marginTop: 2 }}>{importFailure.message}</div>
                </div>
                <Button size="small" onClick={() => setImportFailure(null)}>关闭提示</Button>
              </div>
              {importFailure.reconciliation && importFailure.reconciliation.days?.length > 0 && (
                <div style={{ background: 'var(--wb-surface)', borderRadius: 'var(--wb-radius)', padding: 8, border: '1px solid var(--wb-danger-border)' }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-danger-fg)', marginBottom: 6 }}>
                    回滚前对账失败明细（容差 ≤ ¥{(importFailure.reconciliation.tolerance_cny ?? 0.01).toFixed(2)}）
                  </div>
                  <ReconcileTable reconciliation={importFailure.reconciliation} />
                </div>
              )}
            </div>
          )}

          {!isWarehouse ? (
            <EmptyState title="尚未导入 Hermes 真数仓包，当前为本地高仿真数据" hint={emptyHint} />
          ) : (
            <>
              {/* ② 财务对账明细表 */}
              <div>
                <div style={{ ...S.rowBetween, marginBottom: 8 }}>
                  <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>财务对账明细（9 项核心指标 · 容差 ≤ ¥{tol.toFixed(2)}）</strong>
                  <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>
                    核验时间：{formatBJ(warehouseSync.reconciliation?.checked_at, 'datetime')} · 悬浮金额查看「基准 / 包 / 库」三值
                  </span>
                </div>
                <ReconcileTable reconciliation={warehouseSync.reconciliation || { status: 'missing', tolerance_cny: 0.01, checked_at: null, days: [] }} />
              </div>

              {/* ③ 覆盖区间、10 表规模与认人统计 */}
              <div style={S.splitGrid}>
                <div style={S.panel}>
                  <strong style={{ fontSize: 12.5, color: 'var(--wb-text)' }}>主题数据覆盖区间</strong>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 5, fontSize: 12 }}>
                    {coverageItems.map(([label, val]) => (
                      <div key={label} style={S.kvRow}>
                        <span style={{ color: 'var(--wb-text-2)' }}>{label}</span>
                        <span className="wb-num" style={{ color: 'var(--wb-text)', fontWeight: 500 }}>{val}</span>
                      </div>
                    ))}
                  </div>
                  <div style={{ ...S.rowBetween, marginTop: 2 }}>
                    <strong style={{ fontSize: 12.5, color: 'var(--wb-text)' }}>ERP 销售员认人统计</strong>
                    {onGoErpTab && (
                      <Button type="link" size="small" icon={<LinkOutlined />} style={{ padding: 0, height: 'auto', fontSize: 12 }} onClick={onGoErpTab}>
                        前往认人与异常店铺
                      </Button>
                    )}
                  </div>
                  <div style={S.ownerGrid}>
                    {ownerCards.map((item) => {
                      const inner = (
                        <>
                          <div style={{ fontSize: 11, color: 'var(--wb-text-2)', whiteSpace: 'nowrap' }}>{item.label}</div>
                          <div className="wb-num" style={{ fontSize: 16, fontWeight: 600, color: item.tone || 'var(--wb-text)', marginTop: 2 }}>
                            {item.value.toLocaleString('zh-CN')}
                          </div>
                        </>
                      )
                      return item.clickable && onGoErpTab ? (
                        <button key={item.label} type="button" onClick={onGoErpTab} style={{ ...S.ownerCard, cursor: 'pointer' }} aria-label={`查看${item.label}（${item.value}）`}>
                          {inner}
                        </button>
                      ) : (
                        <div key={item.label} style={S.ownerCard}>{inner}</div>
                      )
                    })}
                  </div>
                </div>

                <div style={S.panel}>
                  <div style={S.rowBetween}>
                    <strong style={{ fontSize: 12.5, color: 'var(--wb-text)' }}>10 张经营分析表规模</strong>
                    <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                      合计 <strong style={{ color: 'var(--wb-text)' }}>{totalRows.toLocaleString('zh-CN')}</strong> 行
                    </span>
                  </div>
                  <div style={S.tableGrid}>
                    {TABLE_LABEL_LIST.map(([key, label]) => {
                      const cnt = counts[key]
                      const hasVal = cnt !== undefined && cnt !== null && Number.isFinite(Number(cnt))
                      return (
                        <div key={key} style={S.tblCell}>
                          <Tooltip title={key}>
                            <span style={{ color: 'var(--wb-text-2)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{label}</span>
                          </Tooltip>
                          <span className="wb-num" style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap', textAlign: 'right' }}>
                            {hasVal ? Number(cnt).toLocaleString('zh-CN') : '—'}
                          </span>
                        </div>
                      )
                    })}
                  </div>
                </div>
              </div>
            </>
          )}
        </Space>
      </Spin>
    </Card>
  )
}
