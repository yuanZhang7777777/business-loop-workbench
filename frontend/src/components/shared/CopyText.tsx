import { CopyOutlined } from '@ant-design/icons'
import { message } from 'antd'

async function copy(text: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 浏览器可能存在 Clipboard API 但拒绝写入，继续使用用户点击触发的传统复制。
  }
  const previous = document.activeElement
  const area = document.createElement('textarea')
  area.value = text
  area.readOnly = true
  area.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none'
  try {
    document.body.appendChild(area)
    area.focus({ preventScroll: true })
    area.select()
    return document.execCommand('copy')
  } catch {
    return false
  } finally {
    area.remove()
    if (previous instanceof HTMLElement) previous.focus({ preventScroll: true })
  }
}

export function CopyText({ text, children }: { text?: string | number | null; children?: React.ReactNode }) {
  const value = text == null ? '' : String(text)
  if (!value.trim()) return children ?? '—'
  return (
    <span className="wb-copy-text">
      <span title={value}>{children ?? value}</span>
      <button type="button" title="复制" aria-label={`复制 ${value}`} onClick={async e => {
        e.stopPropagation()
        if (await copy(value)) message.success('已复制')
        else message.error('复制失败，请手动选中复制')
      }}>
        <CopyOutlined />
      </button>
    </span>
  )
}
