import React from 'react'
import { Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { CopyText } from '../../../components/shared'
import type {
  UnshippedOrderColumnMeta,
  UnshippedOrderKind,
  UnshippedOrderRecord,
} from '../../../types/losses'

export function formatInt(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  return Math.round(val).toLocaleString('zh-CN')
}

export function formatSignedCny(val: number | null | undefined, decimals = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  return `${sign}¥${abs.toLocaleString('zh-CN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (!text) return false
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // fallback below
  }
  try {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.style.position = 'fixed'
    textarea.style.left = '-9999px'
    textarea.style.top = '0'
    document.body.appendChild(textarea)
    textarea.focus()
    textarea.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(textarea)
    return ok
  } catch {
    return false
  }
}

const COPY_KEYS = new Set(['order_id', 'order_no', 'erp_order_no', 'platform_order_no', 'sku', 'shop_name'])
const HIDDEN_RAW_KEYS = new Set([
  'row_key',
  'owner_user_id',
  'owner_match',
  'dispatched_item_id',
  'raw_row_index',
])

const FALLBACK_LABELS: Record<string, string> = {
  order_no: '订单号',
  order_id: '订单号',
  erp_order_no: 'ERP 订单号',
  platform_order_no: '平台订单号',
  group: '集团',
  shop_name: '店铺',
  owner_name: '负责人',
  decider_name: '决策主管',
  sku: 'SKU',
  site: '站点',
  country: '国家',
  warehouse_type: '仓型',
  problem_type: '问题类型（大白话）',
  howto: '怎么处理（傻瓜步骤）',
  guidance: '决策说明',
  est_loss_cny: '预估亏损(¥)',
  loss_cny: '亏损金额(¥)',
  profit_cny: '利润(¥)',
  margin_pct: '毛利率',
  status: '执行状态',
  reason: '原因说明',
  result: '回执结果',
  price_before: '调前价',
  target_price: '目标价',
  price_after: '调后价',
  transfer_qty: '调拨件数',
  from_warehouse: '调出仓',
  to_warehouse: '调入仓',
  action: '执行动作',
  executed_at: '执行时间',
}

const PRIORITY_BY_KIND: Record<UnshippedOrderKind, string[]> = {
  void: [
    'order_id',
    'order_no',
    'shop_name',
    'gross_profit_cny',
    'est_loss_cny',
    'fulfillment_type',
    'is_blocked',
    'warehouse',
    'shop_owner',
    'salesperson',
    'custom_status',
  ],
  exception: [
    'order_id',
    'order_no',
    'owner_name',
    'shop_name',
    'problem_type',
    'howto',
    'gross_profit_cny',
    'est_loss_cny',
    'fulfillment_type',
    'warehouse',
    'remark',
  ],
  zhuting: ['shop_name', 'sku', 'trigger_orders', 'pre_margin_pct', 'precheck_type', 'price_change', 'status', 'result_note'],
  ops: ['sku', 'from_salesperson', 'from_warehouse', 'transfer_qty', 'to_salesperson', 'to_warehouse', 'remark'],
  erp: ['order_id', 'group', 'shop_name', 'fulfillment_type', 'sync_unblock', 'target_status'],
}

function isNumericKey(key: string): boolean {
  return /(cny|amount|price|loss|profit|qty|count|orders|pct|rate|margin|days)$/i.test(key) && key !== 'price_change'
}

export function buildOrderColumns(
  kind: UnshippedOrderKind,
  items: UnshippedOrderRecord[],
  rawLabels?: Record<string, string>,
  columnMeta?: UnshippedOrderColumnMeta[],
): ColumnsType<UnshippedOrderRecord> {
  const labelMap: Record<string, string> = { ...(rawLabels || {}) }
  const keySet = new Set<string>()
  if (columnMeta && columnMeta.length > 0) {
    columnMeta.forEach((c) => {
      if (c.key && !HIDDEN_RAW_KEYS.has(c.key)) {
        keySet.add(c.key)
        if (c.raw_label) labelMap[c.key] = c.raw_label
      }
    })
  }
  if (rawLabels) {
    Object.keys(rawLabels).forEach((k) => {
      if (!HIDDEN_RAW_KEYS.has(k)) keySet.add(k)
    })
  }
  items.slice(0, 5).forEach((row) => {
    Object.keys(row).forEach((k) => {
      if (!HIDDEN_RAW_KEYS.has(k)) keySet.add(k)
    })
  })

  const priority = PRIORITY_BY_KIND[kind] || []
  const orderedKeys = Array.from(keySet).sort((a, b) => {
    const ia = priority.indexOf(a)
    const ib = priority.indexOf(b)
    if (ia !== -1 && ib !== -1) return ia - ib
    if (ia !== -1) return -1
    if (ib !== -1) return 1
    return 0
  })

  return orderedKeys.slice(0, 14).map((key, idx) => {
    const label = labelMap[key] || FALLBACK_LABELS[key] || key
    const numeric = isNumericKey(key)
    const isLongText = /(howto|guidance|reason|message|desc|note|problem_type|remark)/i.test(key)

    return {
      title: label,
      dataIndex: key,
      key,
      fixed: idx === 0 ? 'left' : undefined,
      align: numeric ? 'right' : 'left',
      width: isLongText ? 220 : numeric ? 110 : idx === 0 ? 155 : 132,
      ellipsis: !isLongText ? true : undefined,
      render: (val: unknown) => {
        if (COPY_KEYS.has(key) && (typeof val === 'string' || typeof val === 'number')) {
          return <CopyText text={val} />
        }
        if (val === null || val === undefined || val === '') {
          return <span style={{ color: 'var(--wb-text-3)' }}>—</span>
        }
        if (typeof val === 'number' && Number.isFinite(val)) {
          const isMoney = /(cny|loss|profit|amount)/i.test(key)
          const isPct = /(pct|rate|margin)/i.test(key)
          const color =
            /(loss|profit)/i.test(key) && val < 0
              ? 'var(--wb-danger-fg)'
              : /(profit)/i.test(key) && val > 0
                ? 'var(--wb-success-fg)'
                : 'var(--wb-text)'
          const text = isMoney
            ? formatSignedCny(val, 2)
            : isPct
              ? `${val.toFixed(2)}%`
              : val.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
          return (
            <span className="wb-num-right" style={{ color, fontWeight: isMoney ? 600 : 400 }}>
              {text}
            </span>
          )
        }
        const str = String(val)
        if (key === 'problem_type') {
          return <span style={{ fontWeight: 600, color: 'var(--wb-text)' }}>{str}</span>
        }
        if (key === 'howto') {
          return (
            <Tooltip title={str}>
              <span style={{ color: 'var(--wb-text-2)', fontSize: 12, lineHeight: 1.5 }}>{str}</span>
            </Tooltip>
          )
        }
        if (str.length > 26) {
          return (
            <Tooltip title={str}>
              <span className={numeric ? 'wb-num-right' : undefined}>{str}</span>
            </Tooltip>
          )
        }
        return <span className={numeric || idx === 0 ? 'wb-num' : undefined}>{str}</span>
      },
    }
  })
}

export function extractFallbackErpSearchString(items: UnshippedOrderRecord[]): string {
  const candidates: string[] = []
  for (const row of items) {
    const val =
      row.erp_search_string ||
      row.erp_order_no ||
      row.order_no ||
      row.order_id ||
      row.platform_order_no
    if (val !== undefined && val !== null && String(val).trim()) {
      candidates.push(String(val).trim())
    }
  }
  return Array.from(new Set(candidates)).join(',')
}
