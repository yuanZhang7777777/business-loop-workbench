import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpOutlined, LinkOutlined } from '@ant-design/icons'
import { Button, Popover, Tag } from 'antd'
import { apiFetch } from '../api/client'
import { useAuth } from '../context/AuthContext'
import './portalMenu.css'

interface PortalLink {
  id: number
  category: string
  name: string
  url: string
  description: string
  badge: string
}

export const PORTAL_CATEGORIES: Record<string, string> = {
  company_system: 'ERP 与业务系统',
  internal_tool: '数据与工具',
  online_sheet: '在线表格',
}

export function PortalMenu({ compact }: { compact: boolean }) {
  const { user } = useAuth()
  const [open, setOpen] = useState(false)
  const links = useQuery({
    queryKey: ['portal-links', user?.id],
    queryFn: () => apiFetch<{ items: PortalLink[] }>('/api/portal/links'),
    enabled: open && !!user,
    staleTime: 30_000,
    retry: false,
  })
  const items = links.data?.items ?? []
  const content = (
    <div className="wb-portal-menu">
      {links.isLoading ? <span role="status">正在读取入口…</span>
        : links.isError ? <div role="alert">入口加载失败 <Button size="small" onClick={() => links.refetch()}>重试</Button></div>
        : !items.length ? <span>暂未配置入口，请联系管理员。</span>
        : Object.entries(PORTAL_CATEGORIES).map(([key, label]) => {
            const group = items.filter(item => item.category === key)
            if (!group.length) return null
            return (
              <section key={key} aria-label={label}>
                <h3>{label}</h3>
                {group.map(item => (
                  <a key={item.id} href={item.url} target="_blank" rel="noopener noreferrer" onClick={() => setOpen(false)}>
                    <span>{item.name}{item.description && <small>{item.description}</small>}</span>
                    {item.badge && <Tag>{item.badge}</Tag>}
                    <ArrowUpOutlined rotate={45} aria-hidden />
                  </a>
                ))}
              </section>
            )
          })}
    </div>
  )
  return (
    <Popover content={content} trigger="click" placement={compact ? 'top' : 'bottomRight'} open={open} onOpenChange={setOpen}>
      <Button size="small" type="text" aria-label="常用入口" aria-expanded={open}
        icon={<LinkOutlined />} title="常用入口">
        <span className="wb-btn-label-md">常用入口</span>
      </Button>
    </Popover>
  )
}
