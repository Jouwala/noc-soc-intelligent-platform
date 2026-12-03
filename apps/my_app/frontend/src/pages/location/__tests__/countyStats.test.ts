import { describe, expect, it } from 'vitest'

import {
  activeTabs, columnsFor, countySlug, fmtValue, openTechs, parseCountyStats, sortRows, type CountyRow, type CountyStats, type OpenLayers,
} from '../countyStats'

const blk = (samples: number, pop: number, cells: number, good: number, fair: number, weak: number, rsrp: number | null) => ({
  cov: { cells, good, fair, weak, mean_rsrp: rsrp },
  users: { samples, per_km2: samples / 10 },
  pop: { pop, density: pop / 10 },
  sites: { '2G': 1, '3G': 2, '4G': 3, '5G': 0 },
  cells: { '2G': 3, '3G': 4, '4G': 9, '5G': 0 },
  cmp: { coverage_gap: 1, capacity_risk: 0, user_growth: 2, nodata_populated: 0, nodata_other: 5, normal: 7 },
})
const rows: CountyRow[] = [
  { key: 'Bomi', area_km2: 10, ...blk(100, 1000, 10, 5, 3, 2, -96.5) },
  { key: 'River Cess', area_km2: 10, ...blk(300, 500, 0, 0, 0, 0, null) },
  { key: 'Lofa', area_km2: 10, ...blk(200, 2000, 20, 10, 5, 5, -90) },
]
const stats: CountyStats = {
  version: 1, built_at: '2026-12-03T00:00:00+00:00', labels: ['coverage_gap', 'normal'], method: { good_dbm: -95, weak_dbm: -105, cell_m: 200 },
  counties: rows, total: { area_km2: 30, ...blk(600, 3500, 30, 15, 8, 7, -93) }, outside: blk(0, 0, 0, 0, 0, 0, null), national: { samples: 600, pop: 3500 },
}
const none: OpenLayers = { coverage: false, users: false, g2: false, g3: false, g4: false, g5: false, pop: false, composite: false }

describe('tabs', () => {
  it('shows nothing when no layer is open', () => expect(activeTabs(none)).toEqual([]))
  it('maps layers to tabs in fixed order', () => {
    expect(activeTabs({ ...none, composite: true, coverage: true, g4: true })).toEqual(['cov', 'sites', 'cmp'])
    expect(activeTabs({ ...none, pop: true, users: true })).toEqual(['users', 'pop'])
  })
  it('lists only the open technologies', () => expect(openTechs({ ...none, g5: true, g2: true })).toEqual(['2G', '5G']))
})

describe('columns', () => {
  const total = stats.total
  it('coverage shares come from grid-cell counts', () => {
    const cols = columnsFor('cov', [], [])
    const g = cols.find((c) => c.id === 'good')!
    expect(g.get(rows[0], total)).toBeCloseTo(50)
    expect(g.get(rows[1], total)).toBeNull() // 0 cells → no share, not NaN
    expect(cols.find((c) => c.id === 'rsrp')!.get(rows[2], total)).toBe(-90)
  })
  it('user / population shares use the in-county total', () => {
    expect(columnsFor('users', [], []).find((c) => c.id === 'share')!.get(rows[2], total)).toBeCloseTo(33.333, 2)
    expect(columnsFor('pop', [], []).find((c) => c.id === 'share')!.get(rows[0], total)).toBeCloseTo(28.571, 2)
  })
  it('site columns follow the open technologies', () => {
    expect(columnsFor('sites', ['4G', '5G'], []).map((c) => c.id)).toEqual(['s4G', 's5G'])
    expect(columnsFor('sites', [], []).length).toBe(4)
    expect(columnsFor('sites', ['3G'], [])[0].get(rows[0], total)).toBe(2)
  })
  it('composite columns come from the label list', () => {
    const cols = columnsFor('cmp', [], stats.labels)
    expect(cols.map((c) => c.labelKey)).toEqual(['loc.cty.cmp.coverage_gap', 'loc.cty.cmp.normal'])
    expect(cols[1].get(rows[0], total)).toBe(7)
  })
})

describe('format / sort / parse', () => {
  it('formats values', () => {
    expect(fmtValue(null, 'int', 'en-US')).toBe('—')
    expect(fmtValue(1234567.4, 'int', 'en-US')).toBe('1,234,567')
    expect(fmtValue(12.345, 'pct', 'en-US')).toBe('12.3%')
    expect(fmtValue(-96.49, 'dbm', 'en-US')).toBe('-96.5')
  })
  it('slugs county names', () => {
    expect(countySlug('River Cess')).toBe('river_cess')
    expect(countySlug('Grand Cape Mount')).toBe('grand_cape_mount')
  })
  it('sorts by value with nulls last, and by name', () => {
    const cols = columnsFor('cov', [], [])
    const nm = (r: CountyRow) => r.key
    expect(sortRows(rows, cols, stats.total, { col: 'rsrp', dir: 'desc' }, nm).map(nm)).toEqual(['Lofa', 'Bomi', 'River Cess'])
    expect(sortRows(rows, cols, stats.total, { col: 'rsrp', dir: 'asc' }, nm).map(nm)).toEqual(['Bomi', 'Lofa', 'River Cess'])
    expect(sortRows(rows, cols, stats.total, { col: 'name', dir: 'asc' }, nm).map(nm)).toEqual(['Bomi', 'Lofa', 'River Cess'])
  })
  it('rejects malformed files', () => {
    expect(() => parseCountyStats({})).toThrow()
    expect(parseCountyStats(stats).counties.length).toBe(3)
  })
})
