/* ============================================================================
 * 用户分布云图 NGD1 解包 / 色阶 / 瓦片绘制（vitest，纯函数）
 * ============================================================================
 * 守住三件「错了不报错、只是图画歪」的事：
 *   1. 字节偏移与后端 pack_density 一致（tests/test_ngi_coverage_api.py 守另一半）；
 *   2. 色阶按 log 拉伸、以 P99 封顶 —— 否则长尾数据下除热点外全图看不见；
 *   3. 瓦片绘制不画方块（用户明确要求不要 grid 边框）：只允许 drawImage 圆斑。
 * ========================================================================== */
import { describe, expect, it } from 'vitest'

import { buildIndex } from '../coverageGrid'
import {
  DENSITY_RAMP, densityAlpha, densityColor, densityScale, drawDensityTile, levelOf,
  parseDensityBlob, splatRadius, type DensityCtx, type Splat,
} from '../densityGrid'

function packDensity(rows: [number, number, number][]): ArrayBuffer {
  const n = rows.length
  const buf = new ArrayBuffer(8 + 12 * n)
  const u8 = new Uint8Array(buf)
  u8.set([78, 71, 68, 49]) // "NGD1"
  new DataView(buf).setUint32(4, n, true)
  const lon = new Float32Array(buf, 8, n)
  const lat = new Float32Array(buf, 8 + 4 * n, n)
  const weight = new Float32Array(buf, 8 + 8 * n, n)
  rows.forEach(([x, y, w], i) => { lon[i] = x; lat[i] = y; weight[i] = w })
  return buf
}

describe('parseDensityBlob', () => {
  it('按 NGD1 偏移解出经纬度与采样点', () => {
    const g = parseDensityBlob(packDensity([[-10.8, 6.3, 12], [-10.799, 6.301, 3400]]))
    expect(g.count).toBe(2)
    expect(g.lon[1]).toBeCloseTo(-10.799, 5)
    expect(g.lat[0]).toBeCloseTo(6.3, 5)
    expect(Array.from(g.weight)).toEqual([12, 3400])
  })

  it('魔数不对 / 截断时明确报错，而不是画一片乱点', () => {
    const bad = packDensity([[-10.8, 6.3, 1]])
    new Uint8Array(bad)[0] = 0
    expect(() => parseDensityBlob(bad)).toThrow(/magic/)
    expect(() => parseDensityBlob(packDensity([[-10.8, 6.3, 1]]).slice(0, 14))).toThrow(/truncated/)
    expect(() => parseDensityBlob(new ArrayBuffer(3))).toThrow(/short/)
  })

  it('空云图合法', () => {
    expect(parseDensityBlob(packDensity([])).count).toBe(0)
  })
})

describe('色阶', () => {
  const grid = parseDensityBlob(packDensity(
    Array.from({ length: 100 }, (_, i) => [-10.8 + i * 1e-4, 6.3, i + 1] as [number, number, number]),
  ))

  it('densityScale 给出 p99 / max / 总和', () => {
    const s = densityScale(grid)
    expect(s.total).toBe(5050) // 1+2+…+100
    expect(s.max).toBe(100)
    expect(s.p99).toBeGreaterThan(90)
    expect(s.p99).toBeLessThanOrEqual(100)
  })

  it('levelOf 为 0 时是 0，P99 及更大封到 1，且单调递增', () => {
    expect(levelOf(0, 100)).toBe(0)
    expect(levelOf(-5, 100)).toBe(0)
    expect(levelOf(100, 100)).toBe(1)
    expect(levelOf(999999, 100)).toBe(1)
    expect(levelOf(1, 100)).toBeLessThan(levelOf(10, 100))
    expect(levelOf(10, 100)).toBeLessThan(levelOf(100, 100))
  })

  it('log 拉伸让中位数量级的格也能落到中间色阶（线性会贴底）', () => {
    // 中位数 26、p99 约 8586 的真实分布：线性只有 0.3%，log 约 36%
    expect(levelOf(26, 8586)).toBeGreaterThan(0.25)
    expect(levelOf(26, 8586)).toBeLessThan(0.5)
    expect(levelOf(8586, 8586)).toBeCloseTo(1, 6)
  })

  it('densityColor 在两端取到调色板端点，超出范围被夹住', () => {
    expect(densityColor(0)).toBe(DENSITY_RAMP[0].color)
    expect(densityColor(1)).toBe(DENSITY_RAMP[DENSITY_RAMP.length - 1].color)
    expect(densityColor(-1)).toBe(DENSITY_RAMP[0].color)
    expect(densityColor(2)).toBe(DENSITY_RAMP[DENSITY_RAMP.length - 1].color)
    expect(densityColor(0.5)).toMatch(/^#[0-9a-f]{6}$/)
  })

  it('稀疏处更透明（云图要有浓度层次）', () => {
    expect(densityAlpha(0)).toBeLessThan(densityAlpha(1))
  })
})

describe('drawDensityTile', () => {
  // Monrovia 附近铺 40×40 个 200 m 格
  const step = 200 / 111320
  const rows: [number, number, number][] = []
  for (let i = 0; i < 40; i++) {
    for (let j = 0; j < 40; j++) rows.push([-10.8 + i * step, 6.3 + j * step, (i * 40 + j) % 500 + 1])
  }
  const grid = parseDensityBlob(packDensity(rows))
  const index = buildIndex(grid)
  const scale = densityScale(grid)

  it('只画圆斑（drawImage），不画方块 / 描边 —— 用户要求不要 grid 边框', () => {
    const z = 14
    const t = {
      x: Math.floor(((-10.8 + 20 * step + 180) / 360) * 2 ** z),
      y: Math.floor((0.5 - Math.log((1 + Math.sin((6.3 + 20 * step) * Math.PI / 180))
        / (1 - Math.sin((6.3 + 20 * step) * Math.PI / 180))) / (4 * Math.PI)) * 2 ** z),
    }
    const levels: number[] = []
    const ctx: DensityCtx = {
      globalAlpha: 1,
      drawImage(img: CanvasImageSource) {
        expect(img).toBeTruthy()
      },
    }
    const splat = (level: number, radius: number): Splat => {
      levels.push(level)
      expect(radius).toBeGreaterThanOrEqual(2.2)
      return { img: { width: 8, height: 8 } as unknown as CanvasImageSource, size: 8 }
    }
    const n = drawDensityTile(ctx, index, scale, z, t.x, t.y, 256, 200, splat)
    expect(n).toBeGreaterThan(0)
    expect(levels.length).toBe(n)
    // 升序绘制：热点压在冷色之上
    for (let i = 1; i < levels.length; i++) expect(levels[i]).toBeGreaterThanOrEqual(levels[i - 1])
  })

  it('splatRadius 随缩放夹在 2.2~28 px', () => {
    expect(splatRadius(0.3)).toBe(2.2)
    expect(splatRadius(10)).toBeCloseTo(12.5, 6)
    expect(splatRadius(9999)).toBe(28)
  })
})
