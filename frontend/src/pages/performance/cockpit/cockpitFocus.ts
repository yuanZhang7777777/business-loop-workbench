import type { CockpitFocus } from '../../../types/cockpit'

export type OverviewViewMode = 'cockpit' | 'radar'

export const OVERVIEW_VIEW_STORAGE_KEY = 'wb.overview.view.v1'

export function loadStoredOverviewView(): OverviewViewMode {
  try {
    const raw = sessionStorage.getItem(OVERVIEW_VIEW_STORAGE_KEY)
    if (raw === 'radar' || raw === 'cockpit') return raw
  } catch {
    // ignore storage errors
  }
  return 'cockpit'
}

export function saveStoredOverviewView(mode: OverviewViewMode): void {
  try {
    sessionStorage.setItem(OVERVIEW_VIEW_STORAGE_KEY, mode)
  } catch {
    // ignore storage errors
  }
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/

/**
 * 解析 M4 视图 A 定位键（§2.3.1 ④）：
 * - cockpit:shop_loss:{YYYY-MM-DD}:{shop_name}
 * - cockpit:sku_refund:{YYYY-MM-DD}:{site}:{sku}
 * - cockpit:order_drop:{YYYY-MM-DD}:{shop_name}
 * - cockpit:order_surge:{YYYY-MM-DD}:{shop_name}
 */
export function parseCockpitFocus(raw: string | undefined | null): CockpitFocus | null {
  if (!raw || !raw.startsWith('cockpit:')) return null
  const rest = raw.slice('cockpit:'.length)
  const firstColon = rest.indexOf(':')
  if (firstColon <= 0) return null

  const kind = rest.slice(0, firstColon)
  if (
    kind !== 'shop_loss' &&
    kind !== 'sku_refund' &&
    kind !== 'order_drop' &&
    kind !== 'order_surge'
  ) {
    return null
  }

  const afterKind = rest.slice(firstColon + 1)
  const secondColon = afterKind.indexOf(':')
  if (secondColon <= 0) return null

  const date = afterKind.slice(0, secondColon)
  if (!DATE_RE.test(date)) return null

  const tail = afterKind.slice(secondColon + 1)
  if (!tail) return null

  if (kind === 'sku_refund') {
    const thirdColon = tail.indexOf(':')
    if (thirdColon <= 0) return null
    const site = tail.slice(0, thirdColon)
    const key = tail.slice(thirdColon + 1)
    if (!site || !key) return null
    return { kind, date, site, key, raw }
  }

  return { kind, date, key: tail, raw }
}

export function getCockpitFocusLabel(f: CockpitFocus): string {
  switch (f.kind) {
    case 'shop_loss':
      return `亏损店铺 ${f.key}（${f.date}）`
    case 'sku_refund':
      return `高退款 SKU ${f.key}（${f.site === 'ALL' ? '全平台' : f.site} · ${f.date}）`
    case 'order_drop':
      return `订单骤减店铺 ${f.key}（${f.date}）`
    case 'order_surge':
      return `订单激增店铺 ${f.key}（${f.date}）`
  }
}
