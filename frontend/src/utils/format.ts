/**
 * 全站统一北京时间（Asia/Shanghai）格式化 + 业务状态/来源中文化映射
 */

export function formatBJ(
  iso: string | null | undefined,
  mode: 'datetime' | 'short' | 'date' = 'datetime',
): string {
  if (!iso) return '-'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).formatToParts(d)
  const map: Record<string, string> = {}
  for (const p of parts) {
    if (p.type !== 'literal') map[p.type] = p.value
  }
  const yyyy = map.year || ''
  const mm = map.month || ''
  const dd = map.day || ''
  const hh = map.hour === '24' ? '00' : map.hour || '00'
  const mi = map.minute || '00'
  if (mode === 'date') return `${yyyy}-${mm}-${dd}`
  if (mode === 'short') return `${mm}-${dd} ${hh}:${mi}`
  return `${yyyy}-${mm}-${dd} ${hh}:${mi}`
}

export const COUNTRY_CN: Record<string, string> = {
  TH: '泰国',
  PH: '菲律宾',
  MY: '马来西亚',
  VN: '越南',
  BR: '巴西',
  ID: '印尼',
}

export const SOURCE_CATEGORY_META: Record<string, { label: string; color: string }> = {
  risk_alert: { label: '>2pp 费率风险', color: 'volcano' },
  loss_order: { label: '亏损单整改', color: 'red' },
  shop_listing: { label: '刊登与空转店', color: 'purple' },
  clearance_lag: { label: '清仓滞后督办', color: 'orange' },
  inventory_alert: { label: '货盘库存预警', color: 'blue' },
  reprice_failed: { label: '调价失败/锁价兜底', color: 'geekblue' },
  unshipped_loss: { label: '未发货重亏/异常跟进', color: 'red' },
  pallet_accrual: { label: '死库计提预警', color: 'gold' },
  manual: { label: '手工派单', color: 'default' },
}

export function formatCurrency(val: number | null | undefined, compact = false): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const sign = val < 0 ? '-' : ''
  const abs = Math.abs(val)
  if (compact && abs >= 1_000_000) {
    return `${sign}¥${(abs / 10000).toFixed(1)}万`
  }
  return `${sign}¥${Math.round(abs).toLocaleString('zh-CN')}`
}

export function formatSignedPp(val: number | null | undefined, digits = 1): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return '—'
  const fixed = val.toFixed(digits)
  return val > 0 ? `+${fixed}pp` : `${fixed}pp`
}

export const EFFECT_STATUS_META: Record<string, { label: string; color: string }> = {
  improved: { label: '回验已改善', color: 'green' },
  pending_check: { label: '待次日回验', color: 'blue' },
  unchanged: { label: '暂未变化', color: 'gold' },
  worsened: { label: '仍在恶化', color: 'red' },
}

export const EVENT_ACTION_CN: Record<string, { label: string; color: string }> = {
  quick_done: { label: '一键已办', color: 'green' },
  undone: { label: '撤销勾选', color: 'orange' },
  created: { label: '发起流转', color: 'blue' },
  handover: { label: '离职交接', color: 'blue' },
  failed_archived: { label: '系统归档', color: 'default' },
  started: { label: '开始处理', color: 'cyan' },
  submitted: { label: '提交验收', color: 'purple' },
  verified: { label: '验收闭环', color: 'green' },
  returned: { label: '退回重办', color: 'red' },
  extension_requested: { label: '申请延期', color: 'orange' },
  extension_approved: { label: '同意延期', color: 'green' },
  extension_rejected: { label: '驳回延期', color: 'red' },
  effect_checked: { label: '真数回验', color: 'geekblue' },
}

export const STATUS_META: Record<string, { label: string; color: string }> = {
  pending: { label: '待接单', color: 'orange' },
  in_progress: { label: '处理中', color: 'processing' },
  submitted: { label: '待验收', color: 'purple' },
  verified: { label: '已闭环', color: 'green' },
  returned: { label: '已退回', color: 'red' },
  failed_archived: { label: '已归档', color: 'default' },
}
