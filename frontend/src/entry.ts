import { ApiError } from './api/client'
import { fetchSession, insecureConnection, loginSession, type SessionInfo } from './api/auth'

// 服务器只提供启动提示。有 Cookie 仍须经过 /me 验证，不把账号或票据写入 HTML。
const page = document.documentElement
const form = document.querySelector<HTMLFormElement>('#entry-form')!
const fields = form.querySelector('fieldset')!
const account = form.querySelector<HTMLInputElement>('#entry-user')!
const password = form.querySelector<HTMLInputElement>('#entry-password')!
const toggle = form.querySelector<HTMLButtonElement>('[aria-controls="entry-password"]')!
const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]')!
const status = document.getElementById('entry-status')!
const error = document.getElementById('entry-error')!
const retry = document.getElementById('entry-retry')!
document.getElementById('entry')!.dataset.ready = 'true'
document.getElementById('entry-warning')!.hidden = !insecureConnection
retry.hidden = true

const loadWorkbench = () => import('./main')

// 用户开始填写时并行下载。网络节省模式下等认证通过再下载，失败由正式挂载处理。
function warmWorkbench() {
  const connection = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection
  if (connection?.saveData) return
  void loadWorkbench().catch(() => {})
  // 默认落地页和主程序并行下载。只预取静态代码，认证完成前不请求业务数据。
  const route = location.hash.split('?')[0]
  if (!route || route === '#/' || route === '#/perf/overview') {
    void import('./pages/performance/OverviewPage').catch(() => {})
  }
}

async function openWorkbench(session?: SessionInfo) {
  form.hidden = true
  status.textContent = '正在加载工作台…'
  const slow = window.setTimeout(() => {
    status.textContent = '工作台仍在加载，可继续等待或重新加载。'
    retry.hidden = false
  }, 8000)
  try {
    const { mountWorkbench } = await loadWorkbench()
    mountWorkbench(session)
  } catch {
    status.textContent = ''
    error.textContent = '工作台加载失败，请检查网络后重新加载。'
    retry.hidden = false
  } finally {
    window.clearTimeout(slow)
  }
}

function showLogin(message = '') {
  page.dataset.entry = 'login'
  status.textContent = ''
  error.textContent = message
  submit.textContent = '登录'
  fields.disabled = submit.disabled = false
}

async function authenticate(restoring: boolean) {
  const controller = new AbortController()
  const timeout = window.setTimeout(() => controller.abort(), 20000)
  try {
    const session = restoring
      ? await fetchSession(controller.signal)
      : await loginSession(account.value.trim(), password.value, controller.signal)
    if (!session?.user) throw new Error('invalid session')
    password.value = ''
    void openWorkbench(session)
  } catch (err) {
    if (!restoring) {
      showLogin(err instanceof ApiError ? err.message : '登录请求未完成，请检查网络后重试。')
    } else if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      showLogin(err.message)
    } else {
      status.textContent = ''
      error.textContent = '暂时无法确认登录状态，请重新加载。'
      retry.hidden = false
    }
  } finally {
    window.clearTimeout(timeout)
  }
}

toggle.onclick = () => {
  const reveal = password.type === 'password'
  password.type = reveal ? 'text' : 'password'
  toggle.textContent = reveal ? '隐藏' : '显示'
  toggle.setAttribute('aria-label', reveal ? '隐藏密码' : '显示密码')
}

form.addEventListener('input', warmWorkbench, { once: true })
form.onsubmit = (event) => {
  event.preventDefault()
  if (submit.disabled) return
  if (!account.value.trim()) {
    error.textContent = '请输入姓名账号'
    account.focus()
    return
  }
  fields.disabled = submit.disabled = true
  submit.textContent = '正在登录…'
  error.textContent = ''
  void authenticate(false)
}

if (page.dataset.entry === 'login') {
  showLogin()
} else if (page.dataset.entry === 'session') {
  status.textContent = '正在确认登录状态…'
  warmWorkbench()
  void authenticate(true)
} else {
  // 开发模式、Vite 代理或未提供启动提示的旧版后端继续走完整的身份检测和演示入口。
  void openWorkbench()
}
