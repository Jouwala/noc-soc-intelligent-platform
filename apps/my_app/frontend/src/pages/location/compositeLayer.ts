/* ============================================================================
 * location/compositeLayer.ts —— 「综合评估（200 米）」图层的纯函数（解包、UTM 换算、格查找）
 * ============================================================================
 *
 * 数据由 backend/services/ngi_data/ngi_composite.py 离线生成（见该文件头），前端只读三个静态文件：
 *   public/layers/composite_200m.png          Web Mercator 像素的叠加图（1 格 ≈ 2×2 px），L.imageOverlay 直接贴
 *   public/layers/composite_200m.json         bounds / 图例计数 / 阈值 / 生成时间
 *   public/layers/composite_200m_cells.bin    点击弹窗用的逐格指标（约 2 MB，打开图层后才取）
 *
 * 网格：UTM 29N（EPSG:32629），200 m 方格，`ix = floor(E/200)`、`iy = floor(N/200)`。
 * 点击时前端把经纬度换成 UTM 东/北（Krüger 级数，与 pyproj 对照误差 < 1 mm）再查格。
 *
 * CMP1 二进制（小端、无填充；必须与后端 ngi_composite.py 的 CELLS_FORMAT 同步）：
 *   头 12 B：魔数 "CMP1" | uint32 n | uint16 recSize(=33) | uint16 cellM
 *   每格 33 B：ix u16 | iy u16 | samples u32 | rsrp×10 i16(-32768=无) | good% u8(255=无) | pop×10 u32 |
 *             dist_all/10m u16 | dist 2G,3G,4G,5G /10m u16×4 | 格内站点 2G,3G,4G,5G u8×4 | 1 km 内站点 u8 |
 *             flags u8(bit0 低可信 / bit1 站点密) | classes u8(cov 0-1 | user 2-3 | pop 4-5 | site 6-7) | label u8
 * ========================================================================== */

export const COMPOSITE_MAGIC = 'CMP1'
export const COMPOSITE_HEAD = 12
export const COMPOSITE_REC = 33

/** 与后端 LABELS 的顺序一致（label 字节是这里的下标） */
export const COMPOSITE_LABELS = [
  'coverage_gap', 'capacity_risk', 'user_growth', 'nodata_populated', 'nodata_other', 'normal',
] as const
export type CompositeLabel = (typeof COMPOSITE_LABELS)[number]

export const COV_CLASSES = ['nodata', 'weak', 'fair', 'good'] as const
export const LEVEL_CLASSES = ['none', 'low', 'mid', 'high'] as const
export const SITE_CLASSES = ['near', 'mid', 'far'] as const
export const SITE_RATS = ['2G', '3G', '4G', '5G'] as const

export type CompositeLabelMeta = { key: CompositeLabel; zh: string; en: string; rgba: number[]; cells: number }

export type CompositeMeta = {
  version: number
  built_at: string
  /** [[south, west], [north, east]] */
  bounds: [[number, number], [number, number]]
  width: number
  height: number
  cell_m: number
  low_conf_alpha: number
  low_conf_n: number
  labels: CompositeLabelMeta[]
  cells: number
  cells_with_samples: number
  low_conf_cells: number
  sample_total: number
  pop_total: number
  thresholds: { good_dbm: number; weak_dbm: number; near_m: number; far_m: number; dense_n: number; dense_radius_m: number }
  cells_file: string
  cells_bytes: number
  source?: { run_id?: number; synced_at?: string | null }
}

export type CompositeCell = {
  ix: number
  iy: number
  samples: number
  rsrp: number | null
  /** 0~1：样本里 RSRP ≥ -95 dBm 的比例 */
  goodShare: number | null
  pop: number
  /** 米 */
  distAll: number
  /** 米，顺序 2G, 3G, 4G, 5G */
  dist: number[]
  sitesInCell: number[]
  sites1km: number
  lowConf: boolean
  dense: boolean
  cov: (typeof COV_CLASSES)[number]
  user: (typeof LEVEL_CLASSES)[number]
  popClass: (typeof LEVEL_CLASSES)[number]
  site: (typeof SITE_CLASSES)[number]
  label: CompositeLabel
}

export type CompositeCells = {
  count: number
  cellM: number
  view: DataView
  /** key = ix * 65536 + iy → 记录下标 */
  index: Map<number, number>
}

/* ---------------------------------------------------------------- UTM 29N（Krüger） */
const A = 6378137
const F = 1 / 298.257223563
const N = F / (2 - F)
const AA = (A / (1 + N)) * (1 + (N * N) / 4 + (N ** 4) / 64)
const K0 = 0.9996
const LON0 = -9
const ALPHA = [N / 2 - (2 * N ** 2) / 3 + (5 * N ** 3) / 16, (13 * N ** 2) / 48 - (3 * N ** 3) / 5, (61 * N ** 3) / 240]
const BETA = [N / 2 - (2 * N ** 2) / 3 + (37 * N ** 3) / 96, N ** 2 / 48 + N ** 3 / 15, (17 * N ** 3) / 480]
const DELTA = [2 * N - (2 * N ** 2) / 3 - 2 * N ** 3, (7 * N ** 2) / 3 - (8 * N ** 3) / 5, (56 * N ** 3) / 15]
const RAD = Math.PI / 180

/** 经纬度（度）→ UTM 29N [东, 北]（米） */
export function utm29(lat: number, lon: number): [number, number] {
  const s = Math.sin(lat * RAD)
  const dl = (lon - LON0) * RAD
  const q = (2 * Math.sqrt(N)) / (1 + N)
  const t = Math.sinh(Math.atanh(s) - q * Math.atanh(q * s))
  const xi0 = Math.atan2(t, Math.cos(dl))
  const et0 = Math.atanh(Math.sin(dl) / Math.sqrt(1 + t * t))
  let xi = xi0
  let et = et0
  for (let j = 1; j <= 3; j++) {
    xi += ALPHA[j - 1] * Math.sin(2 * j * xi0) * Math.cosh(2 * j * et0)
    et += ALPHA[j - 1] * Math.cos(2 * j * xi0) * Math.sinh(2 * j * et0)
  }
  return [500000 + K0 * AA * et, K0 * AA * xi]
}

/** UTM 29N [东, 北]（米）→ [纬度, 经度]（度） */
export function utm29Inverse(e: number, n: number): [number, number] {
  const xi = n / (K0 * AA)
  const et = (e - 500000) / (K0 * AA)
  let xi0 = xi
  let et0 = et
  for (let j = 1; j <= 3; j++) {
    xi0 -= BETA[j - 1] * Math.sin(2 * j * xi) * Math.cosh(2 * j * et)
    et0 -= BETA[j - 1] * Math.cos(2 * j * xi) * Math.sinh(2 * j * et)
  }
  const chi = Math.asin(Math.sin(xi0) / Math.cosh(et0))
  let ph = chi
  for (let j = 1; j <= 3; j++) ph += DELTA[j - 1] * Math.sin(2 * j * chi)
  const lam = LON0 * RAD + Math.atan2(Math.sinh(et0), Math.cos(xi0))
  return [ph / RAD, lam / RAD]
}

/* ---------------------------------------------------------------- 解包与查找 */
export function parseCompositeCells(buf: ArrayBuffer): CompositeCells {
  if (buf.byteLength < COMPOSITE_HEAD) throw new Error(`composite cells too short (${buf.byteLength} B)`)
  const view = new DataView(buf)
  const magic = String.fromCharCode(view.getUint8(0), view.getUint8(1), view.getUint8(2), view.getUint8(3))
  if (magic !== COMPOSITE_MAGIC) throw new Error(`composite cells: bad magic ${JSON.stringify(magic)}`)
  const count = view.getUint32(4, true)
  const rec = view.getUint16(8, true)
  const cellM = view.getUint16(10, true)
  if (rec !== COMPOSITE_REC) throw new Error(`composite cells: record size ${rec} ≠ ${COMPOSITE_REC}`)
  if (buf.byteLength < COMPOSITE_HEAD + count * rec) {
    throw new Error(`composite cells truncated: ${buf.byteLength} < ${COMPOSITE_HEAD + count * rec}`)
  }
  const index = new Map<number, number>()
  for (let i = 0; i < count; i++) {
    const o = COMPOSITE_HEAD + i * rec
    index.set(view.getUint16(o, true) * 65536 + view.getUint16(o + 2, true), i)
  }
  return { count, cellM, view, index }
}

export function decodeCell(cells: CompositeCells, i: number): CompositeCell {
  const v = cells.view
  const o = COMPOSITE_HEAD + i * COMPOSITE_REC
  const rsrp = v.getInt16(o + 8, true)
  const good = v.getUint8(o + 10)
  const flags = v.getUint8(o + 29 + 1)
  const cls = v.getUint8(o + 31)
  const label = COMPOSITE_LABELS[v.getUint8(o + 32)] ?? 'normal'
  const dist = [0, 1, 2, 3].map((k) => v.getUint16(o + 17 + 2 * k, true) * 10)
  const sitesInCell = [0, 1, 2, 3].map((k) => v.getUint8(o + 25 + k))
  return {
    ix: v.getUint16(o, true),
    iy: v.getUint16(o + 2, true),
    samples: v.getUint32(o + 4, true),
    rsrp: rsrp === -32768 ? null : rsrp / 10,
    goodShare: good === 255 ? null : good / 100,
    pop: v.getUint32(o + 11, true) / 10,
    distAll: v.getUint16(o + 15, true) * 10,
    dist,
    sitesInCell,
    sites1km: v.getUint8(o + 29),
    lowConf: (flags & 1) === 1,
    dense: (flags & 2) === 2,
    cov: COV_CLASSES[cls & 3],
    user: LEVEL_CLASSES[(cls >> 2) & 3],
    popClass: LEVEL_CLASSES[(cls >> 4) & 3],
    site: SITE_CLASSES[Math.min(2, (cls >> 6) & 3)],
    label,
  }
}

/** 经纬度所在的 200 m 格：{ix, iy} 与（若有数据）该格的指标 */
export function locateCell(cells: CompositeCells, lat: number, lon: number): { ix: number; iy: number; cell: CompositeCell | null } {
  const [e, n] = utm29(lat, lon)
  const ix = Math.floor(e / cells.cellM)
  const iy = Math.floor(n / cells.cellM)
  const i = cells.index.get(ix * 65536 + iy)
  return { ix, iy, cell: i == null ? null : decodeCell(cells, i) }
}

/** 一格的四个角（[[lat,lon] × 4]），画外框用 */
export function cellCorners(ix: number, iy: number, cellM: number): [number, number][] {
  return [[0, 0], [1, 0], [1, 1], [0, 1]].map(([dx, dy]) => utm29Inverse((ix + dx) * cellM, (iy + dy) * cellM))
}
