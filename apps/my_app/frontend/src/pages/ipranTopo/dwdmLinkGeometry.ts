/** 只改变链路几何形状；端点仍逐条来自 API，站内边也必须有可点选的非零路径。 */
import type { Pt, TopoNode } from './types'
import { dwdmNodeExtent } from './compactDwdmLayout'

export function dwdmLinkGeometry(a: Pt, b: Pt, source: TopoNode, target: TopoNode, cap = 1) {
  const point = (p: Pt) => `${p.x} ${p.y}`
  if (source.id === target.id) {
    const p = (x: number, y: number) => `${a.x + x * cap} ${a.y + y * cap}`
    return { d: `M${p(-18, -23)} C${p(-62, -94)} ${p(62, -94)} ${p(18, -23)}`,
      d1: `M${p(-18, -23)} C${p(-40, -58.5)} ${p(-20, -76.25)} ${p(0, -76.25)}`,
      d2: `M${p(0, -76.25)} C${p(20, -76.25)} ${p(40, -58.5)} ${p(18, -23)}`,
      label: { x: a.x, y: a.y - 76 * cap } }
  }
  if (Math.abs(a.y - b.y) < 1) {
    const sign = Math.sign(b.x - a.x) || 1
    return { d: `M${a.x + sign * 24 * cap} ${a.y} L${b.x - sign * 24 * cap} ${b.y}`,
      d1: `M${a.x + sign * 24 * cap} ${a.y} L${(a.x + b.x) / 2} ${a.y}`,
      d2: `M${(a.x + b.x) / 2} ${a.y} L${b.x - sign * 24 * cap} ${b.y}`,
      label: { x: (a.x + b.x) / 2, y: a.y } }
  }
  // 两端都从侧面进出，绕开上方型号和下方站名；中段仍显示真实斜向连接。
  const upper = a.y < b.y ? a : b
  const lower = a.y < b.y ? b : a
  const upNode = a.y < b.y ? source : target
  const lowNode = a.y < b.y ? target : source
  const sign = Math.sign(lower.x - upper.x) || 1
  const ux = upper.x + sign * (dwdmNodeExtent(upNode).halfWidth + 10) * cap
  const lx = lower.x - sign * (dwdmNodeExtent(lowNode).halfWidth + 10) * cap
  const start = { x: upper.x + sign * 24 * cap, y: upper.y + 12 * cap }
  const u = { x: ux, y: upper.y + (dwdmNodeExtent(upNode).bottom + 14) * cap }
  const l = { x: lx, y: lower.y - 52 * cap }
  const end = { x: lower.x - sign * 24 * cap, y: lower.y - 12 * cap }
  const points = [start, { x: ux, y: start.y }, u, l, { x: lx, y: end.y }, end]
  if (a.y > b.y) points.reverse()
  const middle = { x: (u.x + l.x) / 2, y: (u.y + l.y) / 2 }
  const path = (pts: Pt[]) => `M${pts.map(point).join(' L')}`
  return { d: path(points), d1: path([...points.slice(0, 3), middle]), d2: path([middle, ...points.slice(3)]),
    label: { x: u.x + (l.x - u.x) * .3, y: u.y + (l.y - u.y) * .3 } }
}
