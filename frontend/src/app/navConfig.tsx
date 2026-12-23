import React from 'react'
import {
  AlertOutlined,
  AppstoreOutlined,
  BarChartOutlined,
  BoxPlotOutlined,
  CheckCircleOutlined,
  DeleteOutlined,
  FundOutlined,
  HeartOutlined,
  LineChartOutlined,
  RadarChartOutlined,
  RobotOutlined,
  SafetyOutlined,
  ShopOutlined,
  SyncOutlined,
} from '@ant-design/icons'
import type { PageKey } from '../types/navigation'
import type { DomainKey } from './routes'

export interface NavLeafItem {
  key: PageKey
  label: string
  icon: React.ReactNode
  isNew?: boolean
  archived?: boolean
  adminOnly?: boolean
}

export interface NavDomainGroup {
  key: DomainKey
  label: string
  emoji: string
  icon: React.ReactNode
  hasTodoBadge?: boolean
  children: NavLeafItem[]
  /** 预留给未来阶段性自动化专项的归档项（默认折叠） */
  archivedChildren?: NavLeafItem[]
}

export const NAV_DOMAINS: NavDomainGroup[] = [
  {
    key: 'domain.perf',
    label: '业绩与店铺',
    emoji: '📊',
    icon: <BarChartOutlined />,
    children: [
      { key: 'perf.overview', label: '经营总览与风险雷达', icon: <FundOutlined /> },
      { key: 'perf.shops', label: '店铺经营与刊登动销', icon: <ShopOutlined /> },
    ],
  },
  {
    key: 'domain.pallet',
    label: '货盘与调价',
    emoji: '📦',
    icon: <BoxPlotOutlined />,
    children: [
      { key: 'pallet.health', label: '货盘健康度总览', icon: <HeartOutlined />, isNew: true },
      { key: 'pallet.skus', label: '全量商品货盘 (SKU×国)', icon: <AppstoreOutlined /> },
      { key: 'pallet.panel_trend', label: '全量货盘极速趋势', icon: <RadarChartOutlined />, isNew: true },
      { key: 'pallet.clearance', label: '清仓与淘汰专项', icon: <DeleteOutlined /> },
      { key: 'pallet.repricing', label: '定位与自动调价追踪', icon: <LineChartOutlined />, isNew: true },
    ],
  },
  {
    key: 'domain.loss',
    label: '亏损订单',
    emoji: '🛡️',
    icon: <SafetyOutlined />,
    children: [
      { key: 'loss.unshipped', label: '未发货亏损缺货', icon: <RobotOutlined />, isNew: true },
      { key: 'loss.shipped', label: '已发货亏损订单归因', icon: <AlertOutlined /> },
    ],
    archivedChildren: [],
  },
  {
    key: 'domain.tasks',
    label: '整改流转与待办',
    emoji: '🔄',
    icon: <SyncOutlined />,
    hasTodoBadge: true,
    children: [
      { key: 'tasks.items', label: '整改待办流转', icon: <SyncOutlined /> },
      { key: 'tasks.review', label: '延期审批与效果复盘', icon: <CheckCircleOutlined /> },
    ],
  },
]
