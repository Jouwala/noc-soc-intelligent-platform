/** Compact Centered Topology 的绘制尺度与纯坐标算法（只服务 DWDM 专页）。 */
import { shortModel, wrapName } from './deviceGlyphModel'
import type { LayoutResult, Pt, TopoEdge, TopoNode } from './types'

export interface DwdmCanvasSize { width: number; height: number }

/** 画布 viewBox 与容器像素一一对应，下面的尺寸就是初始 Fit View 的屏幕像素。 */
export const COMPACT_DWDM_STYLE = {
  iconSize: 40,
  nameFontSize: 12.5,
  nameLineHeight: 15,
  nameBaseline: 39,
  modelFontSize: 10.5,
  modelBaseline: -27,
  alarmRadius: 4.6,
  linkWidth: 2.8,
  weakLinkWidth: 3.5,
  linkGlowExtra: 3.5,
  linkLabelFontSize: 11.5,
} as const

/** 以设备图标包围盒计的占幅；名称额外向外伸出的少量宽度仍留在安全边距内。 */
const CONTENT_WIDTH_RATIO = 0.795
const CONTENT_HEIGHT_RATIO = 0.80
const MIN_ROW_PITCH = 88

/** 用宽高比与节点数选择行列：10 个点、约 1.6:1 的画布得到 4×3，而不是死板的 5×2。 */
export function chooseDwdmColumns(count: number, width: number, height: number): number {
  if (count <= 1) return 1
  const aspect = Math.max(0.25, width / Math.max(1, height))
  const ideal = Math.round(Math.sqrt(count * aspect))
  return Math.max(1, Math.min(count, Math.max(count >= 3 ? 3 : 1, ideal)))
}

/** 按原 x 顺序连续分列，数量从中间向两侧对称分配（10 个点、4 列 → 2/3/3/2）。
 * 列数少的区段不会把节点全挤到一侧，图标包围盒的横向重心正好在画布中线。
 */
function columnGroups(sorted: number[], cols: number): number[][] {
  const n = sorted.length
  const counts = Array<number>(cols).fill(Math.floor(n / cols))
  const middle = (cols - 1) / 2
  const order = Array.from({ length: cols }, (_, i) => i)
    .sort((a, b) => Math.abs(a - middle) - Math.abs(b - middle) || a - b)
  for (let k = 0; k < n % cols; k++) counts[order[k]]++
  const groups: number[][] = []
  let start = 0
  for (const count of counts) {
    groups.push(sorted.slice(start, start + count))
    start += count
  }
  return groups
}

/** 一列正好占满所有行时，试排该列（最多 6 个点）。优先避免同列首尾相连的边
 * 从中间节点背后穿过，其次才照顾原有北→南顺序；不增删任何边。
 */
function orderFullColumn(group: number[], rows: number, source: LayoutResult, edges: TopoEdge[], nodes: TopoNode[]): number[] {
  const sorted = [...group].sort((a, b) => source.pos[a].y - source.pos[b].y || a - b)
  if (group.length !== rows || rows > 6) return sorted
  const linked = new Set(edges.filter((e) => e.s !== e.t).map((e) => [e.s, e.t].sort().join('|')))
  const ys = sorted.map((i) => source.pos[i].y)
  const lo = Math.min(...ys)
  const span = Math.max(1e-6, Math.max(...ys) - lo)
  let best = sorted
  let bestCost = Infinity
  const visit = (prefix: number[], rest: number[]) => {
    if (!rest.length) {
      let cost = 0
      for (let a = 0; a < rows; a++) {
        cost += Math.abs((source.pos[prefix[a]].y - lo) / span - a / (rows - 1))
        for (let b = a + 2; b < rows; b++) {
          if (linked.has([nodes[prefix[a]].id, nodes[prefix[b]].id].sort().join('|'))) cost += 100
        }
      }
      if (cost < bestCost - 1e-9) { bestCost = cost; best = prefix }
      return
    }
    rest.forEach((id, k) => visit([...prefix, id], [...rest.slice(0, k), ...rest.slice(k + 1)]))
  }
  visit([], sorted)
  return best
}

/** 专页紧凑坐标：输出与画布像素一致的坐标，不改原始 layout / 后端坐标。 */
export function compactDwdmLayout(
  source: LayoutResult,
  nodes: TopoNode[],
  canvas: DwdmCanvasSize,
  edges: TopoEdge[] = [],
): LayoutResult {
  const visible = nodes.map((_, i) => i).filter((i) => {
    const p = source.pos[i]
    return !!p && Number.isFinite(p.x) && Number.isFinite(p.y) && p.x > -9990 && p.y > -9990
  })
  if (!visible.length || canvas.width < 1 || canvas.height < 1) {
    return { ...source, pos: source.pos.map((p) => ({ ...p })) }
  }

  const n = visible.length
  const cols = chooseDwdmColumns(n, canvas.width, canvas.height)
  const rows = Math.ceil(n / cols)
  const style = COMPACT_DWDM_STYLE

  // 名称/型号决定纵向实际占用；名称下方可能折行，全部纳入后再对齐视觉中心。
  const topExtent = Math.max(style.iconSize / 2,
    ...visible.map((i) => shortModel(nodes[i].model)
      ? -style.modelBaseline + style.modelFontSize * 1.05 : style.iconSize / 2))
  const bottomExtent = Math.max(...visible.map((i) =>
    style.nameBaseline + (wrapName(nodes[i].name).length - 1) * style.nameLineHeight + style.nameFontSize * 0.24))
  const targetW = Math.max(style.iconSize, canvas.width * CONTENT_WIDTH_RATIO)
  const targetH = Math.min(canvas.height,
    Math.max(canvas.height * CONTENT_HEIGHT_RATIO, topExtent + bottomExtent + MIN_ROW_PITCH * (rows - 1)))
  const spanX = targetW - style.iconSize
  const spanY = targetH - topExtent - bottomExtent
  const left = (canvas.width - spanX) / 2
  const top = (canvas.height - targetH) / 2 + topExtent

  const sorted = [...visible].sort((a, b) => source.pos[a].x - source.pos[b].x || a - b)
  const groups = columnGroups(sorted, cols)
  const overhang = (ids: number[]) => Math.max(0, ...ids.map((i) => {
    const widest = Math.max(...wrapName(nodes[i].name).map((line) => line.length))
    return widest * style.nameFontSize * 0.52 / 2 - style.iconSize / 2
  }))
  // 最左/最右列的站名可能比图标宽；把整组反向平移半个差值，让可见内容的包围盒居中。
  const shiftX = cols > 1 ? (overhang(groups[groups.length - 1]) - overhang(groups[0])) / 2 : 0
  const pos: Pt[] = source.pos.map((p) => ({ ...p }))
  groups.forEach((group, col) => {
    const ordered = orderFullColumn(group, rows, source, edges, nodes)
    ordered.forEach((id, j) => {
      const row = ordered.length === 1 ? (rows - 1) / 2 : (j * (rows - 1)) / (ordered.length - 1)
      pos[id] = {
        x: cols === 1 ? canvas.width / 2 : left - shiftX + (col * spanX) / (cols - 1),
        y: rows === 1 ? canvas.height / 2 + (topExtent - bottomExtent) / 2 : top + (row * spanY) / (rows - 1),
      }
    })
  })
  return { ...source, pos }
}
