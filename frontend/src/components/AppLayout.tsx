import React, { useEffect, useMemo, useState } from 'react'
import {
  CheckSquareOutlined,
  FolderOutlined,
  InfoCircleOutlined,
  KeyOutlined,
  LogoutOutlined,
  MenuOutlined,
  QuestionCircleOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  SwapOutlined,
} from '@ant-design/icons'
import { Button, Drawer, Layout, Select, Tooltip } from 'antd'
import { PortalMenu } from './PortalMenu'
import { NAV_DOMAINS } from '../app/navConfig'
import { getDomainKeyForPage, PAGE_TITLES } from '../app/routes'
import { useAuth } from '../context/AuthContext'
import type { DataFreshnessInfo, PageKey } from '../types/navigation'
import { formatBJ } from '../utils/format'
import { DataGlossaryDrawer, SupervisorContextBanner } from './shared'

const { Header, Sider, Content } = Layout

interface AppLayoutProps {
  compact: boolean
  activePage: PageKey
  onSelectPage: (key: PageKey) => void
  todoBadgeCount: number
  drawerOpen: boolean
  onToggleDrawer: () => void
  onChangePassword: () => void
  onOpenGuide: () => void
  freshness: DataFreshnessInfo | null
  children: React.ReactNode
}

const ROLE_CN: Record<string, string> = {
  manager: '事业部经理',
  hr: 'HRBP',
  admin: '系统管理员',
  supervisor: '业务主管',
  operator: '一线运营',
}

const SHORT_ROLE_CN: Record<string, string> = {
  manager: '经理',
  hr: 'HRBP',
  admin: '管理员',
  supervisor: '主管',
  operator: '运营',
}

export const AppLayout: React.FC<AppLayoutProps> = ({
  compact,
  activePage,
  onSelectPage: navigate,
  todoBadgeCount,
  drawerOpen,
  onToggleDrawer,
  onChangePassword,
  onOpenGuide,
  freshness,
  children,
}) => {
  const { user, dingtalkDryRun, devQuickLogin, devUsers, devSwitch, logout } = useAuth()
  const [switching, setSwitching] = useState(false)
  const [navOpen, setNavOpen] = useState(false)
  const [glossaryOpen, setGlossaryOpen] = useState(false)

  const onSelectPage = (page: PageKey) => {
    setNavOpen(false)
    navigate(page)
  }

  useEffect(() => setNavOpen(false), [compact, user?.id])

  const activeDomainLabel = useMemo(() => {
    if (activePage === 'admin') return '系统管理'
    const domKey = getDomainKeyForPage(activePage)
    const found = NAV_DOMAINS.find((d) => d.key === domKey)
    return found?.label || '业绩与店铺'
  }, [activePage])

  const handleSwitch = async (uid: number) => {
    setSwitching(true)
    try {
      await devSwitch(uid)
      const nextU = devUsers.find((u) => u.id === uid)
      if (activePage === 'admin' && nextU && !nextU.can_access_admin) {
        onSelectPage('perf.overview')
      }
    } finally {
      setSwitching(false)
    }
  }

  const avatarChar = (user?.display_name || '经').trim().slice(0, 1)

  const navigation = (
      <Sider
        width={compact ? '100%' : 224}
        theme="light"
        className="wb-sider"
        style={{
          position: 'sticky',
          top: 0,
          height: compact ? '100%' : '100vh',
          flexShrink: 0,
        }}
      >
        <div
          role="button"
          tabIndex={0}
          className="wb-sider-brand"
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              onSelectPage('perf.overview')
            }
          }}
          onClick={() => onSelectPage('perf.overview')}
        >
          <div className="wb-sider-brand-mark">经</div>
          <div style={{ lineHeight: 1.25, minWidth: 0 }}>
            <div style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--wb-text)', whiteSpace: 'nowrap' }}>
              经营闭环工作台
            </div>
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)', whiteSpace: 'nowrap' }}>集团一部 · v1.0</div>
          </div>
        </div>

        {/* Mixpanel 标志性唯一主操作按钮：全局一键呼出/收起右侧待办浮窗 */}
        <div className="wb-sider-cta-wrap">
          <button
            type="button"
            className="wb-sider-cta"
            onClick={() => { setNavOpen(false); onToggleDrawer() }}
            aria-pressed={drawerOpen}
            title={drawerOpen ? '收起右侧待办速览浮窗' : '展开右侧待办速览浮窗'}
          >
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7 }}>
              <CheckSquareOutlined />
              <span>{drawerOpen ? '收起待办浮窗' : '待办速览浮窗'}</span>
            </span>
            {todoBadgeCount > 0 && <span className="wb-sider-cta-badge">{todoBadgeCount}</span>}
          </button>
        </div>

        {/* Mixpanel 静态分组导航：无手风琴折叠箭头、柔和中性灰选中胶囊 */}
        <nav className="wb-sider-nav" aria-label="主导航">
          {NAV_DOMAINS.map((domain) => {
            const visibleChildren = domain.children.filter((c) => !c.adminOnly || user?.can_access_admin)
            const archivedChildren = (domain.archivedChildren || []).filter(
              (c) => !c.adminOnly || user?.can_access_admin,
            )
            if (visibleChildren.length === 0 && archivedChildren.length === 0) return null
            return (
              <div key={domain.key} className="wb-sider-group">
                <div className="wb-sider-group-title">
                  <span>{domain.label}</span>
                  {domain.hasTodoBadge && todoBadgeCount > 0 && (
                    <span className="wb-nav-count-pill">{todoBadgeCount}</span>
                  )}
                </div>
                {visibleChildren.map((child) => {
                  const isActive = activePage === child.key
                  return (
                    <button
                      key={child.key}
                      type="button"
                      className={`wb-nav-link${isActive ? ' active' : ''}`}
                      aria-current={isActive ? 'page' : undefined}
                      onClick={() => onSelectPage(child.key)}
                    >
                      <span className="wb-nav-link-icon">{child.icon}</span>
                      <span className="wb-nav-item-label" title={child.label}>
                        {child.label}
                      </span>
                      {child.isNew && <span className="wb-nav-new-tag">NEW</span>}
                    </button>
                  )
                })}
                {archivedChildren.length > 0 && (
                  <div style={{ marginTop: 2 }}>
                    <div className="wb-sider-group-title" style={{ fontSize: 10.5, paddingLeft: 14 }}>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <FolderOutlined /> 已归档专项
                      </span>
                    </div>
                    {archivedChildren.map((ac) => {
                      const isActive = activePage === ac.key
                      return (
                        <button
                          key={ac.key}
                          type="button"
                          className={`wb-nav-link${isActive ? ' active' : ''}`}
                          style={{ paddingLeft: 18 }}
                          aria-current={isActive ? 'page' : undefined}
                          onClick={() => onSelectPage(ac.key)}
                        >
                          <span className="wb-nav-link-icon">{ac.icon}</span>
                          <span className="wb-nav-item-label" title={ac.label}>
                            {ac.label}
                          </span>
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}
        </nav>

        <div className="wb-sider-footer">
          <div className="wb-sider-avatar">{avatarChar}</div>
          <div style={{ minWidth: 0, flex: 1, lineHeight: 1.35 }}>
            <div
              style={{
                fontWeight: 600,
                fontSize: 12.5,
                color: 'var(--wb-text)',
                whiteSpace: 'nowrap',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
              }}
            >
              {user?.display_name}
              <span style={{ fontWeight: 400, color: 'var(--wb-text-3)', marginLeft: 5, fontSize: 11 }}>
                {ROLE_CN[user?.role || 'operator'] || user?.role}
              </span>
            </div>
            <Tooltip title={user?.department_name || '集团事业一部'}>
              <div
                style={{
                  fontSize: 11,
                  color: 'var(--wb-text-3)',
                  whiteSpace: 'nowrap',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                }}
              >
                {user?.department_name || '集团事业一部'}
              </div>
            </Tooltip>
          </div>
          {user?.can_access_admin && (
            <Tooltip title="后台治理与真数仓对账哨兵">
              <Button
                size="small"
                type={activePage === 'admin' ? 'primary' : 'text'}
                aria-label="后台治理"
                icon={<SettingOutlined />}
                onClick={() => onSelectPage('admin')}
              />
            </Tooltip>
          )}
        </div>
      </Sider>
  )

  const glossaryButton = (
    <Tooltip title="查看数据口径">
      <Button
        size="small"
        type="text"
        aria-label="数据口径"
        aria-haspopup="dialog"
        aria-expanded={glossaryOpen}
        icon={<InfoCircleOutlined />}
        onClick={() => setGlossaryOpen(true)}
      >
        {!compact && <span className="wb-btn-label-lg">数据口径</span>}
      </Button>
    </Tooltip>
  )

  const actions = (
    <div className="wb-header-right">
      {!compact && glossaryButton}
      <Tooltip title="查看当前岗位 3 步使用指引">
        <Button
          size="small"
          type="text"
          aria-label="查看3步上手指引"
          icon={<QuestionCircleOutlined />}
          onClick={() => { setNavOpen(false); onOpenGuide() }}
        >
          <span className="wb-btn-label-lg">3步上手</span>
        </Button>
      </Tooltip>

      <PortalMenu key={user?.id} compact={compact} />

      {user?.can_access_admin && (
        <Tooltip title="组织账号、ERP 认人、Hermes 数据同步哨兵与审计">
          <Button
            size="small"
            type={activePage === 'admin' ? 'primary' : 'text'}
            aria-label="打开后台治理"
            icon={<SettingOutlined />}
            onClick={() => onSelectPage('admin')}
          >
            <span className="wb-btn-label-md">后台治理</span>
          </Button>
        </Tooltip>
      )}

      {devQuickLogin && devUsers.length > 0 && (
        <Select
          size="small"
          loading={switching}
          value={user?.id}
          onChange={handleSwitch}
          style={{ width: 168 }}
          popupMatchSelectWidth={248}
          suffixIcon={<SwapOutlined />}
          showSearch
          filterOption={(input, option) =>
            String(option?.searchLabel || option?.label || '')
              .toLowerCase()
              .includes(input.trim().toLowerCase())
          }
          optionRender={(option) => <span>{option.data.fullLabel}</span>}
          options={devUsers.map((u) => {
            const shortRole = SHORT_ROLE_CN[u.role] || u.role
            const fullRole = ROLE_CN[u.role] || u.role
            return {
              value: u.id,
              label: `${u.display_name} · ${shortRole}`,
              searchLabel: `${u.display_name} ${shortRole} ${fullRole}`,
              fullLabel: `${u.display_name}（${fullRole}${u.direct_report_count > 0 ? ` · ${u.direct_report_count}人` : ''}）`,
            }
          })}
        />
      )}

      <Tooltip title="修改密码">
        <Button size="small" type="text" aria-label="修改密码" icon={<KeyOutlined />} onClick={onChangePassword}>
          <span className="wb-btn-label-lg">修改密码</span>
        </Button>
      </Tooltip>
      <Tooltip title="退出登录">
        <Button size="small" type="text" aria-label="退出登录" icon={<LogoutOutlined />} onClick={() => logout()} />
      </Tooltip>
    </div>
  )

  const freshnessTime = freshness?.warehouse_imported_at || freshness?.latest_sync_at
  const freshnessKind = freshness?.warehouse_imported_at ? '入库' : '上游更新'
  return (
    <Layout hasSider={!compact} style={{ minHeight: '100vh', background: 'var(--wb-canvas)' }}>
      {compact ? (
        <Drawer
          open={navOpen}
          title="工作台导航"
          placement="left"
          width="min(360px, 100vw)"
          onClose={() => setNavOpen(false)}
          styles={{ body: { padding: 0 } }}
          footer={actions}
        >
          {navigation}
        </Drawer>
      ) : navigation}

      <Layout style={{ minWidth: 0, background: 'var(--wb-canvas)' }}>
        <Header className="wb-header">
          {compact && (
            <Button type="text" aria-label="打开导航" aria-expanded={navOpen} icon={<MenuOutlined />} onClick={() => setNavOpen(true)} />
          )}
          <div className="wb-header-left">
            <span className="wb-crumb-domain">{activeDomainLabel}</span>
            <span className="wb-crumb-sep" aria-hidden="true">/</span>
            <span className="wb-header-title">{PAGE_TITLES[activePage] || '经营总览与风险雷达'}</span>

            {user?.data_scope && (
              <Tooltip title={`数据权限范围：${user.data_scope.label}`}>
                <span className="wb-scope-pill">{user.data_scope.label}</span>
              </Tooltip>
            )}

            {!compact && <SupervisorContextBanner />}

            {freshness && (
              <Tooltip
                title={
                  freshness.ready
                    ? `最新业务日 ${freshness.latest_date}，${freshnessKind}时间 ${freshnessTime ? formatBJ(freshnessTime, 'datetime') : '待核实'}（北京时间）`
                    : '今日部分上游数据正在补同步中，稍后自动刷新'
                }
              >
                <span className="wb-freshness">
                  <span
                    className="wb-freshness-dot"
                    style={{ background: freshness.ready ? 'var(--wb-success-fill)' : 'var(--wb-warning-fill)' }}
                  />
                  {freshness.ready ? (
                    <span className="wb-freshness-time wb-num">
                      <span className="wb-freshness-prefix">{freshnessKind} </span>
                      {freshnessTime ? formatBJ(freshnessTime, 'short') : '待核实'}
                    </span>
                  ) : (
                    <span className="wb-freshness-time">同步延迟</span>
                  )}
                </span>
              </Tooltip>
            )}

            {dingtalkDryRun && (devQuickLogin || user?.can_access_admin) && (
              <Tooltip title="试运行防误发保护：提醒仅写入 Hermes 机器人队列，暂不外发真实群或私聊">
                <span className="wb-dryrun-tag">
                  <SafetyCertificateOutlined />
                  <span>
                    试运行<span className="wb-dryrun-detail"> · 不外发</span>
                  </span>
                </span>
              </Tooltip>
            )}
          </div>

          {compact && glossaryButton}
          {compact ? (
            <Button aria-pressed={drawerOpen} icon={<CheckSquareOutlined />} onClick={onToggleDrawer}>
              待办{todoBadgeCount > 0 ? ` (${todoBadgeCount})` : ''}
            </Button>
          ) : actions}
        </Header>

        {user && (
          <DataGlossaryDrawer key={activePage} activePage={activePage} user={user} freshness={freshness}
            open={glossaryOpen} onClose={() => setGlossaryOpen(false)} />
        )}
        <Content className={`wb-main-content${drawerOpen ? ' drawer-docked' : ''}`}>
          {compact && <SupervisorContextBanner />}
          {children}
        </Content>
      </Layout>
    </Layout>
  )
}
