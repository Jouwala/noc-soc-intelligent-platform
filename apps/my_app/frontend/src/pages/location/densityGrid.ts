/* ============================================================================
 * location/densityGrid.ts —— 「用户分布」200 m 栅格的解包、色阶与瓦片绘制（纯函数）
 * ============================================================================
 *
 * 数据：`app.ngi_coverage_grid.total_sample_points`（50 m 格点的采样点总数），
 * 后端按 200 m 见方聚合后下发 `NGD1`（见 ngi_coverage_api.py::density_blob）：
 *
 *   [0,4)        魔数 "NGD1"
 *   [4,8)        uint32 n
 *   [8,8+4n)     float32 格中心经度
 *   [8+4n,8+8n)  float32 格中心纬度
 *   [8+8n,8+12n) float32 采样点总数（该 200 m 格内 total_sample_points 之和）
 *
 * 画法（2026-12-02 用户澄清：「user 密度本来就是 200×200 的栅格，不要显示成点」）：
 *   每格画一个**填色方块**，只填色、不描边 —— 让人一眼看到 200 m 的格子，
 *   又不是一张带发丝缝的棋盘格（方块边界对齐全像素，相邻格公共边共用一个整数）。
 *   2026-11-30 那版曾按「不要 grid 的边框」误解成径向圆斑云图，是把栅格画成了点；
 *   用户要的是栅格本身。逐格 createRadialGradient / 精灵缓存都已删除。
 *
 * 色阶：采样点分布极度长尾（200 m 格中位数 26、p99 约 8.6 千、最大值 7.6 万），
 * 线性拉伸会让除少数热点外全图看不见，所以按 log(1+n) 归一化到 p99。
 * ========================================================================== */
import { collectTile, latOfMercY, metersPerPixel, type GridIndex } from './coverageGrid'

export const DENSITY_MAGIC = 'NGD1'

export type DensityGrid = {
  count: number
  lon: Float32Array
  lat: Float32Array
  weight: Float32Array
}

export type DensityScale = {
  /** 色阶的上界：把 log 归一化的 99 分位；超过它的格一律按最深色画 */
  p99: number
  max: number
  /** 全部格的采样点之和（图例展示用，与库里 50 m 表的总和一致） */
  total: number
}

/* -------------------------------------------------------------- 解包 */

export function parseDensityBlob(buf: ArrayBuffer): DensityGrid {
  if (buf.byteLength < 8) throw new Error(`density blob too short (${buf.byteLength} B)`)
  const head = new Uint8Array(buf, 0, 4)
  const magic = String.fromCharCode(head[0], head[1], head[2], head[3])
  if (magic !== DENSITY_MAGIC) throw new Error(`density blob: bad magic ${JSON.stringify(magic)}`)
  const count = new DataView(buf).getUint32(4, true)
  const need = 8 + count * 12
  if (buf.byteLength < need) throw new Error(`density blob truncated: ${buf.byteLength} < ${need}`)
  return {
    count,
    lon: new Float32Array(buf, 8, count),
    lat: new Float32Array(buf, 8 + 4 * count, count),
    weight: new Float32Array(buf, 8 + 8 * count, count),
  }
}

/* -------------------------------------------------------------- 色阶 */

/** 99 分位（排序副本；2.9 万个 float 排序约几毫秒，只在解包后算一次） */
function percentile(values: Float32Array, q: number): number {
  const n = values.length
  if (!n) return 0
  const sorted = Float32Array.from(values)
  sorted.sort()
  const k = Math.min(n - 1, Math.max(0, Math.floor(q * (n - 1))))
  return sorted[k]
}

export function densityScale(grid: DensityGrid): DensityScale {
  let total = 0
  let max = 0
  for (let i = 0; i < grid.count; i++) {
    const w = grid.weight[i]
    if (!Number.isFinite(w) || w <= 0) continue
    total += w
    if (w > max) max = w
  }
  const p99 = Math.max(percentile(grid.weight, 0.99), 1)
  return { p99, max, total }
}

/**
 * 采样点 → 0~1 色阶位置。log(1+n) 让「稀疏但有值」的区域也看得见；
 * p99 封顶，避免单个 7.6 万的热点把其余 99% 的格压成同一个颜色。
 */
export function levelOf(weight: number, p99: number): number {
  const w = Number.isFinite(weight) ? weight : 0
  if (w <= 0) return 0
  const top = Math.log1p(Math.max(1, p99))
  if (top <= 0) return 0
  return Math.min(1, Math.log1p(w) / top)
}

/** 稀疏 → 密集（蓝 → 青 → 绿 → 黄 → 橙 → 红） */
export const DENSITY_RAMP: readonly { at: number; color: string }[] = [
  { at: 0.0, color: '#1d4ed8' },
  { at: 0.25, color: '#0891b2' },
  { at: 0.45, color: '#10b981' },
  { at: 0.62, color: '#84cc16' },
  { at: 0.78, color: '#facc15' },
  { at: 0.9, color: '#f97316' },
  { at: 1.0, color: '#dc2626' },
]

function hexToRgb(hex: string): [number, number, number] {
  const v = parseInt(hex.slice(1), 16)
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255]
}

/** 色阶位置 → `#rrggbb`（在相邻两档之间线性插值） */
export function densityColor(level: number): string {
  const t = Math.min(1, Math.max(0, Number.isFinite(level) ? level : 0))
  const R = DENSITY_RAMP
  let a = R[0]
  let b = R[R.length - 1]
  for (let i = 0; i < R.length - 1; i++) {
    if (t >= R[i].at && t <= R[i + 1].at) { a = R[i]; b = R[i + 1]; break }
  }
  const span = b.at - a.at
  const f = span <= 0 ? 0 : (t - a.at) / span
  const ca = hexToRgb(a.color)
  const cb = hexToRgb(b.color)
  const mix = ca.map((v, i) => Math.round(v + (cb[i] - v) * f))
  return `#${mix.map((v) => v.toString(16).padStart(2, '0')).join('')}`
}

/** 稀疏处的色块更淡，密集处更实 —— 栅格才看得出「浓度」的层次 */
export function densityAlpha(level: number): number {
  const t = Math.min(1, Math.max(0, level))
  return 0.22 + 0.5 * t
}

export function rgba(hex: string, alpha: number): string {
  const [r, g, b] = hexToRgb(hex)
  return `rgba(${r},${g},${b},${alpha.toFixed(3)})`
}

/** CSS 渐变串，给图例的色带用 */
export function rampCss(): string {
  return `linear-gradient(90deg, ${DENSITY_RAMP.map((s) => `${s.color} ${(s.at * 100).toFixed(0)}%`).join(', ')})`
}

/* -------------------------------------------------------------- 绘制 */

export type DensityFillCtx = {
  fillStyle: string | CanvasGradient | CanvasPattern
  fillRect: (x: number, y: number, w: number, h: number) => void
  beginPath: () => void
  rect: (x: number, y: number, w: number, h: number) => void
  fill: () => void
}

/** 色阶量化档数：绘制时按档分组，fillStyle 只切 ~25 次 */
export const DENSITY_STEPS = 24

/** 色阶位置 → 0~24 的整档（同档共用一个 rgba 串，避免逐格拼字符串） */
export function densityStep(level: number): number {
  return Math.min(DENSITY_STEPS, Math.max(0, Math.round(level * DENSITY_STEPS)))
}

const fillCache = new Map<number, string>()

function fillOf(step: number): string {
  let fill = fillCache.get(step)
  if (!fill) {
    const level = step / DENSITY_STEPS
    fill = rgba(densityColor(level), densityAlpha(level))
    fillCache.set(step, fill)
  }
  return fill
}

/**
 * 在一张瓦片上画 200 m 格网；返回画了多少格。ctx 是 CSS 像素坐标系（调用方负责 dpr 缩放）。
 *
 * 每格一个填色方块（2026-12-02 用户澄清：数据本来就是 200×200 的栅格，不要画成点）。
 * 两个细节决定「看起来是栅格」还是「看起来是棋盘格」：
 *   · 方块边界对齐到整数像素：相邻格的公共边落到同一个整数，抗锯齿不会抠出发丝缝；
 *   · 一格不足 1 px 时（约 z ≤ 9）多格落进同一像素，那里只画色阶最高的一格 ——
 *     否则半透明色块反复叠画，稀疏区会被叠成实色，颜色也不再是那一格的值。
 * 方块层按色阶升序画（稀疏先画、热点压在上面），高亮处的亚像素重叠不会被冷色盖住。
 */
export function drawDensityTile(
  ctx: DensityFillCtx, index: GridIndex<DensityGrid>, scale: DensityScale,
  z: number, tx: number, ty: number, tileSize: number, cellM: number,
): number {
  const worldPx = tileSize * 2 ** z
  const latC = latOfMercY((ty + 0.5) / 2 ** z)
  const cellPx = cellM / metersPerPixel(latC, z, tileSize)
  const size = Math.max(1, cellPx)
  const padHalf = size / 2
  // 方块会压进相邻瓦片，取点要带上半个方块的外扩，否则瓦片边界处会出现断带
  const ids = collectTile(index, z, tx, ty, tileSize, padHalf + 2)
  if (!ids.length) return 0

  const ox = tx * tileSize
  const oy = ty * tileSize
  const groups = new Map<number, number[]>()
  for (const i of ids) {
    const step = densityStep(levelOf(index.grid.weight[i], scale.p99))
    let g = groups.get(step)
    if (!g) { g = []; groups.set(step, g) }
    g.push(i)
  }

  if (cellPx < 1) {
    // 低层级：一个 200 m 格不到 1 px。从密到疏画、每个像素只落一次，
    // 保证该像素显示的是覆盖它的最高色阶，而不是几格半透明色的叠加。
    const drawn = new Set<number>()
    const steps = Array.from(groups.keys()).sort((a, b) => b - a)
    for (const step of steps) {
      ctx.fillStyle = fillOf(step)
      for (const i of groups.get(step)!) {
        const px = Math.round(index.mx[i] * worldPx - ox)
        const py = Math.round(index.my[i] * worldPx - oy)
        const key = (px + 8) * 1024 + (py + 8)
        if (drawn.has(key)) continue
        drawn.add(key)
        ctx.fillRect(px, py, 1, 1)
      }
    }
    return ids.length
  }

  const steps = Array.from(groups.keys()).sort((a, b) => a - b)
  // 外扩半像素：部分 4×4 块的格中心取的是块内子格均值（缺格时中心会偏），
  // 相邻方块之间实测会漏出 1 px 底色细缝。外扩后同一档的格子并成一条路径一次填充
  // （重叠区只算一次，不会叠色），跨档的接缝只重叠 1 px，看不出深色格线。
  const half = size / 2 + 0.5
  for (const step of steps) {
    ctx.fillStyle = fillOf(step)
    ctx.beginPath()
    for (const i of groups.get(step)!) {
      const x = index.mx[i] * worldPx - ox
      const y = index.my[i] * worldPx - oy
      const x0 = Math.round(x - half)
      const y0 = Math.round(y - half)
      const x1 = Math.round(x + half)
      const y1 = Math.round(y + half)
      ctx.rect(x0, y0, Math.max(1, x1 - x0), Math.max(1, y1 - y0))
    }
    ctx.fill()
  }
  return ids.length
}
