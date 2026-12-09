/* ============================================================================
 * 链路趋势面积图的纯几何（vitest 可测，不碰 React / DOM）
 * ----------------------------------------------------------------------------
 * 三条约定：
 *   1. **缺值的时刻要断开**：某方向在那个时刻没有采样时，不能把两侧的点连起来
 *      画成一条假线，更不能补 0 —— 与图上的「无数据 ≠ 0%」同一取向。
 *   2. Y 轴上界取 1 / 2 / 5 × 10^n，与 PRTG 看板那张趋势图同一套（`PrtgCharts.tsx`
 *      的 niceMax），两张图的刻度读法一致。
 *   3. 区间是**闭区间下标对** [a, b]（a===b 表示单点，画点而不是画线）。
 * ========================================================================== */

/** 取一个「好看」的 Y 轴上界：1 / 2 / 5 × 10^n；非有限值或 ≤0 时给 1。 */
export function niceMax(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 1
  const exp = Math.floor(Math.log10(value))
  const base = Math.pow(10, exp)
  const n = value / base
  const step = n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10
  return step * base
}

/**
 * 某个方向上连续有值的下标区间（缺值处断开）。
 *
 * `points` 只要求每项带一个可空的数值字段；`null` / `undefined` / `NaN`
 * 都算「这一时刻没有数」。
 */
export function segments<T extends Record<string, any>>(
  points: T[], key: keyof T & string,
): [number, number][] {
  const out: [number, number][] = []
  let start = -1
  points.forEach((p, i) => {
    const v = p[key]
    const has = typeof v === 'number' && Number.isFinite(v)
    if (has && start < 0) start = i
    if (!has && start >= 0) { out.push([start, i - 1]); start = -1 }
  })
  if (start >= 0) out.push([start, points.length - 1])
  return out
}
