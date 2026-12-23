import { useServerSort } from '../../utils/tableSort'
import React, { useEffect, useMemo, useState } from 'react'
import { CloseCircleOutlined, DownloadOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Input, Select, Space, Table, Tag, Tooltip, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { invalidateDashboardQueries, useDashboardMeta, useDashboardSkus } from '../../api/hooks/useDashboard'
import { invalidateTasksQueries } from '../../api/hooks/useTasks'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import {
  CopyText,
  DispatchModal,
  EmptyState,
  ErrorState,
  FilterBar,
  PageHeader,
  PageSkeleton,
  ProvisioningBadge,
  SceneChips,
} from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { SkuPalletRow, SkuSortKey } from '../../types/dashboard'
import type { DispatchDraft } from '../../types/navigation'
import { COUNTRY_CN } from '../../utils/format'

const SKU_SCENES = [
  { key: 'all', label: '全部货盘' },
  { key: 'profit_low_margin', label: '利润款低毛利' },
  { key: 'aging_120', label: '高库龄滞销(>120天)' },
  { key: 'stockout_soon', label: '快断货热卖' },
  { key: 'zero_sales_stock', label: '零动销有货' },
  { key: 'new_60', label: '新品(≤60天)破零' },
  { key: 'accrual', label: '12.2 计提名单(4,229)' },
  { key: 'prov_accrued', label: '本月计提款' },
  { key: 'prov_pre_warning', label: '30天准计提' },
]

const SORT_OPTIONS: { value: SkuSortKey; label: string }[] = [
  { value: 'stock_value', label: '在库货值' },
  { value: 'prov_amount', label: '月度计提金额' },
  { value: 'pre_amount', label: '准计提预估' },
  { value: 'sku', label: '子SKU' },
  { value: 'shop_name', label: '店铺' },
  { value: 'goods_tier', label: '大小货' },
  { value: 'stock_age_days', label: '库龄' },
  { value: 'listing_days', label: '上架天数' },
  { value: 'daily_sales', label: '日均单销' },
  { value: 'sales_30d', label: '30天单销' },
  { value: 'overseas_qty', label: '海外在库' },
  { value: 'unit_cost', label: '单价' },
  { value: 'retain_days', label: '保留天数' },
  { value: 'overstock_qty', label: '超储件数' },
  { value: 'pre_days_left', label: '距门槛天数' },
  { value: 'dos_days', label: '周转天数' },
]

export const SkuPalletPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  onFreshnessUpdate,
}) => {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { focus, clearFocus, resetFilters, getQueryParams, filters, lockedSupervisor } = useGlobalFilter()
  const isSupPlus = Boolean(user?.can_dispatch)

  const [scene, setScene] = useState('all')
  const sorting = useServerSort('stock_value', 'desc')
  const sort = sorting.field as SkuSortKey
  const setSort = sorting.choose
  const [searchInput, setSearchInput] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [exporting, setExporting] = useState(false)
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)

  const { data: meta } = useDashboardMeta()
  const { data, isLoading, isFetching, isPlaceholderData, isError, error, refetch } = useDashboardSkus(scene, search, sort, page, 20, sorting.direction)
  const pending = isLoading || isPlaceholderData
  const updating = pending || isFetching || searchInput !== search

  useEffect(() => {
    setPage(1)
  }, [filters, lockedSupervisor])

  useEffect(() => {
    setSelectedKeys([])
  }, [filters, lockedSupervisor, scene, sort, sorting.direction, page, searchInput, focus?.nonce])

  useEffect(() => {
    if (meta?.data_freshness) onFreshnessUpdate?.(meta.data_freshness)
  }, [meta?.data_freshness, onFreshnessUpdate])

  useEffect(() => {
    if (searchInput === search) return
    const t = window.setTimeout(() => {
      setSearch(searchInput)
      setPage(1)
    }, 280)
    return () => window.clearTimeout(t)
  }, [searchInput, search])

  // 响应待办 / 货盘健康度 / 清仓名单定位跳转
  const isFocusedHere = focus?.page === 'pallet.skus'
  useEffect(() => {
    if (!isFocusedHere || !focus) return
    const nextScene = focus.scene || 'all'
    setScene(nextScene)
    if (nextScene === 'prov_accrued') setSort('prov_amount')
    else if (nextScene === 'prov_pre_warning') setSort('pre_amount')
    const kw = focus.search || ''
    setSearchInput(kw)
    setSearch(kw)
    setPage(1)
  }, [isFocusedHere, focus?.nonce])

  const handleClearFocus = () => {
    setSearchInput('')
    setSearch('')
    setScene('all')
    setSort('stock_value')
    setPage(1)
    clearFocus()
  }

  const focusKey = isFocusedHere ? focus.highlight || focus.search || '' : ''
  const items = pending || isError ? [] : data?.items || []
  const selectedRows = items.filter((row) => !row.dispatched_item_id && selectedKeys.includes(row.id))
  const matchFocus = (r: SkuPalletRow) => {
    if (!focusKey) return false
    const low = focusKey.toLowerCase()
    const skuCountry = `${r.sku}:${r.country}`.toLowerCase()
    return (
      r.sku.toLowerCase().includes(low) ||
      skuCountry === low ||
      r.shop_name.toLowerCase().includes(low) ||
      r.operator_name.toLowerCase().includes(low) ||
      String(r.id) === focusKey
    )
  }
  const focusMatched = !focusKey || items.some(matchFocus)

  const handleExportCsv = async () => {
    setExporting(true)
    try {
      const qs = new URLSearchParams()
      const qParams = getQueryParams({ scene, search, sort, sort_dir: sorting.direction })
      Object.entries(qParams).forEach(([k, v]) => qs.set(k, String(v)))
      const resp = await fetch(`/api/dashboard/skus/export?${qs.toString()}`, {
        credentials: 'include',
      })
      if (!resp.ok) {
        message.error('导出 CSV 失败')
        return
      }
      const blob = await resp.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `sku_pallet_${scene}_${sort}.csv`
      a.click()
      URL.revokeObjectURL(url)
    } catch {
      message.error('导出 CSV 失败，请稍后重试')
    } finally {
      setExporting(false)
    }
  }

  const buildSkuDraft = (r: SkuPalletRow): DispatchDraft => {
    const isProvCase =
      (r.prov_amount_cny ?? 0) > 0 ||
      Boolean(r.prov_pre_warning) ||
      scene === 'prov_accrued' ||
      scene === 'prov_pre_warning'
    if (isProvCase) {
      const hasAccrued = (r.prov_amount_cny ?? 0) > 0
      return {
        assignee_name: r.operator_name,
        title: hasAccrued
          ? `压降月度计提：${r.sku}（本月计提 ¥${Math.round(r.prov_amount_cny || 0).toLocaleString('zh-CN')}）`
          : `准计提提前清化：${r.sku}（还剩 ${r.days_to_threshold ?? '-'} 天跨过 60 天门槛）`,
        source_category: 'pallet_accrual',
        shop_name: r.shop_name,
        sku: r.sku,
        country: r.country,
        platform: r.platform,
        baseline_metric_label: hasAccrued ? '月度计提金额' : '30天准计提预估',
        baseline_metric_value: `¥${Math.round(hasAccrued ? r.prov_amount_cny || 0 : r.prov_pre_amount_cny || 0).toLocaleString('zh-CN')}`,
        sku_record_id: r.id,
        ref_key: `pallet_prov:${r.sku}:${r.country}`,
        data_page: 'pallet.skus',
        highlight_key: r.sku,
      }
    }
    return {
      assignee_name: r.operator_name,
      title: `处理 ${r.sku}（${r.stock_alert !== '正常' ? r.stock_alert : r.special_tag || r.plm_position}）`,
      source_category: 'inventory_alert',
      shop_name: r.shop_name,
      sku: r.sku,
      country: r.country,
      platform: r.platform,
      baseline_metric_label: r.stock_alert === '即将断货' ? '海外仓可发' : '在库货值',
      baseline_metric_value:
        r.stock_alert === '即将断货'
          ? `${r.overseas_available_qty} 件`
          : `¥${Math.round(r.stock_value_cny).toLocaleString('zh-CN')}`,
      sku_record_id: r.id,
      data_page: 'pallet.skus',
      highlight_key: r.sku,
    }
  }

  const openDispatch = (targets: DispatchDraft[]) => {
    if (updating || isError) return
    if (!targets.length) {
      message.warning('请先勾选至少一条 SKU 记录')
      return
    }
    setDispatchTargets(targets)
    setDispatchOpen(true)
  }

  const handleDispatchDone = (itemIds: number[]) => {
    setSelectedKeys([])
    invalidateDashboardQueries(queryClient)
    invalidateTasksQueries(queryClient)
    onTaskCreated?.(itemIds)
  }

  const sceneOptions = useMemo(
    () =>
      SKU_SCENES.map((sc) => ({
        key: sc.key,
        label: sc.label,
        count: isError ? undefined : data?.scene_counts?.[sc.key],
      })),
    [data?.scene_counts, isError],
  )

  const columns: ColumnsType<SkuPalletRow> = [
    {
      ...sorting.column(sort === 'shop_name' ? sort : 'sku'),
      title: '子SKU / 店铺 / PLM定位',
      width: 196,
      fixed: 'left',
      render: (_, r) => {
        const subText = `${COUNTRY_CN[r.country] || r.country} · ${r.platform} · ${r.shop_name} · ${r.operator_name}`
        return (
          <div style={{ maxWidth: 184 }}>
            <Space size={4} wrap>
              <strong className="wb-num" style={{ display: 'block', maxWidth: 180 }}><CopyText text={r.sku} /></strong>
              <Tag color={r.inventory_bucket === '清仓淘汰盘' ? 'orange' : 'blue'} style={{ margin: 0, fontSize: 10.5 }}>
                {r.plm_position}
              </Tag>
              {r.is_accrual && (
                <Tag color="geekblue" style={{ margin: 0, fontSize: 10 }}>
                  12.2名单
                </Tag>
              )}
            </Space>
            <Tooltip title={subText}>
              <div
                style={{
                  fontSize: 11,
                  color: 'var(--wb-text-3)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                <CopyText text={r.shop_name}>{subText}</CopyText>
              </div>
            </Tooltip>
          </div>
        )
      },
    },
    {
      ...sorting.column('goods_tier'),
      title: '大小货 / 仓型',
      width: 96,
      render: (_, r) => (
        <div style={{ whiteSpace: 'nowrap' }}>
          <div style={{ fontSize: 12 }}>{r.goods_tier}</div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>{r.warehouse_type}</div>
        </div>
      ),
    },
    {
      ...sorting.column(sort === 'listing_days' ? sort : 'stock_age_days'),
      title: '上架 / 库龄',
      align: 'right',
      width: 82,
      render: (_, r) => (
        <div className="wb-num-right" style={{ fontSize: 12 }}>
          <span>上架 {r.listing_days}d</span>
          <div style={{ fontSize: 11, color: r.stock_age_days >= 120 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)' }}>
            库龄 {r.stock_age_days}d
          </div>
        </div>
      ),
    },
    {
      ...sorting.column(sort === 'sales_30d' ? sort : 'daily_sales'),
      title: '日均 / 30d销',
      align: 'right',
      width: 82,
      render: (_, r) => (
        <div className="wb-num-right">
          <strong>{r.daily_sales}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>30d: {r.sales_30d_qty}</div>
        </div>
      ),
    },
    {
      ...sorting.column('overseas_qty'),
      title: (
        <div className="wb-th-stack">
          <span>海外在库</span>
          <span className="wb-th-sub">四维库存</span>
        </div>
      ),
      align: 'right',
      width: 132,
      render: (_, r) => (
        <Tooltip
          title={`海外仓可发 ${r.overseas_available_qty} · 公共池 ${r.public_pool_qty} · 本地海外仓 ${r.local_overseas_qty} · 在途 ${r.overseas_in_transit_qty}`}
        >
          <div className="wb-num-right">
            <strong>
              {r.overseas_onhand_qty !== undefined
                ? r.overseas_onhand_qty.toLocaleString('zh-CN')
                : r.spot_total_qty.toLocaleString('zh-CN')}
            </strong>
            <span style={{ fontSize: 11, color: 'var(--wb-text-3)', marginLeft: 4 }}>
              (途 {r.overseas_in_transit_qty})
            </span>
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
              发{r.overseas_available_qty} · 公{r.public_pool_qty} · 本{r.local_overseas_qty}
            </div>
          </div>
        </Tooltip>
      ),
    },
    {
      ...sorting.column(sort === 'unit_cost' ? sort : 'stock_value'),
      title: '货值 / 单价',
      align: 'right',
      width: 96,
      render: (_, r) => (
        <div className="wb-num-right">
          <strong>¥{Math.round(r.stock_value_cny).toLocaleString('zh-CN')}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
            {r.unit_cost_cny !== undefined ? `单价 ¥${r.unit_cost_cny.toFixed(1)}` : '单价 —'}
          </div>
        </div>
      ),
    },
    {
      ...sorting.column('retain_days'),
      title: (
        <div className="wb-th-stack">
          <span>保留天数</span>
          <span className="wb-th-sub">保留件数</span>
        </div>
      ),
      align: 'right',
      width: 92,
      render: (_, r) =>
        r.prov_retain_days !== undefined ? (
          <div className="wb-num-right">
            <span>{r.prov_retain_days} 天</span>
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
              保留 {(r.prov_retain_qty ?? 0).toFixed(1)} 件
            </div>
          </div>
        ) : (
          <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>
            —
          </span>
        ),
    },
    {
      ...sorting.column('overstock_qty'),
      title: '超储件数',
      align: 'right',
      width: 74,
      render: (_, r) =>
        r.prov_excess_qty !== undefined ? (
          <span
            className="wb-num-right"
            style={{
              fontWeight: r.prov_excess_qty > 0 ? 600 : 400,
              color: r.prov_excess_qty > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)',
            }}
          >
            {r.prov_excess_qty > 0 ? r.prov_excess_qty.toFixed(1) : '0'}
          </span>
        ) : (
          <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>
            —
          </span>
        ),
    },
    {
      ...sorting.column('prov_amount'),
      title: (
        <div className="wb-th-stack">
          <span>月度计提</span>
          <span className="wb-th-sub">金额</span>
        </div>
      ),
      align: 'right',
      width: 92,
      render: (_, r) =>
        r.prov_amount_cny !== undefined ? (
          r.prov_amount_cny > 0 ? (
            <strong className="wb-num-right" style={{ color: 'var(--wb-danger-fg)' }}>
              ¥{Math.round(r.prov_amount_cny).toLocaleString('zh-CN')}
            </strong>
          ) : (
            <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>
              ¥0
            </span>
          )
        ) : (
          <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>
            —
          </span>
        ),
    },
    {
      ...sorting.column(sort === 'pre_days_left' ? sort : 'pre_amount'),
      title: '月度计提状态',
      width: 138,
      render: (_, r) => (
        <ProvisioningBadge
          provAmount={r.prov_amount_cny ?? 0}
          preWarning={Boolean(r.prov_pre_warning)}
          preAmount={r.prov_pre_amount_cny ?? 0}
          daysToThreshold={r.days_to_threshold}
        />
      ),
    },
    {
      ...sorting.column('dos_days'),
      title: (
        <div className="wb-th-stack is-left">
          <span>周转 / 预警</span>
          <span className="wb-th-sub">操作</span>
        </div>
      ),
      width: 112,
      render: (_, r) => (
        <Space direction="vertical" size={2}>
          <Space size={4}>
            <span
              className="wb-num"
              style={{
                fontSize: 11,
                whiteSpace: 'nowrap',
                color: r.turnover_days > 120 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)',
              }}
            >
              {r.turnover_days >= 900 ? '零动销' : `${r.turnover_days}天`}
            </span>
            <Tag
              color={
                r.stock_alert === '即将断货'
                  ? 'red'
                  : r.stock_alert === '零动销预警'
                    ? 'orange'
                    : r.stock_alert === '高库龄积压'
                      ? 'volcano'
                      : 'green'
              }
              style={{ margin: 0, fontSize: 10 }}
            >
              {r.stock_alert}
            </Tag>
          </Space>
          {r.dispatched_item_id ? (
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 18, fontSize: 11 }}
              disabled={updating}
              onClick={() => onFocusTask?.(r.dispatched_item_id!)}
            >
              已派单 #{r.dispatched_item_id} ↗
            </Button>
          ) : (
            <Button
              size="small"
              type="link"
              style={{ padding: 0, height: 18, fontSize: 11 }}
              disabled={updating}
              onClick={() => openDispatch([buildSkuDraft(r)])}
            >
              {isSupPlus ? '派单处理' : '加待办'}
            </Button>
          )}
        </Space>
      ),
    },
  ]

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <PageHeader
        title="全量商品货盘 (SKU×国)"
        subtitle="四维库存、上架天数与真实库龄双轨展示，集成经理 12/11 月度死库计提核算结果"
        freshness={meta?.data_freshness}
        extra={
          <Button size="small" icon={<DownloadOutlined />} disabled={updating || isError || !data?.total} loading={exporting} onClick={handleExportCsv}>
            导出当前筛选 CSV
          </Button>
        }
      />

      {isFocusedHere && (
        <div className="wb-jump-banner">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: 1 }}>
            <Tag color="blue" style={{ margin: 0, fontWeight: 600 }}>
              正在定位
            </Tag>
            <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
              {focus.sourceTitle || focusKey || 'SKU 目标'}
            </strong>
            {focusKey && <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>关键词：{focusKey}</span>}
            {!updating && !isError && !focusMatched && (
              <Tag color="orange" style={{ margin: 0 }}>
                目标已不在当前数据中（可能已处理）
              </Tag>
            )}
          </div>
          <Button size="small" icon={<CloseCircleOutlined />} onClick={handleClearFocus}>
            清除定位
          </Button>
        </div>
      )}

      <FilterBar options={meta?.filter_options} showDays={false} />

      <div className="wb-section-card">
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <SceneChips
              loading={pending}
              options={sceneOptions}
              value={scene}
              onChange={(k) => {
                setScene(k)
                setPage(1)
              }}
            />
            <Space size={8} wrap>
              {updating && !pending && <PageSkeleton variant="refresh" label="正在更新货盘" />}
              <Select
                size="small"
                aria-label="货盘排序"
                value={sort + ':' + sorting.direction}
                onChange={(v) => {
                  const [field, dir] = v.split(':')
                  setSort(field, dir === 'asc' ? 'asc' : 'desc')
                  setPage(1)
                }}
                style={{ width: 166 }}
                options={SORT_OPTIONS.flatMap(({ value, label }) => [
                  { value: value + ':desc', label: label + ' · 降序' },
                  { value: value + ':asc', label: label + ' · 升序' },
                ])}
              />
              <Input
                size="small"
                allowClear
                prefix={<SearchOutlined />}
                placeholder="搜子SKU / 店铺 / 定位"
                style={{ width: 200 }}
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
              />
              {isSupPlus && (
                <Button
                  size="small"
                  type="primary"
                  icon={<SendOutlined />}
                  disabled={updating || isError || selectedRows.length === 0}
                  onClick={() => openDispatch(selectedRows.map(buildSkuDraft))}
                >
                  批量派单 ({selectedRows.length})
                </Button>
              )}
            </Space>
          </div>

          {pending ? (
            <PageSkeleton variant="table" rows={10} label="正在加载货盘"
              columns={columns.map(({ title, width, align }) => ({ title: typeof title === 'function' ? undefined : title, width, align }))}
            />
          ) : isError ? (
            <ErrorState error={error} onRetry={() => refetch()} />
          ) : items.length === 0 ? (
            <EmptyState
              title="当前条件下暂无匹配 SKU"
              hint="尝试切换场景胶囊、清空搜索关键词或重置筛选条件。"
              action={
                <Button
                  size="small"
                  onClick={() => {
                    setScene('all')
                    setSort('stock_value')
                    setSearchInput('')
                    setSearch('')
                    setPage(1)
                    resetFilters()
                  }}
                >
                  重置全部筛选
                </Button>
              }
            />
          ) : (
            <Table
              className="wb-data-table"
              size="small"
              rowKey="id"
              aria-busy={updating}
              dataSource={items}
              columns={columns}
              onChange={sorting.onChange(() => setPage(1))}
              rowClassName={(r) => (matchFocus(r) ? 'wb-row-focused' : '')}
              rowSelection={isSupPlus ? {
                selectedRowKeys: selectedRows.map((row) => row.id),
                onChange: setSelectedKeys,
                getCheckboxProps: (row) => ({ disabled: updating || Boolean(row.dispatched_item_id) }),
              } : undefined}
              pagination={{
                current: page,
                pageSize: 20,
                total: data?.total || 0,
                showSizeChanger: false,
                showTotal: (t) => `共 ${t.toLocaleString('zh-CN')} 条 SKU`,
                onChange: (p) => setPage(p),
              }}
              scroll={{ x: 'max-content' }}
            />
          )}
        </Space>
      </div>

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="pallet.skus"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </Space>
  )
}

export default SkuPalletPage
