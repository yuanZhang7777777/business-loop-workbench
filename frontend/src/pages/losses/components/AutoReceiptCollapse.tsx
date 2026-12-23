import React, { useEffect, useMemo, useState } from 'react'
import { SearchOutlined } from '@ant-design/icons'
import { Button, Collapse, Input, Space, Table, Tabs } from 'antd'
import { useUnshippedOrders } from '../../../api/hooks/useAutomation'
import { EmptyState, ErrorState, PageSkeleton } from '../../../components/shared'
import type { UnshippedOrderRecord } from '../../../types/losses'
import { useServerSort } from '../../../utils/tableSort'
import { buildOrderColumns } from './lossesFormatters'

type ReceiptKind = 'zhuting' | 'ops' | 'erp'

export interface AutoReceiptCollapseProps {
  runDay?: string
  shift?: string
  refreshTick: number
}

const ReceiptTabContent: React.FC<{
  kind: ReceiptKind
  runDay?: string
  shift?: string
  enabled: boolean
  refreshTick: number
}> = ({ kind, runDay, shift, enabled, refreshTick }) => {
  const sorting = useServerSort()
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [draftSearch, setDraftSearch] = useState('')
  const [search, setSearch] = useState('')

  useEffect(() => {
    setPage(1)
  }, [runDay, shift, kind])

  const { data, isLoading, isFetching, isError, error, refetch } = useUnshippedOrders(
    {
      run_day: runDay,
      shift,
      kind,
      search: search || undefined,
      page,
      page_size: pageSize,
      ...sorting.params,
    },
    { enabled, refreshTick },
  )

  const items = data?.items || []
  const columns = useMemo(
    () => buildOrderColumns(kind, items, data?.raw_labels || data?.raw_label, data?.columns),
    [data?.columns, data?.raw_label, data?.raw_labels, items, kind],
  )

  if (!enabled) return null
  if (isLoading) return <PageSkeleton variant="table" />
  if (isError) return <ErrorState error={error} onRetry={() => refetch()} title="自动执行回执加载失败" />

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <Space size={8} wrap>
        <Input
          size="small"
          allowClear
          prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
          placeholder="搜索订单号 / 店铺 / SKU"
          value={draftSearch}
          onChange={(e) => {
            setDraftSearch(e.target.value)
            if (!e.target.value) {
              setSearch('')
              setPage(1)
            }
          }}
          onPressEnter={() => {
            setSearch(draftSearch.trim())
            setPage(1)
          }}
          style={{ width: 220 }}
        />
        <Button
          size="small"
          onClick={() => {
            setSearch(draftSearch.trim())
            setPage(1)
          }}
        >
          查询
        </Button>
        <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
          共 {data?.total ?? 0} 条回执记录
        </span>
      </Space>

      {items.length === 0 ? (
        <EmptyState title="本班暂无该类自动执行回执明细" hint="可能本班该链路无触发订单，或已按权限裁剪。" />
      ) : (
        <Table<UnshippedOrderRecord>
          rowKey={(r, idx) =>
            String(r.order_no || r.erp_order_no || r.order_id || r.row_key || `${kind}-${page}-${idx}`)
          }
          size="small"
          loading={isFetching && !isLoading}
          dataSource={items}
          columns={sorting.columns(columns)}
          onChange={sorting.onChange(() => setPage(1))}
          scroll={{ x: Math.max(820, columns.length * 130) }}
          pagination={{
            current: page,
            pageSize,
            total: data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [10, 20, 50, 100],
            showTotal: (t) => `共 ${t} 条`,
            onChange: (p, ps) => {
              setPage(p)
              setPageSize(ps)
            },
          }}
        />
      )}
    </div>
  )
}

export const AutoReceiptCollapse: React.FC<AutoReceiptCollapseProps> = ({
  runDay,
  shift,
  refreshTick,
}) => {
  const [activeKeys, setActiveKeys] = useState<string[]>([])
  const [activeTab, setActiveTab] = useState<ReceiptKind>('zhuting')

  const isExpanded = activeKeys.includes('receipts')

  return (
    <Collapse
      activeKey={activeKeys}
      onChange={(keys) => setActiveKeys(Array.isArray(keys) ? keys.map(String) : [String(keys)])}
      style={{
        background: 'var(--wb-surface)',
        border: '1px solid var(--wb-border)',
        borderRadius: 'var(--wb-radius-lg)',
      }}
      items={[
        {
          key: 'receipts',
          label: (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
                本班自动执行回执（03 表 · 只读明细，按需展开加载）
              </span>
              <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                竹亭 3% 提价 / OPS 同仓调拨 / ERP 解禁转物流
              </span>
            </div>
          ),
          children: (
            <Tabs
              size="small"
              activeKey={activeTab}
              onChange={(k) => setActiveTab(k as ReceiptKind)}
              items={[
                {
                  key: 'zhuting',
                  label: '竹亭 3% 提价回执',
                  children: (
                    <ReceiptTabContent
                      kind="zhuting"
                      runDay={runDay}
                      shift={shift}
                      enabled={isExpanded && activeTab === 'zhuting'}
                      refreshTick={refreshTick}
                    />
                  ),
                },
                {
                  key: 'ops',
                  label: 'OPS 同仓自动调拨明细',
                  children: (
                    <ReceiptTabContent
                      kind="ops"
                      runDay={runDay}
                      shift={shift}
                      enabled={isExpanded && activeTab === 'ops'}
                      refreshTick={refreshTick}
                    />
                  ),
                },
                {
                  key: 'erp',
                  label: 'ERP 自动解禁与转物流明细',
                  children: (
                    <ReceiptTabContent
                      kind="erp"
                      runDay={runDay}
                      shift={shift}
                      enabled={isExpanded && activeTab === 'erp'}
                      refreshTick={refreshTick}
                    />
                  ),
                },
              ]}
            />
          ),
        },
      ]}
    />
  )
}
