/** DWDM 专页的确定性两行五列模板；只改变绘制坐标，不改 API 数据或连接。 */
import { wrapName } from './deviceGlyphModel'
import type { LayoutResult, TopoNode } from './types'

export interface DwdmCanvasSize { width: number; height: number }
export interface DwdmBox { x: number; y: number; w: number; h: number }
export const COMPACT_DWDM_STYLE = {
  iconSize: 46, nameFontSize: 13, nameLineHeight: 16, nameBaseline: 42,
  modelFontSize: 10.5, modelBaseline: -32, alarmRadius: 4.6,
  linkWidth: 2.8, weakLinkWidth: 3, linkGlowExtra: 2, linkLabelFontSize: 12,
} as const

export const DWDM_ROWS = [
  ['Orange', 'Kakata', 'Gbarnga', 'Sanniquellie', 'Danane'],
  ['ODC', 'RIA', 'Buchanan', 'Botota', 'Tokadeh'],
] as const

/** UME 的既有拼写只在显示和站位匹配时归一；id、name、接口与抽屉数据不变。 */
export function dwdmDisplayName(name: string): string {
  return name.trim().toLowerCase() === 'sanniqueline' ? 'Sanniquellie' : name
}

export function dwdmNodeExtent(node: TopoNode) {
  const lines = wrapName(dwdmDisplayName(node.name))
  return {
    halfWidth: Math.max(37, ...lines.map((line) => line.length * 7 / 2)),
    top: 85, // 包含站内自环、+N 徽标与型号
    bottom: 46 + (lines.length - 1) * 16,
  }
}

/** 已知站点保留槽位；未知/重复站点按名称和 id 追加到下方，不静默丢弃。 */
export function compactDwdmLayout(source: LayoutResult, nodes: TopoNode[], canvas: DwdmCanvasSize): LayoutResult {
  if (!nodes.length || canvas.width <= 0 || canvas.height <= 0) {
    return { ...source, pos: source.pos.map((p) => ({ ...p })) }
  }
  const slots = new Map<string, { row: number; col: number }>()
  DWDM_ROWS.forEach((row, r) => row.forEach((name, c) => slots.set(name.toLowerCase(), { row: r, col: c })))
  const used = new Set<string>()
  const extra: number[] = []
  const places = nodes.map((node, i) => {
    const key = dwdmDisplayName(node.name).trim().toLowerCase()
    const slot = slots.get(key)
    if (slot && !used.has(key)) { used.add(key); return slot }
    extra.push(i)
    return { row: 0, col: 0 }
  })
  extra.sort((a, b) => nodes[a].name.localeCompare(nodes[b].name) || nodes[a].id.localeCompare(nodes[b].id))
  extra.forEach((id, i) => { places[id] = { row: 2 + Math.floor(i / 5), col: i % 5 } })
  const rows = 2 + Math.ceil(extra.length / 5)
  const left = Math.max(...nodes.map((v, i) => places[i].col === 0 ? dwdmNodeExtent(v).halfWidth : 0), 37)
  const right = Math.max(...nodes.map((v, i) => places[i].col === 4 ? dwdmNodeExtent(v).halfWidth : 0), 37)
  const bottom = Math.max(...nodes.map((v) => dwdmNodeExtent(v).bottom))
  const spanX = Math.max(440, canvas.width * .8 - left - right)
  const spanY = Math.max((rows - 1) * 200, canvas.height * .64 - 85 - bottom)
  const x = (canvas.width - spanX - right + left) / 2
  const y = (canvas.height - spanY - bottom + 85) / 2
  return { ...source, pos: places.map((p) => ({ x: x + p.col * spanX / 4, y: y + p.row * spanY / (rows - 1) })) }
}

/** Fit 根据实际 SVG 内容边界（包含文字、自环与徽标）留白，并保持画布宽高比。 */
export function fitDwdmBounds(bounds: DwdmBox, canvas: DwdmCanvasSize): DwdmBox {
  const ratio = canvas.width / Math.max(1, canvas.height)
  const w = Math.max(bounds.w / .8, bounds.h / .64 * ratio, 1)
  const h = w / ratio
  return { x: bounds.x + bounds.w / 2 - w / 2, y: bounds.y + bounds.h / 2 - h / 2, w, h }
}
