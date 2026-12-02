import { describe, expect, it } from 'vitest'

import {
  COMPOSITE_HEAD, COMPOSITE_REC, cellCorners, decodeCell, locateCell, parseCompositeCells, utm29, utm29Inverse,
} from '../compositeLayer'

/** 按后端 CELLS_FORMAT 手工打一格，守住前后端二进制格式 */
function pack(cells: { ix: number; iy: number; samples: number; rsrp10: number; good: number; pop10: number; dall: number;
  d: number[]; s: number[]; n1: number; flags: number; cls: number; label: number }[]): ArrayBuffer {
  const buf = new ArrayBuffer(COMPOSITE_HEAD + cells.length * COMPOSITE_REC)
  const v = new DataView(buf)
  'CMP1'.split('').forEach((c, i) => v.setUint8(i, c.charCodeAt(0)))
  v.setUint32(4, cells.length, true); v.setUint16(8, COMPOSITE_REC, true); v.setUint16(10, 200, true)
  cells.forEach((c, i) => {
    const o = COMPOSITE_HEAD + i * COMPOSITE_REC
    v.setUint16(o, c.ix, true); v.setUint16(o + 2, c.iy, true); v.setUint32(o + 4, c.samples, true)
    v.setInt16(o + 8, c.rsrp10, true); v.setUint8(o + 10, c.good); v.setUint32(o + 11, c.pop10, true)
    v.setUint16(o + 15, c.dall, true); c.d.forEach((x, k) => v.setUint16(o + 17 + 2 * k, x, true))
    c.s.forEach((x, k) => v.setUint8(o + 25 + k, x)); v.setUint8(o + 29, c.n1); v.setUint8(o + 30, c.flags)
    v.setUint8(o + 31, c.cls); v.setUint8(o + 32, c.label)
  })
  return buf
}

describe('utm29', () => {
  it('matches pyproj (EPSG:32629) to < 1 mm', () => {
    const [e, n] = utm29(6.3, -10.78)
    expect(e).toBeCloseTo(303087.6575675738, 3)
    expect(n).toBeCloseTo(696703.1324880898, 3)
    const [e2, n2] = utm29(7.0, -9.0)
    expect(e2).toBeCloseTo(500000, 6)
    expect(n2).toBeCloseTo(773748.8657700638, 3)
  })
  it('round-trips', () => {
    const [e, n] = utm29(8.4, -7.5)
    const [lat, lon] = utm29Inverse(e, n)
    expect(lat).toBeCloseTo(8.4, 8)
    expect(lon).toBeCloseTo(-7.5, 8)
  })
})

describe('composite cells', () => {
  const [e, n] = utm29(6.3, -10.78)
  const ix = Math.floor(e / 200)
  const iy = Math.floor(n / 200)
  const buf = pack([{ ix, iy, samples: 1739, rsrp10: -1084, good: 12, pop10: 3046, dall: 59, d: [100, 200, 59, 65535],
    s: [0, 1, 2, 0], n1: 2, flags: 3, cls: 1 | (3 << 2) | (3 << 4) | (1 << 6), label: 0 },
  { ix: ix + 1, iy, samples: 0, rsrp10: -32768, good: 255, pop10: 0, dall: 5, d: [1, 1, 1, 1], s: [0, 0, 0, 0], n1: 0, flags: 0, cls: 0, label: 4 }])
  it('decodes a record', () => {
    const cells = parseCompositeCells(buf)
    expect(cells.count).toBe(2)
    const r = locateCell(cells, 6.3, -10.78)
    expect(r.ix).toBe(ix)
    expect(r.cell).toMatchObject({
      samples: 1739, rsrp: -108.4, goodShare: 0.12, pop: 304.6, distAll: 590, sites1km: 2, lowConf: true, dense: true,
      cov: 'weak', user: 'high', popClass: 'high', site: 'mid', label: 'coverage_gap', sitesInCell: [0, 1, 2, 0],
    })
    expect(r.cell?.dist).toEqual([1000, 2000, 590, 655350])
  })
  it('null fields and misses', () => {
    const cells = parseCompositeCells(buf)
    const c = decodeCell(cells, 1)
    expect(c.rsrp).toBeNull()
    expect(c.goodShare).toBeNull()
    expect(c.label).toBe('nodata_other')
    expect(locateCell(cells, 5.0, -10.0).cell).toBeNull()
  })
  it('rejects bad blobs', () => {
    expect(() => parseCompositeCells(new ArrayBuffer(4))).toThrow()
    const bad = buf.slice(0)
    new DataView(bad).setUint8(0, 0x58)
    expect(() => parseCompositeCells(bad)).toThrow(/bad magic/)
    expect(() => parseCompositeCells(buf.slice(0, COMPOSITE_HEAD + 10))).toThrow(/truncated/)
  })
  it('corners are ~200 m apart', () => {
    const c = cellCorners(ix, iy, 200)
    expect(c).toHaveLength(4)
    expect(Math.abs(c[1][0] - c[0][0])).toBeLessThan(0.003)
  })
})
