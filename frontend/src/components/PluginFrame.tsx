import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Spin } from 'antd'

export interface PluginFrameProps {
  src: string
  title: string
  expectedSource?: string
  onReady?: (payload: any) => void
  onDispatch?: (payload: any) => void
  height?: string
  minHeight?: number | string
  reloadNonce?: number
  loadingTip?: string
}

function isSameOriginSrc(rawSrc: string): boolean {
  const trimmed = (rawSrc || '').trim()
  if (!trimmed) return false
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return true
  try {
    const parsed = new URL(trimmed, window.location.origin)
    return parsed.origin === window.location.origin
  } catch {
    return false
  }
}

export const PluginFrame: React.FC<PluginFrameProps> = ({
  src,
  title,
  expectedSource,
  onReady,
  onDispatch,
  height = 'calc(100vh - 138px)',
  minHeight = 620,
  reloadNonce = 0,
  loadingTip = '正在加载插件工作台...',
}) => {
  const [loading, setLoading] = useState(true)
  const iframeRef = useRef<HTMLIFrameElement | null>(null)
  const onReadyRef = useRef(onReady)
  const onDispatchRef = useRef(onDispatch)
  const hideTimerRef = useRef<number | null>(null)

  onReadyRef.current = onReady
  onDispatchRef.current = onDispatch

  const safeSrc = useMemo(() => (isSameOriginSrc(src) ? src : ''), [src])
  const frameKey = `${safeSrc}::${reloadNonce}`

  // src 或 reloadNonce 变更时重置加载遮罩
  useEffect(() => {
    setLoading(true)
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current)
      hideTimerRef.current = null
    }
    return () => {
      if (hideTimerRef.current !== null) {
        window.clearTimeout(hideTimerRef.current)
        hideTimerRef.current = null
      }
    }
  }, [frameKey])

  // 严格校验同源与消息源标识，监听 wb:ready / wb:dispatch
  useEffect(() => {
    const handleMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      const data = event.data
      if (!data || typeof data !== 'object') return

      const msgType = (data as { type?: unknown }).type
      const msgSource = (data as { source?: unknown }).source
      const msgPayload = (data as { payload?: unknown }).payload

      if (expectedSource && msgSource !== expectedSource) return

      if (msgType === 'wb:ready') {
        if (hideTimerRef.current !== null) {
          window.clearTimeout(hideTimerRef.current)
          hideTimerRef.current = null
        }
        setLoading(false)
        onReadyRef.current?.(msgPayload)
        return
      }

      if (msgType === 'wb:dispatch') {
        onDispatchRef.current?.(msgPayload)
      }
    }

    window.addEventListener('message', handleMessage)
    return () => window.removeEventListener('message', handleMessage)
  }, [expectedSource])

  const handleFrameLoad = () => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current)
    }
    // 允许插件首帧 wb:ready 抢先平滑隐藏，兜底 120ms 后关闭遮罩
    hideTimerRef.current = window.setTimeout(() => {
      setLoading(false)
      hideTimerRef.current = null
    }, 120)
  }

  return (
    <div
      style={{
        position: 'relative',
        width: '100%',
        height,
        minHeight,
        background: 'var(--wb-surface)',
        border: '1px solid var(--wb-border)',
        borderRadius: 'var(--wb-radius-lg)',
        overflow: 'hidden',
      }}
    >
      {safeSrc ? (
        <iframe
          key={frameKey}
          ref={iframeRef}
          src={safeSrc}
          title={title}
          allow="clipboard-write"
          onLoad={handleFrameLoad}
          style={{
            width: '100%',
            height: '100%',
            border: 'none',
            display: 'block',
            background: 'var(--wb-surface)',
          }}
        />
      ) : null}

      <div
        aria-hidden={!loading}
        style={{
          position: 'absolute',
          inset: 0,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 10,
          background: 'var(--wb-surface)',
          opacity: loading ? 1 : 0,
          pointerEvents: loading ? 'auto' : 'none',
          transition: 'opacity 140ms ease',
          zIndex: 2,
        }}
      >
        <Spin size="default" />
        <span style={{ fontSize: 12.5, color: 'var(--wb-text-2)' }}>{loadingTip}</span>
      </div>
    </div>
  )
}

export default PluginFrame
