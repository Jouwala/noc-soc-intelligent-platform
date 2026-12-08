/* ============================================================================
 * 链路趋势面积图的纯几何（vitest，纯函数）
 * ============================================================================
 * 两件事必须守住：
 *   1. 缺值的时刻**断开**，不得跨缺口连线、也不得补 0（与图上「无数据 ≠ 0%」一致）；
 *   2. Y 轴上界是 1/2/5×10^n，与 PRTG 看板那张趋势图同一套读数。
 * ========================================================================== */
import { describe, expect, it } from 'vitest'

import { niceMax, segments } from '../trendScale'

describe('趋势面积图几何', () => {
  it('Y 轴上界取 1/2/5×10^n，非法值回落到 1', () => {
    expect(niceMax(0)).toBe(1)
    expect(niceMax(-3)).toBe(1)
    expect(niceMax(Number.NaN)).toBe(1)
    expect(niceMax(0.7)).toBe(1)
    expect(niceMax(3.2)).toBe(5)
    expect(niceMax(12)).toBe(20)
    expect(niceMax(41)).toBe(50)
    expect(niceMax(120)).toBe(200)
  })

  it('连续有值的一段是一个区间（闭区间下标）', () => {
    const pts = [{ v: 1 }, { v: 2 }, { v: 3 }]
    expect(segments(pts, 'v')).toEqual([[0, 2]])
  })

  it('中间缺口断开，不跨缺口连线', () => {
    const pts = [{ v: 1 }, { v: null }, { v: 3 }, { v: 4 }, { v: null }, { v: null }]
    expect(segments(pts, 'v')).toEqual([[0, 0], [2, 3]])
  })

  it('开头/结尾缺值不影响区间下标', () => {
    const pts = [{ v: null }, { v: 5 }, { v: 6 }, { v: undefined }]
    expect(segments(pts, 'v')).toEqual([[1, 2]])
  })

  it('全空返回空数组（界面据此显示「无数据」而不是一条 0 线）', () => {
    expect(segments([{ v: null }, { v: NaN }], 'v')).toEqual([])
    expect(segments([], 'v')).toEqual([])
  })

  it('单点也成段（调用方画点、不画线）', () => {
    const pts = [{ v: null }, { v: 7 }, { v: null }]
    expect(segments(pts, 'v')).toEqual([[1, 1]])
  })
})
