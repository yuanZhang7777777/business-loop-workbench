import { useServerSort } from '../../../utils/tableSort'
import React, { useEffect, useMemo, useState } from 'react'
import { CopyOutlined, SearchOutlined } from '@ant-design/icons'
import { Alert, Button, Drawer, Input, Space, Table, message } from 'antd'
import { useUnshippedOrders } from '../../../api/hooks/useAutomation'
import { EmptyState, ErrorState, PageSkeleton } from '../../../components/shared'
import type { UnshippedOrderRecord } from '../../../types/losses'
import {
  buildOrderColumns,
  copyTextToClipboard,
  extractFallbackErpSearchString,
} from './lossesFormatters'

export interface UnshippedOrderDrawerTarget {
  kind: 'void' | 'exception'
  title: string
  subtitle?: string
  shop?: string
  owner?: string
  problem_type?: string
  howto?: string
}

export interface UnshippedOrderDrawerProps {
  open: boolean
  runDay?: string
  shift?: string
  target: UnshippedOrderDrawerTarget | null
  refreshTick: number
  onClose: () => void
}

export const UnshippedOrderDrawer: React.FC<UnshippedOrderDrawerProps> = ({
  open,
  runDay,
  shift,
  target,
  refreshTick,
  onClose,
}) => {
  const sorting = useServerSort()
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [draftSearch, setDraftSearch] = useState('')
  const [search, setSearch] = useState('')

  useEffect(() => {
    setPage(1)
    sorting.choose()
    setDraftSearch('')
    setSearch('')
  }, [target?.kind, target?.shop, target?.owner, target?.problem_type, runDay, shift])

  const { data, isLoading, isFetching, isError, error, refetch } = useUnshippedOrders(
    {
      run_day: runDay,
      shift,
      kind: target?.kind ?? 'void',
      shop: target?.shop,
      owner: target?.owner,
      problem_type: target?.problem_type,
      search: search || undefined,
      page,
      page_size: pageSize,
      ...sorting.params,
    },
    { enabled: open && Boolean(target), refreshTick },
  )

  const items = data?.items || []

  const columns = useMemo(
    () =>
      buildOrderColumns(
        target?.kind ?? 'void',
        items,
        data?.raw_labels || data?.raw_label,
        data?.columns,
      ),
    [data?.columns, data?.raw_label, data?.raw_labels, items, target?.kind],
  )

  const erpSearchString = useMemo(() => {
    if (target?.kind !== 'void') return ''
    if (data?.erp_search_string && data.erp_search_string.trim()) {
      return data.erp_search_string.trim()
    }
    return extractFallbackErpSearchString(items)
  }, [data?.erp_search_string, items, target?.kind])

  const isCrossDept = Boolean(
    target?.kind === 'exception' &&
      (`${target.problem_type || ''} ${target.howto || ''}`.includes('跨部') ||
        `${target.problem_type || ''} ${target.howto || ''}`.includes('调拨')),
  )

  const handleCopyErp = async () => {
    if (!erpSearchString) {
      message.warning('当前暂无可复制的 ERP 搜索串')
      return
    }
    const ok = await copyTextToClipboard(erpSearchString)
    if (ok) {
      message.success('已复制 ERP 搜索串，可直接粘贴到 ERP 订单查询框')
    } else {
      message.error('复制失败，请手动选中复制')
    }
  }

  return (
    <Drawer
      title={target?.title || '订单明细'}
      placement="right"
      width={780}
      open={open}
      onClose={onClose}
      extra={
        target?.kind === 'void' ? (
          <Button
            size="small"
            type="primary"
            icon={<CopyOutlined />}
            disabled={!erpSearchString}
            onClick={handleCopyErp}
          >
            复制 ERP 搜索串
          </Button>
        ) : null
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        {target?.subtitle && (
          <div style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>{target.subtitle}</div>
        )}

        {/* 01 重亏表：ERP 搜索串快捷复制盒 */}
        {target?.kind === 'void' && erpSearchString && (
          <div
            style={{
              background: 'var(--wb-surface-subtle)',
              border: '1px solid var(--wb-border)',
              borderRadius: 'var(--wb-radius)',
              padding: '8px 10px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
            }}
          >
            <div style={{ minWidth: 0, flex: 1 }}>
              <div style={{ fontSize: 11, color: 'var(--wb-text-2)', marginBottom: 2 }}>
                ERP 搜索框逗号拼接串（批量标作废直贴）
              </div>
              <div
                className="wb-num"
                style={{
                  fontSize: 12,
                  color: 'var(--wb-text)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
                title={erpSearchString}
              >
                {erpSearchString}
              </div>
            </div>
            <Button size="small" icon={<CopyOutlined />} onClick={handleCopyErp}>
              复制 ERP 搜索串
            </Button>
          </div>
        )}

        {/* 02 异常表：大白话与傻瓜步骤摘要 + 跨部调拨提示 */}
        {target?.kind === 'exception' && (target.problem_type || target.howto) && (
          <div
            style={{
              background: 'var(--wb-warning-bg)',
              border: '1px solid #fde68a',
              borderRadius: 'var(--wb-radius)',
              padding: '8px 12px',
              fontSize: 12,
              color: 'var(--wb-text-2)',
              lineHeight: 1.6,
            }}
          >
            {target.problem_type && (
              <div>
                <strong style={{ color: 'var(--wb-text)' }}>问题类型（大白话）：</strong>
                {target.problem_type}
              </div>
            )}
            {target.howto && (
              <div>
                <strong style={{ color: 'var(--wb-text)' }}>怎么处理（傻瓜步骤）：</strong>
                {target.howto}
              </div>
            )}
          </div>
        )}

        {isCrossDept && (
          <Alert
            type="info"
            showIcon
            message="跨部调拨操作指引"
            description="请先联系调出方负责人确认可调数量，确认后复制 02 表「跨部调拨 OPS 模板」A~G 列直接导入 OPS 提交调拨。"
          />
        )}

        {/* 抽屉内搜索 */}
        <Space size={8} wrap>
          <Input
            size="small"
            allowClear
            prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
            placeholder="搜索订单号 / SKU / 关键词"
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
            style={{ width: 240 }}
          />
          <Button
            size="small"
            onClick={() => {
              setSearch(draftSearch.trim())
              setPage(1)
            }}
          >
            搜索
          </Button>
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
            共 {data?.total ?? 0} 条订单明细
          </span>
        </Space>

        {/* 明细表 */}
        {isLoading ? (
          <PageSkeleton variant="table" />
        ) : isError ? (
          <ErrorState error={error} onRetry={() => refetch()} title="订单明细加载失败" />
        ) : items.length === 0 ? (
          <EmptyState title="暂无符合条件的订单明细" hint="可清空搜索关键词后重新查看。" />
        ) : (
          <Table<UnshippedOrderRecord>
            rowKey={(r, idx) =>
              String(r.order_no || r.erp_order_no || r.order_id || r.row_key || `row-${page}-${idx}`)
            }
            size="small"
            loading={isFetching && !isLoading}
            dataSource={items}
            columns={sorting.columns(columns)}
            onChange={sorting.onChange(() => setPage(1))}
            scroll={{ x: Math.max(680, columns.length * 130) }}
            pagination={{
              current: page,
              pageSize,
              total: data?.total ?? 0,
              showSizeChanger: true,
              pageSizeOptions: [10, 20, 50, 100],
              showTotal: (t) => `共 ${t} 单`,
              onChange: (p, ps) => {
                setPage(p)
                setPageSize(ps)
              },
            }}
          />
        )}
      </div>
    </Drawer>
  )
}
