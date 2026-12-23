import React, { useMemo, useState } from 'react'
import { EyeOutlined, SendOutlined } from '@ant-design/icons'
import { Button, Space, Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { EmptyState, StatusLight } from '../../../components/shared'
import type { UnshippedExceptionOwnerRow } from '../../../types/losses'
import { formatInt } from './lossesFormatters'

export interface ExceptionOwnersTableProps {
  rows: UnshippedExceptionOwnerRow[]
  isOperator: boolean
  currentUserId?: number | null
  currentUserName?: string
  highlightKey?: string
  focusSearch?: string
  onViewOrders: (row: UnshippedExceptionOwnerRow) => void
  onDispatchRows: (rows: UnshippedExceptionOwnerRow[]) => void
  onFocusTask?: (taskId: number) => void
}

function isCrossDeptTransfer(problemType: string, howto: string): boolean {
  const combined = `${problemType || ''} ${howto || ''}`
  return combined.includes('跨部') || combined.includes('调拨')
}

export const ExceptionOwnersTable: React.FC<ExceptionOwnersTableProps> = ({
  rows,
  isOperator,
  currentUserId,
  currentUserName,
  highlightKey,
  focusSearch,
  onViewOrders,
  onDispatchRows,
  onFocusTask,
}) => {
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [showAll, setShowAll] = useState(false)

  const canDispatchRow = (row: UnshippedExceptionOwnerRow): boolean => {
    if (row.dispatched_item_id) return false
    if (!isOperator) return true
    if (currentUserId && row.owner_user_id && row.owner_user_id === currentUserId) return true
    if (currentUserName && row.owner_name === currentUserName) return true
    return false
  }

  const sortedRows = useMemo(
    () => [...rows].sort((a, b) => (b.pending_orders || 0) - (a.pending_orders || 0)),
    [rows],
  )

  const hasFocusInTail = useMemo(() => {
    if (!highlightKey && !focusSearch) return false
    const q = (focusSearch || '').trim().toLowerCase()
    const idx = sortedRows.findIndex(
      (r) =>
        (highlightKey && r.row_key === highlightKey) ||
        (q &&
          (r.owner_name.toLowerCase().includes(q) ||
            r.problem_type.toLowerCase().includes(q))),
    )
    return idx >= 10
  }, [focusSearch, highlightKey, sortedRows])

  const visibleRows = showAll || hasFocusInTail ? sortedRows : sortedRows.slice(0, 10)

  const anyDispatchable = useMemo(
    () => sortedRows.some((r) => canDispatchRow(r)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [sortedRows, isOperator, currentUserId, currentUserName],
  )

  const selectedRows = useMemo(() => {
    const keySet = new Set(selectedKeys.map(String))
    return sortedRows.filter((r) => keySet.has(r.row_key) && canDispatchRow(r))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedKeys, sortedRows, isOperator, currentUserId, currentUserName])

  const columns: ColumnsType<UnshippedExceptionOwnerRow> = [
    {
      title: '通知对象',
      dataIndex: 'owner_name',
      key: 'owner_name',
      fixed: 'left',
      width: 96,
      render: (name: string, r) => (
        <div style={{ whiteSpace: 'nowrap' }}>
          <span style={{ fontWeight: 600, color: 'var(--wb-text)' }}>{name || '未匹配'}</span>
          {r.owner_match === 'unmatched' && (
            <Tag color="warning" style={{ marginLeft: 4, fontSize: 10, lineHeight: '16px' }}>
              待补别名
            </Tag>
          )}
        </div>
      ),
    },
    {
      title: '集团',
      dataIndex: 'group',
      key: 'group',
      width: 68,
      render: (g: string) => <span style={{ color: 'var(--wb-text-2)', whiteSpace: 'nowrap' }}>{g || '—'}</span>,
    },
    {
      title: '问题类型',
      dataIndex: 'problem_type',
      key: 'problem_type',
      width: 162,
      render: (pt: string, r) => (
        <div style={{ maxWidth: 150 }}>
          <Tooltip title={pt || '—'}>
            <div
              style={{
                fontWeight: 500,
                color: 'var(--wb-text)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {pt || '—'}
            </div>
          </Tooltip>
          {isCrossDeptTransfer(pt, r.howto) && (
            <Tag color="blue" style={{ marginTop: 2, marginInlineEnd: 0, fontSize: 10, lineHeight: '16px' }}>
              跨部调拨
            </Tag>
          )}
        </div>
      ),
    },
    {
      title: (
        <div className="wb-th-stack">
          <span>待处理</span>
          <span className="wb-th-sub">单数</span>
        </div>
      ),
      dataIndex: 'pending_orders',
      key: 'pending_orders',
      align: 'right',
      width: 74,
      sorter: (a, b) => a.pending_orders - b.pending_orders,
      render: (v: number) => (
        <span className="wb-num-right" style={{ fontWeight: 600, color: 'var(--wb-warning-fg)' }}>
          {formatInt(v)}
        </span>
      ),
    },
    {
      title: '怎么处理',
      dataIndex: 'howto',
      key: 'howto',
      width: 244,
      render: (howto: string, r) => {
        const cross = isCrossDeptTransfer(r.problem_type, howto)
        return (
          <div style={{ maxWidth: 232, fontSize: 12, lineHeight: 1.45 }}>
            <Tooltip title={howto}>
              <div
                style={{
                  color: 'var(--wb-text-2)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {howto || '—'}
              </div>
            </Tooltip>
            {cross && (
              <div
                style={{
                  fontSize: 11,
                  color: 'var(--wb-primary)',
                  marginTop: 2,
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                操作提示：找调出方确认后复制 02 表 A~G 列直传 OPS
              </div>
            )}
          </div>
        )
      },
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
      width: 140,
      render: (_: unknown, row) => {
        const allowDispatch = canDispatchRow(row)
        return (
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
            {allowDispatch && (
              <Button
                size="small"
                type="primary"
                ghost
                icon={<SendOutlined />}
                style={{ padding: '0 6px' }}
                title={isOperator ? '加入我的待办' : '一键派送给通知对象'}
                onClick={() => onDispatchRows([row])}
              >
                {isOperator ? '加待办' : '派送'}
              </Button>
            )}
          </Space>
        )
      },
    },
  ]

  const isFocusedRow = (r: UnshippedExceptionOwnerRow) => {
    if (highlightKey && r.row_key === highlightKey) return true
    if (
      focusSearch &&
      (r.owner_name.toLowerCase().includes(focusSearch.trim().toLowerCase()) ||
        r.problem_type.toLowerCase().includes(focusSearch.trim().toLowerCase()))
    ) {
      return true
    }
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
            异常需人工跟进与跨部调拨（02 表 · 按负责人汇总）
          </span>
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)', marginLeft: 8 }}>
            共 {sortedRows.length} 组通知事项 · 按待处理单数降序
          </span>
        </div>

        <Space size={8} wrap>
          {sortedRows.length > 10 && !hasFocusInTail && (
            <Button size="small" type="link" onClick={() => setShowAll((v) => !v)}>
              {showAll ? '收起至 Top 10' : `展开全部（${sortedRows.length} 组）`}
            </Button>
          )}
          {anyDispatchable && (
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
              {isOperator ? '批量加入我的待办' : '批量派送给通知对象'}
              {selectedRows.length > 0 ? `（${selectedRows.length}）` : ''}
            </Button>
          )}
        </Space>
      </div>

      {sortedRows.length === 0 ? (
        <EmptyState
          title="本班无异常人工跟进事项"
          hint="当前筛选范围或班次下暂无 02 表异常需人工跟进记录。"
        />
      ) : (
        <Table<UnshippedExceptionOwnerRow>
          rowKey="row_key"
          size="small"
          pagination={showAll || hasFocusInTail ? { pageSize: 20, showTotal: (t) => `共 ${t} 组事项` } : false}
          dataSource={visibleRows}
          columns={columns}
          scroll={{ x: 'max-content' }}
          rowClassName={(r) => (isFocusedRow(r) ? 'wb-row-focused' : '')}
          rowSelection={
            anyDispatchable
              ? {
                  selectedRowKeys: selectedKeys,
                  onChange: (keys) => setSelectedKeys(keys),
                  getCheckboxProps: (r) => ({
                    disabled: !canDispatchRow(r),
                    title: r.dispatched_item_id
                      ? `已在流转 #${r.dispatched_item_id}`
                      : !canDispatchRow(r)
                        ? '仅可派送本人名下异常事项'
                        : undefined,
                  }),
                }
              : undefined
          }
        />
      )}
    </div>
  )
}
