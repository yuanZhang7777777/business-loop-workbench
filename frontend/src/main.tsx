import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ConfigProvider, unstableSetRender } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import type { SessionInfo } from './api/auth'
import { AuthProvider } from './context/AuthContext'
import { GlobalFilterProvider } from './context/GlobalFilterContext'
import './styles/tokens.css'
import './index.css'

// Ant Design 5 的静态 message、Modal 等仍从 react-dom 查找旧版 render。
const roots = new WeakMap<Element | DocumentFragment, ReactDOM.Root>()
unstableSetRender((node, container) => {
  const root = roots.get(container) ?? ReactDOM.createRoot(container)
  roots.set(container, root)
  root.render(node)
  return async () => {
    await Promise.resolve()
    root.unmount()
    roots.delete(container)
  }
})

const createQueryClient = () => new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 60_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
})

// AuthProvider 在身份或权限变化时重新挂载这一层，旧请求只能写回其原本的缓存。
const SessionQueries = ({ children }: React.PropsWithChildren) => {
  const [client] = React.useState(createQueryClient)
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

export const mountWorkbench = (initialSession?: SessionInfo) => ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <AuthProvider initialSession={initialSession}>
      <ConfigProvider
        locale={zhCN}
        theme={{
          token: {
            colorPrimary: '#5c4ce6',
            colorPrimaryHover: '#4c3cd6',
            colorPrimaryActive: '#4334bf',
            colorLink: '#5c4ce6',
            colorLinkHover: '#4c3cd6',
            colorSuccess: '#16a36a',
            colorWarning: '#e5930c',
            colorError: '#e5484d',
            borderRadius: 7,
            borderRadiusLG: 10,
            borderRadiusSM: 5,
            fontSize: 13,
            colorBgLayout: '#ffffff',
            colorBgContainer: '#ffffff',
            colorBorder: '#e8eaef',
            colorBorderSecondary: '#f2f3f6',
            colorText: '#18191f',
            colorTextSecondary: '#555866',
            colorTextTertiary: '#6b6f7e',
            controlOutline: 'rgba(92, 76, 230, 0.14)',
            boxShadowSecondary: '0 8px 24px rgba(24, 25, 31, 0.08)',
            fontFamily:
              "'Inter', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Microsoft YaHei', 'Segoe UI', sans-serif",
          },
          components: {
            Table: {
              cellPaddingBlockSM: 9,
              cellPaddingInlineSM: 10,
              headerBg: '#ffffff',
              headerColor: '#6b6f7e',
              headerSplitColor: 'transparent',
              borderColor: '#f2f3f6',
              rowHoverBg: '#f8f9fb',
              footerBg: '#f8f9fb',
            },
            Card: {
              paddingLG: 16,
              borderRadiusLG: 10,
              headerBg: '#ffffff',
              headerHeightSM: 42,
            },
            Button: {
              defaultBorderColor: '#e8eaef',
              defaultColor: '#18191f',
              primaryShadow: 'none',
              defaultShadow: 'none',
              dangerShadow: 'none',
            },
            Tabs: {
              inkBarColor: '#5c4ce6',
              itemSelectedColor: '#5c4ce6',
              itemHoverColor: '#18191f',
              itemColor: '#6b6f7e',
            },
            Segmented: {
              trackBg: '#f4f5f8',
              itemSelectedBg: '#ffffff',
              itemSelectedColor: '#18191f',
              itemColor: '#555866',
            },
            Tag: {
              borderRadiusSM: 5,
            },
            Modal: {
              borderRadiusLG: 10,
            },
            Drawer: {
              paddingLG: 18,
            },
          },
        }}
      >
        <SessionQueries>
          <GlobalFilterProvider>
            <App />
          </GlobalFilterProvider>
        </SessionQueries>
      </ConfigProvider>
    </AuthProvider>
  </React.StrictMode>,
)
