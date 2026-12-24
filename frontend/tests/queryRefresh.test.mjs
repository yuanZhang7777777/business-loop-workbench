import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { QueryClient, QueryObserver } from '@tanstack/react-query'
import ts from 'typescript'

const source = path => readFileSync(new URL('../src/' + path, import.meta.url), 'utf8')
const noop = () => {}
function callback(client, code, name, additions = {}) {
  const vars = { queryClient: client, user: { id: 7 }, useCallback: fn => fn, activePage: 'perf.shops',
    clearDeepLinkTaskId: noop, setActiveTaskId: noop, setTaskFocusTick: noop, setDrawerOpen: noop, ...additions }
  const js = ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  return new Function(...Object.keys(vars), js + ';return ' + name)(...Object.values(vars))
}

const floating = ['tasks', 'floating-summary', 7]
test('C07 plugin dispatch passes the full ERP alias to the modal', () => {
  const page = source('pages/pallet/PanelTrendPluginPage.tsx')
  const code = page.slice(page.indexOf('const PLUGIN_SOURCE'), page.indexOf('export const PanelTrendPluginPage')) +
    page.slice(page.indexOf('  const handlePluginDispatch'), page.indexOf('  const latestDay ='))
  let draft
  const dispatch = callback(null, code, 'handlePluginDispatch', {
    user: { role: 'manager' }, COUNTRY_CN: { TH: '泰国' }, readyInfo: null, statusData: null,
    setDispatchTargets: rows => { draft = rows[0] }, setDispatchOpen: noop,
  })
  for (const seller of ['合成运营甲(TH)', '合成运营甲（站点）']) {
    dispatch({ seller, country: '泰国', sku: 'SYN-ALIAS', metrics: { latestTurnover: 110 } })
    assert.equal(draft.extra.seller, seller)
    assert.equal(draft.assignee_name, seller)
    assert.ok(draft.ref_key.endsWith(':' + seller))
  }
})

for (const warm of [true, false]) {
  test('C10 consecutive writes refresh latest data, warm=' + warm, async () => {
    const client = new QueryClient()
    const app = source('App.tsx')
    const refresh = callback(client, app.slice(app.indexOf('  const notifyTodoChanged'),
      app.indexOf('  const handleJumpFromTodo')), 'notifyTodoChanged')
    if (warm) client.setQueryData(floating, 0)
    let commits = 0
    const launches = []
    let release
    const blocked = new Promise(resolve => { release = resolve })
    const observer = new QueryObserver(client, { queryKey: floating, staleTime: Infinity, queryFn: async () => {
      const value = commits
      launches.push(value)
      await blocked
      return value
    } })
    const stop = observer.subscribe(noop)
    try {
      refresh([++commits])
      refresh([++commits])
      release()
      await new Promise(resolve => setImmediate(resolve))
      assert.equal(client.getQueryData(floating), 2)
      assert.deepEqual(launches, warm ? [1, 2] : [0, 1, 2])
    } finally {
      stop()
      client.clear()
    }
  })
}

test('C10 dispatch pages delegate one refresh per successful write', () => {
  const client = new QueryClient()
  const app = source('App.tsx')
  const onTaskCreated = callback(client, app.slice(app.indexOf('  const notifyTodoChanged'),
    app.indexOf('  const handleJumpFromTodo')), 'notifyTodoChanged')
  const invalidations = []
  const invalidate = client.invalidateQueries.bind(client)
  client.invalidateQueries = filters => { invalidations.push(filters); return invalidate(filters) }
  for (const page of ['performance/ShopsPage', 'pallet/SkuPalletPage', 'pallet/PalletHealthPage',
    'pallet/RepricingTrackingPage', 'pallet/ClearancePage', 'losses/ShippedLossPage',
    'losses/UnshippedAutomationPage', 'losses/components/ShippedAutoRepricePanel']) {
    const code = source('pages/' + page + '.tsx')
    const start = code.indexOf('  const handleDispatchDone')
    const done = callback(client, code.slice(start, code.indexOf('\n  }', start) + 4), 'handleDispatchDone',
      { onTaskCreated, setSelectedKeys: noop })
    invalidations.length = 0
    done([1])
    assert.equal(invalidations.length, 1, page)
    assert.equal(invalidations[0].predicate({ queryKey: floating }), true)
    assert.equal(invalidations[0].predicate({ queryKey: ['tasks', 'assignees', 7] }), false)
    assert.equal(invalidations[0].predicate({ queryKey: ['tasks', 'items', 8] }), false)
  }
  client.clear()
})

for (const modal of ['CreateUserModal', 'EditUserModal', 'DeactivateUserModal', 'handleSupervisorChange']) {
  test('C11 ' + modal + ' refreshes role-scoped data', async () => {
    const client = new QueryClient()
    const admin = source('pages/admin/AdminSettingsPage.tsx')
    const supervisor = modal === 'handleSupervisorChange'
    const name = supervisor ? modal : admin.split('<' + modal)[1].split('/>')[0].match(/onSuccess=\{(\w+)\}/)[1]
    let code = admin.slice(admin.indexOf('  const loadAll'), admin.indexOf('  const missing'))
    if (supervisor) code += admin.slice(admin.indexOf('  const handleSupervisorChange'), admin.indexOf('  const handleResetPassword'))
    const refresh = callback(client, code, name, { apiFetch: async () => ({}), message: { success: noop } })
    const keys = [floating, ['tasks', 'assignees', 7], ['dashboard', 'overview', 7],
      ['plugins', 'sku-panel-status', 7], ['admin-settings', 7, 'org/tree'], ['pallet', 'health', 7]]
    for (const key of keys) client.setQueryData(key, 1)
    try {
      await refresh()
      for (const key of keys) assert.equal(client.getQueryState(key).isInvalidated, true, key.join('/'))
    } finally {
      client.clear()
    }
  })
}
