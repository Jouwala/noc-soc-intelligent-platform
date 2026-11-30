/* ============================================================================
 * location/densityGrid.ts —— 「用户分布」热力云图的解包、色阶与瓦片绘制（纯函数）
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
 * 为什么不用方块画（2026-11-30 用户要求「不要 grid 的边框」）：
 *   200 m 格在 z11~z13 只有 2~12 px，画成 fillRect 就是一张带发丝缝的棋盘格，
 *   一眼能看出「一格一格」；而用户要的是分布云图。所以每格画成一团柔和的
 *   径向圆斑（半径 ≈ 1.6 格），相邻圆斑互相叠压 —— 没有直线边、没有格缝，
 *   远看是连续的云，放大后仍能看出 200 m 的空间尺度。
 *   圆斑用「预制精灵 + drawImage」而不是每格 createRadialGradient：
 *   一个瓦片上千格，逐格建渐变会卡主线程（17.8 万 50 m 格点的教训见 coverageGrid.ts）。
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

/** 稀疏处的圆斑更淡，密集处更实 —— 云图才有「浓度」的层次 */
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

export type Splat = { img: CanvasImageSource; size: number }
export type SplatFactory = (level: number, radius: number) => Splat

export type DensityCtx = {
  globalAlpha: number
  drawImage: (img: CanvasImageSource, dx: number, dy: number, dw: number, dh: number) => void
}

/** 圆斑半径（CSS px）：1.25 格（相邻格仍叠压，看不出格缝；又不至于把底图糊死） */
export function splatRadius(cellPx: number): number {
  return Math.max(2.2, Math.min(28, cellPx * 1.25))
}

/**
 * 在一张瓦片上画一片云；返回画了多少格。ctx 是 CSS 像素坐标系（调用方负责 dpr 缩放）。
 * 按色阶升序画（稀疏先画、热点压在上面），这样热点不会被周围的冷色盖住。
 */
export function drawDensityTile(
  ctx: DensityCtx, index: GridIndex<DensityGrid>, scale: DensityScale,
  z: number, tx: number, ty: number, tileSize: number, cellM: number,
  splat: SplatFactory,
): number {
  const worldPx = tileSize * 2 ** z
  const latC = latOfMercY((ty + 0.5) / 2 ** z)
  const radius = splatRadius(cellM / metersPerPixel(latC, z, tileSize))
  // 圆斑会压进相邻瓦片，取点要带上半径的外扩，否则瓦片边界处会出现水平/垂直断带
  const ids = collectTile(index, z, tx, ty, tileSize, radius + 2)
  if (!ids.length) return 0

  const cells = ids.map((i) => ({ i, level: levelOf(index.grid.weight[i], scale.p99) }))
  cells.sort((a, b) => a.level - b.level)

  const ox = tx * tileSize
  const oy = ty * tileSize
  ctx.globalAlpha = 1
  for (const c of cells) {
    const sp = splat(c.level, radius)
    const half = sp.size / 2
    ctx.drawImage(sp.img, index.mx[c.i] * worldPx - ox - half,
      index.my[c.i] * worldPx - oy - half, sp.size, sp.size)
  }
  return cells.length
}
