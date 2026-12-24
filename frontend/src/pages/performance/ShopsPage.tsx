import { byNumber, byText } from '../../utils/tableSort'
import React, { useEffect, useMemo, useState } from 'react'
import { CloseCircleOutlined, SearchOutlined, SendOutlined } from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Input, Space, Table, Tag, Tooltip, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { formatWan } from '../../api/client'
import { parseHashRoute } from '../../app/routes'
import { formatCnyExact } from './cockpit/cockpitFormat'
import { invalidateDashboardQueries, useDashboardMeta, useDashboardShops } from '../../api/hooks/useDashboard'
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
  SceneChips,
} from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { ShopMetricRow } from '../../types/dashboard'
import type { DispatchDraft } from '../../types/navigation'
import { COUNTRY_CN, STATUS_META } from '../../utils/format'

const SHOP_SCENES = [
  { key: 'all', label: '全部店铺' },
  { key: 'loss_shop', label: '亏损风险店' },
  { key: 'margin_drop', label: '毛利下滑>2pp' },
  { key: 'cost_spike', label: '营销/退款超标' },
  { key: 'listing_lag', label: '刊登不达标' },
  { key: 'zero_order_7d', label: '7天零单空转' },
  { key: 'vn3pf', label: 'VN3pf 成长店' },
]

export const ShopsPage: React.FC<WorkbenchPageProps> = ({
  onTaskCreated,
  onFocusTask,
  onFreshnessUpdate,
}) => {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { focus, clearFocus, resetFilters, filters, lockedSupervisor, navigate, getQueryParams } = useGlobalFilter()
  const isFocusedHere = focus?.page === 'perf.shops'
  const { params } = parseHashRoute(window.location.hash)
  const drill = isFocusedHere && params.from === 'cockpit' && params.date && params.q
    ? { anchor_date: params.date, days: params.granularity === 'week' ? 7 : 1,
        operator: params.operator, exact_shop: params.q }
    : undefined
  const isSupPlus = Boolean(user?.can_dispatch)

  const initialSearch = isFocusedHere ? focus.search || '' : ''
  const [scene, setScene] = useState(isFocusedHere ? focus.scene || 'all' : 'all')
  const [searchInput, setSearchInput] = useState(initialSearch)
  const [search, setSearch] = useState(initialSearch)
  const [selectedKeys, setSelectedKeys] = useState<React.Key[]>([])
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)

  const { data: meta } = useDashboardMeta()
  const { data, isLoading, isFetching, isError, error, refetch } = useDashboardShops(scene, drill ? '' : search, drill)
  const editing = !drill && search !== searchInput
  const loading = !data && isLoading
  useEffect(() => {
    setSelectedKeys([])
  }, [filters, lockedSupervisor, scene, searchInput, focus?.nonce])

  useEffect(() => {
    if (meta?.data_freshness) onFreshnessUpdate?.(meta.data_freshness)
  }, [meta?.data_freshness, onFreshnessUpdate])

  useEffect(() => {
    const t = window.setTimeout(() => setSearch(searchInput), 280)
    return () => window.clearTimeout(t)
  }, [searchInput])

  // 响应待办 / 浮窗定位模式
  useEffect(() => {
    if (!isFocusedHere || !focus) return
    setScene(focus.scene || 'all')
    const kw = focus.search || ''
    setSearchInput(kw)
    setSearch(kw)
  }, [isFocusedHere, focus?.nonce])

  const handleClearFocus = () => {
    setSearchInput('')
    setSearch('')
    setScene('all')
    clearFocus()
  }

  const focusKey = isFocusedHere ? focus.highlight || focus.search || '' : ''
  const items = data?.items || []
  const matchFocus = (r: ShopMetricRow) => {
    if (drill) return r.shop_name === drill.exact_shop
    if (!focusKey) return false
    const low = focusKey.toLowerCase()
    return r.shop_name.toLowerCase().includes(low) || r.operator_name.toLowerCase().includes(low)
  }
  const selected = items.filter((x) => !x.active_task_id && !x.multiple_operators && selectedKeys.includes(x.shop_name))
  const focusMatched = !focusKey || items.some(matchFocus)

  const buildShopDraft = (r: ShopMetricRow): DispatchDraft => ({
    assignee_name: r.operator_name,
    title: r.is_zero_order_7d
      ? `激活 7 天零单空转店 ${r.shop_name}`
      : r.weekly_listing_rate_pct < 80
        ? `补齐 ${r.shop_name} 周刊登达标（当前 ${r.weekly_listing_rate_pct}%）`
        : `整改 ${r.shop_name} 毛利/费率异常（死库前 ${r.deadstock_margin_pct}%）`,
    source_category: r.is_zero_order_7d || r.weekly_listing_rate_pct < 80 ? 'shop_listing' : 'risk_alert',
    shop_name: r.shop_name,
    country: r.country,
    platform: r.platform,
    baseline_metric_label: r.is_zero_order_7d
      ? '7天利用率'
      : r.weekly_listing_rate_pct < 80
        ? '周刊登达成率'
        : '死库前毛利率',
    baseline_metric_value: r.is_zero_order_7d
      ? '0%'
      : r.weekly_listing_rate_pct < 80
        ? `${r.weekly_listing_rate_pct}%`
        : `${r.deadstock_margin_pct}%`,
    data_page: 'perf.shops',
    highlight_key: r.shop_name,
    extra: { board: 'shop', date: data?.end_date, days: drill?.days ?? filters.days,
      filters: getQueryParams(drill ? { operator: drill.operator, warehouse_type: 'all', age_bucket: 'all', accrual_only: false } : {}) },
  })

  const openDispatch = (targets: DispatchDraft[]) => {
    if (!targets.length) {
      message.warning('请先勾选至少一家店铺')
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
      SHOP_SCENES.map((sc) => ({
        key: sc.key,
        label: sc.label,
        count: data?.scene_counts?.[sc.key],
      })),
    [data?.scene_counts],
  )

  const columns: ColumnsType<ShopMetricRow> = [
    {
      title: '店铺 / 平台站点',
      sorter: byText(r => r.shop_name),
      width: 192,
      fixed: 'left',
      render: (_, r) => {
        const subText = `${r.platform} · ${COUNTRY_CN[r.country] || r.country} · ${r.goods_tier} · ${r.operator_name}`
        return (
          <div style={{ maxWidth: 180 }}>
            <Space size={4} wrap>
              <Tooltip title={r.shop_name}>
                <strong
                  style={{
                    display: 'inline-block',
                    maxWidth: r.is_vn3pf || r.is_zero_order_7d ? 124 : 176,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    verticalAlign: 'bottom',
                  }}
                >
                  <CopyText text={r.shop_name} />
                </strong>
              </Tooltip>
              {r.is_vn3pf && (
                <Tag color="geekblue" style={{ margin: 0, fontSize: 10 }}>
                  VN3pf
                </Tag>
              )}
              {r.is_zero_order_7d && (
                <Tag color="red" style={{ margin: 0, fontSize: 10 }}>
                  7天零单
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
                {subText}
              </div>
            </Tooltip>
          </div>
        )
      },
    },
    {
      title: '营收 / 订单',
      sorter: byNumber(r => r.revenue_cny),
      align: 'right',
      width: drill ? 126 : 92,
      render: (_, r) => (
        <div className="wb-num-right">
          <strong>{drill ? formatCnyExact(r.revenue_cny) : formatWan(r.revenue_cny)}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>{r.order_cnt.toLocaleString('zh-CN')} 单</div>
        </div>
      ),
    },
    {
      sorter: byNumber(r => r.deadstock_margin_pct),
      title: (
        <div className="wb-th-stack">
          <span>{drill ? '真实一毛' : '死库前毛利'}</span>
          <span className="wb-th-sub">{drill ? '毛利率 / 较3日' : '较3日'}</span>
        </div>
      ),
      align: 'right',
      width: 90,
      render: (_, r) => (
        <div className="wb-num-right">
          {drill && <div>{formatCnyExact(r.real_profit_cny)}</div>}
          <strong style={{ color: r.deadstock_margin_pct < 5 ? 'var(--wb-danger-fg)' : 'var(--wb-success-fg)' }}>
            {r.deadstock_margin_pct}%
          </strong>
          {r.margin_delta_3d_pp !== 0 && (
            <div
              style={{
                fontSize: 11,
                color:
                  r.margin_delta_3d_pp <= -2
                    ? 'var(--wb-danger-fg)'
                    : r.margin_delta_3d_pp >= 2
                      ? 'var(--wb-success-fg)'
                      : 'var(--wb-text-3)',
              }}
            >
              {r.margin_delta_3d_pp > 0 ? `+${r.margin_delta_3d_pp}` : r.margin_delta_3d_pp}pp
            </div>
          )}
        </div>
      ),
    },
    {
      title: '上线毛利',
      sorter: byNumber(r => r.online_margin_pct),
      dataIndex: 'online_margin_pct',
      align: 'right',
      width: 74,
      render: (v: number) => <span className="wb-num-right">{v}%</span>,
    },
    {
      title: '营销 / 退款率',
      sorter: byNumber(r => r.ad_rate_pct),
      align: 'right',
      width: 90,
      render: (_, r) => (
        <div className="wb-num-right" style={{ fontSize: 12 }}>
          <span style={{ color: r.ad_rate_pct >= 14 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)' }}>
            广 {r.ad_rate_pct}%
          </span>
          <div style={{ color: r.refund_rate_pct >= 6 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)', fontSize: 11 }}>
            退 {r.refund_rate_pct}%
          </div>
        </div>
      ),
    },
    {
      title: '客单价',
      sorter: byNumber(r => r.aov_cny),
      dataIndex: 'aov_cny',
      align: 'right',
      width: 68,
      render: (v: number) => <span className="wb-num-right">¥{v}</span>,
    },
    {
      sorter: byNumber(r => r.has_listing_snapshot ? r.total_listings : null),
      title: (
        <div className="wb-th-stack">
          <span>在线 Listing</span>
          <span className="wb-th-sub">有效 / 爆款</span>
        </div>
      ),
      align: 'right',
      width: 114,
      render: (_, r) => !r.has_listing_snapshot ? '暂无快照' : (
        <div className="wb-num-right" style={{ fontSize: 12 }}>
          <strong>{r.total_listings}</strong>
          <span style={{ color: 'var(--wb-text-2)' }}>
            {' '}
            ({r.effective_listings}/{r.hot_listings})
          </span>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>近3月新刊 {r.new_listings_90d}</div>
        </div>
      ),
    },
    {
      sorter: byNumber(r => r.has_listing_snapshot && r.weekly_listing_target ? r.weekly_listing_rate_pct : null),
      title: (
        <div className="wb-th-stack">
          <span>周刊登达成</span>
          <span className="wb-th-sub">7天利用率</span>
        </div>
      ),
      align: 'right',
      width: 114,
      render: (_, r) => !r.has_listing_snapshot ? '暂无快照' : (
        <div className="wb-num-right">
          {!r.weekly_listing_target ? '未设周目标' : <span
            style={{
              color: r.weekly_listing_rate_pct < 80 ? 'var(--wb-warning-fg)' : 'var(--wb-success-fg)',
              fontWeight: 600,
            }}
          >
            {r.weekly_listing_actual}/{r.weekly_listing_target} ({r.weekly_listing_rate_pct}%)
          </span>}
          <div style={{ fontSize: 11, color: r.utilization_7d_pct === 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)' }}>
            利用率 {r.utilization_7d_pct}%
          </div>
        </div>
      ),
    },
    {
      title: '正常亏损',
      sorter: byNumber(r => r.normal_loss_cny),
      align: 'right',
      width: 84,
      render: (_, r) =>
        r.normal_loss_cny > 0 ? (
          <strong className="wb-num-right" style={{ color: 'var(--wb-danger-fg)' }}>
            ¥{Math.round(r.normal_loss_cny).toLocaleString('zh-CN')}
          </strong>
        ) : (
          <span className="wb-num-right" style={{ color: 'var(--wb-text-3)' }}>
            —
          </span>
        ),
    },
    {
      title: '整改流转',
      width: 88,
      render: (_, r) =>
        r.active_task_id ? (
          <Tag
            color={STATUS_META[r.active_task_status || '']?.color || 'processing'}
            style={{ cursor: 'pointer', margin: 0 }}
            onClick={() => onFocusTask?.(r.active_task_id!)}
          >
            {STATUS_META[r.active_task_status || '']?.label || '流转中'} ↗
          </Tag>
        ) : r.multiple_operators ? (
          <Tooltip title="同店涉及多名运营，请回到总览选定销售员后再派单"><span>请先选销售员</span></Tooltip>
        ) : (
          <Button
            size="small"
            type="link"
            style={{ padding: 0 }}
            disabled={editing || isFetching}
            onClick={() => openDispatch([buildShopDraft(r)])}
          >
            {isSupPlus ? '派单整改' : '加待办'}
          </Button>
        ),
    },
  ]

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <PageHeader
        title="店铺经营与刊登动销"
        subtitle="盈利、费率、Listing 四维动销、周刊登率与 7 天利用率一表贯通"
        freshness={meta?.data_freshness}
        extra={isFetching && data ? <PageSkeleton variant="refresh" label="正在更新店铺数据…" /> : undefined}
      />

      {isFocusedHere && (
        <div className="wb-jump-banner" style={{ flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: 1 }}>
            <Tag color="blue" style={{ margin: 0, fontWeight: 600 }}>
              {drill ? '总览下钻' : '正在定位'}
            </Tag>
            <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>
              {focus.sourceTitle || focusKey || '店铺目标'}
            </strong>
            {drill ? (
              <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>
                发货日 {data && data.start_date !== data.end_date ? `${data.start_date} 至 ` : ''}{drill.anchor_date}
                {drill.operator && ` · 销售员 ${drill.operator}`} · 刊登与 7 天利用率为最新快照
              </span>
            ) : focusKey && <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>关键词：{focusKey}</span>}
            {!isFetching && !isError && !focusMatched && (
              <Tag color="orange" style={{ margin: 0 }}>
                {drill ? '该周期与筛选下暂无可见发货' : '目标已不在当前数据中（可能已处理）'}
              </Tag>
            )}
          </div>
          {drill && (
            <Button size="small" onClick={() => window.history.state?.wbShopScope
              ? window.history.back() : navigate('perf.overview')}>
              返回总览
            </Button>
          )}
          <Button size="small" icon={<CloseCircleOutlined />} onClick={handleClearFocus}>
            清除定位
          </Button>
        </div>
      )}

      <FilterBar options={meta?.filter_options}
        hideFields={drill ? ['days', 'warehouse_type', 'age_bucket', 'accrual_only'] : undefined}
      />

      <div className="wb-section-card">
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <SceneChips options={sceneOptions} value={scene} onChange={setScene} loading={loading} />
            <Space size={8} wrap>
              <Input
                size="small"
                disabled={!!drill}
                allowClear
                prefix={<SearchOutlined />}
                placeholder="搜店铺 / 运营 / 主管"
                style={{ width: 210 }}
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
              />
              {isSupPlus && (
                <Button
                  size="small"
                  type="primary"
                  icon={<SendOutlined />}
                  disabled={!selected.length || isFetching || editing}
                  onClick={() => openDispatch(selected.map(buildShopDraft))}
                >
                  批量发起整改 ({selected.length})
                </Button>
              )}
            </Space>
          </div>

          {isError ? (
            <ErrorState error={error} onRetry={() => refetch()} />
          ) : !loading && items.length === 0 ? (
            <EmptyState
              title="当前条件下暂无匹配店铺"
              hint="尝试切换场景胶囊、清空搜索关键词或重置筛选条件。"
              action={
                <Button
                  size="small"
                  onClick={() => {
                    handleClearFocus()
                    resetFilters()
                  }}
                >
                  重置全部筛选
                </Button>
              }
            />
          ) : (
            <Table
              className={loading ? 'wb-data-table wb-shop-loading' : 'wb-data-table'}
              size="small"
              rowKey="shop_name"
              locale={{ emptyText: (
                <PageSkeleton
                  variant="table"
                  showHeader={false}
                  label="正在加载店铺数据"
                  rows={drill ? 1 : 15}
                  columns={[
                    ...(isSupPlus ? [{ width: 32 }] : []),
                    ...columns.map(({ width, align }) => ({ width, align })),
                  ]}
                />
              ) }}
              dataSource={items}
              columns={columns}
              rowClassName={(r) => (matchFocus(r) ? 'wb-row-focused' : '')}
              rowSelection={isSupPlus ? {
                selectedRowKeys: selected.map((r) => r.shop_name), onChange: setSelectedKeys,
                getCheckboxProps: (r) => ({ disabled: r.multiple_operators || !!r.active_task_id || editing || isFetching }),
              } : undefined}
              pagination={{ pageSize: 15, showSizeChanger: false, showTotal: (t) => `共 ${t} 家店铺` }}
              scroll={{ x: 'max-content' }}
            />
          )}
        </Space>
      </div>

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="perf.shops"
        onClose={() => setDispatchOpen(false)}
        onDone={handleDispatchDone}
      />
    </Space>
  )
}

export default ShopsPage
