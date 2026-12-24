import React, { useEffect, useMemo, useRef, useState } from 'react'
import { CopyOutlined, DownloadOutlined, KeyOutlined, SearchOutlined } from '@ant-design/icons'
import { Alert, Button, Checkbox, Form, Input, Modal, Radio, Select, Space, Table, Tag, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { apiFetch } from '../../../api/client'
import type { AuthUser } from '../../../context/AuthContext'
import type { BatchResetPasswordItem } from '../../../types/dashboard'
import { formatBJ } from '../../../utils/format'

export interface OrgDepartmentOption {
  id: number
  name: string
  dept_path?: string
}

export interface OrgSupervisorOption {
  id: number
  display_name: string
  role: string
  department_name?: string
}

export interface OrgUserRecord {
  id: number
  login_name: string
  display_name: string
  role: string
  position_title?: string
  department_id?: number | null
  department_name?: string
  supervisor_id?: number | null
  supervisor_name?: string
  employment_status: string
  requires_management_handover?: boolean
  must_change_password?: boolean
  last_login_at?: string | null
  is_admin?: boolean
  is_hr?: boolean
  aliases?: string[]
  dingtalk_userid?: string
  note?: string
}

export interface TempPasswordInfo {
  title?: string
  login_name: string
  display_name: string
  temp_password: string
}

const ROLE_CN: Record<string, string> = {
  manager: '事业部经理',
  hr: 'HRBP',
  admin: '系统管理员',
  supervisor: '业务主管',
  operator: '一线运营',
}

const EMP_STATUS_CN: Record<string, string> = {
  active: '在职',
  resigned: '已离职',
  transferred_out: '已调出',
  handover: '交接中',
}

const ALL_ROLES = [
  { value: 'operator', label: '一线运营 (operator)' },
  { value: 'supervisor', label: '业务主管 (supervisor)' },
  { value: 'hr', label: 'HRBP (hr)' },
  { value: 'manager', label: '事业部经理 (manager)' },
  { value: 'admin', label: '系统管理员 (admin)' },
]

type InitialPasswordMode = 'pinyin_initial' | 'random'

const PASSWORD_MODE_OPTIONS: { value: InitialPasswordMode; label: string }[] = [
  { value: 'pinyin_initial', label: '既有初始化规则' },
  { value: 'random', label: '10 位强随机临时密码' },
]

function parseAliases(raw?: string): string[] {
  if (!raw) return []
  const seen = new Set<string>()
  const out: string[] = []
  for (const part of raw.split(/[,，\n]+/)) {
    const clean = part.trim()
    if (clean && !seen.has(clean)) {
      seen.add(clean)
      out.push(clean)
    }
  }
  return out
}

function copyAccountPassword(loginName: string, tempPassword: string, okText = '已复制账号与临时密码，请私发给同事') {
  const txt = `工作台登录账号：${loginName}\n一次性临时密码：${tempPassword}\n登录后可在右上角修改个人密码。`
  if (!navigator.clipboard?.writeText) {
    message.warning('当前浏览器不支持一键复制，请手动选中复制')
    return
  }
  navigator.clipboard
    .writeText(txt)
    .then(() => message.success(okText))
    .catch(() => message.warning('剪贴板写入受限，请手动复制'))
}

function escapeCsvCell(val: string | number | null | undefined): string {
  let str = String(val ?? '')
  // N4: 防止 Excel / WPS CSV 公式注入（= + - @ 制表符/回车开头前置单引号）
  if (/^[=+\-@\t\r]/.test(str)) {
    str = `'${str}`
  }
  return /[",\r\n]/.test(str) ? `"${str.replace(/"/g, '""')}"` : str
}

function downloadBatchPasswordsCsv(items: BatchResetPasswordItem[]) {
  const header = ['姓名', '登录账号', '系统角色', '部门', '一次性临时密码', '首次登录提醒']
  const rows = items.map((it) => [
    it.display_name,
    it.login_name,
    ROLE_CN[it.role] || it.role,
    it.department_name || '',
    it.temp_password,
    '登录后可在右上角修改个人密码',
  ])
  const csvBody = [header, ...rows].map((row) => row.map(escapeCsvCell).join(',')).join('\r\n')
  const blob = new Blob(['\uFEFF' + csvBody], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const d = new Date()
  const p = (n: number) => String(n).padStart(2, '0')
  const a = document.createElement('a')
  a.href = url
  a.download = `workbench_d0_temp_passwords_${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}_${p(d.getHours())}${p(d.getMinutes())}.csv`
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const TempPasswordCard: React.FC<{ info: TempPasswordInfo; alertText: string }> = ({ info, alertText }) => (
  <Space direction="vertical" size={10} style={{ width: '100%', marginTop: 8 }}>
    <Alert type="warning" showIcon message={alertText} />
    <div style={{ padding: 12, background: 'var(--wb-surface-subtle)', borderRadius: 'var(--wb-radius)', border: '1px solid var(--wb-border)' }}>
      <div>员工姓名：<strong>{info.display_name}</strong></div>
      <div style={{ marginTop: 4 }}>登录账号：<code>{info.login_name}</code></div>
      <div style={{ marginTop: 4 }}>
        一次性临时密码：
        <code style={{ fontSize: 15, fontWeight: 700, color: 'var(--wb-primary)' }}>{info.temp_password}</code>
      </div>
    </div>
  </Space>
)

interface UserProfileFormFieldsProps {
  mode: 'create' | 'edit'
  isSysAdmin: boolean
  roleDisabled?: boolean
  roleExtra?: string
  departments: OrgDepartmentOption[]
  assignableSupervisors: OrgSupervisorOption[]
  excludeSupervisorId?: number
}

const UserProfileFormFields: React.FC<UserProfileFormFieldsProps> = ({
  mode,
  isSysAdmin,
  roleDisabled = false,
  roleExtra,
  departments,
  assignableSupervisors,
  excludeSupervisorId,
}) => {
  const roleOptions = ALL_ROLES.map((r) => ({
    value: r.value,
    label: !isSysAdmin && r.value === 'admin' ? '系统管理员（仅系统管理员可分配）' : r.label,
    disabled: !isSysAdmin && r.value === 'admin',
  }))
  const deptOptions = departments.map((d) => ({
    value: d.id,
    label: d.dept_path && d.dept_path !== d.name ? `${d.name}（${d.dept_path}）` : d.name,
  }))
  const supOptions = assignableSupervisors
    .filter((s) => s.id !== excludeSupervisorId)
    .map((s) => ({ value: s.id, label: `${s.display_name}（${s.department_name || ROLE_CN[s.role] || s.role}）` }))

  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: '0 12px' }}>
        {mode === 'create' ? (
          <>
            <Form.Item name="display_name" label="员工姓名" rules={[{ required: true, whitespace: true, message: '请输入员工姓名' }]}>
              <Input maxLength={60} placeholder="如：林青" />
            </Form.Item>
            <Form.Item name="login_name" label="登录账号（可留空，默认同姓名）">
              <Input maxLength={60} placeholder="留空则默认使用员工姓名" />
            </Form.Item>
          </>
        ) : null}
        <Form.Item name="role" label="系统角色" rules={[{ required: true, message: '请选择系统角色' }]} extra={roleExtra}>
          <Select disabled={roleDisabled} options={roleOptions} />
        </Form.Item>
        <Form.Item name="position_title" label="职位">
          <Input maxLength={80} placeholder="如：泰国站运营" />
        </Form.Item>
        <Form.Item name="department_id" label="所属部门">
          <Select allowClear showSearch optionFilterProp="label" placeholder="选择所属部门" options={deptOptions} />
        </Form.Item>
        <Form.Item name="supervisor_id" label={mode === 'edit' ? '直属主管（变更自动迁移待办）' : '直属主管'}>
          <Select allowClear showSearch optionFilterProp="label" placeholder="运营/主管选择直属主管，管理层留空" options={supOptions} />
        </Form.Item>
        {mode === 'edit' && (
          <Form.Item name="dingtalk_userid" label="钉钉 UserID">
            <Input maxLength={80} placeholder="企业钉钉通讯录 UserID" />
          </Form.Item>
        )}
      </div>
      {mode === 'create' && (
        <Form.Item name="dingtalk_userid" label="钉钉 UserID（可选，用于机器人私聊提醒）">
          <Input maxLength={80} placeholder="填写企业钉钉通讯录 UserID" />
        </Form.Item>
      )}
      <Form.Item name="aliases_text" label="ERP 销售员别名（多个用逗号分隔）">
        <Input maxLength={240} placeholder="如：林青-TH1, 林青(海外仓)" />
      </Form.Item>
      <Form.Item name="note" label="备注" style={{ marginBottom: 0 }}>
        <Input maxLength={240} placeholder="业务分工或入职说明（可选）" />
      </Form.Item>
    </>
  )
}

/* ==================== 1. 新建员工弹窗 ==================== */

export interface CreateUserModalProps {
  open: boolean
  currentUser: AuthUser
  departments: OrgDepartmentOption[]
  assignableSupervisors: OrgSupervisorOption[]
  onClose: () => void
  onSuccess: () => void
}

export const CreateUserModal: React.FC<CreateUserModalProps> = ({
  open,
  currentUser,
  departments,
  assignableSupervisors,
  onClose,
  onSuccess,
}) => {
  const [form] = Form.useForm()
  const [submitting, setSubmitting] = useState(false)
  const [createdInfo, setCreatedInfo] = useState<TempPasswordInfo | null>(null)
  const isSysAdmin = currentUser.role === 'admin'

  useEffect(() => {
    if (open) {
      setCreatedInfo(null)
      form.resetFields()
      form.setFieldsValue({ role: 'operator', password_mode: 'pinyin_initial' })
    }
  }, [open, form])

  const handleCreate = async () => {
    const vals = await form.validateFields()
    const payload: Record<string, unknown> = {
      display_name: String(vals.display_name || '').trim(),
      role: vals.role,
      password_mode: (vals.password_mode as InitialPasswordMode) || 'pinyin_initial',
    }
    const loginTrim = String(vals.login_name || '').trim()
    if (loginTrim) payload.login_name = loginTrim
    if (vals.department_id != null) payload.department_id = vals.department_id
    if (vals.supervisor_id != null) payload.supervisor_id = vals.supervisor_id
    const posTrim = String(vals.position_title || '').trim()
    if (posTrim) payload.position_title = posTrim
    const dtTrim = String(vals.dingtalk_userid || '').trim()
    if (dtTrim) payload.dingtalk_userid = dtTrim
    const aliases = parseAliases(vals.aliases_text)
    if (aliases.length > 0) payload.aliases = aliases
    const noteTrim = String(vals.note || '').trim()
    if (noteTrim) payload.note = noteTrim

    setSubmitting(true)
    try {
      const res = await apiFetch<{ ok: boolean; user?: { login_name?: string; display_name?: string }; temp_password: string }>(
        '/api/admin/org/users',
        { method: 'POST', body: payload },
      )
      setCreatedInfo({
        login_name: res.user?.login_name || loginTrim || String(vals.display_name).trim(),
        display_name: res.user?.display_name || String(vals.display_name).trim(),
        temp_password: res.temp_password,
      })
      message.success('员工账号已创建，请立即复制一次性临时密码')
      onSuccess()
    } catch (e: any) {
      message.error(e?.message || '新建员工账号失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={createdInfo ? '员工账号已创建 · 一次性临时密码' : '新增在职员工账号'}
      open={open}
      width={620}
      onCancel={onClose}
      footer={
        createdInfo ? (
          <Space>
            <Button type="primary" icon={<CopyOutlined />} onClick={() => copyAccountPassword(createdInfo.login_name, createdInfo.temp_password)}>
              复制账号与临时密码
            </Button>
            <Button
              onClick={() => {
                setCreatedInfo(null)
                form.resetFields()
                form.setFieldsValue({ role: 'operator', password_mode: 'pinyin_initial' })
              }}
            >
              继续新增下一位
            </Button>
            <Button onClick={onClose}>完成关闭</Button>
          </Space>
        ) : (
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button type="primary" loading={submitting} onClick={handleCreate}>确认创建</Button>
          </Space>
        )
      }
    >
      {createdInfo ? (
        <TempPasswordCard
          info={createdInfo}
          alertText="一次性临时密码仅本次展示，请立即复制私发给同事；对方登录后可在右上角修改个人密码。"
        />
      ) : (
        <Form form={form} layout="vertical" style={{ marginTop: 10 }}>
          <UserProfileFormFields
            mode="create"
            isSysAdmin={isSysAdmin}
            roleExtra={!isSysAdmin ? '非系统管理员不可创建系统管理员账号' : undefined}
            departments={departments}
            assignableSupervisors={assignableSupervisors}
          />
          <Form.Item name="password_mode" label="初始密码规则" style={{ marginTop: 12, marginBottom: 0 }}>
            <Radio.Group options={PASSWORD_MODE_OPTIONS} style={{ display: 'flex', flexDirection: 'column', gap: 4 }} />
          </Form.Item>
        </Form>
      )}
    </Modal>
  )
}

/* ==================== 2. 编辑员工弹窗 ==================== */

export interface EditUserModalProps {
  target: OrgUserRecord | null
  currentUser: AuthUser
  departments: OrgDepartmentOption[]
  assignableSupervisors: OrgSupervisorOption[]
  onClose: () => void
  onSuccess: () => void
}

export const EditUserModal: React.FC<EditUserModalProps> = ({
  target,
  currentUser,
  departments,
  assignableSupervisors,
  onClose,
  onSuccess,
}) => {
  const [form] = Form.useForm()
  const [submitting, setSubmitting] = useState(false)

  const isSysAdmin = currentUser.role === 'admin'
  const isSelf = Boolean(target && target.id === currentUser.id)
  const isTargetAdminLocked = Boolean(target && !isSysAdmin && target.role === 'admin')
  const roleDisabled = isSelf || isTargetAdminLocked
  const roleExtra = isSelf
    ? '禁止修改自身角色（防锁死管理权限）'
    : isTargetAdminLocked
      ? '仅系统管理员可撤销系统管理员角色'
      : !isSysAdmin
        ? '非系统管理员不可赋予或撤销系统管理员角色'
        : undefined

  useEffect(() => {
    if (target) {
      form.setFieldsValue({
        role: target.role,
        department_id: target.department_id ?? undefined,
        supervisor_id: target.supervisor_id ?? undefined,
        position_title: target.position_title || '',
        dingtalk_userid: target.dingtalk_userid || '',
        aliases_text: Array.isArray(target.aliases) ? target.aliases.join(', ') : '',
        note: target.note || '',
      })
    }
  }, [target, form])

  const handleSave = async () => {
    if (!target || isTargetAdminLocked) return
    const vals = await form.validateFields()
    const payload: Record<string, unknown> = {
      department_id: vals.department_id ?? null,
      supervisor_id: vals.supervisor_id ?? null,
      position_title: String(vals.position_title || '').trim(),
      dingtalk_userid: String(vals.dingtalk_userid || '').trim(),
      note: String(vals.note || '').trim(),
    }
    const origAliases = Array.isArray(target.aliases) ? target.aliases : []
    const nextAliases = parseAliases(vals.aliases_text)
    if (origAliases.join('\u0000') !== nextAliases.join('\u0000')) {
      payload.aliases = nextAliases
    }
    if (!roleDisabled && vals.role) payload.role = vals.role

    setSubmitting(true)
    try {
      const res = await apiFetch<{ ok?: boolean; migrated_tasks?: number }>(`/api/admin/org/users/${target.id}`, {
        method: 'PATCH',
        body: payload,
      })
      const mig = res?.migrated_tasks ? `（同步迁移 ${res.migrated_tasks} 件在途待办）` : ''
      message.success(`员工「${target.display_name}」资料已更新${mig}`)
      onClose()
      onSuccess()
    } catch (e: any) {
      message.error(e?.message || '更新员工资料失败')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Modal
      title={target ? `编辑员工资料：${target.display_name}` : '编辑员工资料'}
      open={Boolean(target)}
      width={620}
      onCancel={onClose}
      onOk={handleSave}
      okText="保存修改"
      okButtonProps={{ disabled: isTargetAdminLocked }}
      confirmLoading={submitting}
    >
      {target && (
        <Space direction="vertical" size={10} style={{ width: '100%', marginTop: 8 }}>
          {isTargetAdminLocked && (
            <Alert type="warning" showIcon message="仅系统管理员可编辑系统管理员账号" />
          )}
          <div style={{ padding: '8px 12px', background: 'var(--wb-surface-subtle)', border: '1px solid var(--wb-border)', borderRadius: 'var(--wb-radius)', fontSize: 12, color: 'var(--wb-text-2)', display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
            <span>员工姓名：<strong style={{ color: 'var(--wb-text)' }}>{target.display_name}</strong>（只读，保护 ERP 归属）</span>
            <span>登录账号：<strong style={{ color: 'var(--wb-text)' }}>{target.login_name}</strong></span>
            <span>在职状态：<strong style={{ color: 'var(--wb-text)' }}>{EMP_STATUS_CN[target.employment_status] || target.employment_status}</strong></span>
          </div>
          <Form form={form} layout="vertical">
            <UserProfileFormFields
              mode="edit"
              isSysAdmin={isSysAdmin}
              roleDisabled={roleDisabled}
              roleExtra={roleExtra}
              departments={departments}
              assignableSupervisors={assignableSupervisors}
              excludeSupervisorId={target.id}
            />
          </Form>
        </Space>
      )}
    </Modal>
  )
}

/* ==================== 3. D0 批量初始化密码弹窗 ==================== */

export interface BatchResetPasswordModalProps {
  open: boolean
  currentUser: AuthUser
  users: OrgUserRecord[]
  onClose: () => void
  onSuccess: () => void
}

export const BatchResetPasswordModal: React.FC<BatchResetPasswordModalProps> = ({
  open,
  currentUser,
  users,
  onClose,
  onSuccess,
}) => {
  const [scope, setScope] = useState<'never_logged_in' | 'selected'>('never_logged_in')
  const [passwordMode, setPasswordMode] = useState<InitialPasswordMode>('pinyin_initial')
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [searchKw, setSearchKw] = useState('')
  const [confirmChecked, setConfirmChecked] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [allOrgUsers, setAllOrgUsers] = useState<OrgUserRecord[] | null>(null)
  const [loadingUsers, setLoadingUsers] = useState(false)
  const [result, setResult] = useState<{ count: number; skipped_self?: boolean; items: BatchResetPasswordItem[] } | null>(null)
  const usersFallbackRef = useRef<OrgUserRecord[]>(users)
  usersFallbackRef.current = users

  // B-NEW-1: 仅在弹窗打开/关闭切换时重置表单并拉取全量未筛选花名册，绝不依赖 users，防止 onSuccess 刷新父表清空一次性密码结果
  useEffect(() => {
    if (!open) return
    setScope('never_logged_in')
    setPasswordMode('pinyin_initial')
    setSelectedIds([])
    setSearchKw('')
    setConfirmChecked(false)
    setResult(null)
    let cancelled = false
    setLoadingUsers(true)
    apiFetch<{ users?: OrgUserRecord[] }>('/api/admin/org/tree', { params: { unassigned_only: false } })
      .then((res) => {
        if (!cancelled) setAllOrgUsers(Array.isArray(res?.users) ? res.users : usersFallbackRef.current)
      })
      .catch(() => {
        if (!cancelled) setAllOrgUsers(usersFallbackRef.current)
      })
      .finally(() => {
        if (!cancelled) setLoadingUsers(false)
      })
    return () => {
      cancelled = true
    }
  }, [open])

  const sourceUsers = allOrgUsers ?? users
  const eligibleActiveUsers = useMemo(
    () => sourceUsers.filter((u) => u.employment_status === 'active' && u.id !== currentUser.id),
    [sourceUsers, currentUser.id],
  )
  const neverLoggedInUsers = useMemo(() => eligibleActiveUsers.filter((u) => !u.last_login_at), [eligibleActiveUsers])
  const filteredCandidates = useMemo(() => {
    const kw = searchKw.trim().toLowerCase()
    if (!kw) return eligibleActiveUsers
    return eligibleActiveUsers.filter(
      (u) =>
        u.display_name.toLowerCase().includes(kw) ||
        u.login_name.toLowerCase().includes(kw) ||
        (u.department_name || '').toLowerCase().includes(kw),
    )
  }, [eligibleActiveUsers, searchKw])

  const cappedNeverCount = Math.min(200, neverLoggedInUsers.length)
  const targetCount = scope === 'never_logged_in' ? cappedNeverCount : selectedIds.length

  const handleBatchReset = async () => {
    if (!confirmChecked) return message.warning('请先勾选强确认复选框')
    if (scope === 'selected' && selectedIds.length === 0) return message.warning('请至少勾选一位需要重置密码的员工')
    const body: Record<string, unknown> = { scope, confirm: true, password_mode: passwordMode }
    if (scope === 'selected') body.user_ids = selectedIds
    setSubmitting(true)
    try {
      const res = await apiFetch<{ ok: boolean; count: number; skipped_self?: boolean; items: BatchResetPasswordItem[] }>(
        '/api/admin/org/users/batch-reset-passwords',
        { method: 'POST', body },
      )
      setResult({ count: res.count ?? (res.items || []).length, skipped_self: res.skipped_self, items: res.items || [] })
      message.success(`已为 ${res.count ?? (res.items || []).length} 名员工生成初始临时密码`)
      onSuccess()
    } catch (e: any) {
      message.error(e?.message || '批量初始化密码失败')
    } finally {
      setSubmitting(false)
    }
  }

  const candidateCols: ColumnsType<OrgUserRecord> = [
    {
      title: '姓名 / 账号',
      width: 170,
      render: (_, r) => (
        <div>
          <strong>{r.display_name}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>{r.login_name}</div>
        </div>
      ),
    },
    { title: '部门', dataIndex: 'department_name', width: 135, render: (v) => v || '—' },
    { title: '角色', dataIndex: 'role', width: 96, render: (v: string) => <Tag style={{ margin: 0 }}>{ROLE_CN[v] || v}</Tag> },
    {
      title: '登录状态',
      width: 128,
      render: (_, r) => (
        <span className="wb-num" style={{ fontSize: 11.5, color: r.last_login_at ? 'var(--wb-text-2)' : 'var(--wb-warning-fg)' }}>
          {r.last_login_at ? formatBJ(r.last_login_at, 'short') : '从未登录'}
        </span>
      ),
    },
  ]

  const resultCols: ColumnsType<BatchResetPasswordItem> = [
    { title: '姓名', dataIndex: 'display_name', width: 100, render: (v) => <strong>{v}</strong> },
    { title: '登录账号', dataIndex: 'login_name', width: 120, render: (v) => <code>{v}</code> },
    { title: '角色', dataIndex: 'role', width: 92, render: (v) => ROLE_CN[v] || v },
    { title: '部门', dataIndex: 'department_name', width: 130, render: (v) => v || '—' },
    {
      title: '一次性临时密码',
      dataIndex: 'temp_password',
      width: 138,
      render: (v: string) => <code className="wb-num" style={{ fontWeight: 700, color: 'var(--wb-primary)', whiteSpace: 'nowrap' }}>{v}</code>,
    },
    {
      title: '操作',
      width: 82,
      render: (_, r) => (
        <Button size="small" type="link" icon={<CopyOutlined />} style={{ padding: 0, height: 'auto' }} onClick={() => copyAccountPassword(r.login_name, r.temp_password, `已复制「${r.display_name}」临时密码`)}>
          复制
        </Button>
      ),
    },
  ]

  return (
    <Modal
      title={result ? 'D0 批量初始化密码完成 · 一次性结果清单' : 'D0 批量初始化临时密码（仅系统管理员）'}
      open={open}
      width={760}
      onCancel={onClose}
      footer={
        result ? (
          <Space>
            <Button type="primary" icon={<DownloadOutlined />} disabled={result.items.length === 0} onClick={() => downloadBatchPasswordsCsv(result.items)}>
              一键导出私发 CSV（UTF-8 BOM）
            </Button>
            <Button onClick={onClose}>关闭窗口</Button>
          </Space>
        ) : (
          <Space>
            <Button onClick={onClose}>取消</Button>
            <Button type="primary" danger icon={<KeyOutlined />} loading={submitting || loadingUsers} disabled={loadingUsers || !confirmChecked || targetCount === 0} onClick={handleBatchReset}>
              立即重置（{loadingUsers ? '加载中' : `${targetCount} 人`}）
            </Button>
          </Space>
        )
      }
    >
      {result ? (
        <Space direction="vertical" size={12} style={{ width: '100%', marginTop: 8 }}>
          <Alert type="warning" showIcon message="服务端绝不落盘明文密码；以下清单仅在本次浏览器内存中展示一次，关闭窗口后无法找回，请立即导出 CSV 或逐条私发。" />
          <Space size={8} wrap className="wb-num">
            <span className="wb-pill wb-pill-primary">已重置 {result.count} 人</span>
            {result.skipped_self && <span className="wb-pill wb-pill-neutral">已自动跳过本人账号</span>}
          </Space>
          <Table<BatchResetPasswordItem>
            className="wb-data-table"
            size="small"
            rowKey="user_id"
            dataSource={result.items}
            columns={resultCols}
            pagination={result.items.length > 10 ? { pageSize: 10, showSizeChanger: false } : false}
            scroll={{ x: 'max-content' }}
          />
        </Space>
      ) : (
        <Space direction="vertical" size={12} style={{ width: '100%', marginTop: 8 }}>
          <Alert type="info" showIcon style={{ fontSize: 12 }} message="适用于 D0 正式推广发号：请将生成的临时密码单独交给本人，吊销旧会话并解除失败锁定；自动跳过操作者本人及非在职员工。" />
          <div>
            <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--wb-text)', marginBottom: 6 }}>初始密码规则</div>
            <Radio.Group value={passwordMode} onChange={(e) => setPasswordMode(e.target.value)} options={PASSWORD_MODE_OPTIONS} style={{ display: 'flex', flexDirection: 'column', gap: 4 }} />
          </div>
          <div>
            <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--wb-text)', marginBottom: 8 }}>选择重置范围</div>
            <Radio.Group value={scope} onChange={(e) => { setScope(e.target.value); setConfirmChecked(false) }}>
              <Space direction="vertical" size={6}>
                <Radio value="never_logged_in">
                  从未登录的在职员工（当前预计 <strong className="wb-num">{loadingUsers ? '…' : cappedNeverCount}</strong> 人{neverLoggedInUsers.length > 200 ? `，单次上限 200 / 共 ${neverLoggedInUsers.length} 人` : ''}，已排除本人）
                </Radio>
                <Radio value="selected">
                  手动勾选指定员工（已选 <strong className="wb-num">{selectedIds.length}</strong> 人）
                </Radio>
              </Space>
            </Radio.Group>
          </div>
          {scope === 'selected' && (
            <Space direction="vertical" size={8} style={{ width: '100%' }}>
              <Input size="small" allowClear prefix={<SearchOutlined />} placeholder="按姓名、账号或部门筛选在职员工（自动排除本人）" value={searchKw} onChange={(e) => setSearchKw(e.target.value)} />
              <Table<OrgUserRecord>
                className="wb-data-table"
                size="small"
                rowKey="id"
                dataSource={filteredCandidates}
                columns={candidateCols}
                pagination={{ pageSize: 6, showSizeChanger: false }}
                scroll={{ x: 'max-content' }}
                rowSelection={{ selectedRowKeys: selectedIds, preserveSelectedRowKeys: true, onChange: (keys) => setSelectedIds(keys.map((k) => Number(k))) }}
              />
            </Space>
          )}
          <div style={{ padding: '10px 12px', background: 'var(--wb-warning-bg)', border: '1px solid var(--wb-warning-border)', borderRadius: 'var(--wb-radius)' }}>
            <Checkbox checked={confirmChecked} onChange={(e) => setConfirmChecked(e.target.checked)}>
              <span style={{ color: 'var(--wb-warning-fg)', fontWeight: 500, fontSize: 12.5 }}>
                确认立即重置并吊销所选账号旧会话，系统将自动跳过本人
              </span>
            </Checkbox>
          </div>
        </Space>
      )}
    </Modal>
  )
}

/* ==================== 4. 单人重置密码结果 & 5. 离职停用交接 ==================== */

export const TempPasswordResultModal: React.FC<{ result: TempPasswordInfo | null; onClose: () => void }> = ({ result, onClose }) => (
  <Modal
    title={result?.title || '密码已重置并解除登录锁定'}
    open={Boolean(result)}
    onCancel={onClose}
    footer={[
      <Button key="copy" type="primary" icon={<CopyOutlined />} onClick={() => result && copyAccountPassword(result.login_name, result.temp_password)}>
        复制账号与临时密码
      </Button>,
      <Button key="close" onClick={onClose}>关闭</Button>,
    ]}
  >
    {result && <TempPasswordCard info={result} alertText="该临时密码仅本次展示，请立即复制私发给同事；对方登录后可在右上角修改个人密码。" />}
  </Modal>
)

export const DeactivateUserModal: React.FC<{
  target: OrgUserRecord | null
  users: OrgUserRecord[]
  onClose: () => void
  onSuccess: () => void
}> = ({ target, users, onClose, onSuccess }) => {
  const [form] = Form.useForm()
  const [submitting, setSubmitting] = useState(false)

  useEffect(() => {
    if (target) form.setFieldsValue({ employment_status: 'resigned', handover_to_user_id: undefined, note: '' })
  }, [target, form])

  const handleDeactivate = async () => {
    if (!target) return
    const vals = await form.validateFields()
    setSubmitting(true)
    try {
      const res = await apiFetch<{ employment_status: string; handed_over_tasks: number }>(
        `/api/admin/org/users/${target.id}/deactivate`,
        { method: 'POST', body: vals },
      )
      message.success(`账号状态已更新为「${EMP_STATUS_CN[res.employment_status] || res.employment_status}」，自动交接在途待办 ${res.handed_over_tasks} 件`)
      onClose()
      onSuccess()
    } catch (e: any) {
      message.error(e?.message || '操作失败')
    } finally {
      setSubmitting(false)
    }
  }

  const needsManager = target?.requires_management_handover
  const eligible = (u: OrgUserRecord) => {
    if (!target || u.id === target.id || u.employment_status !== 'active') return false
    if (!needsManager) return true
    if (u.role === 'operator' && !u.is_admin && !u.is_hr) return false
    const seen = new Set([target.id])
    let current: OrgUserRecord | undefined = u
    while (current) {
      if (seen.has(current.id)) return false
      seen.add(current.id)
      const parentId: number | null | undefined = current.supervisor_id
      current = users.find(x => x.id === parentId)
    }
    return true
  }
  return (
    <Modal title={`离职 / 调出停用交接：${target?.display_name || ''}`} open={Boolean(target)} onCancel={onClose} onOk={handleDeactivate} confirmLoading={submitting}>
      <Form form={form} layout="vertical" style={{ marginTop: 10 }}>
        <Form.Item name="employment_status" label="变更状态" rules={[{ required: true }]}>
          <Select options={[{ label: '离职停用', value: 'resigned' }, { label: '调出事业部', value: 'transferred_out' }]} />
        </Form.Item>
        <Form.Item name="handover_to_user_id" label="在途整改、督办和下属交接给"
          rules={[{ required: needsManager, message: '请选择在职主管或管理层' }]}
          extra={needsManager ? '涉及下属、督办或审批，须选非下属的在职主管或管理层，不能自批。每日自动待办单独归档。' : '有在途整改时必填。每日自动待办单独归档，无需交接。'}>
          <Select
            allowClear
            showSearch
            optionFilterProp="label"
            options={users
              .filter(eligible)
              .map((u) => ({ value: u.id, label: `${u.display_name}（${u.department_name || ''}）` }))}
          />
        </Form.Item>
        <Form.Item name="note" label="交接备注">
          <Input />
        </Form.Item>
      </Form>
    </Modal>
  )
}
