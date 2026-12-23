import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { CloseCircleOutlined, ExportOutlined, ReloadOutlined } from '@ant-design/icons'
import { Button, Space, Tooltip, message } from 'antd'
import { useRefreshSkuPanel, useSkuPanelStatus } from '../../api/hooks/usePlugins'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { PluginFrame } from '../../components/PluginFrame'
import { DispatchModal, EmptyState, ErrorState, PageSkeleton, StatusLight } from '../../components/shared'
import type { LightStatus } from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { DispatchDraft, SourceCategory } from '../../types/navigation'
import type { SkuPanelGroupStat, SkuPanelWbDispatchPayload, SkuPanelWbReadyPayload } from '../../types/plugins'
import { COUNTRY_CN, formatBJ } from '../../utils/format'

const PLUGIN_SOURCE = 'sku-country-panel-web'
const DEFAULT_EMBED_URL = '/api/plugins/sku-panel/app/index.html'
const CODE_TO_CN: Record<string, string> = { ...COUNTRY_CN, SG: '新加坡' }
const CN_TO_CODE: Record<string, string> = Object.fromEntries(
  Object.entries(CODE_TO_CN).map(([code, cn]) => [cn, code]),
)

const toCountryCn = (raw?: string): string => {
  const s = (raw || '').trim()
  return s ? CODE_TO_CN[s.toUpperCase()] || s : ''
}

const toCountryCode = (raw?: string): string => {
  const s = (raw || '').trim()
  if (!s) return ''
  return CN_TO_CODE[s] || (CODE_TO_CN[s.toUpperCase()] ? s.toUpperCase() : s)
}

const stripSellerSuffix = (raw?: string): string =>
  (raw || '').trim().replace(/(?:\s*[（(][^()（）]*[)）])+$/u, '').trim()

const buildSafeRefKey = (raw: string): string => {
  if (raw.length <= 110) return raw
  let h = 0x811c9dc5
  for (let i = 0; i < raw.length; i += 1) {
    h ^= raw.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return `${raw.slice(0, 100)}:${(h >>> 0).toString(16).padStart(8, '0')}`
}

const asNum = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

const formatGroupsSummary = (groups?: Record<string, SkuPanelGroupStat>): string =>
  groups
    ? Object.entries(groups)
        .filter(([, s]) => typeof s?.rowCount === 'number' && Number.isFinite(s.rowCount) && s.rowCount > 0)
        .map(([k, s]) => `${k} ${Math.round(s.rowCount).toLocaleString('zh-CN')}`)
        .join(' · ')
    : ''

export const PanelTrendPluginPage: React.FC<WorkbenchPageProps> = ({ onTaskCreated, refreshTick = 0 }) => {
  const { user } = useAuth()
  const { lockedSupervisor, supervisorLockedBySelf, focus, clearFocus } = useGlobalFilter()
  const statusQuery = useSkuPanelStatus(true, refreshTick)
  const refreshMutation = useRefreshSkuPanel()

  const [reloadNonce, setReloadNonce] = useState(0)
  const [readyInfo, setReadyInfo] = useState<SkuPanelWbReadyPayload | null>(null)
  const [dispatchTargets, setDispatchTargets] = useState<DispatchDraft[]>([])
  const [dispatchOpen, setDispatchOpen] = useState(false)

  const canRefreshServer = Boolean(user?.can_access_admin)
  const statusData = statusQuery.data

  useEffect(() => {
    setReadyInfo(null)
    setDispatchOpen(false)
    setDispatchTargets([])
  }, [user?.id])

  const pageFocus = focus?.page === 'pallet.panel_trend' ? focus : null
  const { focusSku, focusCountryCn } = useMemo(() => {
    if (!pageFocus) return { focusSku: '', focusCountryCn: '' }
    let sku = (pageFocus.search || '').trim()
    let countryRaw = (pageFocus.country || '').trim()
    if (!sku && pageFocus.highlight) {
      const [hSku, hCountry] = pageFocus.highlight.split('|')
      if (hSku) sku = hSku.trim()
      if (!countryRaw && hCountry) countryRaw = hCountry.trim()
    }
    return { focusSku: sku, focusCountryCn: toCountryCn(countryRaw) }
  }, [pageFocus])

  const isPluginReady = Boolean(
    statusData && statusData.enabled && (statusData.status === 'fresh' || statusData.status === 'stale'),
  )
  const fullScreenUrl = statusData?.embed_url || DEFAULT_EMBED_URL

  const iframeSrc = useMemo(() => {
    const qs = new URLSearchParams({ embed: '1', parent_origin: window.location.origin })
    // 主管本人已由服务端 SCWP 分片按团队裁剪，仅管理层手动锁定主管时透传初始主管筛选
    if (lockedSupervisor && !supervisorLockedBySelf) qs.set('supervisor', lockedSupervisor)
    if (focusSku) qs.set('sku', focusSku)
    if (focusCountryCn) qs.set('country', focusCountryCn)
    return `${fullScreenUrl}${fullScreenUrl.includes('?') ? '&' : '?'}${qs.toString()}`
  }, [fullScreenUrl, lockedSupervisor, supervisorLockedBySelf, focusSku, focusCountryCn])

  const handleRefresh = async () => {
    if (canRefreshServer) {
      try {
        await refreshMutation.mutateAsync()
        message.success('已清除服务端分片缓存并刷新最新快照')
        setReadyInfo(null)
        setReloadNonce((n) => n + 1)
      } catch (err: any) {
        message.error(err?.message || '刷新货盘插件缓存失败')
      }
      return
    }
    setReadyInfo(null)
    await statusQuery.refetch()
    setReloadNonce((n) => n + 1)
  }

  const handlePluginReady = useCallback((payload: SkuPanelWbReadyPayload) => {
    if (payload && typeof payload === 'object') setReadyInfo(payload)
  }, [])

  const handlePluginDispatch = useCallback(
    (payload: SkuPanelWbDispatchPayload) => {
      if (!payload || typeof payload !== 'object' || !payload.sku) return
      const m = payload.metrics || {}
      const margin = asNum(m.fin30dPreDeadMargin)
      const turnover = asNum(m.latestTurnover)
      const val = asNum(m.latestVal)
      const assignee =
        user?.role === 'operator'
          ? user.display_name
          : stripSellerSuffix(payload.seller) || stripSellerSuffix(payload.supervisor) || ''
      const countryCode = toCountryCode(payload.country)
      const countryLabel = (payload.country || countryCode || '未知站点').trim()
      const bizGroup = (payload.bizGroup || '').trim()
      const loc = (payload.loc || '').trim()
      const dayStr = (payload.latestDay || readyInfo?.latestDay || statusData?.latest_day || 'latest').trim()
      const sourceCategory: SourceCategory =
        (margin !== null && margin < 0) || (turnover !== null && turnover > 90) ? 'pallet_accrual' : 'inventory_alert'

      const marginStr = margin !== null ? `${margin.toFixed(1)}%` : '—'
      const turnoverStr = turnover !== null ? `${Math.round(turnover).toLocaleString('zh-CN')}天` : '—'
      const valStr = val !== null ? `¥${Math.round(val).toLocaleString('zh-CN')}` : '—'
      const noteParts = [
        payload.dept ? `开发部：${payload.dept}` : '',
        loc ? `定位：${loc}` : '',
        payload.warehouse ? `主仓：${payload.warehouse}` : '',
      ].filter(Boolean)

      const advice = typeof payload.note === 'string' ? payload.note.trim().slice(0, 400) : ''
      const taskTitle = typeof payload.taskTitle === 'string' ? payload.taskTitle.trim().slice(0, 180) : ''
      const context = noteParts.length ? `全量货盘极速趋势（${noteParts.join(' · ')}）` : '来自全量货盘极速趋势'
      const prefix = `[${bizGroup || '全量货盘'}] ${payload.sku} (${countryLabel})`
      setDispatchTargets([
        {
          assignee_name: assignee,
          title: taskTitle ? `${prefix} ${taskTitle}`.slice(0, 240) : `${prefix} ${loc || '货盘'} 趋势整改`,
          source_category: sourceCategory,
          sku: payload.sku,
          country: countryCode,
          note: advice ? `${context}；${advice}` : context,
          baseline_metric_label: '30日死库前利润率 / 在库周转 / 货值',
          baseline_metric_value: `${marginStr} / ${turnoverStr} / ${valStr}`,
          ref_key: buildSafeRefKey(`sku_panel:${dayStr}:${bizGroup || 'all'}:${payload.sku}:${countryCode || 'ALL'}`),
          data_page: 'pallet.panel_trend',
          highlight_key: `${payload.sku}|${countryCode}`,
          extra: {
            bizGroup, country: payload.country || '', loc, latestDay: dayStr,
            fin30dPreDeadMargin: margin, latestTurnover: turnover, latestVal: val,
          },
        },
      ])
      setDispatchOpen(true)
    },
    [user?.role, user?.display_name, readyInfo?.latestDay, statusData?.latest_day],
  )

  const latestDay = readyInfo?.latestDay || statusData?.latest_day || ''
  const hasFinance = Boolean(statusData?.has_finance || (readyInfo?.financeSchemaVersion ?? 0) > 0)
  const visibleRows = statusData ? statusData.visible_rows : readyInfo?.rowCount ?? 0
  const scopeLevel = statusData?.data_scope?.level || user?.data_scope?.level || 'self'
  const isRefreshing = refreshMutation.isPending || (statusQuery.isFetching && !statusQuery.isLoading)

  const freshness: { light: LightStatus; text: string; tip: string } = (() => {
    if (!statusData) return { light: 'gray', text: '检测快照状态...', tip: '正在读取插件状态' }
    if (!statusData.enabled || statusData.status === 'disabled') {
      return { light: 'gray', text: '插件已停用', tip: statusData.message || '管理员已停用此微应用插件' }
    }
    if (statusData.status === 'missing' || statusData.status === 'error') {
      return {
        light: 'red',
        text: statusData.status === 'error' ? '快照解析异常' : '快照未就绪',
        tip: statusData.message || '未检测到有效快照文件',
      }
    }
    const baseText = `${latestDay ? `数据截至 ${latestDay}` : '快照已就绪'}${hasFinance ? ' · F01 财务五率' : ''}`
    const tip = [
      latestDay ? `数据日：${latestDay}` : null,
      statusData.generated_at ? `构建时间：${formatBJ(statusData.generated_at, 'datetime')}` : null,
      statusData.age_hours !== null && Number.isFinite(statusData.age_hours)
        ? `距今：${statusData.age_hours.toFixed(1)}h（阈值 ${statusData.stale_after_hours}h）`
        : null,
      statusData.message || null,
    ].filter(Boolean).join(' · ')
    if (statusData.status === 'stale') {
      const hrs = statusData.age_hours !== null && Number.isFinite(statusData.age_hours) ? `已过期 ${Math.round(statusData.age_hours)}h` : '已过期'
      return { light: 'amber', text: `${baseText}（${hrs}）`, tip }
    }
    return { light: 'green', text: baseText, tip }
  })()

  const rowsTxt = Math.max(0, Math.round(visibleRows)).toLocaleString('zh-CN')
  const scopeLabel = scopeLevel === 'team' ? '团队' : '个人'
  const scopeBadge =
    scopeLevel === 'all'
      ? { cls: 'wb-pill wb-pill-primary', text: `全盘视图 · ${rowsTxt} 行`, tip: '管理层全量权限，高速读取完整 SCWP 分片' }
      : { cls: 'wb-pill wb-pill-good', text: `服务端已按${scopeLabel}裁剪 · ${rowsTxt} 行`, tip: `服务端 SCWP 二进制分片已按${scopeLabel}范围裁剪，网络仅传输授权数据行` }

  const groupsSummary = formatGroupsSummary(
    statusData?.groups && Object.keys(statusData.groups).length > 0 ? statusData.groups : readyInfo?.groups,
  )

  if (statusQuery.isLoading && !statusData) return <PageSkeleton variant="page" />
  if (statusQuery.isError && !statusData) {
    return <ErrorState error={statusQuery.error} onRetry={() => statusQuery.refetch()} title="全量货盘极速趋势状态加载失败" />
  }

  const isDisabled = !statusData || !statusData.enabled || statusData.status === 'disabled'

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div
        style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap',
          gap: '8px 12px', padding: '8px 12px', background: 'var(--wb-surface)',
          border: '1px solid var(--wb-border)', borderRadius: 'var(--wb-radius-lg)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '6px 8px', minWidth: 0 }}>
          <h1 style={{ margin: 0, fontSize: 16, fontWeight: 700, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>
            全量货盘极速趋势
          </h1>
          <Tooltip title={freshness.tip}>
            <span><StatusLight status={freshness.light} text={freshness.text} compact /></span>
          </Tooltip>
          {isPluginReady && <Tooltip title={scopeBadge.tip}><span className={scopeBadge.cls}>{scopeBadge.text}</span></Tooltip>}
          {isPluginReady && groupsSummary && <span className="wb-pill wb-pill-neutral">{groupsSummary}</span>}
        </div>

        <Space size={8} wrap style={{ flexShrink: 0 }}>
          <Button size="small" icon={<ReloadOutlined spin={isRefreshing} />} loading={isRefreshing} onClick={handleRefresh}>
            刷新快照
          </Button>
          <Button
            size="small" icon={<ExportOutlined />} disabled={!isPluginReady}
            href={isPluginReady ? fullScreenUrl : undefined}
            target={isPluginReady ? '_blank' : undefined}
            rel={isPluginReady ? 'noopener noreferrer' : undefined}
          >
            新窗口全屏打开
          </Button>
        </Space>
      </div>

      {pageFocus && (
        <div className="wb-jump-banner">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', minWidth: 0, flex: 1 }}>
            <span className="wb-pill wb-pill-primary">正在定位</span>
            <strong style={{ fontSize: 13, color: 'var(--wb-text)' }}>{pageFocus.sourceTitle || focusSku || '全量货盘目标'}</strong>
            {focusSku && <span className="wb-num" style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>SKU：{focusSku}</span>}
            {focusCountryCn && <span style={{ fontSize: 12, color: 'var(--wb-text-2)' }}>国家：{focusCountryCn}</span>}
          </div>
          <Button size="small" icon={<CloseCircleOutlined />} onClick={() => clearFocus()}>清除定位</Button>
        </div>
      )}

      {!isPluginReady ? (
        <EmptyState
          title={isDisabled ? '「全量货盘极速趋势」插件当前已停用' : statusData?.status === 'error' ? '全量货盘快照解析异常' : '全量货盘快照尚未同步就绪'}
          hint={
            statusData?.message ||
            (isDisabled
              ? '当前环境已关闭 sku_country_panel 微应用插件，重新启用后可无感恢复。'
              : '尚未在插件快照目录检测到可用的 SCWP 二进制文件（meta.json / core.*.bin），请联系管理员同步快照后重试。')
          }
          action={
            <Button size="small" type={isDisabled ? 'default' : 'primary'} icon={<ReloadOutlined />} loading={isRefreshing} onClick={handleRefresh}>
              {isDisabled ? '重新检测状态' : canRefreshServer ? '重新扫描快照' : '重试加载'}
            </Button>
          }
        />
      ) : (
        <PluginFrame
          key={`sku-panel-u-${user?.id ?? 'anon'}`}
          src={iframeSrc}
          title="全量货盘极速趋势"
          expectedSource={PLUGIN_SOURCE}
          onReady={handlePluginReady}
          onDispatch={handlePluginDispatch}
          height={pageFocus ? 'calc(100vh - 186px)' : 'calc(100vh - 138px)'}
          reloadNonce={reloadNonce + (pageFocus?.nonce || 0)}
          loadingTip="正在加载全量货盘极速趋势分片..."
        />
      )}

      <DispatchModal
        open={dispatchOpen}
        targets={dispatchTargets}
        sourceTab="pallet.panel_trend"
        onClose={() => setDispatchOpen(false)}
        onDone={(ids) => onTaskCreated?.(ids)}
      />
    </div>
  )
}

export default PanelTrendPluginPage
