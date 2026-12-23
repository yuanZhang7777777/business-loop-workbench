import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

export function TodoCelebration() {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [visible, setVisible] = useState(true)
  useEffect(() => {
    const el = canvas.current
    const ctx = el?.getContext('2d')
    if (!el || !ctx || matchMedia('(prefers-reduced-motion: reduce)').matches) {
      setVisible(false)
      return
    }
    const w = el.width = innerWidth
    const h = el.height = innerHeight
    const colors = ['#5c4ce6', '#047857', '#d97706', '#0284c7']
    const pieces = Array.from({ length: 64 }, (_, i) => ({
      vx: (Math.random() - .5) * Math.min(900, w),
      vy: -120 - Math.random() * 360,
      spin: Math.random() * 14 - 7,
      color: colors[i % colors.length],
    }))
    const start = performance.now()
    let frame = 0
    function draw(now: number) {
      if (!ctx) return
      const t = (now - start) / 1000
      ctx.clearRect(0, 0, w, h)
      if (t >= 1.2) return setVisible(false)
      ctx.globalAlpha = Math.min(1, (1.2 - t) * 3)
      for (const p of pieces) {
        ctx.save()
        ctx.translate(w / 2 + p.vx * t, h * .42 + p.vy * t + 530 * t * t)
        ctx.rotate(p.spin * t)
        ctx.fillStyle = p.color
        ctx.fillRect(-3, -2, 7, 4)
        ctx.restore()
      }
      frame = requestAnimationFrame(draw)
    }
    frame = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(frame)
  }, [])
  return visible ? createPortal(
    <canvas ref={canvas} aria-hidden style={{ position: 'fixed', inset: 0, zIndex: 1090, pointerEvents: 'none' }} />,
    document.body,
  ) : null
}
