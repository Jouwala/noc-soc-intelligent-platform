/** DWDM Fit：测量实际 SVG 字形与基准链路，不用旧 NMS 坐标边界。 */
import { useLayoutEffect, useState, type RefObject } from 'react'
import { fitDwdmBounds, type DwdmBox, type DwdmCanvasSize } from './compactDwdmLayout'
import type { Pt, TopoNode } from './types'

export function useDwdmFit(
  ref: RefObject<HTMLDivElement | null>, enabled: boolean,
  viewport: DwdmCanvasSize | undefined, nodes: TopoNode[], pos: Pt[],
) {
  const [home, setHome] = useState<DwdmBox | null>(null)
  useLayoutEffect(() => {
    if (!enabled || !viewport || !nodes.length) return
    const measure = () => {
      const root = ref.current
      if (!root) return
      const boxes: { x: number; y: number; right: number; bottom: number }[] = []
      // getBBox 忽略节点自身 transform：文字边界用本地坐标，再加本次模板坐标。
      root.querySelectorAll<SVGGElement>('[data-dwdm-node]').forEach((el, i) => {
        const b = el.getBBox()
        boxes.push({ x: pos[i].x + b.x, y: pos[i].y + b.y,
          right: pos[i].x + b.x + b.width, bottom: pos[i].y + b.y + b.height })
      })
      root.querySelectorAll<SVGGraphicsElement>('[data-dwdm-fit]').forEach((el) => {
        const b = el.getBBox()
        boxes.push({ x: b.x - 2, y: b.y - 2, right: b.x + b.width + 2, bottom: b.y + b.height + 2 })
      })
      if (!boxes.length) return
      const x = Math.min(...boxes.map((b) => b.x)), y = Math.min(...boxes.map((b) => b.y))
      const next = fitDwdmBounds({ x, y, w: Math.max(...boxes.map((b) => b.right)) - x,
        h: Math.max(...boxes.map((b) => b.bottom)) - y }, viewport)
      setHome((old) => old && Math.abs(old.x - next.x) + Math.abs(old.y - next.y) +
        Math.abs(old.w - next.w) + Math.abs(old.h - next.h) < .1 ? old : next)
    }
    measure()
    // 字体异步加载会改变 getBBox；解绑避免页面卸载后更新状态。
    document.fonts.addEventListener('loadingdone', measure)
    return () => document.fonts.removeEventListener('loadingdone', measure)
  }, [enabled, viewport, nodes, pos, ref])
  return home
}
