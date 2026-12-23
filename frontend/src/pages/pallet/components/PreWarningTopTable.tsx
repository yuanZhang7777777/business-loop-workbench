import React, { useMemo, useState } from 'react'
import { SendOutlined } from '@ant-design/icons'
import { Button, Space, Table, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { CopyText, EmptyState, StatusLight } from '../../../components/shared'
import { COUNTRY_CN } from '../../../utils/format'
import type { PreWarningSkuRow } from '../../../types/pallet'
import { formatCnyExact, formatQty } from './palletFormatters'

export interface PreWarningTopTableProps {
  rows: PreWarningSkuRow[]
  isOperator: boolean
  highlightKey?: string
  searchHint?: string
  onDispatchRows: (rows: PreWarningSkuRow[]) => void
  onFocusTask?: (taskId: number) => void
  onViewAllPreWarning: () => void
}

export const PreWarningTopTable: React.FC<PreWarningTopTableProps> = ({
  rows,
  isOperator,
  highlightKey,
  searchHint,
  onDispatchRows,
  onFocusTask,
  onViewAllPreWarning,
}) => {
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])

  const rowKeyFn = (r: PreWarningSkuRow) => `${r.sku}:${r.country}:${r.sku_record_id}`

  const selectedRows = useMemo(() => {
    const keySet = new Set(selectedKeys.map(String))
    return rows.filter((r) => keySet.has(rowKeyFn(r)) && !r.dispatched_item_id)
  }, [rows, selectedKeys])

  const columns: ColumnsType<PreWarningSkuRow> = [
    {
      title: 'SKU / 国家',
      dataIndex: 'sku',
      key: 'sku',
      fixed: 'left',
      width: 138,
      render: (sku: string, r) => (
        <div style={{ maxWidth: 138, overflowWrap: 'anywhere' }}>
          <div className="wb-num" style={{ whiteSpace: 'normal', fontWeight: 600, color: 'var(--wb-text)' }}>
            <CopyText text={sku} />
          </div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
            {COUNTRY_CN[r.country] ? `${COUNTRY_CN[r.country]} (${r.country})` : r.country || '—'}
          </div>
        </div>
      ),
    },
    {
      title: '店铺',
      dataIndex: 'shop_name',
      key: 'shop_name',
      width: 134,
      render: (s: string) => <div style={{ maxWidth: 122 }}><CopyText text={s} /></div>,
    },
    {
      title: '运营',
      dataIndex: 'operator_name',
      key: 'operator_name',
      width: 74,
      render: (op: string, r) => (
        <Tooltip title={r.supervisor_name ? `所属主管：${r.supervisor_name}` : undefined}>
          <span style={{ whiteSpace: 'nowrap' }}>{op || '未归属'}</span>
        </Tooltip>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>上架 / 距门槛</span>
          <span className="wb-th-sub">60天门槛</span>
        </div>
      ),
      dataIndex: 'days_to_threshold',
      key: 'days_to_threshold',
      align: 'right',
      width: 104,
      sorter: (a, b) => a.days_to_threshold - b.days_to_threshold,
      render: (d: number, r) => (
        <div className="wb-num-right">
          <div
            style={{
              fontWeight: 600,
              color: d <= 7 ? 'var(--wb-danger-fg)' : d <= 15 ? 'var(--wb-warning-fg)' : 'var(--wb-text)',
            }}
          >
            还剩 {d} 天
          </div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>上架 {formatQty(r.listing_days)} 天</div>
        </div>
      ),
    },
    {
      title: '单销',
      dataIndex: 'daily_sales',
      key: 'daily_sales',
      align: 'right',
      width: 64,
      render: (v: number) => <span className="wb-num-right">{Number.isFinite(v) ? v.toFixed(2) : '—'}</span>,
    },
    {
      title: '海外在库',
      dataIndex: 'overseas_onhand_qty',
      key: 'overseas_onhand_qty',
      align: 'right',
      width: 80,
      render: (v: number) => <span className="wb-num-right">{formatQty(v)} 件</span>,
    },
    {
      title: '保留件数',
      dataIndex: 'retain_qty',
      key: 'retain_qty',
      align: 'right',
      width: 82,
      render: (v: number, r) => (
        <Tooltip title={`保留天数：${r.retain_days} 天档`}>
          <span className="wb-num-right">{formatQty(v, 1)} 件</span>
        </Tooltip>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>预估月度计提</span>
          <span className="wb-th-sub">新增上限</span>
        </div>
      ),
      dataIndex: 'projected_prov_amount_cny',
      key: 'projected_prov_amount_cny',
      align: 'right',
      width: 116,
      sorter: (a, b) => a.projected_prov_amount_cny - b.projected_prov_amount_cny,
      render: (v: number) => (
        <span className="wb-num-right" style={{ fontWeight: 600, color: 'var(--wb-warning-fg)' }}>
          {formatCnyExact(v, 2)}
        </span>
      ),
    },
    {
      title: '流转状态',
      dataIndex: 'dispatched_item_id',
      key: 'dispatched_item_id',
      width: 118,
      render: (id: number | null, r) => {
        if (id) {
          return (
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 'auto', fontWeight: 600 }}
              onClick={() => onFocusTask?.(id)}
            >
              已在流转 #{id}
            </Button>
          )
        }
        return (
          <Space size={6}>
            <StatusLight status="gray" text="未派单" compact />
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 'auto' }}
              onClick={() => onDispatchRows([r])}
            >
              {isOperator ? '加入待办' : '派单'}
            </Button>
          </Space>
        )
      },
    },
  ]

  const isFocusedRow = (r: PreWarningSkuRow) => {
    if (!highlightKey && !searchHint) return false
    const key1 = `pallet_pre:${r.sku}:${r.country}`
    const key2 = `${r.sku}:${r.country}`
    return (
      (highlightKey && (highlightKey === key1 || highlightKey === key2 || highlightKey === `pallet_prov:${key2}` || highlightKey === r.sku)) ||
      (searchHint && String(r.sku).toLowerCase() === searchHint.trim().toLowerCase())
    )
  }

  return (
    <div className="wb-surface-card">
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
          marginBottom: 10,
        }}
      >
        <div>
          <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
            30 天准计提明细{rows.length > 0 ? ` · 预估新增金额前 ${rows.length} 条` : ''}
          </span>
          <span style={{ fontSize: 12, color: 'var(--wb-text-2)', marginLeft: 8 }}>
            上架 31–60 天且海外在库超出保留件数，点击表头可在榜内排序
          </span>
        </div>

        <Space size={8} wrap>
          <Button size="small" onClick={onViewAllPreWarning}>
            查看全量 30 天准计提明细
          </Button>
          <Button
            size="small"
            type="primary"
            icon={<SendOutlined />}
            disabled={selectedRows.length === 0}
            onClick={() => {
              onDispatchRows(selectedRows)
              setSelectedKeys([])
            }}
          >
            {isOperator ? '加入我的待办' : '批量派单'}
            {selectedRows.length > 0 ? `（${selectedRows.length}）` : ''}
          </Button>
        </Space>
      </div>

      {rows.length === 0 ? (
        <EmptyState
          title="当前筛选下暂无 30 天准计提预警 SKU"
          hint="说明当前范围内没有上架 31–60 天且海外在库超储的海外仓 SKU。"
        />
      ) : (
        <Table<PreWarningSkuRow>
          rowKey={rowKeyFn}
          size="small"
          pagination={false}
          dataSource={rows}
          columns={columns}
          scroll={{ x: 'max-content' }}
          rowClassName={(r) => (isFocusedRow(r) ? 'wb-row-focused' : '')}
          rowSelection={{
            selectedRowKeys: selectedKeys,
            onChange: (keys) => setSelectedKeys(keys),
            getCheckboxProps: (record) => ({
              disabled: Boolean(record.dispatched_item_id),
              title: record.dispatched_item_id ? `已在流转 #${record.dispatched_item_id}` : undefined,
            }),
          }}
        />
      )}
    </div>
  )
}
