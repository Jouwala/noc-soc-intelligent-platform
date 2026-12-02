/* ============================================================================
 * 用户分布栅格 NGD1 解包 / 色阶 / 瓦片绘制（vitest，纯函数）
 * ============================================================================
 * 守住三件「错了不报错、只是图画歪」的事：
 *   1. 字节偏移与后端 pack_density 一致（tests/test_ngi_coverage_api.py 守另一半）；
 *   2. 色阶按 log 拉伸、以 P99 封顶 —— 否则长尾数据下除热点外全图看不见；
 *   3. 瓦片绘制按 200 m 格画填色方块（2026-12-02 用户澄清：数据本来就是 200×200
 *      的栅格，不要画成点）；低层级一格不足 1 px 时同像素只画一次。
 * ========================================================================== */
import { describe, expect, it } from 'vitest'

import { buildIndex } from '../coverageGrid'
import {
  DENSITY_RAMP, DENSITY_STEPS, densityAlpha, densityColor, densityScale, densityStep,
  drawDensityTile, levelOf, parseDensityBlob, type DensityFillCtx,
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

  it('空栅格合法', () => {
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

  it('稀疏处更透明（色块仍要看得出浓度层次）', () => {
    expect(densityAlpha(0)).toBeLessThan(densityAlpha(1))
  })

  it('densityStep 把 0~1 映到 0~24 整档', () => {
    expect(densityStep(0)).toBe(0)
    expect(densityStep(1)).toBe(DENSITY_STEPS)
    expect(densityStep(2)).toBe(DENSITY_STEPS)
    expect(densityStep(0.5)).toBe(12)
  })
})

/* Monrovia 附近铺 40×40 个 200 m 格，供绘制用 */
const step = 200 / 111320
const rows: [number, number, number][] = []
for (let i = 0; i < 40; i++) {
  for (let j = 0; j < 40; j++) rows.push([-10.8 + i * step, 6.3 + j * step, (i * 40 + j) % 500 + 1])
}
const grid = parseDensityBlob(packDensity(rows))
const index = buildIndex(grid)
const scale = densityScale(grid)

/** 盖住网格中心的瓦片坐标 */
function tileAt(z: number): { x: number; y: number } {
  const lon = -10.8 + 20 * step
  const lat = 6.3 + 20 * step
  const s = Math.sin((lat * Math.PI) / 180)
  return {
    x: Math.floor(((lon + 180) / 360) * 2 ** z),
    y: Math.floor((0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * 2 ** z),
  }
}

describe('drawDensityTile', () => {
  it('按 200 m 格画填色方块（fillRect），不再是圆斑 / 点', () => {
    const z = 15 // 200 m ≈ 38 px
    const t = tileAt(z)
    const rects: { x: number; y: number; w: number; h: number }[] = []
    const ctx: DensityFillCtx = {
      fillStyle: '',
      fillRect() { throw new Error('高缩放层级不应画 1 px 点') },
      beginPath() {},
      rect(x, y, w, h) { rects.push({ x, y, w, h }) },
      fill() {},
    }
    const n = drawDensityTile(ctx, index, scale, z, t.x, t.y, 256, 200)
    expect(n).toBeGreaterThan(0)
    expect(rects.length).toBe(n)
    for (const r of rects) {
      // z15 下一个 200 m 格约 38 px；允许 ±1 px 的像素对齐误差
      expect(r.w).toBeGreaterThan(20)
      expect(Math.abs(r.w - r.h)).toBeLessThanOrEqual(1)
    }
  })

  it('按色阶升序画（热点压在冷色之上）：alpha 随绘制顺序不降', () => {
    const z = 15
    const t = tileAt(z)
    const alphas: number[] = []
    const ctx: DensityFillCtx = {
      fillStyle: '',
      fillRect() { throw new Error('高缩放层级不应画 1 px 点') },
      beginPath() {},
      rect() {},
      fill() {
        const m = /rgba\(\d+,\d+,\d+,([\d.]+)\)/.exec(String(ctx.fillStyle))
        expect(m).not.toBeNull()
        alphas.push(Number(m![1]))
      },
    }
    const n = drawDensityTile(ctx, index, scale, z, t.x, t.y, 256, 200)
    expect(n).toBeGreaterThan(0)
    expect(new Set(alphas).size).toBeGreaterThan(1)
    for (let i = 1; i < alphas.length; i++) expect(alphas[i]).toBeGreaterThanOrEqual(alphas[i - 1])
  })

  it('低层级一格不足 1 px：同像素只画一次，不把半透明色叠成实色', () => {
    const z = 7 // 200 m ≈ 0.5 px
    const t = tileAt(z)
    const seen = new Set<string>()
    let drawn = 0
    let dup = 0
    const ctx: DensityFillCtx = {
      fillStyle: '',
      fillRect(x, y, w, h) {
        expect(w).toBe(1)
        expect(h).toBe(1)
        const k = `${x},${y}`
        if (seen.has(k)) dup += 1
        seen.add(k)
        drawn += 1
      },
      beginPath() { throw new Error('低缩放层级不应走方块路径') },
      rect() { throw new Error('低缩放层级不应走方块路径') },
      fill() { throw new Error('低缩放层级不应走方块路径') },
    }
    const n = drawDensityTile(ctx, index, scale, z, t.x, t.y, 256, 200)
    expect(n).toBeGreaterThan(0)
    expect(drawn).toBeGreaterThan(0)
    expect(dup).toBe(0)
  })
})
