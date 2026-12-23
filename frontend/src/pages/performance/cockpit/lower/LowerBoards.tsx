import React, { useEffect, useRef, useState } from 'react'
import type { CockpitLowerBoardsProps } from '../../../../types/cockpit'
import { FinanceMonthlyBoard } from './FinanceMonthlyBoard'
import { HeatmapBoard } from './HeatmapBoard'
import { RefundSkuBoard } from './RefundSkuBoard'
import './lowerBoards.css'

/**
 * 视图 A 板块 4–6 容器：
 * - 板块 4：高退款子 SKU（RefundSkuBoard）
 * - 板块 5：店铺 & 产品近 7 天热力排行 + 订单异动 TOP5（HeatmapBoard）
 * - 板块 6：月度财报树形表（FinanceMonthlyBoard）
 * 三大板块各自独立请求与四态处理，互不阻塞。
 */
export const CockpitLowerBoards: React.FC<CockpitLowerBoardsProps> = ({
  params,
  layout,
  canDispatch,
  focus,
  focusNonce,
  onDispatch,
  onFocusResolved,
}) => {
  const refundFocus = focus?.kind === 'sku_refund' ? focus : null
  const swingFocus =
    focus?.kind === 'order_drop' || focus?.kind === 'order_surge' ? focus : null
  const marker = useRef<HTMLDivElement>(null)
  const [started, setStarted] = useState(() => Boolean(focus) || typeof IntersectionObserver === 'undefined')

  // 首次接近下方板块才发起三组请求。加载后保留 DOM、滚动位置和展开状态。
  // 任务回跳必须直接挂载目标行，不能等用户滚动到占位区。
  useEffect(() => {
    if (started) return
    if (focus || !marker.current) {
      setStarted(true)
      return
    }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        observer.disconnect()
        setStarted(true)
      }
    }, { rootMargin: '600px 0px' })
    observer.observe(marker.current)
    return () => observer.disconnect()
  }, [focus, started])

  if (!started && !focus) {
    return (
      <div ref={marker} className="cockpit-lower-section" style={{ minHeight: 240 }}>
        <button className="wb-alert-link-btn" style={{ alignSelf: 'flex-start' }} onClick={() => setStarted(true)}>
          加载退款、热力图和月度财报
        </button>
      </div>
    )
  }

  return (
    <div className="cockpit-lower-stack">
      <RefundSkuBoard
        params={params}
        layout={layout}
        canDispatch={canDispatch}
        focus={refundFocus}
        focusNonce={focusNonce}
        onDispatch={onDispatch}
        onFocusResolved={onFocusResolved}
      />

      <HeatmapBoard
        params={params}
        layout={layout}
        canDispatch={canDispatch}
        focus={swingFocus}
        focusNonce={focusNonce}
        onDispatch={onDispatch}
        onFocusResolved={onFocusResolved}
      />

      <FinanceMonthlyBoard operator={params.operator} />
    </div>
  )
}

export default CockpitLowerBoards
