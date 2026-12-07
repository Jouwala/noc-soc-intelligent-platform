/* ============================================================================
 * Key Link 图表排序（2026-12-06 按用户要求：按名字排，同一站点的图聚在一起）
 * ----------------------------------------------------------------------------
 * 后端 /api/prtg/key-link 的 graphs 按 PRTG 地图对象位置（top/left）下发 ——
 * 那是地图上的摆放顺序，页面上看是乱的。这里在渲染前按图名重排，
 * 只影响顺序，不改数据。
 *
 * 2026-12-07 用户要求改为**倒序**（Z → A）：YAKRO 这类排在字母表后段的图到最前，
 * 同一站点的图仍连在一起。
 *
 * 排序名 ≠ 显示名：PRTG 地图对象名带 `(005) to ` / `(007) ` 这类编号前缀，
 * 前缀是地图上的链路编号，不是链路名字。排序时忽略它，
 * `(005) to YAKRO-2 LINK` 才会和 `YAKRO-1 LINK` / `YAKRO-3-ID ...` /
 * `YAKRO_LAG(20Gbps)` 排在一起；标题仍显示原始图名（LiveGraph 直接用接口的
 * name）。
 * ========================================================================== */

export interface KeyLinkOrderRow {
  sensor_id: number
  name: string | null
  top?: number | null
  left?: number | null
}

export type KeyLinkSortOrder = 'asc' | 'desc'

/** 地图对象编号前缀：`(005) to ` / `(007) ` / `[12] ` 这类；只剥前缀本身。 */
const MAP_NUMBER_PREFIX = /^\s*[([]\s*\d+\s*[)\]]\s*(?:to\s+)?/i

/** 参与排序的名字：去掉编号前缀；空名字返回空串（排序时排最后）。 */
export function keyLinkSortName(name?: string | null): string {
  return String(name ?? '').replace(MAP_NUMBER_PREFIX, '').trim()
}

function rank(value?: number | null): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : Number.MAX_SAFE_INTEGER
}

/**
 * 图名比较；缺省升序，'desc' 为倒序（Z → A）。
 * 两条与方向无关的约定：
 *   ① 连图名都取不到的图永远排最后（同 prtgGroupSort 的 null 约定：升降序都不改变「空值在最后」）；
 *   ② 同名时按地图位置、sensor_id 升序兜底 —— 7 天视图每 5 秒静默轮询一次，
 *      比较结果必须稳定，否则同分图会随刷新换位置。
 */
export function compareKeyLinkGraphs(
  a: KeyLinkOrderRow,
  b: KeyLinkOrderRow,
  order: KeyLinkSortOrder = 'asc',
): number {
  const an = keyLinkSortName(a.name)
  const bn = keyLinkSortName(b.name)
  if (an !== bn) {
    // 没名字的图排最后（标题会退回 Sensor <id>），升序 / 倒序都一样
    if (!an) return 1
    if (!bn) return -1
    const ax = an.toLowerCase()
    const bx = bn.toLowerCase()
    if (ax !== bx) {
      const cmp = ax < bx ? -1 : 1
      return order === 'desc' ? -cmp : cmp
    }
  }
  const aName = String(a.name ?? '').toLowerCase()
  const bName = String(b.name ?? '').toLowerCase()
  if (aName !== bName) return aName < bName ? -1 : 1
  if (rank(a.top) !== rank(b.top)) return rank(a.top) - rank(b.top)
  if (rank(a.left) !== rank(b.left)) return rank(a.left) - rank(b.left)
  return a.sensor_id - b.sensor_id
}

/** 返回新数组，不改入参（调用方 data 会被下一次轮询整个替换）。 */
export function orderKeyLinkGraphs<T extends KeyLinkOrderRow>(
  graphs: T[],
  order: KeyLinkSortOrder = 'asc',
): T[] {
  return [...graphs].sort((a, b) => compareKeyLinkGraphs(a, b, order))
}
