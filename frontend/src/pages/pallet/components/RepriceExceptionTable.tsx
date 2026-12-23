import { useServerSort } from '../../../utils/tableSort'
import React, { useEffect, useMemo, useState } from 'react'
import { ReloadOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import { Button, Input, Segmented, Select, Space, Table, Tag, Tooltip } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useRepricingExceptions } from '../../../api/hooks/usePallet'
import {
  CopyText,
  EmptyState,
  ErrorState,
  PageSkeleton,
  SceneChips,
  StatusLight,
} from '../../../components/shared'
import type {
  RepriceExceptionGroupBy,
  RepriceExceptionRowItem,
  RepriceExceptionSkuItem,
  RepriceExceptionStatus,
} from '../../../types/pallet'
import { formatBJ } from '../../../utils/format'
import { formatQty, formatSignedPct } from './palletFormatters'

export interface RepriceExceptionTableProps {
  status: RepriceExceptionStatus
  site: string
  reason: string
  search: string
  groupBy: RepriceExceptionGroupBy
  siteOptions: string[]
  lockedSupervisor: string | null
  isOperator: boolean
  highlightKey?: string
  focusSearch?: string
  refreshTick: number
  onStatusChange: (s: RepriceExceptionStatus) => void
  onSiteChange: (s: string) => void
  onReasonChange: (r: string) => void
  onSearchChange: (q: string) => void
  onGroupByChange: (g: RepriceExceptionGroupBy) => void
  onResetFilters: () => void
  onDispatchItems: (items: RepriceExceptionSkuItem[]) => void
  onFocusTask?: (taskId: number) => void
  onFocusMatchChange?: (found: boolean) => void
}

const STATUS_CHIPS = [
  { key: 'open', label: '待处理（失败+未入库）' },
  { key: 'failed', label: '调价失败' },
  { key: 'pending', label: '调价中' },
  { key: 'not_entered', label: '未入库/拦截' },
]

const ROW_STATUS_META: Record<string, { label: string; light: 'red' | 'amber' | 'green' | 'gray' }> = {
  failed: { label: '调价失败', light: 'red' },
  not_entered: { label: '未入库/拦截', light: 'amber' },
  pending: { label: '调价中', light: 'gray' },
  success: { label: '调价成功', light: 'green' },
}

const linkColumns: ColumnsType<RepriceExceptionRowItem> = [
  {
    title: '店铺',
    dataIndex: 'shop_name',
    key: 'shop_name',
    width: 140,
    ellipsis: true,
    render: (s: string) => <CopyText text={s} />,
  },
  {
    title: '变体 / Model ID',
    dataIndex: 'item_model_id',
    key: 'item_model_id',
    width: 136,
    ellipsis: true,
    render: (v: string) => <span className="wb-num" style={{ whiteSpace: 'nowrap' }}>{v || '—'}</span>,
  },
  {
    title: '调前价',
    dataIndex: 'price_before',
    key: 'price_before',
    align: 'right',
    width: 74,
    render: (v: number | null) => (
      <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{v !== null ? v.toFixed(2) : '—'}</span>
    ),
  },
  {
    title: '目标价',
    dataIndex: 'target_price',
    key: 'target_price',
    align: 'right',
    width: 74,
    render: (v: number | null) => (
      <span className="wb-num-right" style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
        {v !== null ? v.toFixed(2) : '—'}
      </span>
    ),
  },
  {
    title: '调后价',
    dataIndex: 'price_after',
    key: 'price_after',
    align: 'right',
    width: 74,
    render: (v: number | null) => (
      <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{v !== null ? v.toFixed(2) : '—'}</span>
    ),
  },
  {
    title: '调幅',
    dataIndex: 'change_pct',
    key: 'change_pct',
    align: 'right',
    width: 72,
    render: (v: number | null) => (
      <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatSignedPct(v, 1)}</span>
    ),
  },
  {
    title: '状态',
    dataIndex: 'status',
    key: 'status',
    width: 96,
    render: (s: string) => {
      const m = ROW_STATUS_META[s] || { label: s || '未知', light: 'gray' as const }
      return <StatusLight status={m.light} text={m.label} compact />
    },
  },
  {
    title: '原因归类',
    dataIndex: 'reason',
    key: 'reason',
    width: 160,
    ellipsis: true,
    render: (r: string) => r || '—',
  },
  {
    title: '平台返回信息',
    dataIndex: 'platform_message',
    key: 'platform_message',
    width: 180,
    ellipsis: true,
    render: (msg: string) =>
      msg ? (
        <Tooltip title={msg}>
          <span style={{ color: 'var(--wb-text-2)' }}>{msg}</span>
        </Tooltip>
      ) : (
        '—'
      ),
  },
  {
    title: '执行时间',
    dataIndex: 'executed_at',
    key: 'executed_at',
    width: 116,
    render: (t: string | null) => (
      <span className="wb-num" style={{ whiteSpace: 'nowrap' }}>{t ? formatBJ(t, 'short') : '—'}</span>
    ),
  },
]

const ExpandedSkuLinks: React.FC<{
  sku: string
  site: string
  status: RepriceExceptionStatus
  reason: string
  refreshTick: number
}> = ({ sku, site, status, reason, refreshTick }) => {
  const sorting = useServerSort()
  const { data, isLoading, isError, error, refetch } = useRepricingExceptions<RepriceExceptionRowItem>(
    {
      status,
      site,
      reason: reason || undefined,
      search: sku,
      group_by: 'row',
      page: 1,
      page_size: 50,
      ...sorting.params,
    },
    { enabled: true, refreshTick },
  )

  if (isLoading) return <PageSkeleton variant="table" />
  if (isError) return <ErrorState error={error} onRetry={() => refetch()} title="链接级明细加载失败" />

  const rows = (data?.items || []).filter((r) => !r.sku || r.sku === sku)

  return (
    <div
      style={{
        background: 'var(--wb-surface-subtle)',
        border: '1px solid var(--wb-border)',
        borderRadius: 'var(--wb-radius)',
        padding: '8px 10px',
      }}
    >
      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text-2)', marginBottom: 6 }}>
        SKU {sku} ({site}) 链接级明细（展示前 {rows.length} / 共 {data?.total ?? rows.length} 条）
      </div>
      <Table<RepriceExceptionRowItem>
        className="wb-data-table"
        rowKey={(r) => `${r.row_key}-${r.item_model_id}-${r.shop_name || ''}`}
        size="small"
        pagination={false}
        dataSource={rows}
        columns={sorting.columns(linkColumns)}
        onChange={sorting.onChange()}
        scroll={{ x: 'max-content' }}
      />
    </div>
  )
}

export const RepriceExceptionTable: React.FC<RepriceExceptionTableProps> = ({
  status,
  site,
  reason,
  search,
  groupBy,
  siteOptions,
  lockedSupervisor,
  isOperator,
  highlightKey,
  focusSearch,
  refreshTick,
  onStatusChange,
  onSiteChange,
  onReasonChange,
  onSearchChange,
  onGroupByChange,
  onResetFilters,
  onDispatchItems,
  onFocusTask,
  onFocusMatchChange,
}) => {
  const skuSort = useServerSort()
  const rowSort = useServerSort()
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const [draftSearch, setDraftSearch] = useState(search)
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])

  useEffect(() => {
    setDraftSearch(search)
  }, [search])

  // 筛选变动时回到第一页并清空勾选
  useEffect(() => {
    setPage(1)
    setSelectedKeys([])
  }, [status, site, reason, search, groupBy, lockedSupervisor])

  const skuQuery = useRepricingExceptions<RepriceExceptionSkuItem>(
    {
      status,
      site: site || undefined,
      reason: reason || undefined,
      search: search || undefined,
      group_by: 'sku',
      ...skuSort.params,
      page,
      page_size: pageSize,
    },
    { enabled: groupBy === 'sku', refreshTick },
  )

  const rowQuery = useRepricingExceptions<RepriceExceptionRowItem>(
    {
      status,
      site: site || undefined,
      reason: reason || undefined,
      search: search || undefined,
      group_by: 'row',
      ...rowSort.params,
      page,
      page_size: pageSize,
    },
    { enabled: groupBy === 'row', refreshTick },
  )

  const activeQuery = groupBy === 'sku' ? skuQuery : rowQuery
  const reasonOptions = activeQuery.data?.reason_options || []

  const skuItems = skuQuery.data?.items || []
  const rowItems = rowQuery.data?.items || []

  useEffect(() => {
    if (!onFocusMatchChange) return
    if (!highlightKey && !focusSearch) {
      onFocusMatchChange(true)
      return
    }
    if (activeQuery.isLoading) return
    const q = (focusSearch || '').trim().toLowerCase()
    const matched =
      groupBy === 'sku'
        ? skuItems.some(
            (it) =>
              (highlightKey && it.row_key === highlightKey) ||
              (q && (it.sku.toLowerCase() === q || it.row_key.toLowerCase().includes(q))),
          )
        : rowItems.some(
            (it) =>
              (highlightKey && it.row_key === highlightKey) ||
              (q && it.sku.toLowerCase() === q),
          )
    onFocusMatchChange(matched)
  }, [activeQuery.isLoading, focusSearch, groupBy, highlightKey, onFocusMatchChange, rowItems, skuItems])

  const selectedSkuRows = useMemo(() => {
    const keySet = new Set(selectedKeys.map(String))
    return skuItems.filter((it) => keySet.has(it.row_key) && !it.dispatched_item_id)
  }, [selectedKeys, skuItems])

  const skuColumns: ColumnsType<RepriceExceptionSkuItem> = [
    {
      title: 'SKU / 商品',
      dataIndex: 'sku',
      key: 'sku',
      width: 152,
      render: (sku: string, r) => (
        <div style={{ maxWidth: 136 }}>
          <div className="wb-num" style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            <CopyText text={sku} />
          </div>
          <Tooltip title={r.product_name || r.main_sku}>
            <div
              style={{
                fontSize: 11,
                color: 'var(--wb-text-2)',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
                maxWidth: 142,
              }}
            >
              {r.product_name || r.main_sku || '—'}
            </div>
          </Tooltip>
        </div>
      ),
    },
    {
      title: '站点',
      dataIndex: 'site',
      key: 'site',
      width: 76,
      render: (s: string, r) => (
        <span style={{ whiteSpace: 'nowrap' }}>{r.country ? `${r.country} (${s})` : s || '—'}</span>
      ),
    },
    {
      title: '负责人',
      dataIndex: 'operator_name',
      key: 'operator_name',
      width: 112,
      render: (op: string, r) => (
        <div style={{ whiteSpace: 'nowrap' }}>
          <div style={{ fontWeight: 500, color: 'var(--wb-text)' }}>
            {op || '未匹配'}
            {r.owner_match === 'unmatched' && (
              <Tag color="warning" style={{ marginLeft: 4, fontSize: 10, lineHeight: '16px' }}>
                待补别名
              </Tag>
            )}
          </div>
          {r.supervisor_name && (
            <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>主管：{r.supervisor_name}</div>
          )}
        </div>
      ),
    },
    {
      title: '计划',
      dataIndex: 'plan_links',
      key: 'plan_links',
      align: 'right',
      width: 60,
      render: (v: number) => <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>{formatQty(v)}</span>,
    },
    {
      title: '失败',
      dataIndex: 'failed_links',
      key: 'failed_links',
      align: 'right',
      width: 60,
      render: (v: number) => (
        <span
          className="wb-num-right"
          style={{ fontWeight: 600, whiteSpace: 'nowrap', color: v > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)' }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '未入库',
      dataIndex: 'not_entered_links',
      key: 'not_entered_links',
      align: 'right',
      width: 66,
      render: (v: number) => (
        <span
          className="wb-num-right"
          style={{ fontWeight: 600, whiteSpace: 'nowrap', color: v > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-3)' }}
        >
          {formatQty(v)}
        </span>
      ),
    },
    {
      title: '目标价',
      dataIndex: 'target_price',
      key: 'target_price',
      align: 'right',
      width: 74,
      render: (v: number | null) => (
        <span className="wb-num-right" style={{ whiteSpace: 'nowrap' }}>
          {v !== null && Number.isFinite(v) ? v.toFixed(2) : '—'}
        </span>
      ),
    },
    {
      title: '主因与处理建议',
      dataIndex: 'top_reason',
      key: 'top_reason',
      width: 220,
      render: (topReason: string, r) => (
        <div style={{ maxWidth: 212 }}>
          <div
            style={{
              fontWeight: 600,
              color: 'var(--wb-text)',
              fontSize: 12,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {topReason || '—'}
          </div>
          {r.suggestion && (
            <Tooltip title={r.suggestion}>
              <div
                style={{
                  fontSize: 11,
                  color: 'var(--wb-text-2)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {r.suggestion}
              </div>
            </Tooltip>
          )}
        </div>
      ),
    },
    {
      title: '流转状态',
      dataIndex: 'dispatched_item_id',
      key: 'dispatched_item_id',
      width: 116,
      render: (id: number | null, r) => {
        if (id) {
          return (
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 'auto', fontWeight: 600, whiteSpace: 'nowrap' }}
              onClick={() => onFocusTask?.(id)}
            >
              已在流转 #{id}
            </Button>
          )
        }
        return (
          <Space size={6} style={{ whiteSpace: 'nowrap' }}>
            <StatusLight status="gray" text="未派单" compact />
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 'auto' }}
              onClick={() => onDispatchItems([r])}
            >
              {isOperator ? '加入待办' : '转待办'}
            </Button>
          </Space>
        )
      },
    },
  ]

  const flatRowColumns: ColumnsType<RepriceExceptionRowItem> = [
    {
      title: 'SKU',
      dataIndex: 'sku',
      key: 'sku',
      width: 124,
      render: (sku: string) => (
        <span className="wb-num" style={{ fontWeight: 600, whiteSpace: 'nowrap', display: 'block', maxWidth: 112 }}><CopyText text={sku} /></span>
      ),
    },
    {
      title: '站点',
      dataIndex: 'site',
      key: 'site',
      width: 60,
    },
    ...linkColumns,
  ]

  const isFocusedRow = (rowKey: string, sku: string) => {
    if (highlightKey && rowKey === highlightKey) return true
    if (focusSearch && sku.toLowerCase() === focusSearch.trim().toLowerCase()) return true
    return false
  }

  return (
    <div className="wb-surface-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {/* 顶栏 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          flexWrap: 'wrap',
          gap: 8,
        }}
      >
        <div>
          <span style={{ fontSize: 14, fontWeight: 600, color: 'var(--wb-text)' }}>
            失败 / 未入库兜底清单
          </span>
          <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)', marginLeft: 8 }}>
            共 {formatQty(activeQuery.data?.total ?? 0)} 条
            {lockedSupervisor ? ` · 已按锁定主管「${lockedSupervisor}」筛选` : ''}
          </span>
        </div>

        <Space size={8} wrap>
          <Segmented
            size="small"
            value={groupBy}
            onChange={(v) => onGroupByChange(v as RepriceExceptionGroupBy)}
            options={[
              { value: 'sku', label: '按 SKU×站点 聚合' },
              { value: 'row', label: '链接级明细' },
            ]}
          />
          {groupBy === 'sku' && (
            <Button
              size="small"
              type="primary"
              icon={<SendOutlined />}
              disabled={selectedSkuRows.length === 0}
              onClick={() => {
                onDispatchItems(selectedSkuRows)
                setSelectedKeys([])
              }}
            >
              {isOperator ? '加入我的待办' : '一键转整改待办'}
              {selectedSkuRows.length > 0 ? `（${selectedSkuRows.length}）` : ''}
            </Button>
          )}
        </Space>
      </div>

      {/* 筛选条 */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <SceneChips
          options={STATUS_CHIPS}
          value={status}
          onChange={(k) => onStatusChange(k as RepriceExceptionStatus)}
        />
        <Space wrap size={8}>
          <Select
            size="small"
            allowClear
            placeholder="全部站点"
            value={site || undefined}
            onChange={(v) => onSiteChange(v || '')}
            style={{ width: 108 }}
            options={(siteOptions.length ? siteOptions : ['PH', 'TH']).map((s) => ({
              value: s,
              label: s,
            }))}
          />
          <Select
            size="small"
            allowClear
            showSearch
            placeholder="全部原因归类"
            value={reason || undefined}
            onChange={(v) => onReasonChange(v || '')}
            style={{ width: 230 }}
            options={reasonOptions.map((r) => ({ value: r, label: r }))}
          />
          <Input
            size="small"
            allowClear
            prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
            placeholder="搜索 SKU / 品名 / 店铺 / 运营"
            value={draftSearch}
            onChange={(e) => {
              setDraftSearch(e.target.value)
              if (!e.target.value) onSearchChange('')
            }}
            onPressEnter={() => onSearchChange(draftSearch.trim())}
            style={{ width: 220 }}
          />
          <Button size="small" onClick={() => onSearchChange(draftSearch.trim())}>
            查询
          </Button>
          <Button size="small" icon={<ReloadOutlined />} onClick={onResetFilters}>
            重置
          </Button>
        </Space>
      </div>

      {/* 表格区 */}
      {activeQuery.isLoading ? (
        <PageSkeleton variant="table" />
      ) : activeQuery.isError ? (
        <ErrorState
          error={activeQuery.error}
          onRetry={() => activeQuery.refetch()}
          title="失败兜底清单加载失败"
        />
      ) : groupBy === 'sku' ? (
        skuItems.length === 0 ? (
          <EmptyState
            title="当前筛选下无异常兜底 SKU"
            hint={
              activeQuery.data?.source?.status === 'missing'
                ? activeQuery.data.source.message || '执行回执数据源未就绪'
                : '可切换状态标签或重置站点/原因筛选后查看。'
            }
          />
        ) : (
          <Table<RepriceExceptionSkuItem>
            className="wb-data-table"
            rowKey="row_key"
            size="small"
            loading={skuQuery.isFetching && !skuQuery.isLoading}
            dataSource={skuItems}
            columns={skuSort.columns(skuColumns, ['dispatched_item_id'])}
            onChange={skuSort.onChange(() => { setPage(1); setSelectedKeys([]) })}
            scroll={{ x: 'max-content' }}
            rowClassName={(r) => (isFocusedRow(r.row_key, r.sku) ? 'wb-row-focused' : '')}
            rowSelection={{
              selectedRowKeys: selectedKeys,
              onChange: (keys) => setSelectedKeys(keys),
              getCheckboxProps: (r) => ({
                disabled: Boolean(r.dispatched_item_id),
                title: r.dispatched_item_id ? `已在流转 #${r.dispatched_item_id}` : undefined,
              }),
            }}
            expandable={{
              expandedRowRender: (record) => (
                <ExpandedSkuLinks
                  sku={record.sku}
                  site={record.site}
                  status={status}
                  reason={reason}
                  refreshTick={refreshTick}
                />
              ),
            }}
            pagination={{
              current: page,
              pageSize,
              total: skuQuery.data?.total ?? 0,
              showSizeChanger: true,
              pageSizeOptions: [10, 20, 50, 100],
              showTotal: (t) => `共 ${t} 条 SKU 记录`,
              onChange: (p, ps) => {
                setPage(p)
                setPageSize(ps)
              },
            }}
          />
        )
      ) : rowItems.length === 0 ? (
        <EmptyState title="当前筛选下无链接级异常明细" hint="可调整筛选条件后重试。" />
      ) : (
        <Table<RepriceExceptionRowItem>
          className="wb-data-table"
          rowKey={(r) => `${r.row_key}-${r.item_model_id}-${r.shop_name || ''}`}
          size="small"
          loading={rowQuery.isFetching && !rowQuery.isLoading}
          dataSource={rowItems}
          columns={rowSort.columns(flatRowColumns)}
          onChange={rowSort.onChange(() => setPage(1))}
          scroll={{ x: 'max-content' }}
          rowClassName={(r) => (isFocusedRow(r.row_key, r.sku) ? 'wb-row-focused' : '')}
          pagination={{
            current: page,
            pageSize,
            total: rowQuery.data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [10, 20, 50, 100],
            showTotal: (t) => `共 ${t} 条链接明细`,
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
