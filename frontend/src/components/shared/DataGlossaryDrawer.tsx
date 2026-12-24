import { useState } from 'react'
import { Drawer } from 'antd'
import { ExportOutlined } from '@ant-design/icons'
import { PAGE_TITLES } from '../../app/routes'
import { dataGlossary, glossaryKey } from '../../constants/dataGlossary'
import type { AuthUser } from '../../context/AuthContext'
import type { DataFreshnessInfo, PageKey } from '../../types/navigation'
import { formatBJ } from '../../utils/format'
import { SceneChips } from './SceneChips'
import './dataGlossary.css'

interface Props {
  activePage: PageKey
  user: Pick<AuthUser, 'role' | 'data_scope'>
  freshness: DataFreshnessInfo | null
  open: boolean
  onClose: () => void
}

type Key = keyof typeof dataGlossary

export function DataGlossaryDrawer({ activePage, user, freshness, open, onClose }: Props) {
  const current = glossaryKey(activePage)
  const [selection, setSelection] = useState<Key | null>(null)
  const selected = selection ?? current
  const entry = dataGlossary[selected]
  const keys = Object.keys(dataGlossary) as Key[]
  const options = [current, ...keys.filter(key => key !== current)].map(key => ({
    key,
    label: (activePage !== 'admin' && key === current ? '当前 · ' : '') + dataGlossary[key].label,
  }))
  const title = selected === 'tasks.board'
    ? (activePage === 'tasks.review' ? PAGE_TITLES['tasks.review'] : '整改待办与延期回验')
    : PAGE_TITLES[selected]
  const level = user.data_scope?.level
    ?? (user.role === 'operator' ? 'self' : user.role === 'supervisor' ? 'team' : 'all')
  const scope = level === 'self' ? '运营 · 仅本人名下数据'
    : level === 'team' ? '主管 · 本人及全部下属的团队数据' : '管理层 · 全事业部数据'
  const timestamp = freshness?.warehouse_imported_at || freshness?.latest_sync_at
  return (
    <Drawer
      title="数据口径"
      width="min(496px, 100vw)"
      open={open}
      onClose={onClose}
      afterOpenChange={visible => { if (!visible) setSelection(null) }}
      footer={<a href="/guide.html" target="_blank" rel="noopener noreferrer">查看完整员工手册 <ExportOutlined /></a>}
      styles={{ body: { padding: 0 } }}
    >
      <div className="wb-glossary wb-num">
        <nav aria-label="切换页面口径">
          <SceneChips options={options} value={selected} onChange={key => setSelection(key as Key)} />
        </nav>
        <article aria-live="polite" aria-atomic="true">
          <h2>{title}</h2>
          <h3>数据来源与时效</h3>
          <p>{entry.source}</p>
          <div className="wb-glossary-time">
            <span>数仓最新业务日 {freshness?.latest_date || '待核实'}</span>
            <span>{freshness?.warehouse_imported_at ? '入库' : '上游更新'} {timestamp ? formatBJ(timestamp, 'datetime') : '待核实'}</span>
            {freshness && !freshness.ready && <strong>同步延迟</strong>}
          </div>
          <h3>核心指标算法</h3>
          {entry.formulas.map(line => <code key={line}>{line}</code>)}
          <h3>已知边界与不含项</h3>
          <p className="wb-glossary-note">{entry.boundary}</p>
          <h3>权限可见范围</h3>
          <p>{scope}</p>
        </article>
      </div>
    </Drawer>
  )
}
