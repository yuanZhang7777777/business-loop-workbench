import React from 'react'
import type { DataFreshnessInfo, FloatingTodoItem, PageKey } from '../types/navigation'

export interface WorkbenchPageProps {
  onTaskCreated?: (itemIds?: number[]) => void
  onFocusTask?: (taskId: number) => void
  onFreshnessUpdate?: (freshness: DataFreshnessInfo) => void
  onJumpToData?: (item: FloatingTodoItem) => void
  refreshTick?: number
  initialSubtab?: 'items' | 'review'
}

export const OverviewLazy = React.lazy(() => import('../pages/performance/OverviewPage'))
export const ShopsLazy = React.lazy(() => import('../pages/performance/ShopsPage'))
export const PalletHealthLazy = React.lazy(() => import('../pages/pallet/PalletHealthPage'))
export const SkuPalletLazy = React.lazy(() => import('../pages/pallet/SkuPalletPage'))
export const PanelTrendPluginLazy = React.lazy(() => import('../pages/pallet/PanelTrendPluginPage'))
export const ClearanceLazy = React.lazy(() => import('../pages/pallet/ClearancePage'))
export const RepricingTrackingLazy = React.lazy(() => import('../pages/pallet/RepricingTrackingPage'))
export const UnshippedAutomationLazy = React.lazy(() => import('../pages/losses/UnshippedAutomationPage'))
export const ShippedLossLazy = React.lazy(() => import('../pages/losses/ShippedLossPage'))
export const TasksConfirmLazy = React.lazy(() => import('../pages/tasks/TasksConfirmPage'))
export const AdminSettingsLazy = React.lazy(() => import('../pages/admin/AdminSettingsPage'))

export const NEW_PAGE_COMPONENTS: Partial<Record<PageKey, React.LazyExoticComponent<React.ComponentType<WorkbenchPageProps>>>> = {
  'pallet.health': PalletHealthLazy,
  'pallet.panel_trend': PanelTrendPluginLazy,
  'pallet.repricing': RepricingTrackingLazy,
  'loss.unshipped': UnshippedAutomationLazy,
}

export const PAGE_COMPONENTS: Record<PageKey, React.LazyExoticComponent<React.ComponentType<WorkbenchPageProps>>> = {
  'perf.overview': OverviewLazy,
  'perf.shops': ShopsLazy,
  'pallet.health': PalletHealthLazy,
  'pallet.skus': SkuPalletLazy,
  'pallet.panel_trend': PanelTrendPluginLazy,
  'pallet.clearance': ClearanceLazy,
  'pallet.repricing': RepricingTrackingLazy,
  'loss.unshipped': UnshippedAutomationLazy,
  'loss.shipped': ShippedLossLazy,
  'tasks.items': TasksConfirmLazy,
  'tasks.review': TasksConfirmLazy,
  admin: AdminSettingsLazy,
}
