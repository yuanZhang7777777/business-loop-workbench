import { byNumber, byText, byDate } from '../../utils/tableSort'
import { useQueries, useQueryClient, type QueryFilters } from '@tanstack/react-query'
import React, { useEffect, useState } from 'react'
import {
  CloudServerOutlined,
  DeleteOutlined,
  DownloadOutlined,
  EditOutlined,
  KeyOutlined,
  PlusOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  TeamOutlined,
  UserDeleteOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Result,
  Select,
  Skeleton,
  Space,
  Switch,
  Table,
  Tabs,
  Tag,
  message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { apiFetch } from '../../api/client'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { PORTAL_CATEGORIES } from '../../components/PortalMenu'
import { PageHeader } from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import type { AdminSyncHealthResponse } from '../../types/dashboard'
import { formatBJ } from '../../utils/format'
import { NotifAuditTab } from './components/NotifAuditTab'
import {
  CreateUserModal,
  DeactivateUserModal,
  EditUserModal,
  TempPasswordResultModal,
} from './components/OrgUserModals'
import type { OrgUserRecord, TempPasswordInfo } from './components/OrgUserModals'
import { RolloutMetrics } from './components/RolloutMetrics'
import { SyncSentinelTab } from './components/SyncSentinelTab'

const ROLE_CN: Record<string, string> = {
  manager: '事业部经理',
  hr: 'HRBP',
  admin: '系统管理员',
  supervisor: '业务主管',
  operator: '一线运营',
}

const EMP_STATUS_CN: Record<string, { label: string; color: string }> = {
  active: { label: '在职', color: 'green' },
  resigned: { label: '已离职', color: 'red' },
  transferred_out: { label: '已调出', color: 'orange' },
  handover: { label: '交接中', color: 'blue' },
}

const ANOMALY_CN: Record<string, string> = {
  unknown_alias: '未识别销售员',
  resigned_owner: '离职人员挂名',
  unassigned: '无主店铺',
}

const RESOURCES = [
  ['org/tree', '组织账号'], ['erp/anomalies', 'ERP 异常'], ['portal/links', '常用入口'],
  ['settings', '提醒设置'], ['notifications', '消息队列'], ['audit', '审计记录'], ['sync-health', '同步健康'],
] as const

const unassigned = (u: OrgUserRecord) =>
  u.role === 'operator' && u.employment_status === 'active' && u.supervisor_id == null

export const AdminSettingsPage: React.FC<WorkbenchPageProps> = () => {
  const { user } = useAuth()

  const [unassignedOnly, setUnassignedOnly] = useState(false)
  const [orgSearch, setOrgSearch] = useState('')
  const [deactTarget, setDeactTarget] = useState<OrgUserRecord | null>(null)
  const [resetResult, setResetResult] = useState<TempPasswordInfo | null>(null)
  const [createUserOpen, setCreateUserOpen] = useState(false)
  const [editUserTarget, setEditUserTarget] = useState<OrgUserRecord | null>(null)
  const [policyTick, setPolicyTick] = useState(0)

  const [testRawName, setTestRawName] = useState('')
  const [testResult, setTestResult] = useState<any>(null)
  const [resolveTarget, setResolveTarget] = useState<any>(null)
  const [resolveForm] = Form.useForm()

  const [savingLink, setSavingLink] = useState(false)
  const [linkModal, setLinkModal] = useState<any>(null)
  const [linkForm] = Form.useForm()

  const [notifForm] = Form.useForm()

  const [activeTab, setActiveTab] = useState('org')
  const [scanningSnapshots, setScanningSnapshots] = useState(false)

  const queryClient = useQueryClient()
  const resources = useQueries({
    queries: RESOURCES.map(([path]) => ({
      queryKey: ['admin-settings', user?.id, path],
      queryFn: () => apiFetch(`/api/admin/${path}`),
      enabled: Boolean(user?.can_access_admin),
      retry: false,
      staleTime: 0,
    })),
  })
  const [org, erp, portals, settings, queue, audit, health] = resources
  const orgData = org.data ?? {}
  const anomalies: any[] = erp.data?.items ?? []
  const portalLinks: any[] = portals.data?.items ?? []
  const notifPolicy = settings.data?.notification_policy
  const healthData: AdminSyncHealthResponse | undefined = health.data
  const loadAll = () => queryClient.invalidateQueries({ queryKey: ['admin-settings', user?.id] })
  const reloadOrganization = () => {
    const affected: QueryFilters = {
      predicate: ({ queryKey: [area] }) =>
        ['admin-settings', 'tasks', 'dashboard', 'plugins', 'pallet', 'losses', 'automation'].includes(String(area)),
    }
    void queryClient.cancelQueries(affected)
    return queryClient.invalidateQueries(affected)
  }
  const missing = (...parts: typeof resources) => {
    if (parts.every((q) => q.data)) return null
    if (parts.some((q) => q.isPending)) return <Skeleton active />
    return <Alert type="warning" message="部分数据未加载，请重试上方提示的项目。" />
  }

  useEffect(() => {
    if (activeTab === 'notif_audit' && notifPolicy && !notifForm.isFieldsTouched()) {
      notifForm.setFieldsValue(notifPolicy)
    }
  }, [activeTab, notifPolicy, notifForm])

  useEffect(() => {
    if (resolveTarget) resolveForm.setFieldsValue({ assignee_id: undefined, bind_as_alias: resolveTarget.anomaly_type === 'unknown_alias', note: '' })
  }, [resolveTarget, resolveForm])

  useEffect(() => {
    if (linkModal) {
      linkForm.setFieldsValue(
        linkModal.id ? linkModal : { category: 'company_system', name: '', url: '', description: '', badge: '', sort_order: 100, is_active: true },
      )
    }
  }, [linkModal, linkForm])

  if (!user?.can_access_admin) {
    return (
      <Result
        status="403"
        title="仅管理层（事业部经理 / HRBP / 系统管理员）可访问管理设置"
        subTitle="当前身份无权修改组织账号、异常店铺认领、常用入口或查看底层数据同步监控。"
      />
    )
  }

  const handleSupervisorChange = async (userId: number, supervisorId: number | null) => {
    try {
      const res = await apiFetch(`/api/admin/org/users/${userId}/supervisor`, {
        method: 'PATCH',
        body: { supervisor_id: supervisorId },
      })
      message.success(`直属主管已更新${res.migrated_tasks ? `（同步迁移 ${res.migrated_tasks} 件在途待办）` : ''}`)
      void reloadOrganization()
    } catch (e: any) {
      message.error(e.message || '更新失败')
    }
  }

  const handleResetPassword = async (record: any) => {
    try {
      const res = await apiFetch(`/api/admin/org/users/${record.id}/reset-password`, { method: 'POST' })
      setResetResult({ login_name: res.login_name, display_name: res.display_name, temp_password: res.temp_password })
      loadAll()
    } catch (e: any) {
      message.error(e.message || '重置密码失败')
    }
  }

  const handleExportAccounts = async () => {
    const resp = await fetch('/api/admin/org/accounts-export', {
      credentials: 'include',
    })
    if (!resp.ok) {
      message.error('导出账号核对表失败')
      return
    }
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'workbench_accounts_checklist.csv'
    a.click()
    URL.revokeObjectURL(url)
  }

  const handleTestErp = async () => {
    if (!testRawName.trim()) return
    const res = await apiFetch('/api/admin/erp/test-match', { method: 'POST', body: { raw_name: testRawName } })
    setTestResult(res)
  }

  const handleResolveAnomaly = async () => {
    if (!resolveTarget) return
    const vals = await resolveForm.validateFields()
    try {
      await apiFetch(`/api/admin/erp/anomalies/${resolveTarget.id}/resolve`, { method: 'POST', body: vals })
      message.success('异常店铺认领已生效')
      setResolveTarget(null)
      loadAll()
    } catch (e: any) {
      message.error(e.message || '保存失败')
    }
  }

  const refreshLinks = () => {
    void queryClient.invalidateQueries({ queryKey: ['portal-links'] })
    void queryClient.invalidateQueries({ queryKey: ['admin-settings', user?.id, 'portal/links'] })
    void queryClient.invalidateQueries({ queryKey: ['admin-settings', user?.id, 'audit'] })
  }

  const handleSaveLink = async () => {
    if (savingLink) return
    const vals = await linkForm.validateFields()
    setSavingLink(true)
    try {
      if (linkModal?.id) {
        await apiFetch(`/api/admin/portal/links/${linkModal.id}`, { method: 'PATCH', body: vals })
        message.success('入口已更新')
      } else {
        await apiFetch('/api/admin/portal/links', { method: 'POST', body: vals })
        message.success('入口已新增')
      }
      setLinkModal(null)
      refreshLinks()
    } catch (e: any) {
      message.error(e.message || '保存失败')
    } finally {
      setSavingLink(false)
    }
  }

  const handleDeleteLink = async (id: number) => {
    try {
      await apiFetch(`/api/admin/portal/links/${id}`, { method: 'DELETE' })
      message.success('入口已删除')
      refreshLinks()
    } catch (e: any) {
      message.error(e.message || '删除失败')
    }
  }

  const handleSaveNotif = async () => {
    const vals = await notifForm.validateFields()
    await apiFetch('/api/admin/settings/notifications', { method: 'PUT', body: vals })
    message.success('Hermes 机器人提醒策略已更新')
    setPolicyTick((t) => t + 1)
    loadAll()
  }

  const handleRefreshSnapshots = async () => {
    setScanningSnapshots(true)
    try {
      const res = await apiFetch<{ ok: boolean; results?: { key: string; status: string; message?: string }[] }>(
        '/api/admin/real-snapshots/refresh',
        { method: 'POST' },
      )
      const list = res.results || []
      const okCnt = list.filter((r) => r.status === 'fresh').length
      const summaryTxt = list.length
        ? `重扫完成：${okCnt}/${list.length} 个实盘源处于新鲜状态`
        : '已触发实盘自动化快照重扫'
      if (okCnt === list.length && list.length > 0) message.success(summaryTxt)
      else message.info(summaryTxt)
      await loadAll()
    } catch (e: any) {
      message.error(e.message || '重扫实盘快照失败')
    } finally {
      setScanningSnapshots(false)
    }
  }

  const filteredUsers = (orgData.users || []).filter((u: any) => {
    if (unassignedOnly && !unassigned(u)) return false
    const kw = orgSearch.trim().toLowerCase()
    if (!kw) return true
    return u.display_name.toLowerCase().includes(kw) || (u.department_name || '').toLowerCase().includes(kw)
  })

  const orgCols: ColumnsType<any> = [
    {
      title: '姓名 / 登录账号',
      sorter: byText(r => r.display_name),
      width: 160,
      render: (_, r) => (
        <div>
          <strong>{r.display_name}</strong>
          {unassigned(r) && (
            <div style={{ fontSize: 12, color: 'var(--wb-warning-fg)' }}>
              {r.shipment_hint ? `F01 · ${r.shipment_hint.shop_count} 店 · 最近 ${r.shipment_hint.last_date}` : '暂无同名 F01 发货'}
            </div>
          )}
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
            账号：{r.login_name} · {r.position_title}
          </div>
        </div>
      ),
    },
    { title: '部门', sorter: byText(r => r.department_name), dataIndex: 'department_name', width: 150 },
    {
      title: '系统角色',
      sorter: byText(r => r.role),
      width: 98,
      render: (_, r) => (
        <Tag color={r.role === 'manager' || r.is_admin || r.is_hr ? 'blue' : r.role === 'supervisor' ? 'cyan' : 'default'}>
          {ROLE_CN[r.role] || r.role}
        </Tag>
      ),
    },
    {
      title: '直属主管（调整自动迁移待办）',
      sorter: byText(r => r.supervisor_name),
      width: 186,
      render: (_, r) =>
        r.role === 'operator' || r.role === 'supervisor' ? (
          <Select
            size="small"
            allowClear
            placeholder="未指定主管"
            style={{ width: 152 }}
            popupMatchSelectWidth={240}
            value={r.supervisor_id || undefined}
            onChange={(val) => handleSupervisorChange(r.id, val ?? null)}
            optionRender={(opt) => <span>{opt.data.fullLabel}</span>}
            options={(orgData.assignable_supervisors || [])
              .filter((s: any) => s.id !== r.id)
              .map((s: any) => ({
                value: s.id,
                label: s.display_name,
                fullLabel: `${s.display_name}（${s.department_name || ROLE_CN[s.role] || s.role}）`,
              }))}
          />
        ) : (
          <span style={{ color: 'var(--wb-text-3)' }}>管理层（全事业部）</span>
        ),
    },
    {
      title: '账号与登录状态',
      sorter: byDate(r => r.last_login_at),
      width: 144,
      render: (_, r) => {
        const m = EMP_STATUS_CN[r.employment_status] || { label: r.employment_status, color: 'default' }
        return (
          <div>
            <Space size={4}>
              <Tag color={m.color} style={{ margin: 0 }}>{m.label}</Tag>
            </Space>
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)', marginTop: 2 }}>
              {r.last_login_at ? `最近 ${formatBJ(r.last_login_at, 'short')}` : '尚未登录'}
            </div>
          </div>
        )
      },
    },
    {
      title: '账号操作',
      width: 240,
      render: (_, r) => {
        if (r.employment_status !== 'active') return '—'
        const adminProtected = r.role === 'admin' && user.role !== 'admin'
        return (
          <Space size={4} style={{ whiteSpace: 'nowrap' }}>
            <Button
              size="small"
              type="link"
              icon={<EditOutlined />}
              style={{ padding: '0 4px' }}
              disabled={adminProtected}
              onClick={() => setEditUserTarget(r)}
            >
              编辑
            </Button>
            <Popconfirm
              title={`重置「${r.display_name}」的密码？将生成一次性随机临时密码、解除登录锁定并吊销旧会话。`}
              disabled={adminProtected}
              onConfirm={() => handleResetPassword(r)}
            >
              <Button size="small" type="link" icon={<KeyOutlined />} style={{ padding: '0 4px' }} disabled={adminProtected}>
                重置密码
              </Button>
            </Popconfirm>
            {r.id !== user.id && !adminProtected && (
              <Button
                size="small"
                danger
                type="text"
                icon={<UserDeleteOutlined />}
                onClick={() => setDeactTarget(r)}
              >
                离职交接
              </Button>
            )}
          </Space>
        )
      },
    },
  ]

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <PageHeader
        title="后台与数据治理"
        subtitle="组织账号、ERP 认人、常用入口、Hermes 机器人队列与数据同步哨兵"
      />

      {resources.map((q, index) => q.isError && (
        <Alert
          key={RESOURCES[index][0]} type="error" showIcon
          message={`${RESOURCES[index][1]}加载失败${q.data ? '，保留上次结果' : ''}`}
          description={q.error.message}
          action={<Button size="small" loading={q.isFetching} onClick={() => q.refetch()}>重试</Button>}
        />
      ))}
      <div className="wb-section-card">
        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          items={[
            {
              key: 'org',
              label: (
                <span>
                  <TeamOutlined /> 组织账号与推行进度（{orgData.summary?.active_user_count ?? '—'} 人）
                </span>
              ),
              children: (
                <Space direction="vertical" size={12} style={{ width: '100%' }}>
                  <RolloutMetrics userId={user.id} supervisors={orgData.assignable_supervisors ?? []} />
                  {missing(org) ?? (
                    <Space direction="vertical" size={12} style={{ width: '100%' }}>
                      <Alert
                        type="info" showIcon style={{ fontSize: 12 }}
                        message="临时密码请单独交给本人，登录后可在右上角修改。忘记密码或账号锁定时，可用「重置密码」生成随机临时密码。"
                      />
                      <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                        <Space size={8} wrap>
                          <Tag color="blue">部门数：{orgData.summary?.department_count || 0}</Tag>
                          <Tag color="green">在职账号：{orgData.summary?.active_user_count || 0}</Tag>
                          <Checkbox checked={unassignedOnly} onChange={(e) => setUnassignedOnly(e.target.checked)}>
                            仅看未指定主管的运营（{orgData.summary?.unassigned_operator_count} 人，其中 {orgData.users?.filter((u: any) => unassigned(u) && u.shipment_hint).length} 人有同名 F01 发货）
                          </Checkbox>
                        </Space>
                        <Space size={8} wrap>
                          <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setCreateUserOpen(true)}>
                            新增员工
                          </Button>
                          <Button size="small" icon={<DownloadOutlined />} onClick={handleExportAccounts}>
                            导出账号与店铺核对表
                          </Button>
                          <Input
                            size="small"
                            allowClear
                            prefix={<SearchOutlined />}
                            placeholder="搜索姓名 / 部门"
                            style={{ width: 210 }}
                            value={orgSearch}
                            onChange={(e) => setOrgSearch(e.target.value)}
                          />
                        </Space>
                      </div>
                      <Table
                        className="wb-data-table"
                        size="small"
                        rowKey="id"
                        dataSource={filteredUsers}
                        columns={orgCols}
                        pagination={{ pageSize: 15, showSizeChanger: false }}
                        scroll={{ x: 'max-content' }}
                      />
                    </Space>
                  )}
                </Space>
              ),
            },
            {
              key: 'erp',
              label: `ERP 认人与异常店铺 (${erp.data ? anomalies.filter((a) => a.status === 'open').length : '—'} 待处理)`,
              children: missing(erp) ?? (
                <Space direction="vertical" size={14} style={{ width: '100%' }}>
                  <Card size="small" title="ERP 销售员自动认人测试（仅匹配在职同事，严防离职派单与重名误撞）">
                    <Space.Compact style={{ width: 460, maxWidth: '100%' }}>
                      <Input
                        placeholder="输入 ERP 原始销售员（如：张三-TH1、李四(海外仓)）"
                        value={testRawName}
                        onChange={(e) => setTestRawName(e.target.value)}
                        onPressEnter={handleTestErp}
                      />
                      <Button type="primary" onClick={handleTestErp}>
                        测试认人
                      </Button>
                    </Space.Compact>
                    {testResult && (
                      <div style={{ marginTop: 10, fontSize: 12 }}>
                        清洗后姓名：<code>{testResult.normalized_name || '(空)'}</code> · 匹配结果：
                        <Tag color={testResult.matched ? 'green' : 'red'} style={{ marginLeft: 4 }}>
                          {testResult.matched ? '已匹配在职同事' : testResult.match_rule === 'departed' ? '命中已离职员工（已拦截）' : '未匹配'}
                        </Tag>
                        {testResult.user && (
                          <span>
                            → 对应同事：<strong>{testResult.user.display_name}</strong>（{ROLE_CN[testResult.user.role] || testResult.user.role}）
                          </span>
                        )}
                      </div>
                    )}
                  </Card>

                  <Table
                    className="wb-data-table"
                    size="small"
                    rowKey="id"
                    dataSource={anomalies}
                    pagination={false}
                    scroll={{ x: 'max-content' }}
                    columns={[
                      { title: '异常店铺', sorter: byText(r => r.shop_name), dataIndex: 'shop_name', width: 200 },
                      { title: '平台 / 站点', sorter: byText(r => r.platform), width: 110, render: (_, r) => `${r.platform} · ${r.country}` },
                      { title: 'ERP 原始销售员', sorter: byText(r => r.erp_salesperson), dataIndex: 'erp_salesperson', width: 160 },
                      { title: '异常原因', sorter: byText(r => r.anomaly_type), dataIndex: 'anomaly_type', width: 130, render: (v) => <Tag color="orange">{ANOMALY_CN[v] || v}</Tag> },
                      { title: '在售 SKU', sorter: byNumber(r => r.active_sku_count), dataIndex: 'active_sku_count', width: 85, align: 'right', render: (v) => <span className="wb-num-right">{v}</span> },
                      {
                        title: '状态 / 接手人',
                        sorter: byText(r => r.status),
                        width: 140,
                        render: (_, r) => (r.status === 'open' ? <Tag color="red">待认领</Tag> : <Tag color="green">{r.temp_assignee_name}</Tag>),
                      },
                      { title: '说明', sorter: byText(r => r.note), dataIndex: 'note' },
                      {
                        title: '操作',
                        width: 105,
                        render: (_, r) => (
                          <Button size="small" type="primary" ghost onClick={() => setResolveTarget(r)}>
                            指派认领
                          </Button>
                        ),
                      },
                    ]}
                  />
                </Space>
              ),
            },
            {
              key: 'portal',
              label: `常用入口配置 (${portals.data ? portalLinks.length : '—'})`,
              children: missing(portals) ?? (
                <Space direction="vertical" size={12} style={{ width: '100%' }}>
                  <Alert type="info" showIcon message="这里维护顶栏「常用入口」。仅添加团队确认过的固定网址，请勿粘贴含登录凭证的链接。" />
                  <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                    <Button size="small" type="primary" icon={<PlusOutlined />} onClick={() => setLinkModal({})}>
                      新增入口
                    </Button>
                  </div>
                  <Table
                    className="wb-data-table"
                    size="small"
                    rowKey="id"
                    dataSource={portalLinks}
                    pagination={false}
                    scroll={{ x: 860 }}
                    columns={[
                      { title: '分类', dataIndex: 'category', width: 135, render: (v) => PORTAL_CATEGORIES[v] || v },
                      { title: '名称', dataIndex: 'name', width: 200, render: (v) => <strong>{v}</strong> },
                      { title: '链接地址', dataIndex: 'url', render: (u) => <a style={{ overflowWrap: 'anywhere' }} href={u} target="_blank" rel="noopener noreferrer">{u}</a> },
                      { title: '状态', dataIndex: 'is_active', width: 80, render: (v) => <Tag color={v ? 'green' : 'default'}>{v ? '启用' : '隐藏'}</Tag> },
                      {
                        title: '操作',
                        width: 120,
                        render: (_, r) => (
                          <Space>
                            <Button size="small" aria-label="编辑入口" icon={<EditOutlined />} onClick={() => setLinkModal(r)} />
                            <Popconfirm title="确认删除此入口？" onConfirm={() => handleDeleteLink(r.id)}>
                              <Button size="small" danger aria-label="删除入口" icon={<DeleteOutlined />} />
                            </Popconfirm>
                          </Space>
                        ),
                      },
                    ]}
                  />
                </Space>
              ),
            },
            {
              key: 'notif_audit',
              label: <span><SafetyCertificateOutlined /> Hermes 机器人队列与审计</span>,
              children: (
                <NotifAuditTab
                  notifForm={notifForm}
                  policyReady={Boolean(notifPolicy)}
                  notifications={queue.data?.items}
                  audits={audit.data?.items}
                  onSaveNotif={handleSaveNotif}
                  orgUsers={orgData.users}
                  policyTick={policyTick}
                  onReloadAdmin={loadAll}
                />
              ),
            },
            {
              key: 'sync_monitor',
              label: <span><CloudServerOutlined /> 数据同步哨兵</span>,
              children: (
                <SyncSentinelTab
                  healthData={healthData}
                  loading={health.isFetching}
                  scanningSnapshots={scanningSnapshots}
                  onRefreshSnapshots={handleRefreshSnapshots}
                  onReloadHealth={async () => { await health.refetch() }}
                  onGoErpTab={() => setActiveTab('erp')}
                />
              ),
            },
          ]}
        />
      </div>

      <CreateUserModal
        open={createUserOpen}
        currentUser={user}
        departments={orgData.departments || []}
        assignableSupervisors={orgData.assignable_supervisors || []}
        onClose={() => setCreateUserOpen(false)}
        onSuccess={reloadOrganization}
      />

      <EditUserModal
        target={editUserTarget}
        currentUser={user}
        departments={orgData.departments || []}
        assignableSupervisors={orgData.assignable_supervisors || []}
        onClose={() => setEditUserTarget(null)}
        onSuccess={reloadOrganization}
      />

      <TempPasswordResultModal result={resetResult} onClose={() => setResetResult(null)} />

      <DeactivateUserModal
        target={deactTarget}
        users={orgData.users || []}
        onClose={() => setDeactTarget(null)}
        onSuccess={reloadOrganization}
      />

      <Modal title={`认领异常店铺：${resolveTarget?.shop_name}`} open={Boolean(resolveTarget)} onCancel={() => setResolveTarget(null)} onOk={handleResolveAnomaly}>
        <Form form={resolveForm} layout="vertical" style={{ marginTop: 10 }}>
          <Form.Item name="assignee_id" label="指派在职接手人" rules={[{ required: true }]}>
            <Select
              showSearch
              optionFilterProp="label"
              options={(orgData.users || [])
                .filter((u: any) => u.employment_status === 'active')
                .map((u: any) => ({ value: u.id, label: `${u.display_name}（${u.department_name}）` }))}
            />
          </Form.Item>
          <Form.Item name="bind_as_alias" valuePropName="checked">
            <Checkbox>同时将「{resolveTarget?.erp_salesperson}」绑定为该员工的 ERP 别名</Checkbox>
          </Form.Item>
          <Form.Item name="note" label="处理备注">
            <Input />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title={linkModal?.id ? '编辑常用入口' : '新增入口'} open={Boolean(linkModal)} onCancel={() => setLinkModal(null)} onOk={handleSaveLink} confirmLoading={savingLink}>
        <Form form={linkForm} layout="vertical" style={{ marginTop: 10 }}>
          <Form.Item name="category" label="分类" rules={[{ required: true }]}>
            <Select options={Object.entries(PORTAL_CATEGORIES).map(([value, label]) => ({ value, label }))} />
          </Form.Item>
          <Form.Item name="name" label="入口名称" rules={[{ required: true }]}><Input /></Form.Item>
          <Form.Item name="url" label="完整 URL（须为真实可访问地址）" rules={[{ required: true }]}><Input placeholder="https://..." /></Form.Item>
          <Form.Item name="description" label="一句话说明"><Input /></Form.Item>
          <Space>
            <Form.Item name="badge" label="标签"><Input style={{ width: 120 }} /></Form.Item>
            <Form.Item name="sort_order" label="排序"><InputNumber min={1} max={999} /></Form.Item>
            <Form.Item name="is_active" label="启用" valuePropName="checked"><Switch /></Form.Item>
          </Space>
        </Form>
      </Modal>
    </Space>
  )
}

export default AdminSettingsPage
