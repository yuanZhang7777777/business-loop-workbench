import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  FileTextOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SendOutlined,
} from '@ant-design/icons'
import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
  message,
} from 'antd'
import type { FormInstance } from 'antd'
import { apiFetch } from '../../../api/client'
import { ErrorState, PageSkeleton, StatusLight } from '../../../components/shared'
import { useAuth } from '../../../context/AuthContext'
import type { DingtalkDispatcherStatus } from '../../../types/dashboard'
import { formatBJ } from '../../../utils/format'
import { AutomationLogDrawer } from './AutomationLogDrawer'
import type { OrgUserRecord } from './OrgUserModals'

const NOTIF_STATUS_CN: Record<string, { label: string; color: string }> = {
  sandbox_logged: { label: '试运行记录（未外发）', color: 'default' },
  pending_hermes_bot: { label: '待 Hermes 机器人推送', color: 'blue' },
  sent: { label: '已推送', color: 'green' },
  failed: { label: '推送失败', color: 'red' },
  unknown: { label: '状态未知（防重发）', color: 'orange' },
}

const AUDIT_ACTION_CN: Record<string, string> = {
  user_login: '账号登录',
  change_password: '修改密码',
  dashboard_batch_dispatch: '看板批量派单',
  task_quick_create: '快速新建待办',
  task_paste_split: '粘贴表格批量拆单',
  task_status_update: '更新待办状态',
  extension_request_create: '提交延期申请',
  extension_request_decide: '审批延期申请',
  org_update_supervisor: '调整直属主管',
  org_reset_password: '重置员工密码与解锁',
  org_user_deactivate: '离职/调出交接',
  org_user_create: '新增员工账号',
  org_user_update: '编辑员工资料与角色',
  org_batch_reset_passwords: '批量初始化临时密码',
  erp_anomaly_resolve: '异常店铺认领',
  portal_link_create: '新增常用入口',
  portal_link_update: '编辑常用入口',
  portal_link_delete: '删除常用入口',
  update_notification_policy: '修改通知策略',
  real_snapshot_refresh: '手动重扫实盘快照',
  dingtalk_dispatch_now: '手动触发钉钉外发',
  dingtalk_test_send: '钉钉单人连通性测试',
  tasks_effect_recheck: '待办效果自动回验',
}

interface NotifAuditTabProps {
  notifForm: FormInstance
  policyReady: boolean
  notifications?: any[]
  audits?: any[]
  onSaveNotif: () => void
  orgUsers?: OrgUserRecord[]
  policyTick?: number
  onReloadAdmin?: () => void | Promise<void>
}

const MONO_FONT = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'

export const NotifAuditTab: React.FC<NotifAuditTabProps> = ({
  notifForm,
  policyReady,
  notifications,
  audits,
  onSaveNotif,
  orgUsers,
  policyTick = 0,
  onReloadAdmin,
}) => {
  const { user } = useAuth()
  const isSysAdmin = user?.role === 'admin'

  const [dispatcherStatus, setDispatcherStatus] = useState<DingtalkDispatcherStatus | null>(null)
  const [dispatcherLoading, setDispatcherLoading] = useState<boolean>(true)
  const [dispatcherError, setDispatcherError] = useState<string | null>(null)
  const [checkedAt, setCheckedAt] = useState<string | null>(null)

  const [dispatchBusy, setDispatchBusy] = useState<'dry' | 'real' | null>(null)
  const [testUserId, setTestUserId] = useState<number | undefined>(undefined)
  const [testDryRun, setTestDryRun] = useState<boolean>(true)
  const [testSending, setTestSending] = useState<boolean>(false)
  const [logJobKey, setLogJobKey] = useState<string | null>(null)

  const loadDispatcherStatus = useCallback(async () => {
    setDispatcherLoading(true)
    setDispatcherError(null)
    try {
      const res = await apiFetch<DingtalkDispatcherStatus>('/api/admin/notifications/dispatcher-status')
      setDispatcherStatus(res)
      setCheckedAt(new Date().toISOString())
    } catch (e: any) {
      setDispatcherError(e?.message || '钉钉外发器运行态势加载失败')
    } finally {
      setDispatcherLoading(false)
    }
  }, [])

  useEffect(() => {
    loadDispatcherStatus()
  }, [loadDispatcherStatus, policyTick])

  const canRealSend = Boolean(dispatcherStatus?.configured && !dispatcherStatus?.dry_run)

  useEffect(() => {
    if (!canRealSend && !testDryRun) {
      setTestDryRun(true)
    }
  }, [canRealSend, testDryRun])

  const boundUsers = useMemo(
    () =>
      (orgUsers ?? []).filter(
        (u) => u.employment_status === 'active' && Boolean(String(u.dingtalk_userid || '').trim()),
      ),
    [orgUsers],
  )

  const handleDispatchNow = async (dryRun: boolean) => {
    setDispatchBusy(dryRun ? 'dry' : 'real')
    try {
      const res = await apiFetch<Record<string, any>>('/api/admin/notifications/dispatch-now', {
        method: 'POST',
        body: { dry_run: dryRun, limit: 50 },
      })
      const modeLabel = dryRun ? '队列试跑（Dry-Run）' : '外发执行'
      const parts = [
        `扫描 ${res?.scanned ?? 0} 条`,
        `已推送 ${res?.sent ?? 0}`,
        res?.skipped_dry_run ? `试跑拦截 ${res.skipped_dry_run}` : '',
        res?.skipped_allowlist ? `白名单跳过 ${res.skipped_allowlist}` : '',
        res?.skipped_unconfigured ? `未配置跳过 ${res.skipped_unconfigured}` : '',
        res?.failed ? `失败 ${res.failed}` : '',
        res?.unknown ? `状态未知 ${res.unknown}` : '',
      ].filter(Boolean)
      if (res?.ok === false) {
        message.warning(`${modeLabel}未执行外发（凭据未配齐）：${parts.join(' · ')}`)
      } else {
        message.success(`${modeLabel}完成：${parts.join(' · ')}`)
      }
      await loadDispatcherStatus()
      await onReloadAdmin?.()
    } catch (e: any) {
      message.error(e?.message || '触发外发器失败')
    } finally {
      setDispatchBusy(null)
    }
  }

  const handleTestSend = async () => {
    if (!testUserId) {
      message.warning('请先选择一位已绑定钉钉 UserID 的在职员工')
      return
    }
    setTestSending(true)
    try {
      const res = await apiFetch<Record<string, any>>('/api/admin/notifications/test-send', {
        method: 'POST',
        body: { user_id: testUserId, dry_run: testDryRun },
      })
      if (res?.status === 'failed' || res?.error) {
        message.warning(`测试发送未完全成功（状态：${res?.status || 'failed'}）：${res?.error || '请查看外发日志'}`)
      } else if (res?.dry_run || testDryRun) {
        message.success(`已写入试运行记录（未真实外发，记录 #${res?.notification_id ?? '—'}）`)
      } else {
        message.success(`已向目标员工发送连通性测试消息（状态：${res?.status || 'sent'}）`)
      }
      await loadDispatcherStatus()
      await onReloadAdmin?.()
    } catch (e: any) {
      message.error(e?.message || '单人连通性测试失败')
    } finally {
      setTestSending(false)
    }
  }

  const realDispatchDisabledReason = !dispatcherStatus
    ? '外发器状态未加载'
    : !dispatcherStatus.configured
      ? `凭据未配齐（缺少：${(dispatcherStatus.missing_creds || []).join(', ') || '环境变量'}）`
      : dispatcherStatus.dry_run
        ? '当前处于试运行保护模式，请先关闭试运行开关并保存策略'
        : ''

  const countItems = dispatcherStatus
    ? [
        { key: 'pending', label: '待推送', value: dispatcherStatus.counts.pending_hermes_bot, tone: 'var(--wb-primary)' },
        { key: 'sandbox', label: '试运行', value: dispatcherStatus.counts.sandbox_logged, tone: 'var(--wb-text-2)' },
        { key: 'sent', label: '已推送', value: dispatcherStatus.counts.sent, tone: 'var(--wb-success-fg)' },
        {
          key: 'failed',
          label: '失败',
          value: dispatcherStatus.counts.failed,
          tone: dispatcherStatus.counts.failed > 0 ? 'var(--wb-danger-fg)' : 'var(--wb-text-2)',
        },
        {
          key: 'unknown',
          label: '状态未知',
          value: dispatcherStatus.counts.unknown,
          tone: dispatcherStatus.counts.unknown > 0 ? 'var(--wb-warning-fg)' : 'var(--wb-text-2)',
        },
      ]
    : []

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {policyReady && <Card size="small" title="Hermes 机器人提醒策略（支持 10 分钟同人消息自动合并防轰炸）">
        <Form form={notifForm} layout="inline" style={{ rowGap: 12 }}>
          <Form.Item name="dingtalk_dry_run" label="试运行防误发开关（开启时仅记队列不外发）" valuePropName="checked">
            <Switch checkedChildren="试运行保护" unCheckedChildren="待机器人外发" />
          </Form.Item>
          <Form.Item name="daily_push_time" label="每日汇总推送时间（北京）"
            extra="服务器固定每日北京时间 09:15 触发汇总。修改此处时间后，需同步更新服务器 cron 才会改变实际推送时刻。">
            <Input style={{ width: 110 }} />
          </Form.Item>
          <Form.Item>
            <Button type="primary" size="small" icon={<SafetyCertificateOutlined />} onClick={onSaveNotif}>
              保存策略
            </Button>
          </Form.Item>
        </Form>
      </Card>}

      <Card
        size="small"
        title="钉钉外发器（Dispatcher）运行态势与连通性测试"
        extra={
          <Space size={8} wrap>
            {checkedAt && (
              <span className="wb-num" style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
                核验于 {formatBJ(checkedAt, 'short')}
              </span>
            )}
            <Button
              size="small"
              icon={<ReloadOutlined spin={dispatcherLoading} />}
              loading={dispatcherLoading}
              onClick={loadDispatcherStatus}
            >
              刷新态势
            </Button>
          </Space>
        }
      >
        {dispatcherLoading && !dispatcherStatus ? (
          <PageSkeleton variant="kpi" />
        ) : dispatcherError && !dispatcherStatus ? (
          <ErrorState
            error={dispatcherError}
            onRetry={loadDispatcherStatus}
            title="钉钉外发器运行态势加载失败"
          />
        ) : dispatcherStatus ? (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            {dispatcherError && (
              <Alert type="error" showIcon style={{ fontSize: 12 }} message={`刷新失败（当前展示上次结果）：${dispatcherError}`} />
            )}
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <StatusLight
                status={dispatcherStatus.configured ? 'green' : 'red'}
                text={dispatcherStatus.configured ? '钉钉凭据已配齐' : '凭据待配置'}
                compact
              />
              <span className={dispatcherStatus.dry_run ? 'wb-pill wb-pill-warn' : 'wb-pill wb-pill-good'}>
                {dispatcherStatus.dry_run ? '试运行保护开启（严禁实发）' : '外发开关已打开'}
              </span>
              <span
                className={
                  dispatcherStatus.allowlist_enabled ? 'wb-pill wb-pill-primary' : 'wb-pill wb-pill-neutral'
                }
              >
                {dispatcherStatus.allowlist_enabled
                  ? `测试白名单生效 · ${dispatcherStatus.allowlist_count} 人`
                  : '测试白名单未启用（全员范围）'}
              </span>
              {dispatcherStatus.public_base_url && (
                <span style={{ fontSize: 11.5, color: 'var(--wb-text-3)', fontFamily: MONO_FONT }}>
                  深链基址：{dispatcherStatus.public_base_url}
                </span>
              )}
            </div>

            {!dispatcherStatus.configured && (dispatcherStatus.missing_creds || []).length > 0 && (
              <Alert
                type="warning"
                showIcon
                style={{ fontSize: 12 }}
                message={
                  <Space size={6} wrap>
                    <span>当前缺失钉钉外发环境变量（页面绝不展示密钥值）：</span>
                    {dispatcherStatus.missing_creds.map((envName) => (
                      <code
                        key={envName}
                        style={{
                          padding: '1px 6px',
                          background: 'var(--wb-surface)',
                          border: '1px solid var(--wb-warning-border)',
                          borderRadius: 'var(--wb-radius-sm)',
                          fontFamily: MONO_FONT,
                          fontSize: 11.5,
                        }}
                      >
                        {envName}
                      </code>
                    ))}
                  </Space>
                }
              />
            )}

            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))',
                gap: 8,
              }}
            >
              {countItems.map((it) => (
                <div
                  key={it.key}
                  style={{
                    padding: '8px 12px',
                    background: 'var(--wb-surface-subtle)',
                    border: '1px solid var(--wb-border)',
                    borderRadius: 'var(--wb-radius)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 2,
                  }}
                >
                  <span style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>{it.label}</span>
                  <span
                    className="wb-num"
                    style={{ fontSize: 18, fontWeight: 700, color: it.tone, lineHeight: 1.3 }}
                  >
                    {Number(it.value || 0).toLocaleString('zh-CN')}
                  </span>
                </div>
              ))}
            </div>

            {isSysAdmin && (
              <div
                style={{
                  padding: '10px 12px',
                  background: 'var(--wb-surface-subtle)',
                  border: '1px solid var(--wb-border)',
                  borderRadius: 'var(--wb-radius)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 10,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <Space size={8} wrap>
                    <Button
                      size="small"
                      icon={<PlayCircleOutlined />}
                      loading={dispatchBusy === 'dry'}
                      disabled={dispatchBusy === 'real'}
                      onClick={() => handleDispatchNow(true)}
                    >
                      试跑一次队列（Dry-Run）
                    </Button>
                    <Tooltip title={realDispatchDisabledReason || undefined}>
                      <span>
                        <Popconfirm
                          title="确认立即真实外发当前待推送队列？仅在已配置凭据且关闭试运行保护时生效（若启用测试白名单则仅发送给白名单人员）。"
                          disabled={!canRealSend}
                          onConfirm={() => handleDispatchNow(false)}
                        >
                          <Button
                            size="small"
                            type="primary"
                            icon={<SendOutlined />}
                            loading={dispatchBusy === 'real'}
                            disabled={!canRealSend || dispatchBusy === 'dry'}
                          >
                            立即执行外发
                          </Button>
                        </Popconfirm>
                      </span>
                    </Tooltip>
                    <Button
                      size="small"
                      icon={<FileTextOutlined />}
                      onClick={() => setLogJobKey('dingtalk_dispatch')}
                    >
                      查看外发日志
                    </Button>
                  </Space>
                  <span style={{ fontSize: 11.5, color: 'var(--wb-text-3)' }}>
                    系统管理员专属安全控制台
                  </span>
                </div>

                <div
                  style={{
                    borderTop: '1px solid var(--wb-border)',
                    paddingTop: 10,
                    display: 'flex',
                    alignItems: 'center',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text)' }}>
                    单人连通性测试：
                  </span>
                  <Select
                    size="small"
                    showSearch
                    allowClear
                    optionFilterProp="label"
                    disabled={!orgUsers}
                    placeholder={
                      !orgUsers ? '组织账号尚未加载' : boundUsers.length > 0
                        ? '选择已绑定钉钉 UserID 的在职员工'
                        : '暂无已绑定钉钉 UserID 的在职员工'
                    }
                    style={{ width: 280, maxWidth: '100%' }}
                    value={testUserId}
                    onChange={(v) => setTestUserId(v)}
                    options={boundUsers.map((u) => ({
                      value: u.id,
                      label: `${u.display_name}（${u.department_name || '未分部门'} · ${u.dingtalk_userid}）`,
                    }))}
                  />
                  <Tooltip title={!canRealSend ? realDispatchDisabledReason : undefined}>
                    <span>
                      <Switch
                        size="small"
                        checked={!testDryRun}
                        disabled={!canRealSend}
                        checkedChildren="实发"
                        unCheckedChildren="试跑"
                        onChange={(real) => setTestDryRun(!real)}
                      />
                    </span>
                  </Tooltip>
                  {testDryRun ? (
                    <Button
                      size="small"
                      icon={<SendOutlined />}
                      loading={testSending}
                      disabled={!testUserId}
                      onClick={handleTestSend}
                    >
                      发送试跑测试
                    </Button>
                  ) : (
                    <Popconfirm
                      title="确认向所选员工真实发送一条钉钉连通性测试消息？"
                      disabled={!testUserId || !canRealSend}
                      onConfirm={handleTestSend}
                    >
                      <Button
                        size="small"
                        type="primary"
                        icon={<SendOutlined />}
                        loading={testSending}
                        disabled={!testUserId || !canRealSend}
                      >
                        真实发送测试
                      </Button>
                    </Popconfirm>
                  )}
                </div>
              </div>
            )}
          </Space>
        ) : null}
      </Card>

      {notifications && <Card size="small" title={`Hermes 机器人提醒队列（最近 ${notifications.length} 条 · 北京时间）`}>
        <Table
          className="wb-data-table"
          size="small"
          rowKey="id"
          dataSource={notifications}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 'max-content' }}
          columns={[
            {
              title: '时间',
              dataIndex: 'created_at',
              width: 145,
              render: (v) => <span className="wb-num" style={{ whiteSpace: 'nowrap' }}>{formatBJ(v, 'datetime')}</span>,
            },
            { title: '接收人 / 群', dataIndex: 'recipient_name', width: 120 },
            { title: '标题', dataIndex: 'title', width: 220 },
            { title: '内容与直达深链', dataIndex: 'content', ellipsis: true },
            {
              title: '推送状态',
              dataIndex: 'status',
              width: 165,
              render: (v) => {
                const m = NOTIF_STATUS_CN[v] || { label: v, color: 'blue' }
                return <Tag color={m.color}>{m.label}</Tag>
              },
            },
          ]}
        />
      </Card>}

      {audits && <Card size="small" title={`系统操作审计留痕（最近 ${audits.length} 条 · 北京时间）`}>
        <Table
          className="wb-data-table"
          size="small"
          rowKey="id"
          dataSource={audits}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 'max-content' }}
          columns={[
            {
              title: '时间',
              dataIndex: 'created_at',
              width: 145,
              render: (v) => <span className="wb-num" style={{ whiteSpace: 'nowrap' }}>{formatBJ(v, 'datetime')}</span>,
            },
            { title: '操作人', dataIndex: 'actor_name', width: 100 },
            { title: '操作动作', dataIndex: 'action', width: 175, render: (v) => <Tag>{AUDIT_ACTION_CN[v] || v}</Tag> },
            { title: '关联编号', width: 150, render: (_, r) => `${r.target_type} #${r.target_id}` },
            { title: '明细记录', dataIndex: 'detail_json', ellipsis: true },
          ]}
        />
      </Card>}

      <AutomationLogDrawer jobKey={logJobKey} onClose={() => setLogJobKey(null)} />
    </Space>
  )
}
