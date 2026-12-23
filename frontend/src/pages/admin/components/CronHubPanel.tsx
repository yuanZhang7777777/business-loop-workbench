import React, { useState } from 'react'
import { ArrowRightOutlined, ExportOutlined, FileTextOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Card, Collapse, Space, Table, Tag, Tooltip, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { useCronHub } from '../../../api/hooks/useAutomation'
import { usePluginRegistry, useRefreshSkuPanel } from '../../../api/hooks/usePlugins'
import { EmptyState, ErrorState, PageSkeleton, StatusLight } from '../../../components/shared'
import type { LightStatus } from '../../../components/shared'
import { useAuth } from '../../../context/AuthContext'
import { useGlobalFilter } from '../../../context/GlobalFilterContext'
import type { CronHubJobItem, CronHubStrategyItem } from '../../../types/dashboard'
import type { PageKey, SourceStatus } from '../../../types/navigation'
import type { PluginEntry } from '../../../types/plugins'
import { formatBJ } from '../../../utils/format'
import { AutomationLogDrawer } from './AutomationLogDrawer'

export interface CronHubPanelProps {
  refreshTick?: number
}

const VALID_PAGES = new Set<PageKey>([
  'perf.overview', 'perf.shops', 'pallet.health', 'pallet.skus', 'pallet.panel_trend',
  'pallet.clearance', 'pallet.repricing', 'loss.unshipped', 'loss.shipped',
  'tasks.items', 'tasks.review', 'admin',
])

const PAGE_LABELS: Partial<Record<PageKey, string>> = {
  'pallet.panel_trend': '极速趋势',
  'pallet.repricing': '调价追踪',
  'loss.unshipped': '未发货自动化',
  'loss.shipped': '已发货亏损',
  'pallet.health': '货盘健康度',
  'pallet.clearance': '清仓专项',
}

const CATEGORY_LABELS: Record<string, string> = {
  positioning: '产品定位',
  reprice: '自动调价',
  clearance: '大货清仓',
  loss: '亏损止损',
}

const LOGGABLE_PLUGIN_KEYS = new Set([
  'daily_blank_backfill',
  'weekly_positioning',
  'monday_reprice',
  'big_goods_20d_sync',
  'unshipped_twice_daily',
  'shipped_loss_daily',
  'sku_panel',
])

function resolvePluginLogKey(entry: PluginEntry): string | null {
  if (entry.code === 'P1' || entry.id === 'sku_country_panel' || entry.id === 'sku_panel') {
    return 'sku_panel'
  }
  if (entry.id && LOGGABLE_PLUGIN_KEYS.has(entry.id)) return entry.id
  return null
}

function resolveJobLight(job: CronHubJobItem): { light: LightStatus; text: string } {
  const st: SourceStatus = job.status || 'missing'
  if (st === 'fresh') return { light: 'green', text: '正常就绪' }
  if (st === 'stale') {
    const hrs = job.age_hours !== null && Number.isFinite(job.age_hours) ? ` ${Math.round(job.age_hours)}h` : ''
    return { light: 'amber', text: `已过期${hrs}` }
  }
  return { light: 'red', text: st === 'error' ? '解析异常' : '未就绪' }
}

function resolvePluginLight(entry: PluginEntry): { light: LightStatus; text: string } {
  if (!entry.enabled || entry.status === 'disabled') return { light: 'gray', text: '已停用' }
  if (entry.status === 'fresh') return { light: 'green', text: '正常就绪' }
  if (entry.status === 'stale') {
    const hrs = entry.age_hours !== null && Number.isFinite(entry.age_hours) ? ` ${Math.round(entry.age_hours)}h` : ''
    return { light: 'amber', text: `已过期${hrs}` }
  }
  return { light: 'red', text: entry.status === 'error' ? '解析异常' : '未就绪' }
}

export const CronHubPanel: React.FC<CronHubPanelProps> = ({ refreshTick = 0 }) => {
  const { user } = useAuth()
  const { navigate } = useGlobalFilter()
  const { data, isLoading, isFetching, isError, error, refetch } = useCronHub({ refreshTick })
  const pluginQuery = usePluginRegistry(true, refreshTick)
  const refreshSkuPanel = useRefreshSkuPanel()

  const [logJobKey, setLogJobKey] = useState<string | null>(null)
  const canRefreshPlugin = Boolean(user?.can_access_admin)
  const canViewLogs = Boolean(user?.can_access_admin)
  const pluginSummary = pluginQuery.data?.summary
  const pluginRows = pluginQuery.data?.plugins || []
  const summary = data?.summary
  const jobs = data?.jobs || []
  const registry = data?.strategy_registry || null
  const registryItems = registry?.items || []

  const handleRefreshPluginCache = async () => {
    try {
      await refreshSkuPanel.mutateAsync()
      message.success('已刷新货盘插件服务端分片缓存')
    } catch (err: any) {
      message.error(err?.message || '刷新货盘插件缓存失败')
    }
  }

  const pluginColumns: ColumnsType<PluginEntry> = [
    {
      title: '代号',
      dataIndex: 'code',
      key: 'code',
      width: 64,
      render: (code: string, r) => (
        <span className={r.kind === 'embedded_app' ? 'wb-pill wb-pill-primary' : 'wb-pill wb-pill-neutral'} style={{ fontWeight: 700 }}>
          {code || '—'}
        </span>
      ),
    },
    {
      title: '名称与协议',
      dataIndex: 'name',
      key: 'name',
      width: 268,
      render: (name: string, r) => (
        <div>
          <Space size={6} wrap>
            <strong style={{ color: 'var(--wb-text)' }}>{name || r.id}</strong>
            <span className={r.kind === 'embedded_app' ? 'wb-pill wb-pill-primary' : 'wb-pill wb-pill-neutral'}>
              {r.kind === 'embedded_app' ? '微应用插件' : '定时回执插件'}
            </span>
          </Space>
          <div style={{ fontSize: 11.5, color: 'var(--wb-text-3)', marginTop: 2 }}>
            {r.headline || r.description || '—'}
          </div>
        </div>
      ),
    },
    {
      title: '上游仓库',
      dataIndex: 'upstream_repo',
      key: 'upstream_repo',
      width: 174,
      render: (repo: string, r) => (
        <div>
          <span style={{ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace', fontSize: 11.5, color: 'var(--wb-text-2)', whiteSpace: 'nowrap' }}>
            {repo || '—'}
          </span>
          {r.supports_dispatch && (
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)', marginTop: 1 }}>支持原生派单闭环</div>
          )}
        </div>
      ),
    },
    {
      title: '状态与数据日',
      key: 'status',
      width: 152,
      render: (_, r) => {
        const info = resolvePluginLight(r)
        return (
          <div style={{ whiteSpace: 'nowrap' }}>
            <Tooltip title={r.message || undefined}>
              <span>
                <StatusLight status={info.light} text={info.text} compact />
              </span>
            </Tooltip>
            <div className="wb-num" style={{ fontSize: 11, color: 'var(--wb-text-3)', marginTop: 2 }}>
              {r.latest_day || '暂无数据日'}
              {r.age_hours !== null && Number.isFinite(r.age_hours) ? ` · ${r.age_hours.toFixed(1)}h` : ''}
            </div>
          </div>
        )
      },
    },
    {
      title: '挂载入口',
      key: 'mount_page',
      width: 158,
      render: (_, r) => {
        const page = r.mount_page && VALID_PAGES.has(r.mount_page as PageKey) ? (r.mount_page as PageKey) : null
        const logKey = canViewLogs ? resolvePluginLogKey(r) : null
        if (!page && !logKey) return <span style={{ color: 'var(--wb-text-3)' }}>—</span>
        return (
          <Space size={10} style={{ whiteSpace: 'nowrap' }}>
            {page && (
              <Tooltip title={`前往 ${PAGE_LABELS[page] || r.route_hash || page}`}>
                <Button
                  size="small"
                  type="link"
                  icon={<ArrowRightOutlined />}
                  style={{ padding: 0, height: 'auto', fontWeight: 500, whiteSpace: 'nowrap' }}
                  onClick={() => navigate(page)}
                >
                  前往
                </Button>
              </Tooltip>
            )}
            {logKey && (
              <Button
                size="small"
                type="link"
                icon={<FileTextOutlined />}
                style={{ padding: 0, height: 'auto', fontWeight: 500, whiteSpace: 'nowrap' }}
                onClick={() => setLogJobKey(logKey)}
              >
                查看日志
              </Button>
            )}
          </Space>
        )
      },
    },
  ]

  const jobColumns: ColumnsType<CronHubJobItem> = [
    {
      title: '代号',
      dataIndex: 'code',
      key: 'code',
      width: 64,
      render: (code: string) => (
        <span className="wb-pill wb-pill-primary" style={{ fontWeight: 700 }}>
          {code || '—'}
        </span>
      ),
    },
    {
      title: '自动化任务名称',
      dataIndex: 'name',
      key: 'name',
      width: 210,
      render: (name: string, r) => (
        <div>
          <div style={{ fontWeight: 600, color: 'var(--wb-text)' }}>{name || r.key}</div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)', marginTop: 2 }}>
            {CATEGORY_LABELS[r.category] || r.category || '自动化'}
            {r.file_name ? ` · ${r.file_name}` : ''}
          </div>
        </div>
      ),
    },
    {
      title: 'Hermes 调度',
      dataIndex: 'schedule',
      key: 'schedule',
      width: 118,
      render: (v: string) => (
        <span className="wb-num" style={{ color: 'var(--wb-text-2)', fontSize: 12 }}>
          {v || '—'}
        </span>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 96,
      render: (_, r) => {
        const info = resolveJobLight(r)
        return (
          <Tooltip title={r.message || undefined}>
            <span>
              <StatusLight status={info.light} text={info.text} compact />
            </span>
          </Tooltip>
        )
      },
    },
    {
      title: '最近运行',
      key: 'freshness',
      width: 132,
      render: (_, r) => (
        <div className="wb-num" style={{ whiteSpace: 'nowrap', fontSize: 12 }}>
          <div style={{ color: 'var(--wb-text)' }}>
            {r.last_run_at ? formatBJ(r.last_run_at, 'short') : '—'}
          </div>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
            {r.biz_date ? r.biz_date : '暂无业务日'}
            {r.age_hours !== null && Number.isFinite(r.age_hours)
              ? ` · ${r.age_hours.toFixed(1)}h`
              : ''}
          </div>
        </div>
      ),
    },
    {
      title: '核心战果摘要',
      dataIndex: 'headline',
      key: 'headline',
      width: 248,
      render: (headline: string, r) => (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <span style={{ fontSize: 12.5, fontWeight: 500, color: 'var(--wb-text)' }}>
            {headline || r.message || '—'}
          </span>
          {(r.metrics || []).length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
              {(r.metrics || []).slice(0, 4).map((m, idx) => (
                <span key={`${m.label}-${idx}`} className="wb-pill wb-pill-neutral">
                  {m.label}：{m.value}
                </span>
              ))}
            </div>
          )}
        </div>
      ),
    },
    {
      title: '入口',
      key: 'actions',
      width: 190,
      render: (_, r) => {
        const targetPage =
          r.target_page && VALID_PAGES.has(r.target_page as PageKey)
            ? (r.target_page as PageKey)
            : null
        const hasLink = Boolean(r.link_url && /^https?:\/\//i.test(r.link_url))
        const showLog = canViewLogs && Boolean(r.key)
        return (
          <Space size={8} style={{ whiteSpace: 'nowrap' }}>
            {targetPage && (
              <Button
                size="small"
                type="link"
                icon={<ArrowRightOutlined />}
                style={{ padding: 0, height: 'auto', fontWeight: 500 }}
                onClick={() => navigate(targetPage)}
              >
                {PAGE_LABELS[targetPage] || '前往页面'}
              </Button>
            )}
            {hasLink && (
              <Button
                size="small"
                type="link"
                icon={<ExportOutlined />}
                style={{ padding: 0, height: 'auto' }}
                href={r.link_url || undefined}
                target="_blank"
                rel="noopener noreferrer"
              >
                在线表
              </Button>
            )}
            {showLog && (
              <Button
                size="small"
                type="link"
                icon={<FileTextOutlined />}
                style={{ padding: 0, height: 'auto', fontWeight: 500 }}
                onClick={() => setLogJobKey(r.key)}
              >
                查看日志
              </Button>
            )}
            {!targetPage && !hasLink && !showLog && <span style={{ color: 'var(--wb-text-3)' }}>—</span>}
          </Space>
        )
      },
    },
  ]

  const strategyColumns: ColumnsType<CronHubStrategyItem> = [
    {
      title: '策略 ID',
      dataIndex: 'strategy_id',
      key: 'strategy_id',
      width: 176,
      render: (id: string) => (
        <span className="wb-num" style={{ fontWeight: 600, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>
          {id || '—'}
        </span>
      ),
    },
    {
      title: '账号',
      dataIndex: 'account',
      key: 'account',
      width: 112,
      render: (v: string) => <span style={{ whiteSpace: 'nowrap' }}>{v || '—'}</span>,
    },
    {
      title: '归属链路',
      dataIndex: 'pipeline',
      key: 'pipeline',
      width: 150,
      render: (v: string) => <Tag style={{ margin: 0 }}>{v || '—'}</Tag>,
    },
    {
      title: '商品对数',
      dataIndex: 'pair_count',
      key: 'pair_count',
      align: 'right',
      width: 90,
      render: (v: number | null) => (
        <span className="wb-num-right" style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>
          {v !== null && v !== undefined && Number.isFinite(v) ? Math.round(v).toLocaleString('zh-CN') : '—'}
        </span>
      ),
    },
    {
      title: '提交时间',
      dataIndex: 'submitted_at',
      key: 'submitted_at',
      width: 132,
      render: (t: string | null) => (
        <span className="wb-num" style={{ whiteSpace: 'nowrap' }}>
          {t ? formatBJ(t, 'short') : '—'}
        </span>
      ),
    },
    {
      title: '关闭时间',
      dataIndex: 'turned_off_at',
      key: 'turned_off_at',
      width: 132,
      render: (t: string | null) => (
        <span className="wb-num" style={{ whiteSpace: 'nowrap', color: 'var(--wb-text-2)' }}>
          {t ? formatBJ(t, 'short') : '—'}
        </span>
      ),
    },
    {
      title: '当前状态',
      dataIndex: 'turned_off',
      key: 'turned_off',
      width: 102,
      render: (turnedOff: boolean, r) => (
        <span className={turnedOff ? 'wb-pill wb-pill-neutral' : 'wb-pill wb-pill-good'}>
          {turnedOff ? '已关闭' : r.status || '在途运行'}
        </span>
      ),
    },
  ]

  const registryHeader = (
    <div
      className="wb-num"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        flexWrap: 'wrap',
        gap: 8,
        width: '100%',
      }}
    >
      <Space size={8} wrap>
        <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>竹亭在途策略注册表</strong>
        <span className="wb-pill wb-pill-neutral">总计 {registry?.total ?? registryItems.length}</span>
        <span
          className={
            (registry?.active_count ?? 0) > 0 ? 'wb-pill wb-pill-good' : 'wb-pill wb-pill-neutral'
          }
        >
          在途运行 {registry?.active_count ?? 0}
        </span>
        <span className="wb-pill wb-pill-neutral">已关闭 {registry?.turned_off_count ?? 0}</span>
      </Space>
      {registry?.source?.file_name && (
        <span style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
          {registry.source.file_name}
          {registry.source.generated_at ? ` · ${formatBJ(registry.source.generated_at, 'short')}` : ''}
        </span>
      )}
    </div>
  )

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Card
        size="small"
        title={
          <Space size={8} wrap>
            <span>热插拔插件注册中心</span>
            {pluginSummary && (
              <Space size={6} wrap className="wb-num" style={{ fontWeight: 500 }}>
                <span className="wb-pill wb-pill-primary">微应用插件 {pluginSummary.embedded_apps}</span>
                <span className="wb-pill wb-pill-neutral">定时回执插件 {pluginSummary.data_receipts}</span>
                <span className={pluginSummary.degraded > 0 ? 'wb-pill wb-pill-warn' : 'wb-pill wb-pill-good'}>
                  健康 {pluginSummary.fresh}/{pluginSummary.total}
                </span>
              </Space>
            )}
          </Space>
        }
        extra={
          <Space size={8} wrap>
            {pluginQuery.data?.generated_at && (
              <span className="wb-num" style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
                核验于 {formatBJ(pluginQuery.data.generated_at, 'short')}
              </span>
            )}
            {canRefreshPlugin && (
              <Button
                size="small"
                icon={<ReloadOutlined spin={refreshSkuPanel.isPending} />}
                loading={refreshSkuPanel.isPending}
                onClick={handleRefreshPluginCache}
              >
                刷新货盘插件缓存
              </Button>
            )}
            <Button
              size="small"
              icon={<ReloadOutlined spin={pluginQuery.isFetching && !pluginQuery.isLoading} />}
              loading={pluginQuery.isFetching && !pluginQuery.isLoading}
              onClick={() => pluginQuery.refetch()}
            >
              刷新
            </Button>
          </Space>
        }
      >
        {pluginQuery.isLoading && !pluginQuery.data ? (
          <PageSkeleton variant="table" />
        ) : pluginQuery.isError && !pluginQuery.data ? (
          <ErrorState error={pluginQuery.error} onRetry={() => pluginQuery.refetch()} title="热插拔插件注册中心加载失败" />
        ) : pluginRows.length === 0 ? (
          <EmptyState title="暂无已注册热插拔插件" hint="等待后端插件注册中心返回微应用与定时回执清单。" />
        ) : (
          <Table<PluginEntry>
            className="wb-data-table"
            size="small"
            rowKey={(r) => r.id || r.code}
            loading={pluginQuery.isFetching && !pluginQuery.isLoading}
            dataSource={pluginRows}
            columns={pluginColumns}
            pagination={false}
            scroll={{ x: 'max-content' }}
          />
        )}
      </Card>

      <Card
        size="small"
      title={
        <Space size={8} wrap>
          <span>Hermes 6 大核心自动化定时任务全景（A1–A6）</span>
          {summary && (
            <Space size={6} wrap className="wb-num" style={{ fontWeight: 500 }}>
              <span className="wb-pill wb-pill-good">就绪 {summary.fresh_count}/{summary.total_jobs}</span>
              {summary.stale_count > 0 && (
                <span className="wb-pill wb-pill-warn">过期 {summary.stale_count}</span>
              )}
              {summary.missing_count > 0 && (
                <span className="wb-pill wb-pill-bad">未就绪 {summary.missing_count}</span>
              )}
              <span className="wb-pill wb-pill-primary">
                在途策略 {summary.active_strategy_count}
              </span>
            </Space>
          )}
        </Space>
      }
      extra={
        <Space size={8} wrap>
          {data?.generated_at && (
            <span className="wb-num" style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
              核验于 {formatBJ(data.generated_at, 'short')}
            </span>
          )}
          {canViewLogs && (
            <>
              <Button size="small" icon={<FileTextOutlined />} onClick={() => setLogJobKey('workbench_sync')}>
                数仓日更日志 (S0)
              </Button>
              <Button size="small" icon={<FileTextOutlined />} onClick={() => setLogJobKey('dingtalk_dispatch')}>
                钉钉外发日志 (D0)
              </Button>
            </>
          )}
          <Button
            size="small"
            icon={<ReloadOutlined spin={isFetching && !isLoading} />}
            loading={isFetching && !isLoading}
            onClick={() => refetch()}
          >
            刷新全景
          </Button>
        </Space>
      }
    >
      {isLoading && !data ? (
        <PageSkeleton variant="table" />
      ) : isError && !data ? (
        <ErrorState
          error={error}
          onRetry={() => refetch()}
          title="Hermes 6 大自动化定时任务全景加载失败"
        />
      ) : (
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          {jobs.length === 0 ? (
            <EmptyState
              title="暂无 Hermes 自动化定时任务状态"
              hint="等待后端扫描 HERMES_AUTOMATION_ROOT 目录下的 A1–A6 运行回执。"
            />
          ) : (
            <Table<CronHubJobItem>
              className="wb-data-table"
              size="small"
              rowKey={(r) => r.key || r.code || r.name}
              loading={isFetching && !isLoading}
              dataSource={jobs}
              columns={jobColumns}
              pagination={false}
              scroll={{ x: 'max-content' }}
            />
          )}

          <Collapse
            size="small"
            defaultActiveKey={(registry?.active_count ?? 0) > 0 ? ['strategy_registry'] : []}
            items={[
              {
                key: 'strategy_registry',
                label: registryHeader,
                children:
                  registryItems.length === 0 ? (
                    <EmptyState
                      title="暂无竹亭策略注册记录"
                      hint={
                        registry?.source?.message ||
                        '当前无在途或已归档的 AIBP00704 竹亭调价策略登记。'
                      }
                    />
                  ) : (
                    <Table<CronHubStrategyItem>
                      className="wb-data-table"
                      size="small"
                      rowKey={(r) => `${r.strategy_id}-${r.pipeline || ''}-${r.submitted_at || ''}`}
                      dataSource={registryItems}
                      columns={strategyColumns}
                      pagination={registryItems.length > 10 ? { pageSize: 10, showSizeChanger: false } : false}
                      scroll={{ x: 'max-content' }}
                    />
                  ),
              },
            ]}
          />
        </Space>
      )}
      </Card>

      <AutomationLogDrawer jobKey={logJobKey} onClose={() => setLogJobKey(null)} />
    </Space>
  )
}
