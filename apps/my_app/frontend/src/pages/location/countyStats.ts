/* ============================================================================
 * location/countyStats —— 右下角「按州统计」表格的纯函数层（无 React / Leaflet）
 * ============================================================================
 * 数据是离线生成的静态文件 layers/county_stats.json（backend/services/ngi_data/ngi_county_stats.py）：
 * 15 个 county 各一行，覆盖 / 用户样本 / 站点 / 人口 / 综合评估五组原始计数；
 * 百分比、占比、密度都在这里由计数算出来，保证「合计」行与各州口径一致。
 * 表格随当前打开的图层出现对应的页签：
 *   覆盖 RSRP → cov；用户分布 → users；2G/3G/LTE/5G NR 小区 → sites（只列已打开的制式）；
 *   人口密度 → pop；综合评估 → cmp。
 * ========================================================================== */

export type Rat = '2G' | '3G' | '4G' | '5G'
export const RATS: Rat[] = ['2G', '3G', '4G', '5G']
export type StatTab = 'cov' | 'users' | 'sites' | 'pop' | 'cmp'
export const TAB_ORDER: StatTab[] = ['cov', 'users', 'sites', 'pop', 'cmp']

export type CountyBlock = {
  cov: { cells: number; good: number; fair: number; weak: number; mean_rsrp: number | null }
  users: { samples: number; per_km2?: number | null }
  pop: { pop: number; density?: number | null }
  sites: Record<Rat, number>
  cells: Record<Rat, number>
  cmp: Record<string, number>
}
export type CountyRow = CountyBlock & { key: string; area_km2: number }
export type CountyStats = {
  version: number
  built_at: string
  labels: string[]
  method: { good_dbm: number; weak_dbm: number; cell_m: number }
  counties: CountyRow[]
  total: CountyBlock & { area_km2: number }
  outside: CountyBlock
  national: { samples: number; pop: number }
}

export type OpenLayers = {
  coverage: boolean
  users: boolean
  g2: boolean
  g3: boolean
  g4: boolean
  g5: boolean
  pop: boolean
  composite: boolean
}

/** 当前打开的图层对应哪些页签（顺序固定）。 */
export function activeTabs(o: OpenLayers): StatTab[] {
  const on: Record<StatTab, boolean> = {
    cov: o.coverage, users: o.users, sites: o.g2 || o.g3 || o.g4 || o.g5, pop: o.pop, cmp: o.composite,
  }
  return TAB_ORDER.filter((k) => on[k])
}

/** 已打开的站点制式（4G = LTE 小区层，5G = 5G NR 小区层）。 */
export function openTechs(o: OpenLayers): Rat[] {
  return RATS.filter((r) => ({ '2G': o.g2, '3G': o.g3, '4G': o.g4, '5G': o.g5 })[r])
}

export type Fmt = 'int' | 'pct' | 'dbm' | 'dec1'
export type StatsRow = CountyBlock & { area_km2?: number }
export type ColSpec = {
  id: string
  labelKey: string
  titleKey?: string
  fmt: Fmt
  get: (r: StatsRow, total: StatsRow) => number | null
}

const ratio = (a: number, b: number): number | null => (b > 0 ? (a / b) * 100 : null)

export function columnsFor(tab: StatTab, techs: Rat[], labels: string[]): ColSpec[] {
  switch (tab) {
    case 'cov':
      return [
        { id: 'rsrp', labelKey: 'loc.cty.col.meanRsrp', titleKey: 'loc.cty.hint.meanRsrp', fmt: 'dbm', get: (r) => r.cov.mean_rsrp },
        { id: 'good', labelKey: 'loc.cty.col.good', titleKey: 'loc.cty.hint.cov', fmt: 'pct', get: (r) => ratio(r.cov.good, r.cov.cells) },
        { id: 'fair', labelKey: 'loc.cty.col.fair', titleKey: 'loc.cty.hint.cov', fmt: 'pct', get: (r) => ratio(r.cov.fair, r.cov.cells) },
        { id: 'weak', labelKey: 'loc.cty.col.weak', titleKey: 'loc.cty.hint.cov', fmt: 'pct', get: (r) => ratio(r.cov.weak, r.cov.cells) },
        { id: 'cells', labelKey: 'loc.cty.col.gridCells', titleKey: 'loc.cty.hint.gridCells', fmt: 'int', get: (r) => r.cov.cells },
      ]
    case 'users':
      return [
        { id: 'samples', labelKey: 'loc.cty.col.samples', titleKey: 'loc.cty.hint.users', fmt: 'int', get: (r) => r.users.samples },
        { id: 'share', labelKey: 'loc.cty.col.share', fmt: 'pct', get: (r, t) => ratio(r.users.samples, t.users.samples) },
        { id: 'perKm2', labelKey: 'loc.cty.col.perKm2', fmt: 'int', get: (r) => r.users.per_km2 ?? null },
      ]
    case 'sites':
      return (techs.length ? techs : RATS).map((rat) => ({
        id: `s${rat}`, labelKey: `loc.cty.col.sites${rat}`, titleKey: 'loc.cty.hint.sites', fmt: 'int' as Fmt, get: (r: StatsRow) => r.sites[rat],
      }))
    case 'pop':
      return [
        { id: 'pop', labelKey: 'loc.cty.col.pop', titleKey: 'loc.cty.hint.pop', fmt: 'int', get: (r) => r.pop.pop },
        { id: 'share', labelKey: 'loc.cty.col.share', fmt: 'pct', get: (r, t) => ratio(r.pop.pop, t.pop.pop) },
        { id: 'density', labelKey: 'loc.cty.col.popKm2', fmt: 'dec1', get: (r) => r.pop.density ?? null },
      ]
    case 'cmp':
    default:
      return labels.map((l) => ({
        id: `c_${l}`, labelKey: `loc.cty.cmp.${l}`, titleKey: `loc.cmp.lab.${l}`, fmt: 'int' as Fmt, get: (r: StatsRow) => r.cmp[l] ?? 0,
      }))
  }
}

export function fmtValue(v: number | null, fmt: Fmt, nl: string): string {
  if (v == null || Number.isNaN(v)) return '—'
  switch (fmt) {
    case 'pct': return `${v.toLocaleString(nl, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`
    case 'dbm': return v.toLocaleString(nl, { minimumFractionDigits: 1, maximumFractionDigits: 1 })
    case 'dec1': return v.toLocaleString(nl, { minimumFractionDigits: 1, maximumFractionDigits: 1 })
    default: return Math.round(v).toLocaleString(nl)
  }
}

/** 州名 → i18n 键里的 slug（`River Cess` → `river_cess`）。 */
export const countySlug = (key: string) => key.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '')

export type SortState = { col: string; dir: 'asc' | 'desc' }

/** 排序：col='name' 按显示名；其余按列值（空值永远排最后）。 */
export function sortRows(
  rows: CountyRow[], cols: ColSpec[], total: StatsRow, sort: SortState, nameOf: (r: CountyRow) => string,
): CountyRow[] {
  const out = rows.slice()
  const sign = sort.dir === 'asc' ? 1 : -1
  if (sort.col === 'name') return out.sort((a, b) => sign * nameOf(a).localeCompare(nameOf(b)))
  const c = cols.find((x) => x.id === sort.col)
  if (!c) return out
  return out.sort((a, b) => {
    const va = c.get(a, total)
    const vb = c.get(b, total)
    if (va == null && vb == null) return nameOf(a).localeCompare(nameOf(b))
    if (va == null) return 1
    if (vb == null) return -1
    return va === vb ? nameOf(a).localeCompare(nameOf(b)) : sign * (va - vb)
  })
}

/** 解析并粗校验 county_stats.json（缺字段就抛错，让面板显示错误而不是画出一张空表）。 */
export function parseCountyStats(j: unknown): CountyStats {
  const o = j as Partial<CountyStats> | null
  if (!o || !Array.isArray(o.counties) || !o.counties.length || !o.total || !o.built_at || !Array.isArray(o.labels)) {
    throw new Error('county_stats.json: unexpected format')
  }
  return o as CountyStats
}
