import { byText, byDate } from '../../utils/tableSort'
import React, { useEffect, useRef, useState } from 'react'
import {
  ArrowRightOutlined,
  CheckCircleOutlined,
  ClockCircleOutlined,
  PlusOutlined,
  RollbackOutlined,
  SearchOutlined,
  SnippetsOutlined,
} from '@ant-design/icons'
import { useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  Button,
  Checkbox,
  Form,
  Input,
  InputNumber,
  Modal,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Timeline,
  message,
} from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { TodoCheck, TodoOrigin, TodoProgress, useTodoActions } from '../../components/shared/TodoActions'
import { apiFetch } from '../../api/client'
import {
  invalidateTasksQueries,
  useFloatingTodoSummary,
  useTaskAssignees,
  useTaskItems,
  useTaskReviewStats,
} from '../../api/hooks/useTasks'
import type { WorkbenchPageProps } from '../../app/pageRegistry'
import { isPageKey, mapLegacyTabToPage } from '../../app/routes'
import { CopyText, EmptyState, ErrorState, PageHeader, PageSkeleton } from '../../components/shared'
import { useAuth } from '../../context/AuthContext'
import { useGlobalFilter } from '../../context/GlobalFilterContext'
import type { FloatingTodoItem } from '../../types/navigation'
import { EFFECT_STATUS_META, EVENT_ACTION_CN, SOURCE_CATEGORY_META, STATUS_META, formatBJ } from '../../utils/format'
import { TasksReviewTab } from './components/TasksReviewTab'
import { TaskStatusDistribution } from './components/TaskStatusDistribution'

export const TasksConfirmPage: React.FC<WorkbenchPageProps> = ({
  initialSubtab = 'items',
  refreshTick = 0,
  onJumpToData,
  onTaskCreated,
}) => {
  const { user } = useAuth()
  const queryClient = useQueryClient()
  const { navigate, setFocus } = useGlobalFilter()
  const isSupPlus = Boolean(user?.can_dispatch)

  const [activeTab, setActiveTab] = useState<'items' | 'review'>(initialSubtab)
  useEffect(() => {
    setActiveTab(initialSubtab)
  }, [initialSubtab])

  const [statusFilter, setStatusFilter] = useState('open')
  const [catFilter, setCatFilter] = useState('all')
  const [overdueOnly, setOverdueOnly] = useState(false)
  const [taskSearchInput, setTaskSearchInput] = useState('')
  const [taskSearch, setTaskSearch] = useState('')

  const dispatchLock = useRef(false)
  const [dispatching, setDispatching] = useState(false)
  const [quickOpen, setQuickOpen] = useState(false)
  const [quickForm] = Form.useForm()
  const [pasteOpen, setPasteOpen] = useState(false)
  const [pasteForm] = Form.useForm()
  const [pasteResult, setPasteResult] = useState<{
    created_count: number
    unmatched?: { line: number; owner: string; reason: string; raw_line: string }[]
  } | null>(null)
  const [statusModal, setStatusModal] = useState<{
    item: FloatingTodoItem
    nextStatus: 'submitted' | 'returned'
  } | null>(null)
  const [statusForm] = Form.useForm()
  const [statusSaving, setStatusSaving] = useState(false)
  const [extModal, setExtModal] = useState<FloatingTodoItem | null>(null)
  const [extForm] = Form.useForm()

  useEffect(() => {
    const t = window.setTimeout(() => setTaskSearch(taskSearchInput), 280)
    return () => window.clearTimeout(t)
  }, [taskSearchInput])

  const itemsQuery = useTaskItems({
    status_filter: statusFilter,
    source_category: catFilter,
    overdue_only: overdueOnly,
    search: taskSearch,
  }, activeTab === 'items')
  const reviewItems = useTaskItems({
    status_filter: 'all', source_category: 'all', overdue_only: false, search: '',
  }, activeTab === 'review')
  const reviewQuery = useTaskReviewStats()
  const assigneesQuery = useTaskAssignees()

  useEffect(() => {
    if (refreshTick > 0) invalidateTasksQueries(queryClient)
  }, [refreshTick, queryClient])

  const refreshAll = () => {
    invalidateTasksQueries(queryClient)
    onTaskCreated?.()
  }

  const handleJump = (item: FloatingTodoItem) => {
    if (onJumpToData) {
      onJumpToData(item)
      return
    }
    const link = item.data_link
    const targetPage = link?.page && isPageKey(link.page) ? link.page : mapLegacyTabToPage(link?.tab)
    setFocus({
      page: targetPage,
      search: link?.search || item.sku || item.shop_name || undefined,
      scene: link?.scene || undefined,
      country: link?.country || item.country || undefined,
      highlight: link?.highlight || undefined,
      runDay: link?.run_day || undefined,
      shift: link?.shift || undefined,
      sourceTaskId: item.id,
      sourceTitle: item.title,
    })
  }

  const handleStatusUpdate = async (itemId: number, status: string, note = '') => {
    try {
      await apiFetch(`/api/tasks/items/${itemId}/status`, { method: 'POST', body: { status, note } })
      message.success(
        status === 'in_progress'
          ? '已开始处理'
          : status === 'submitted'
            ? '已提交验收'
            : status === 'verified'
              ? '已验收闭环，等待验收日之后的业务数据'
              : '已退回重办',
      )
      refreshAll()
      return true
    } catch (e: any) {
      message.error(e.message || '操作失败')
      return false
    }
  }

  const handleConfirmStatusModal = async () => {
    if (!statusModal) return
    const vals = await statusForm.validateFields()
    setStatusSaving(true)
    try {
      if (await handleStatusUpdate(statusModal.item.id, statusModal.nextStatus, vals.note)) {
        setStatusModal(null)
        statusForm.resetFields()
      }
    } finally {
      setStatusSaving(false)
    }
  }

  const submitDispatch = async (paste: boolean) => {
    if (dispatchLock.current) return
    dispatchLock.current = true
    setDispatching(true)
    try {
      const vals = await (paste ? pasteForm : quickForm).validateFields()
      if (paste) {
        const res = await apiFetch<NonNullable<typeof pasteResult>>('/api/tasks/paste-split', { method: 'POST', body: vals })
        setPasteResult(res)
        pasteForm.setFieldValue('raw_text', (res.unmatched ?? []).map(row => row.raw_line).join('\n'))
        if (!res.unmatched?.length) setPasteOpen(false)
        message.success(`成功拆分 ${res.created_count} 条待办${res.unmatched?.length ? `，${res.unmatched.length} 行未匹配需人工核对` : ''}`)
      } else {
        const res = await apiFetch<{ assignee_name: string }>('/api/tasks/quick-create', { method: 'POST', body: vals })
        message.success(`已创建整改待办，责任人：${res.assignee_name}`)
        setQuickOpen(false)
        quickForm.resetFields()
      }
      refreshAll()
    } catch (e: any) {
      if (!e.errorFields) message.error(e.message || (paste ? '拆单失败' : '新建失败'))
    } finally {
      dispatchLock.current = false
      setDispatching(false)
    }
  }

  const handleCreateExtension = async () => {
    if (!extModal) return
    const vals = await extForm.validateFields()
    try {
      await apiFetch('/api/tasks/extensions', {
        method: 'POST',
        body: { work_item_id: extModal.id, extra_days: vals.extra_days, reason: vals.reason },
      })
      message.success('延期申请已提交审批')
      setExtModal(null)
      extForm.resetFields()
      refreshAll()
    } catch (e: any) {
      message.error(e.message || '申请失败')
    }
  }

  const handleDecideExt = async (extId: number, decision: 'approved' | 'rejected') => {
    try {
      await apiFetch(`/api/tasks/extensions/${extId}/decide`, {
        method: 'POST',
        body: { decision, decision_note: decision === 'approved' ? '同意顺延闭环' : '请按原截止时间推进' },
      })
      message.success(decision === 'approved' ? '已同意延期' : '已驳回延期申请')
      refreshAll()
    } catch (e: any) {
      message.error(e.message || '审批失败')
    }
  }

  const summary = useFloatingTodoSummary(true)
  const actions = useTodoActions(refreshAll)
  const selected = (itemsQuery.data?.items || []).filter(x => actions.selected.includes(x.id))
  const toComplete = selected.filter(x => x.can_quick_done).map(x => x.id)
  const toVerify = selected.filter(x => isSupPlus && x.allowed_actions.includes('verify')).map(x => x.id)
  useEffect(() => { actions.setSelected([]) }, [statusFilter, catFilter, overdueOnly, taskSearch, activeTab])

  const taskCols: ColumnsType<FloatingTodoItem> = [
    {
      title: '整改事项与来源',
      sorter: byText(r => r.title),
      width: 285,
      fixed: 'left',
      render: (_, r) => {
        const cat = SOURCE_CATEGORY_META[r.source_category] || {
          label: r.source_category_label || '手工派单',
          color: 'default',
        }
        return (
          <div>
            <Space size={4} wrap style={{ marginBottom: 2 }}>
              <TodoCheck item={r} actions={actions} />
              <TodoOrigin item={r} />
              <Tag color={cat.color} style={{ margin: 0, fontSize: 11 }}>{cat.label}</Tag>
              {r.is_overdue && <Tag color="red" style={{ margin: 0, fontSize: 11 }}>已超期</Tag>}
              {r.has_pending_extension && <Tag color="gold" style={{ margin: 0, fontSize: 11 }}>延期审批中</Tag>}
            </Space>
            <div className={actions.done.includes(r.id) ? 'wb-todo-completing' : undefined}
              style={{ fontWeight: 600, color: 'var(--wb-text)' }}>{r.title}</div>
            <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
              {r.country || r.shop_name || r.sku ? (
                <span className="wb-task-ids">
                  {r.country}
                  {r.shop_name && <CopyText text={r.shop_name} />}
                  {r.sku && <CopyText text={r.sku} />}
                </span>
              ) : '通用经营整改'}
            </div>
          </div>
        )
      },
    },
    {
      title: '责任人 / 主管',
      sorter: byText(r => r.assignee_name),
      width: 118,
      render: (_, r) => (
        <div>
          <strong>{r.assignee_name}</strong>
          <div style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>{r.supervisor_name || '-'}</div>
        </div>
      ),
    },
    {
      title: '建单基线 → 最新回流',
      sorter: byText(r => r.baseline_metric_value),
      width: 230,
      render: (_, r) => {
        if (r.is_daily_routine) return '日常处理，无需回验'
        const eff = EFFECT_STATUS_META[r.effect_status || ''] || { label: '待回验', color: 'default' }
        const observing = r.status !== 'verified'
        return (
          <div>
            {r.baseline_metric_value ? (
              <div className="wb-num" style={{ fontSize: 12 }}>
                <span style={{ color: 'var(--wb-text-3)' }}>{r.baseline_metric_label}：</span>
                <strong>{r.baseline_metric_value}</strong>
                {r.current_metric_value && (
                  <>
                    <span style={{ margin: '0 4px', color: 'var(--wb-text-3)' }}>→</span>
                    <strong style={{ color: !observing && r.effect_status === 'improved' ? 'var(--wb-success-fg)' : 'var(--wb-primary)' }}>
                      {r.current_metric_value}
                    </strong>
                  </>
                )}
              </div>
            ) : (
              <span style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>无绑定量化基线</span>
            )}
            <div style={{ marginTop: 3 }}>
              <Tag color={observing ? 'default' : eff.color} style={{ margin: 0, fontSize: 10 }}>
                {observing ? '建单后观察' : eff.label}
              </Tag>
              {r.effect_summary && <span style={{ fontSize: 11, color: 'var(--wb-text-2)', marginLeft: 5 }}>{r.effect_summary}</span>}
            </div>
          </div>
        )
      },
    },
    {
      title: '状态 / 截止(北京)',
      sorter: byDate(r => r.deadline_at),
      width: 132,
      render: (_, r) => {
        const st = STATUS_META[r.status] || { label: r.status, color: 'default' }
        return (
          <div>
            <Tag color={st.color} style={{ margin: 0 }}>{st.label}</Tag>
            <div className="wb-num" style={{ fontSize: 11, color: r.is_overdue ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)', marginTop: 3 }}>
              {formatBJ(r.deadline_at, 'short')}
            </div>
          </div>
        )
      },
    },
    {
      title: '操作',
      width: 225,
      render: (_, r) => {
        const allowed = r.allowed_actions || []
        return (
          <Space size={4} wrap>
            <Button size="small" type="link" style={{ padding: '0 4px' }} onClick={() => handleJump(r)}>
              查看数据 <ArrowRightOutlined />
            </Button>
            {allowed.includes('start') && (
              <Button size="small" onClick={() => handleStatusUpdate(r.id, 'in_progress')}>开始</Button>
            )}
            {allowed.includes('submit') && (
              <Button size="small" type="primary" ghost onClick={() => { setStatusModal({ item: r, nextStatus: 'submitted' }); statusForm.setFieldsValue({ note: '' }) }}>
                提交验收
              </Button>
            )}
            {allowed.includes('extend') && (
              <Button size="small" icon={<ClockCircleOutlined />} onClick={() => { setExtModal(r); extForm.setFieldsValue({ extra_days: 2, reason: '' }) }}>
                延期
              </Button>
            )}
            {allowed.includes('verify') && (
              <Button size="small" type="primary" icon={<CheckCircleOutlined />} onClick={() => handleStatusUpdate(r.id, 'verified')}>
                验收
              </Button>
            )}
            {allowed.includes('return') && (
              <Button size="small" danger ghost icon={<RollbackOutlined />} onClick={() => { setStatusModal({ item: r, nextStatus: 'returned' }); statusForm.setFieldsValue({ note: '' }) }}>
                退回
              </Button>
            )}
          </Space>
        )
      },
    },
  ]

  const taskData = itemsQuery.data
  const assignees = assigneesQuery.data || []
  const pendingExtCount = reviewQuery.data?.kpis?.pending_extension_count || 0

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      <PageHeader
        title={activeTab === 'review' ? '延期审批与效果复盘' : '整改待办流转'}
        subtitle="建单时记录基线，验收后用下一业务日的数据回验。验收前的变化仅作观察。"
      />

      <div className="wb-section-card">
        <Tabs
          activeKey={activeTab}
          onChange={(k) => {
            const next = k as 'items' | 'review'
            setActiveTab(next)
            navigate(next === 'review' ? 'tasks.review' : 'tasks.items')
          }}
          items={[
            {
              key: 'items',
              label: `整改待办流转（在途 ${taskData?.summary?.open || 0} / 验收后改善 ${taskData?.summary?.improved || 0}）`,
              children: (
                <Space direction="vertical" size={12} style={{ width: '100%' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                    <Space size={8} wrap>
                      <Select
                        size="small"
                        style={{ width: 156 }}
                        value={catFilter}
                        onChange={setCatFilter}
                        options={[
                          { value: 'all', label: '全部问题来源' },
                          ...Object.entries(SOURCE_CATEGORY_META).map(([k, v]) => ({ value: k, label: v.label })),
                        ]}
                      />
                      <Select
                        size="small"
                        style={{ width: 112 }}
                        value={statusFilter}
                        onChange={setStatusFilter}
                        options={[
                          { value: 'all', label: '全部状态' },
                          { value: 'open', label: '全部在途' },
                          { value: 'pending', label: '待接单' },
                          { value: 'in_progress', label: '处理中' },
                          { value: 'submitted', label: '待验收' },
                          { value: 'returned', label: '已退回' },
                          { value: 'verified', label: '已闭环' },
                          { value: 'failed_archived', label: '已归档' },
                        ]}
                      />
                      <Checkbox checked={overdueOnly} onChange={(e) => setOverdueOnly(e.target.checked)}>
                        仅看已超期 ({taskData?.summary?.overdue || 0})
                      </Checkbox>
                      <Input
                        size="small"
                        allowClear
                        prefix={<SearchOutlined />}
                        placeholder="搜标题 / 店铺 / SKU / 责任人"
                        style={{ width: 215 }}
                        value={taskSearchInput}
                        onChange={(e) => setTaskSearchInput(e.target.value)}
                      />
                    </Space>
                    <Space size={8}>
                      {isSupPlus && (
                        <Button
                          size="small"
                          icon={<SnippetsOutlined />}
                          onClick={() => {
                            setPasteResult(null)
                            pasteForm.setFieldsValue({ deadline_days: 1, raw_text: '' })
                            setPasteOpen(true)
                          }}
                        >
                          粘贴表格拆单
                        </Button>
                      )}
                      <Button
                        size="small"
                        type="primary"
                        icon={<PlusOutlined />}
                        onClick={() => {
                          quickForm.setFieldsValue({
                            assignee_name: isSupPlus ? undefined : user?.display_name,
                            source_category: 'manual',
                            deadline_days: 1,
                          })
                          setQuickOpen(true)
                        }}
                      >
                        {isSupPlus ? '快速派单' : '新建自查待办'}
                      </Button>
                    </Space>
                  </div>

                  <TodoProgress data={summary.data?.today_progress} />
                  {selected.length > 0 && (
                    <Space wrap>
                      {toComplete.length > 0 && <Button size="small" type="primary" loading={actions.busy}
                        onClick={() => actions.run(toComplete, 'quick_done')}>一键已办（{toComplete.length}）</Button>}
                      {toVerify.length > 0 && <Button size="small" loading={actions.busy}
                        onClick={() => actions.run(toVerify, 'verify')}>一键验收（{toVerify.length}）</Button>}
                    </Space>
                  )}
                  {taskData && !itemsQuery.isError && (
                    <TaskStatusDistribution
                      items={taskData.items}
                      updating={itemsQuery.isPlaceholderData || taskSearchInput !== taskSearch}
                    />
                  )}
                  {itemsQuery.isLoading && !taskData ? (
                    <PageSkeleton variant="table" />
                  ) : itemsQuery.isError ? (
                    <ErrorState error={itemsQuery.error} onRetry={() => itemsQuery.refetch()} />
                  ) : (taskData?.items?.length || 0) === 0 ? (
                    <EmptyState
                      title="当前筛选下暂无整改待办"
                      hint="可以从各业务看板勾选异常一键派单，或切换状态与来源筛选。"
                    />
                  ) : (
                    <Table
                      className="wb-data-table"
                      size="small"
                      rowKey="id"
                      loading={itemsQuery.isFetching}
                      dataSource={taskData?.items || []}
                      columns={taskCols}
                      onChange={() => actions.setSelected([])}
                      rowSelection={{
                        selectedRowKeys: actions.selected,
                        onChange: keys => actions.setSelected(keys.map(Number)),
                        getTitleCheckboxProps: () => ({ 'aria-label': '全选当前页' }),
                        getCheckboxProps: r => ({
                          disabled: actions.busy || itemsQuery.isPlaceholderData || !(r.can_quick_done || (isSupPlus && r.allowed_actions.includes('verify'))),
                          'aria-label': '批量选择 ' + r.title,
                        }),
                      }}
                      pagination={{ pageSize: 12, showSizeChanger: false }}
                      scroll={{ x: 1020 }}
                      expandable={{
                        expandedRowRender: (r) => (
                          <div style={{ padding: '6px 12px' }}>
                            <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--wb-text)', marginBottom: 8 }}>
                              流转时间线（全流程留痕，不覆盖历史记录）
                            </div>
                            {r.events?.length ? (
                              <Timeline
                                items={r.events.map((ev) => {
                                  const meta = EVENT_ACTION_CN[ev.action === 'effect_rechecked' ? 'effect_checked' : ev.action] || { label: ev.action, color: 'blue' }
                                  return {
                                    color: meta.color === 'default' ? 'gray' : meta.color,
                                    children: (
                                      <div style={{ fontSize: 12 }}>
                                        <Tag color={meta.color} style={{ marginRight: 6, fontSize: 11 }}>{meta.label}</Tag>
                                        <strong>{ev.actor_name}</strong>
                                        <span style={{ color: 'var(--wb-text-3)', marginLeft: 8 }} className="wb-num">
                                          {formatBJ(ev.created_at, 'datetime')}
                                        </span>
                                        {ev.note && <div style={{ color: 'var(--wb-text-2)', marginTop: 2 }}>{ev.note}</div>}
                                      </div>
                                    ),
                                  }
                                })}
                              />
                            ) : (
                              <span style={{ fontSize: 12, color: 'var(--wb-text-3)' }}>暂无流转事件记录</span>
                            )}
                          </div>
                        ),
                      }}
                    />
                  )}
                </Space>
              ),
            },
            {
              key: 'review',
              label: `延期审批与效果复盘${pendingExtCount ? ` (${pendingExtCount} 待批)` : ''}`,
              children: (
                <TasksReviewTab
                  reviewData={reviewQuery.data}
                  items={reviewItems.data?.items.filter(item => !item.is_daily_routine)}
                  itemsComplete={reviewItems.isSuccess && !reviewItems.isPlaceholderData}
                  onJumpToData={handleJump}
                  isLoading={reviewQuery.isLoading}
                  isError={reviewQuery.isError}
                  error={reviewQuery.error}
                  onRetry={() => reviewQuery.refetch()}
                  onDecideExt={handleDecideExt}
                />
              ),
            },
          ]}
        />
      </div>

      <Modal title={isSupPlus ? '快速派发整改待办' : '新建本人自查待办'} open={quickOpen} confirmLoading={dispatching}
        onCancel={() => { if (!dispatching) setQuickOpen(false) }} onOk={() => submitDispatch(false)} okText="确认创建">
        <Form form={quickForm} layout="vertical" disabled={dispatching}>
          {isSupPlus && (
            <Form.Item name="assignee_name" label="指派责任人（仅展示权限范围内在职同事）" rules={[{ required: true, message: '请选择责任人' }]}>
              <Select
                showSearch
                optionFilterProp="label"
                placeholder="请选择在职同事"
                options={assignees.map((a) => ({ value: a.display_name, label: `${a.display_name}（${a.department_name || a.role}）` }))}
              />
            </Form.Item>
          )}
          <Form.Item name="source_category" label="问题来源分类">
            <Select options={Object.entries(SOURCE_CATEGORY_META).map(([k, v]) => ({ value: k, label: v.label }))} />
          </Form.Item>
          <Form.Item name="title" label="整改事项标题" rules={[{ required: true, min: 2, transform: v => v?.trim(), message: '请输入至少 2 个字' }]}>
            <Input placeholder="例如：压降泰国主力店营销费率并清理亏损 SKU" />
          </Form.Item>
          <Space style={{ width: '100%' }} size={8}>
            <Form.Item name="shop_name" label="关联店铺（选填）" style={{ flex: 1 }}>
              <Input placeholder="精确店名便于自动定位" />
            </Form.Item>
            <Form.Item name="sku" label="关联 SKU（选填）" style={{ flex: 1 }}>
              <Input placeholder="如 HZ-TH-1001" />
            </Form.Item>
          </Space>
          <Space style={{ width: '100%' }} size={8}>
            <Form.Item name="baseline_metric_label" label="基线指标名（选填）" style={{ flex: 1 }}>
              <Input placeholder="如 死库前毛利率" />
            </Form.Item>
            <Form.Item name="baseline_metric_value" label="基线数值（选填）" style={{ flex: 1 }}>
              <Input placeholder="如 -2.5%" />
            </Form.Item>
          </Space>
          <Form.Item name="deadline_days" label="截止期限（北京时间目标日 23:59）"
            rules={[{ required: true, type: 'integer', min: 1, max: 30, message: '请输入 1–30 的整数天数' }]}>
            <InputNumber min={1} max={30} addonAfter="天内" style={{ width: 160 }} />
          </Form.Item>
          <Form.Item name="note" label="整改要求说明（选填）">
            <Input.TextArea rows={2} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title="粘贴表格多行自动认人拆单" open={pasteOpen} confirmLoading={dispatching}
        onCancel={() => { if (!dispatching) setPasteOpen(false) }} onOk={() => submitDispatch(true)} okText="识别并拆单" width={620}>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 10, fontSize: 12 }}
          message="支持从 Excel / 钉钉表直接复制多行（按制表符或英文逗号分列：责任人, 店铺, SKU, 整改事项），未匹配在职花名册的行绝不生成无主单。"
        />
        <Form form={pasteForm} layout="vertical" disabled={dispatching}>
          <Form.Item name="deadline_days" label="统一截止期限"
            rules={[{ required: true, type: 'integer', min: 1, max: 14, message: '请输入 1–14 的整数天数' }]}>
            <InputNumber min={1} max={14} addonAfter="天内" style={{ width: 150 }} />
          </Form.Item>
          <Form.Item name="raw_text" label="粘贴明细行" rules={[{ required: true, whitespace: true, message: '请粘贴至少 1 行内容' }]}>
            <Input.TextArea rows={6} placeholder="张三, SH-TH-主力店, HZ-TH-1001, 压缩广告高耗词，将毛利回拉至 6% 以上" />
          </Form.Item>
        </Form>
        {pasteResult?.unmatched && pasteResult.unmatched.length > 0 && (
          <Alert
            type="warning"
            showIcon
            message={`以下 ${pasteResult.unmatched.length} 行未建单（请核对姓名或在职状态）`}
            description={pasteResult.unmatched.map((u) => `第 ${u.line} 行「${u.owner}」：${u.reason}`).join('；')}
          />
        )}
      </Modal>

      <Modal
        title={statusModal?.nextStatus === 'submitted' ? '提交验收 · 填写处理结果' : '退回重办 · 说明补充要求'}
        open={Boolean(statusModal)}
        onCancel={() => { if (!statusSaving) setStatusModal(null) }}
        onOk={handleConfirmStatusModal}
        confirmLoading={statusSaving}
        okText="确认提交"
      >
        <Form form={statusForm} layout="vertical">
          <Form.Item name="note" label="详细说明（至少 3 个字，追加记入时间线）" rules={[{ required: true, min: 3, message: '请填写至少 3 个字' }]}>
            <Input.TextArea rows={3} disabled={statusSaving} placeholder="请写明具体改价幅度、关停广告词或清仓动作" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title="申请延期闭环" open={Boolean(extModal)} onCancel={() => setExtModal(null)} onOk={handleCreateExtension} okText="提交审批">
        <Form form={extForm} layout="vertical">
          <Form.Item name="extra_days" label="申请顺延天数" rules={[{ required: true }]}>
            <InputNumber min={1} max={14} addonAfter="天" style={{ width: 150 }} />
          </Form.Item>
          <Form.Item name="reason" label="延期理由（至少 3 个字）" rules={[{ required: true, min: 3, transform: v => v?.trim(), message: '请写明延期理由' }]}>
            <Input.TextArea rows={3} placeholder="例如：当前大促锁价窗口，活动结束后立即改价并复核" />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  )
}

export default TasksConfirmPage
