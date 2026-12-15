import type { LayoutResult } from './types'

/** 两栏桌面与上下堆叠各有自己的画布形状；桌面版本利用卡片高度，
 * 同时仍比大网拓扑的 1900×1050 紧凑得多。 */
const TARGETS = {
  wide: { w: 700, h: 550 },
  stacked: { w: 900, h: 340 },
} as const

/** DWDM 专页只有少量设备，不沿用大网拓扑的 1900×1050 间距。
 * 保留网管的相对位置与链路关系，收紧间距，让图标和站名在适应窗口时可读。
 * 返回新坐标，不能改写与完整拓扑页共用的布局缓存。
 */
export function compactDwdmLayout(
  layout: LayoutResult,
  mode: keyof typeof TARGETS = 'stacked',
): LayoutResult {
  const visible = layout.pos.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y) && p.x > -9990)
  if (visible.length < 2) return layout
  const minX = Math.min(...visible.map((p) => p.x))
  const minY = Math.min(...visible.map((p) => p.y))
  const width = Math.max(...visible.map((p) => p.x)) - minX
  const height = Math.max(...visible.map((p) => p.y)) - minY
  const { w, h } = TARGETS[mode]
  return {
    ...layout,
    pos: layout.pos.map((p) => p.x > -9990 && Number.isFinite(p.x) && Number.isFinite(p.y)
      ? {
          x: width ? (p.x - minX) * w / width : w / 2,
          y: height ? (p.y - minY) * h / height : h / 2,
        }
      : { ...p }),
  }
}
