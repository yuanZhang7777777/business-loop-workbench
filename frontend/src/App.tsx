import React, { Suspense, useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useQueryClient, type QueryFilters } from '@tanstack/react-query'
import { Alert, Form, Input, Modal, Spin, message } from 'antd'
import { insecureConnection } from './api/auth'
import { apiFetch } from './api/client'
import { useFloatingTodoSummary } from './api/hooks/useTasks'
import { PAGE_COMPONENTS } from './app/pageRegistry'
import { isPageKey, mapLegacyTabToPage } from './app/routes'
import { AppLayout } from './components/AppLayout'
import { TodoCelebration } from './components/shared/TodoCelebration'
import { FloatingTodoDrawer } from './components/FloatingTodoDrawer'
import { RoleGuideModal } from './components/RoleGuideModal'
import { ErrorState, PageSkeleton } from './components/shared'
import { useAuth } from './context/AuthContext'
import { useGlobalFilter } from './context/GlobalFilterContext'
import type { DataFreshnessInfo, FloatingTodoItem, PageKey } from './types/navigation'
import { LoginPage } from './pages/LoginPage'

const narrowScreen = window.matchMedia('(max-width: 1119px)')
function subscribeScreen(onChange: () => void) {
  narrowScreen.addEventListener('change', onChange)
  return () => narrowScreen.removeEventListener('change', onChange)
}

// lazy 组件会缓存失败的导入。只隔离当前页面，刷新时保留地址中的任务深链。
class PageBoundary extends React.Component<React.PropsWithChildren, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div role="alert">
        <ErrorState
          title="页面加载失败"
          error="请检查网络后点击重试刷新页面，或先从导航切换到其他页面。"
          onRetry={() => window.location.reload()}
        />
      </div>
    )
  }
}

export default function App() {
  const { user, loading, devQuickLogin, refreshMe } = useAuth()
  const canEnter = Boolean(user)
  const compact = useSyncExternalStore(subscribeScreen, () => narrowScreen.matches)
  const queryClient = useQueryClient()
  const {
    activePage,
    navigate,
    setFocus,
    deepLinkTaskId,
    clearDeepLinkTaskId,
  } = useGlobalFilter()

  const [drawerOpen, setDrawerOpen] = useState(false)
  const [activeTaskId, setActiveTaskId] = useState<number | null>(null)
  const [taskFocusTick, setTaskFocusTick] = useState(0)
  const [freshness, setFreshness] = useState<DataFreshnessInfo | null>(null)
  const [guideOpen, setGuideOpen] = useState(false)

  const [passwordOpen, setPasswordOpen] = useState(false)
  const autoOpenedForUserRef = useRef<number | null>(null)

  const [pwdForm] = Form.useForm()
  const [savingPwd, setSavingPwd] = useState(false)
  const {
    data: todoSummary = null,
    isFetching: todoLoading,
    error: todoError,
    refetch: refetchTodoSummary,
  } = useFloatingTodoSummary(canEnter)

  const remaining = todoSummary?.my_todo_count
  const previousCount = useRef(remaining)
  const [celebrate, setCelebrate] = useState(false)
  useEffect(() => {
    if (remaining === undefined) return
    if (remaining > 0) setCelebrate(false)
    else if (previousCount.current && todoSummary?.today_progress?.completed_today) setCelebrate(true)
    previousCount.current = remaining
  }, [remaining, todoSummary?.today_progress?.completed_today])

  // 运营有未办待办时首次登录自动展开右侧浮窗
  useEffect(() => {
    if (
      canEnter && user &&
      user.role === 'operator' &&
      todoSummary &&
      todoSummary.total_badge_count > 0 &&
      autoOpenedForUserRef.current !== user.id
    ) {
      autoOpenedForUserRef.current = user.id
      setDrawerOpen(true)
    }
  }, [canEnter, user, todoSummary])

  // 账号切换由 GlobalFilterProvider 按身份重新挂载，刷新指引状态不应打断待办定位。
  useEffect(() => {
    if (user && !devQuickLogin && !user.has_seen_guide) {
      setGuideOpen(true)
    }
  }, [user?.id, user?.has_seen_guide, devQuickLogin])

  const clearActiveTask = useCallback(() => {
    setActiveTaskId(null)
    clearDeepLinkTaskId()
  }, [clearDeepLinkTaskId])

  const changeDrawerOpen = useCallback((open: boolean) => {
    setDrawerOpen(open)
    if (!open) clearActiveTask()
  }, [clearActiveTask])

  // 响应 Hermes 机器人深链 #/tasks/:id
  useEffect(() => {
    if (canEnter && deepLinkTaskId) {
      setActiveTaskId(deepLinkTaskId)
      setTaskFocusTick((t) => t + 1)
      setDrawerOpen(true)
    }
  }, [canEnter, deepLinkTaskId])

  const notifyTodoChanged = useCallback(
    (createdIds?: number[]) => {
      const affected: QueryFilters = {
        predicate: ({ queryKey: [area, key, owner] }) => {
          if (area === 'tasks') return owner === user?.id && key !== 'assignees'
          if (area === 'dashboard') {
            return owner === user?.id && [
              'shops', 'skus', 'losses', 'cockpit/insights', 'cockpit/refund-skus', 'cockpit/heatmap',
            ].includes(String(key))
          }
          return (area === 'pallet' && (key === 'health' || key === 'repricing-exceptions'))
            || (area === 'losses' && key === 'unshipped-automation')
            || (area === 'automation' && (key === 'shipped-automation-items' || key === 'shipped-automation'))
        },
      }
      // 首次加载尚无缓存时，单独 invalidate 会复用写入前的在途请求。
      void queryClient.cancelQueries(affected)
      void queryClient.invalidateQueries(affected)
      if (createdIds && createdIds.length > 0) {
        clearDeepLinkTaskId()
        setActiveTaskId(createdIds[0])
        setTaskFocusTick((t) => t + 1)
        setDrawerOpen(true)
      }
    },
    [queryClient, user?.id, clearDeepLinkTaskId],
  )

  const handleJumpFromTodo = useCallback(
    (item: FloatingTodoItem, fromDrawer = false) => {
      const link = item.data_link
      const targetPage: PageKey =
        link?.page && isPageKey(link.page) ? link.page : mapLegacyTabToPage(link?.tab)

      // 复盘仅回查业务数据，避免浮窗显示另一条未结待办。
      const keepDrawer = !compact && item.status !== 'verified' && item.status !== 'failed_archived'
      autoOpenedForUserRef.current = user?.id ?? null
      setActiveTaskId(keepDrawer ? item.id : null)
      if (keepDrawer && !fromDrawer) setTaskFocusTick((t) => t + 1)
      setDrawerOpen(keepDrawer)
      setFocus({
        page: targetPage,
        search: link?.search || undefined,
        scene: link?.scene || undefined,
        country: link?.country || item.country || undefined,
        highlight: link?.highlight || undefined,
        runDay: link?.run_day || undefined,
        shift: link?.shift || undefined,
        sourceTaskId: item.id,
        sourceTitle: item.title,
      })
    },
    [setFocus, compact, user?.id],
  )

  const handleFocusTaskInDrawer = useCallback(
    (taskId: number) => {
      clearDeepLinkTaskId()
      setActiveTaskId(taskId)
      setTaskFocusTick((t) => t + 1)
      setDrawerOpen(true)
      refetchTodoSummary()
    },
    [refetchTodoSummary, clearDeepLinkTaskId],
  )

  const handleOpenFullTasks = useCallback(
    (subtab: 'items' | 'review' = 'items') => {
      if (compact) changeDrawerOpen(false)
      navigate(subtab === 'review' ? 'tasks.review' : 'tasks.items')
    },
    [navigate, compact, changeDrawerOpen],
  )

  const handleCloseGuide = async () => {
    setGuideOpen(false)
    if (user && !user.has_seen_guide) {
      try {
        await apiFetch('/api/auth/mark-guide-seen', { method: 'POST' })
        refreshMe()
      } catch {
        // ignore
      }
    }
  }

  const changePassword = async (vals: { old_password: string; new_password: string; confirm_password: string }) => {
    if (vals.new_password !== vals.confirm_password) {
      pwdForm.setFields([{ name: 'confirm_password', errors: ['两次输入的新密码不一致'] }])
      return
    }
    setSavingPwd(true)
    try {
      await apiFetch('/api/auth/change-password', {
        method: 'POST',
        body: { old_password: vals.old_password, new_password: vals.new_password },
      })
      message.success('个人密码已修改')
      setPasswordOpen(false)
      pwdForm.resetFields()
      await refreshMe()
    } catch (e: any) {
      pwdForm.setFields([{ name: 'old_password', errors: [e.message || '修改密码失败'] }])
    } finally {
      setSavingPwd(false)
    }
  }

  if (loading) {
    return (
      <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <Spin size="large" tip="正在加载经营闭环工作台..." />
      </div>
    )
  }

  if (!user) {
    return <LoginPage />
  }

  const ActivePageComponent = PAGE_COMPONENTS[activePage] || PAGE_COMPONENTS['perf.overview']

  return (
    <>
      <AppLayout
        onChangePassword={() => setPasswordOpen(true)}
        compact={compact}
        activePage={activePage}
        onSelectPage={navigate}
        todoBadgeCount={todoSummary?.total_badge_count || 0}
        drawerOpen={drawerOpen}
        onToggleDrawer={() => changeDrawerOpen(!drawerOpen)}
        onOpenGuide={() => setGuideOpen(true)}
        freshness={freshness}
      >
        <PageBoundary key={`${user.id}:${activePage}`}>
          <Suspense fallback={<PageSkeleton variant="page" />}>
            <ActivePageComponent
              onTaskCreated={notifyTodoChanged}
              onFocusTask={handleFocusTaskInDrawer}
              onFreshnessUpdate={setFreshness}
              onJumpToData={handleJumpFromTodo}
              initialSubtab={activePage === 'tasks.review' ? 'review' : 'items'}
            />
          </Suspense>
        </PageBoundary>
      </AppLayout>

      {celebrate && <TodoCelebration />}
      <FloatingTodoDrawer
        key={user.id}
        compact={compact}
        open={drawerOpen}
        onOpenChange={changeDrawerOpen}
        summary={todoSummary}
        error={todoError}
        loading={todoLoading}
        activeTaskId={activeTaskId}
        focusTick={taskFocusTick}
        onClearActiveTask={clearActiveTask}
        onJumpToData={(item) => handleJumpFromTodo(item, true)}
        onOpenFullTasks={handleOpenFullTasks}
        onRefresh={() => notifyTodoChanged()}
      />

      <Modal
        title="修改密码"
        open={passwordOpen}
        closable={!savingPwd}
        keyboard={!savingPwd}
        maskClosable={false}
        cancelButtonProps={{ disabled: savingPwd }}
        onCancel={() => { pwdForm.resetFields(); setPasswordOpen(false) }}
        okText="保存新密码"
        confirmLoading={savingPwd}
        onOk={() => pwdForm.submit()}
      >
        {!devQuickLogin && insecureConnection && (
          <Alert type="warning" showIcon message="当前连接未加密，请勿使用其他系统的密码。" />
        )}
        <Form form={pwdForm} layout="vertical" onFinish={changePassword} preserve={false}>
          <Form.Item name="old_password" label="当前密码" rules={[{ required: true, message: '请输入当前密码' }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Form.Item name="new_password" label="设置新密码" rules={[{ required: true, min: 8, message: '至少 8 位且包含字母与数字' }]}>
            <Input.Password autoComplete="new-password" placeholder="至少 8 位，同时包含字母与数字" />
          </Form.Item>
          <Form.Item name="confirm_password" label="再次确认新密码" rules={[{ required: true, message: '请再次输入新密码' }]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
        </Form>
      </Modal>
      <RoleGuideModal open={guideOpen} role={user.role} onClose={handleCloseGuide} />
    </>
  )
}
