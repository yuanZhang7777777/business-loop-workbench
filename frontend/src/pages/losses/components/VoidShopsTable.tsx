import { byNumber, byText } from '../../../utils/tableSort'
import React, { useMemo, useState } from 'react'
import { EyeOutlined, SendOutlined } from '@ant-design/icons'
import { Button, Space, Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { CopyText, EmptyState, StatusLight } from '../../../components/shared'
import type { UnshippedVoidShopRow } from '../../../types/losses'
import { formatInt, formatSignedCny } from './lossesFormatters'

export interface VoidShopsTableProps {
  rows: UnshippedVoidShopRow[]
  canDispatch: boolean
  highlightKey?: string
  focusSearch?: string
  onViewOrders: (row: UnshippedVoidShopRow) => void
  onDispatchRows: (rows: UnshippedVoidShopRow[]) => void
  onFocusTask?: (taskId: number) => void
}

export const VoidShopsTable: React.FC<VoidShopsTableProps> = ({
  rows,
  canDispatch,
  highlightKey,
  focusSearch,
  onViewOrders,
  onDispatchRows,
  onFocusTask,
}) => {
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [showAll, setShowAll] = useState(false)

  // 默认按合计预估亏损从最亏开始排（负值越小越靠前）
  const sortedRows = useMemo(
    () =>
      [...rows].sort(
        (a, b) => (a.est_loss_cny ?? 0) - (b.est_loss_cny ?? 0),
      ),
    [rows],
  )

  const hasFocusInTail = useMemo(() => {
    if (!highlightKey && !focusSearch) return false
    const q = (focusSearch || '').trim().toLowerCase()
    const idx = sortedRows.findIndex(
      (r) =>
        (highlightKey && r.row_key === highlightKey) ||
        (q && r.shop_name.toLowerCase().includes(q)),
    )
    return idx >= 10
  }, [focusSearch, highlightKey, sortedRows])

  const visibleRows = showAll || hasFocusInTail ? sortedRows : sortedRows.slice(0, 10)

  const selectedRows = useMemo(() => {
    const keySet = new Set(selectedKeys.map(String))
    return sortedRows.filter((r) => keySet.has(r.row_key) && !r.dispatched_item_id)
  }, [selectedKeys, sortedRows])

  const columns: ColumnsType<UnshippedVoidShopRow> = [
    {
      title: '店铺 / 集团',
      sorter: byText(r => r.shop_name),
      dataIndex: 'shop_name',
      key: 'shop_name',
      fixed: 'left',
      width: 136,
      render: (name: string, r) => (
        <div style={{ maxWidth: 124 }}>
          <Tooltip title={name || '—'}>
            <div
              style={{
                fontWeight: 600,
                color: 'var(--wb-text)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              <CopyText text={name} />
            </div>
          </Tooltip>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)', whiteSpace: 'nowrap' }}>{r.group || '—'}</div>
        </div>
      ),
    },
    {
      title: '负责人 / 主管',
      sorter: byText(r => r.owner_name),
      dataIndex: 'owner_name',
      key: 'owner_name',
      width: 98,
      render: (name: string, r) => (
        <div style={{ whiteSpace: 'nowrap' }}>
          <span style={{ fontWeight: 500 }}>{name || '未匹配'}</span>
          {r.owner_match === 'unmatched' && (
            <Tag color="warning" style={{ marginLeft: 4, fontSize: 10, lineHeight: '16px' }}>
              待补别名
            </Tag>
          )}
          {r.decider_name && (
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>主管：{r.decider_name}</div>
          )}
        </div>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>待决策</span>
          <span className="wb-th-sub">重亏单</span>
        </div>
      ),
      dataIndex: 'pending_orders',
      key: 'pending_orders',
      align: 'right',
      width: 72,
      sorter: (a, b) => a.pending_orders - b.pending_orders,
      render: (v: number) => (
        <span className="wb-num-right" style={{ fontWeight: 600 }}>
          {formatInt(v)}
        </span>
      ),
    },
    {
      title: '仓型拆解',
      key: 'warehouse_split',
      width: 152,
      render: (_: unknown, r) => (
        <Tooltip
          title={`禁发 ${formatInt(r.blocked_orders)} · 直发 ${formatInt(r.direct_orders)} · 海外仓 ${formatInt(r.overseas_orders)}`}
        >
          <span
            className="wb-num"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              padding: '2px 7px',
              borderRadius: 'var(--wb-radius-sm)',
              background: 'var(--wb-surface-subtle)',
              border: '1px solid var(--wb-border)',
              fontSize: 11,
              color: 'var(--wb-text-2)',
              whiteSpace: 'nowrap',
            }}
          >
            <span>禁发 {formatInt(r.blocked_orders)}</span>
            <span style={{ color: 'var(--wb-border-hover)' }}>·</span>
            <span>直发 {formatInt(r.direct_orders)}</span>
            <span style={{ color: 'var(--wb-border-hover)' }}>·</span>
            <span>海外 {formatInt(r.overseas_orders)}</span>
          </span>
        </Tooltip>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>合计预估亏损</span>
          <span className="wb-th-sub">单均亏损</span>
        </div>
      ),
      dataIndex: 'est_loss_cny',
      key: 'est_loss_cny',
      align: 'right',
      width: 108,
      sorter: byNumber(r => r.est_loss_cny),
      render: (v: number | null, r) => (
        <div className="wb-num-right">
          <div style={{ fontWeight: 600, color: 'var(--wb-danger-fg)' }}>{formatSignedCny(v, 2)}</div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>单均 {formatSignedCny(r.avg_loss_cny, 2)}</div>
        </div>
      ),
    },
    {
      title: '决策说明',
      dataIndex: 'guidance',
      key: 'guidance',
      width: 138,
      render: (g: string) =>
        g ? (
          <Tooltip title={g}>
            <div
              style={{
                maxWidth: 126,
                color: 'var(--wb-text-2)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {g}
            </div>
          </Tooltip>
        ) : (
          '—'
        ),
    },
    {
      title: '流转状态',
      dataIndex: 'dispatched_item_id',
      key: 'dispatched_item_id',
      width: 84,
      render: (id: number | null) =>
        id ? (
          <Button
            size="small"
            type="link"
            style={{ padding: 0, height: 'auto', fontWeight: 600 }}
            onClick={() => onFocusTask?.(id)}
          >
            已在流转 #{id}
          </Button>
        ) : (
          <StatusLight status="gray" text="未派送" compact />
        ),
    },
    {
      title: '操作',
      key: 'actions',
      width: canDispatch ? 136 : 82,
      render: (_: unknown, row) => (
        <Space size={4}>
          <Button
            size="small"
            icon={<EyeOutlined />}
            style={{ padding: '0 6px' }}
            title="查看订单明细"
            onClick={() => onViewOrders(row)}
          >
            明细
          </Button>
          {canDispatch && !row.dispatched_item_id && (
            <Button
              size="small"
              type="primary"
              ghost
              icon={<SendOutlined />}
              style={{ padding: '0 6px' }}
              title="一键派送给主管"
              onClick={() => onDispatchRows([row])}
            >
              派送
            </Button>
          )}
        </Space>
      ),
    },
  ]

  const isFocusedRow = (r: UnshippedVoidShopRow) => {
    if (highlightKey && r.row_key === highlightKey) return true
    if (focusSearch && r.shop_name.toLowerCase().includes(focusSearch.trim().toLowerCase())) return true
    return false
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
            重亏待主管确认作废（01 表 · 按店铺集中度）
          </span>
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)', marginLeft: 8 }}>
            共 {sortedRows.length} 家店铺 · 按合计预估亏损最重排序 · 同日跨班次自动去重
          </span>
        </div>

        <Space size={8} wrap>
          {sortedRows.length > 10 && !hasFocusInTail && (
            <Button size="small" type="link" onClick={() => setShowAll((v) => !v)}>
              {showAll ? '收起至 Top 10' : `展开全部（${sortedRows.length} 店）`}
            </Button>
          )}
          {canDispatch && (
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
              批量派送给主管{selectedRows.length > 0 ? `（${selectedRows.length}）` : ''}
            </Button>
          )}
        </Space>
      </div>

      {sortedRows.length === 0 ? (
        <EmptyState
          title="本班无重亏待确认作废店铺"
          hint="当前筛选范围或班次下暂无 01 表重度亏损店铺记录。"
        />
      ) : (
        <Table<UnshippedVoidShopRow>
          rowKey="row_key"
          size="small"
          pagination={showAll || hasFocusInTail ? { pageSize: 20, showTotal: (t) => `共 ${t} 家店铺` } : false}
          dataSource={visibleRows}
          columns={columns}
          scroll={{ x: 'max-content' }}
          rowClassName={(r) => (isFocusedRow(r) ? 'wb-row-focused' : '')}
          rowSelection={
            canDispatch
              ? {
                  selectedRowKeys: selectedKeys,
                  onChange: (keys) => setSelectedKeys(keys),
                  getCheckboxProps: (r) => ({
                    disabled: Boolean(r.dispatched_item_id),
                    title: r.dispatched_item_id ? `已在流转 #${r.dispatched_item_id}` : undefined,
                  }),
                }
              : undefined
          }
        />
      )}
    </div>
  )
}
