import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckCircleOutlined,
  CheckSquareOutlined,
  CloseOutlined,
  ExportOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SearchOutlined,
} from '@ant-design/icons'
import { Alert, Badge, Button, Checkbox, Drawer, Empty, Form, Input, Modal, Select, Space, Spin, Tabs, Tag, Tooltip, Typography, message } from 'antd'
import { TodoCheck, TodoOrigin, TodoProgress, useTodoActions } from './shared/TodoActions'
import { apiFetch } from '../api/client'
import { useTaskItems } from '../api/hooks/useTasks'
import { useAuth } from '../context/AuthContext'
import type { ExtensionItemInfo, FloatingTodoItem, FloatingTodoSummary } from '../types/navigation'
import { SOURCE_CATEGORY_META, STATUS_META, formatBJ } from '../utils/format'

interface FloatingTodoDrawerProps {
  compact: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
  summary: FloatingTodoSummary | null
  error: Error | null
  loading: boolean
  activeTaskId: number | null
  focusTick?: number
  onClearActiveTask?: () => void
  onJumpToData: (item: FloatingTodoItem) => void
  onOpenFullTasks: (subtab: 'items' | 'review') => void
  onRefresh: () => void
}

type DrawerTabKey = 'my_todo' | 'to_verify' | 'extensions'

const SOURCE_OPTIONS = [
  { value: 'all', label: '全部来源' },
  ...Object.entries(SOURCE_CATEGORY_META).map(([k, v]) => ({ value: k, label: v.label })),
]

export const FloatingTodoDrawer: React.FC<FloatingTodoDrawerProps> = ({
  compact,
  open,
  onOpenChange,
  summary,
  error,
  loading,
  activeTaskId,
  focusTick,
  onClearActiveTask,
  onJumpToData,
  onOpenFullTasks,
  onRefresh,
}) => {
  const { user } = useAuth()
  const isSupPlus = Boolean(user?.can_dispatch)

  const [selectedTab, setSelectedTab] = useState<DrawerTabKey | null>(null)
  const [keyword, setKeyword] = useState('')
  const [sourceFilter, setSourceFilter] = useState('all')
  const [submittingId, setSubmittingId] = useState<number | null>(null)
  const listRef = useRef<HTMLDivElement>(null)

  const [noteModal, setNoteModal] = useState<{ item: FloatingTodoItem; nextStatus: 'submitted' | 'returned' } | null>(null)
  const [noteError, setNoteError] = useState('')
  const [noteForm] = Form.useForm()

  useEffect(() => {
    if (noteModal) {
      setNoteError('')
      noteForm.setFieldsValue({ note: '' })
    }
  }, [noteModal, noteForm])

  const myTodoTasks = summary?.my_todo_tasks || []
  const toVerifyTasks = summary?.to_verify_tasks || []
  const pendingExtensions = summary?.pending_extensions || []
  const totalCount = summary?.total_badge_count || 0

  // 摘要可能晚于用户信息返回。手动切换后轮询不得抢走当前页签。
  // 外部指定任务时撤销残留筛选；在当前列表点上一条、下一条则保留筛选。
  useEffect(() => {
    setSelectedTab(null)
    if (open && activeTaskId != null) {
      setKeyword('')
      setSourceFilter('all')
    }
  }, [open, focusTick])
  const defaultTab = toVerifyTasks.some((item) => item.id === activeTaskId)
    ? 'to_verify'
    : myTodoTasks.length ? 'my_todo' : toVerifyTasks.length ? 'to_verify' : pendingExtensions.length ? 'extensions' : 'my_todo'
  const drawerTab = isSupPlus ? selectedTab ?? defaultTab : 'my_todo'
  // 已派给别人的任务不计入「我要办」「我要验」。优先使用摘要，超出截断范围或已结单再补查。
  const direct = activeTaskId != null && !myTodoTasks.some(x => x.id === activeTaskId)
    && !(isSupPlus && toVerifyTasks.some(x => x.id === activeTaskId))
  const summaryTarget = direct ? summary?.open_tasks?.find(x => x.id === activeTaskId) : undefined
  const lookup = useTaskItems(
    { status_filter: 'all', source_category: 'all', overdue_only: false, search: '' },
    open && direct && !summaryTarget && Boolean(summary || error),
  )
  const target = summaryTarget ?? (direct && !lookup.isError && !lookup.isPlaceholderData && !lookup.isFetching
    ? lookup.data?.items.find(x => x.id === activeTaskId) : undefined)
  const lookingUp = !target && (loading || (!summary && !error) || lookup.isFetching || lookup.isPlaceholderData)

  const filterList = (list: FloatingTodoItem[]) => {
    const kw = keyword.trim().toLowerCase()
    return list.filter((x) => {
      if (sourceFilter !== 'all' && x.source_category !== sourceFilter) return false
      if (!kw) return true
      return (
        x.title.toLowerCase().includes(kw) ||
        x.sku.toLowerCase().includes(kw) ||
        x.shop_name.toLowerCase().includes(kw) ||
        x.assignee_name.toLowerCase().includes(kw)
      )
    })
  }

  const filteredMyTodo = useMemo(() => filterList(myTodoTasks), [myTodoTasks, keyword, sourceFilter])
  const filteredToVerify = useMemo(() => filterList(toVerifyTasks), [toVerifyTasks, keyword, sourceFilter])

  const currentNavList: FloatingTodoItem[] =
    drawerTab === 'my_todo' ? filteredMyTodo : drawerTab === 'to_verify' ? filteredToVerify : []

  const actions = useTodoActions(() => { onClearActiveTask?.(); onRefresh() })
  const verifying = drawerTab === 'to_verify'
  const eligible = currentNavList.filter(x => verifying ? x.allowed_actions.includes('verify') : x.can_quick_done)
  const checkedIds = eligible.filter(x => actions.selected.includes(x.id)).map(x => x.id)
  useEffect(() => { actions.setSelected([]) }, [drawerTab, keyword, sourceFilter, open])

  const activeIdx = currentNavList.findIndex((x) => x.id === activeTaskId)

  useEffect(() => {
    const list = listRef.current
    if (!open || !list || activeTaskId == null) return
    const card = list.querySelector('.wb-todo-card.active')
    if (direct) list.scrollTop = 0
    else if (card) list.scrollTop += card.getBoundingClientRect().top - list.getBoundingClientRect().top
  }, [open, direct, activeTaskId, activeIdx, focusTick])

  const handleStep = (delta: number) => {
    if (!currentNavList.length) return
    if (activeIdx === -1) {
      onJumpToData(currentNavList[0])
      return
    }
    const nextIdx = activeIdx + delta
    if (nextIdx >= currentNavList.length) {
      message.info('已是当前列表最后一条')
      return
    }
    if (nextIdx < 0) {
      message.info('已是当前列表第一条')
      return
    }
    onJumpToData(currentNavList[nextIdx])
  }

  const handleQuickStatus = async (item: FloatingTodoItem, nextStatus: string, note = '') => {
    setSubmittingId(item.id)
    try {
      await apiFetch(`/api/tasks/items/${item.id}/status`, {
        method: 'POST',
        body: { status: nextStatus, note },
      })
      message.success(
        nextStatus === 'in_progress'
          ? '已开始处理'
          : nextStatus === 'submitted'
            ? '已提交验收'
            : nextStatus === 'verified'
              ? '已验收闭环'
              : '已退回重办',
      )
      onRefresh()
      return true
    } catch (e: any) {
      const reason = e.message || '操作失败，请稍后重试'
      if (nextStatus === 'submitted' || nextStatus === 'returned') {
        setNoteError(reason)
      } else {
        message.error(reason)
      }
      return false
    } finally {
      setSubmittingId(null)
    }
  }

  const handleConfirmNoteModal = async (vals: { note: string }) => {
    if (!noteModal) return
    setNoteError('')
    if (!(await handleQuickStatus(noteModal.item, noteModal.nextStatus, vals.note))) return
    setNoteModal(null)
    noteForm.resetFields()
  }

  const handleDecideExt = async (ext: ExtensionItemInfo, decision: 'approved' | 'rejected') => {
    setSubmittingId(ext.id)
    try {
      await apiFetch(`/api/tasks/extensions/${ext.id}/decide`, {
        method: 'POST',
        body: { decision, decision_note: decision === 'approved' ? '同意延期闭环' : '请按原截止时间推进' },
      })
      message.success(decision === 'approved' ? '已同意延期' : '已驳回延期申请')
      onRefresh()
    } catch (e: any) {
      message.error(e.message || '审批失败')
    } finally {
      setSubmittingId(null)
    }
  }

  const renderTaskCard = (item: FloatingTodoItem) => {
    const isActive = item.id === activeTaskId
    const st = STATUS_META[item.status] || { label: item.status, color: 'default' }
    const cat = SOURCE_CATEGORY_META[item.source_category] || {
      label: item.source_category_label || '整改待办',
      color: 'default',
    }
    const allowed = item.status === 'verified' || item.status === 'failed_archived' ? [] : item.allowed_actions || []
    return (
      <div
        key={item.id}
        className={`wb-todo-card${isActive ? ' active' : ''}`}
        onClick={() => onJumpToData(item)}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, marginBottom: 4 }}>
          <Space size={4} wrap>
            {!direct && checkedIds.length > 0 && eligible.some(x => x.id === item.id) ? (
              <Checkbox aria-label={'选择 ' + item.title} checked={checkedIds.includes(item.id)} disabled={actions.busy}
                onClick={e => e.stopPropagation()}
                onChange={e => actions.setSelected(e.target.checked ? [...checkedIds, item.id] : checkedIds.filter(id => id !== item.id))} />
            ) : <TodoCheck item={item} actions={actions} />}
            <TodoOrigin item={item} />
            <Tag color={cat.color} style={{ margin: 0, fontSize: 10 }}>
              {cat.label}
            </Tag>
            <Tag color={st.color} style={{ margin: 0, fontSize: 10 }}>
              {st.label}
            </Tag>
            {item.is_overdue && (
              <Tag color="red" style={{ margin: 0, fontSize: 10 }}>
                已超期
              </Tag>
            )}
            {item.has_pending_extension && (
              <Tag color="gold" style={{ margin: 0, fontSize: 10 }}>
                延期中
              </Tag>
            )}
          </Space>
          {item.deadline_at && (
            <span
              className="wb-num"
              style={{ fontSize: 11, color: item.is_overdue ? 'var(--wb-danger-fg)' : 'var(--wb-text-3)' }}
            >
              {formatBJ(item.deadline_at, 'short')}
            </span>
          )}
        </div>

        <div className={actions.done.includes(item.id) ? 'wb-todo-completing' : undefined}
          style={{ fontWeight: 600, fontSize: 13, color: 'var(--wb-text)', lineHeight: 1.45, marginBottom: 4 }}>
          {item.title}
        </div>

        <div style={{ fontSize: 11, color: 'var(--wb-text-3)', marginBottom: 5 }}>
          {[item.assignee_name, item.country, item.shop_name, item.sku].filter(Boolean).join(' · ')}
        </div>

        {item.baseline_metric_value && (
          <div
            style={{
              fontSize: 11,
              color: 'var(--wb-text-2)',
              background: 'var(--wb-primary-bg)',
              border: '1px solid var(--wb-primary-border)',
              borderRadius: 'var(--wb-radius)',
              padding: '3px 8px',
              marginBottom: 6,
            }}
            className="wb-num"
          >
            {item.baseline_metric_label || '建单基线'}：
            <strong style={{ color: 'var(--wb-primary)' }}>{item.baseline_metric_value}</strong>
            {item.current_metric_value ? ` → ${item.current_metric_value}` : ''}
          </div>
        )}

        {(item.latest_submit_note || item.note) && (
          <div
            style={{
              fontSize: 11,
              color: 'var(--wb-text-2)',
              background: 'var(--wb-surface-subtle)',
              border: '1px solid var(--wb-border)',
              borderRadius: 'var(--wb-radius)',
              padding: '5px 8px',
              marginBottom: 6,
              lineHeight: 1.45,
            }}
          >
            <strong>{item.status === 'submitted' ? '运营整改说明：' : '最新记录：'}</strong>
            {item.status === 'submitted' ? item.latest_submit_note || item.note : item.note}
          </div>
        )}

        <div
          style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}
          onClick={(e) => e.stopPropagation()}
        >
          <Button
            size="small"
            type="link"
            style={{ padding: 0, fontSize: 12, fontWeight: 500 }}
            onClick={() => onJumpToData(item)}
          >
            {item.data_link?.label || '查看数据'} <ArrowRightOutlined />
          </Button>

          <Space size={4}>
            {allowed.includes('start') && (
              <Button
                size="small"
                icon={<PlayCircleOutlined />}
                loading={submittingId === item.id}
                onClick={() => handleQuickStatus(item, 'in_progress')}
              >
                开始
              </Button>
            )}
            {allowed.includes('submit') && (
              <Button
                size="small"
                type="primary"
                ghost
                loading={submittingId === item.id}
                onClick={() => {
                  setNoteModal({ item, nextStatus: 'submitted' })
                }}
              >
                提交验收
              </Button>
            )}
            {allowed.includes('verify') && (
              <Button
                size="small"
                type="primary"
                icon={<CheckCircleOutlined />}
                loading={submittingId === item.id}
                onClick={() => handleQuickStatus(item, 'verified')}
              >
                验收
              </Button>
            )}
            {allowed.includes('return') && (
              <Button
                size="small"
                danger
                ghost
                icon={<RollbackOutlined />}
                loading={submittingId === item.id}
                onClick={() => {
                  setNoteModal({ item, nextStatus: 'returned' })
                }}
              >
                退回
              </Button>
            )}
          </Space>
        </div>
      </div>
    )
  }

  const renderExtCard = (ext: ExtensionItemInfo) => (
    <div key={ext.id} className="wb-todo-card" style={{ cursor: 'default' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
        <Tag color="orange" style={{ margin: 0, fontSize: 11 }}>
          延期申请 · {ext.applicant_name}
        </Tag>
        <span className="wb-num" style={{ fontSize: 11, color: 'var(--wb-text-3)' }}>
          延至 {formatBJ(ext.new_deadline_at, 'date')}
        </span>
      </div>
      <div style={{ fontWeight: 600, fontSize: 13, color: 'var(--wb-text)', marginBottom: 4 }}>
        {ext.work_item_title}
      </div>
      <div style={{ fontSize: 12, color: 'var(--wb-text-2)', marginBottom: 8 }}>申请理由：{ext.reason}</div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 6 }}>
        <Button size="small" danger ghost loading={submittingId === ext.id} onClick={() => handleDecideExt(ext, 'rejected')}>
          驳回
        </Button>
        <Button size="small" type="primary" loading={submittingId === ext.id} onClick={() => handleDecideExt(ext, 'approved')}>
          同意延期
        </Button>
      </div>
    </div>
  )

  const filtering = Boolean(keyword.trim()) || sourceFilter !== 'all'
  const todoCount = filtering ? filteredMyTodo.length : summary?.my_todo_count ?? myTodoTasks.length
  const verifyCount = filtering ? filteredToVerify.length : summary?.to_verify_count ?? toVerifyTasks.length
  const extensionCount = summary?.pending_extension_count ?? pendingExtensions.length
  const shown = drawerTab === 'extensions' ? pendingExtensions.length : verifying ? toVerifyTasks.length : myTodoTasks.length
  const total = drawerTab === 'extensions' ? extensionCount : verifying ? summary?.to_verify_count : summary?.my_todo_count
  const tabItems = isSupPlus
    ? [
        { key: 'my_todo', label: `我要办 (${todoCount})` },
        { key: 'to_verify', label: `我要验 (${verifyCount})` },
        { key: 'extensions', label: `待批延期 (${extensionCount})` },
      ]
    : [{ key: 'my_todo', label: `我的待办 (${todoCount})` }]

  const content = (
        <aside className="wb-float-drawer" aria-label="待办速览浮窗">
          <div
            style={{
              padding: '12px 14px',
              borderBottom: '1px solid var(--wb-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
            }}
          >
            <Space size={8}>
              <CheckSquareOutlined style={{ color: 'var(--wb-primary)', fontSize: 15 }} />
              <span style={{ fontWeight: 700, fontSize: 14, color: 'var(--wb-text)' }}>待办速览</span>
              {totalCount > 0 && <Badge count={totalCount} size="small" />}
            </Space>
            <Space size={4}>
              <Tooltip title="刷新待办">
                <Button
                  size="small"
                  type="text"
                  aria-label="刷新待办"
                  icon={<ReloadOutlined spin={loading} />}
                  onClick={onRefresh}
                />
              </Tooltip>
              <Tooltip title="进入完整整改流转中心">
                <Button
                  size="small"
                  type="text"
                  icon={<ExportOutlined />}
                  onClick={() => onOpenFullTasks(!direct && drawerTab === 'extensions' ? 'review' : 'items')}
                >
                  完整页
                </Button>
              </Tooltip>
              <Tooltip title="收起待办浮窗">
                <Button
                  size="small"
                  type="text"
                  aria-label="收起待办浮窗"
                  icon={<CloseOutlined />}
                  onClick={() => onOpenChange(false)}
                />
              </Tooltip>
            </Space>
          </div>

          <div style={{ padding: '6px 14px' }}><TodoProgress data={summary?.today_progress} /></div>
          {direct ? (
            <div style={{ padding: '8px 12px', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <strong className="wb-num">定位待办 #{activeTaskId}</strong>
              <Button size="small" type="link" onClick={onClearActiveTask}>返回列表</Button>
            </div>
          ) : (
          <>
          <div
            style={{
              padding: '8px 14px',
              background: 'var(--wb-surface-subtle)',
              borderBottom: '1px solid var(--wb-border)',
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            <div style={{ fontSize: 11, color: 'var(--wb-text-2)' }}>
              {compact ? '点待办查看关联数据，返回待办可继续处理。' : '点任意待办自动在左侧定位数据并高亮；支持按来源筛选与「下一条」连续巡检。'}
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              <Select
                size="small"
                value={sourceFilter}
                onChange={setSourceFilter}
                style={{ width: 132, flexShrink: 0 }}
                popupMatchSelectWidth={190}
                options={SOURCE_OPTIONS}
              />
              <Input
                size="small"
                allowClear
                prefix={<SearchOutlined style={{ color: 'var(--wb-text-3)' }} />}
                placeholder="筛 SKU / 店铺 / 标题"
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
            </div>
          </div>

          <div style={{ padding: '0 12px' }}>
            <Tabs
              size="small"
              activeKey={drawerTab}
              onChange={(k) => { setSelectedTab(k as DrawerTabKey); onClearActiveTask?.() }}
              style={{ marginBottom: 4 }}
              items={tabItems}
            />
            {!direct && total !== undefined && total > shown && (
              <Space size={4} wrap>
                <span>共 {total} 项，浮窗仅显示前 {shown} 项{filtering && drawerTab !== 'extensions' ? '，筛选仅限当前列表' : ''}</span>
                <Button size="small" type="link" onClick={() => onOpenFullTasks(drawerTab === 'extensions' ? 'review' : 'items')}>查看全部</Button>
              </Space>
            )}
            {eligible.length > 0 && (
              <Space wrap size={8} style={{ marginBottom: 6 }}>
                <Checkbox checked={checkedIds.length === eligible.length} disabled={actions.busy}
                  indeterminate={checkedIds.length > 0 && checkedIds.length < eligible.length}
                  onChange={e => actions.setSelected(e.target.checked ? eligible.map(x => x.id) : [])}>
                  全选当前页
                </Checkbox>
                <Button size="small" type="primary" disabled={!checkedIds.length} loading={actions.busy && !!checkedIds.length}
                  onClick={() => actions.run(checkedIds, verifying ? 'verify' : 'quick_done')}>
                  {verifying ? '一键验收' : '一键已办'}（{checkedIds.length}）
                </Button>
              </Space>
            )}
          </div>
          </>
          )}

          <div ref={listRef} style={{ flex: 1, overflowY: 'auto', padding: '4px 12px 12px' }}>
            {error && (
              <Alert
                type="error"
                showIcon
                message={summary ? '待办刷新失败，保留上次结果' : '待办加载失败'}
                description={error.message}
                action={<Button size="small" loading={loading} onClick={onRefresh}>重试</Button>}
              />
            )}
            <Spin spinning={loading || (direct && lookingUp)}>
              {direct ? (
                lookingUp ? <div style={{ minHeight: 100 }} role="status">正在定位待办…</div>
                  : target ? renderTaskCard(target)
                  : lookup.isError ? (
                    <Alert type="error" showIcon message="待办详情加载失败"
                      action={<Button size="small" onClick={() => lookup.refetch()}>重试</Button>} />
                  ) : (
                    <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该待办不存在或当前账号无权查看" />
                  )
              ) : !summary ? (loading && <div style={{ minHeight: 100 }} />) : drawerTab === 'extensions' ? (
                pendingExtensions.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无待审批延期申请" style={{ marginTop: 40 }} />
                ) : (
                  pendingExtensions.map(renderExtCard)
                )
              ) : !verifying && !summary.my_todo_count && summary.today_progress?.completed_today ? null
                : currentNavList.length === 0 ? (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={drawerTab === 'my_todo' ? '当前暂无需要处理的待办' : '暂无待验收的下属整改单'}
                  style={{ marginTop: 40 }}
                />
              ) : (
                currentNavList.map(renderTaskCard)
              )}
            </Spin>
          </div>

          {summary && !direct && drawerTab !== 'extensions' && (
            <div
              style={{
                padding: '10px 14px',
                borderTop: '1px solid var(--wb-border)',
                background: 'var(--wb-surface-subtle)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
              }}
            >
              <Button
                size="small"
                icon={<ArrowLeftOutlined />}
                disabled={currentNavList.length <= 1 || activeIdx <= 0}
                onClick={() => handleStep(-1)}
              >
                上一条
              </Button>
              <Typography.Text type="secondary" style={{ fontSize: 12 }} className="wb-num">
                {currentNavList.length === 0
                  ? '0 / 0'
                  : activeIdx >= 0
                    ? `第 ${activeIdx + 1} / ${currentNavList.length} 条`
                    : `共 ${currentNavList.length} 条`}
              </Typography.Text>
              <Button
                size="small"
                type="primary"
                ghost
                disabled={currentNavList.length === 0}
                onClick={() => handleStep(1)}
              >
                下一条 <ArrowRightOutlined />
              </Button>
            </div>
          )}
        </aside>
  )

  return (
    <>
      {compact ? (
        <Drawer
          open={open}
          width="100%"
          closable={false}
          styles={{ body: { padding: 0 } }}
          onClose={() => onOpenChange(false)}
          aria-label="待办速览"
        >
          {content}
        </Drawer>
      ) : open && content}

      <Modal
        title={noteModal?.nextStatus === 'submitted' ? '提交验收 · 填写整改动作' : '退回重办 · 说明需补充事项'}
        open={Boolean(noteModal)}
        onCancel={() => { if (submittingId === null) setNoteModal(null) }}
        onOk={() => noteForm.submit()}
        cancelButtonProps={{ disabled: submittingId !== null }}
        confirmLoading={Boolean(submittingId)}
        okText={noteModal?.nextStatus === 'submitted' ? '确认提交验收' : '确认退回'}
      >
        <div
          style={{
            marginBottom: 10,
            padding: '8px 10px',
            background: 'var(--wb-surface-subtle)',
            borderRadius: 'var(--wb-radius)',
            fontSize: 12,
          }}
        >
          <strong>{noteModal?.item?.title}</strong>
        </div>
        {noteError && <Alert showIcon type="error" message={noteError} style={{ marginBottom: 12 }} />}
        <Form form={noteForm} layout="vertical" onFinish={handleConfirmNoteModal}>
          <Form.Item
            name="note"
            label={
              noteModal?.nextStatus === 'submitted'
                ? '具体处理动作（改价幅度、广告调整、刊登或清仓动作）'
                : '退回原因（将记录在时间线，不覆盖运营说明）'
            }
            rules={[{ required: true, min: 3, message: '请填写至少 3 个字的说明' }]}
          >
            <Input.TextArea
              rows={3}
              placeholder={
                noteModal?.nextStatus === 'submitted'
                  ? '例如：已关闭 3 组高耗词并将售价上调 6%，预计明日毛利回正至 5% 以上'
                  : '例如：营销费率仍高于均值，请补充关闭的高耗词与预算上限'
              }
            />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}
