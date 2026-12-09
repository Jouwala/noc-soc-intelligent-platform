/* ============================================================================
 * IPT 电源趋势的降采样（纯函数，零第三方依赖，vitest 直接测）
 * ============================================================================
 * 背景（2026-12-09 用户要求「下钻里的趋势图能做成一周的吗，目前只要 24 小时」）：
 * 抽屉曲线原先只会按「近 N 小时」把库里 5 分钟一条的原始快照平铺出来。
 * 一周 = 约 1900 个点（实测单站 1912 条 / 648KB），铺在 810px 宽的抽屉里
 * 每点不到半个像素，既看不出趋势、x 轴标签也必然糊成一片，所以长窗口要**按桶取均值**：
 *   6~24 小时 → 不聚合（原始 5 分钟快照，贴近「现在发生了什么」）
 *   72 小时   → 30 分钟均值（144 个点）
 *   168 小时  → 1 小时均值（168 个点）
 *
 * 为什么桶键用字符串而不是时间戳：
 * 库里 snap_time 是本地时间文本 `YYYY-MM-DD HH:MM:SS`（无时区），页面也是直接
 * `slice(5, 16)` 显示。用字符串截断分桶与显示口径天然一致，不会因为
 * `new Date('2026-12-09 14:00:00')` 的解析差异把点挪到别的时区去。
 *
 * 均值口径：每个桶对**非空值**求算术平均；整桶都为空（上游没上报）时保留 null，
 * 曲线在该处断线 —— 不拿 0 顶替（0 W 是「真的没负载/夜间太阳能」，
 * 与「没采到」是两件事，见 AGENTS.md 三.6）。
 * ========================================================================== */

/** 曲线只关心这三条序列 + 时间（与 IptPowerQuery 的 HistoryRow 对齐）。 */
export type TrendRow = {
  snap_time: string
  load_power: number | null
  solar_power: number | null
  battery_soc: number | null
}

/** 时间窗（小时）→ 聚合粒度（分钟）。0 = 不聚合，保持原始 5 分钟快照。 */
export function bucketMinutesFor(hours: number): number {
  if (!Number.isFinite(hours) || hours <= 24) return 0
  if (hours <= 72) return 30
  return 60
}

/** 把一条 `YYYY-MM-DD HH:MM:SS` 归到它所属桶的起始时刻（同格式）。 */
export function bucketKey(snapTime: string, minutes: number): string {
  // 空值/异常格式原样返回：宁可少聚合一条，也不把点丢到 1970 年去
  if (!/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(snapTime)) return snapTime
  if (minutes <= 0) return snapTime
  if (minutes >= 60) {
    // 小时桶：只可能整点对齐（5 分钟节拍），保留到小时
    return `${snapTime.slice(0, 13)}:00:00`
  }
  const minute = Number(snapTime.slice(14, 16))
  const half = minute < 30 ? '00' : '30'
  return `${snapTime.slice(0, 14)}${half}:00`
}

type Acc = { load: number[]; solar: number[]; soc: number[] }

function push(acc: Acc, field: keyof Acc, v: unknown) {
  if (v == null || v === '') return
  const n = Number(v)
  if (Number.isFinite(n)) acc[field].push(n)
}

const mean = (xs: number[]) =>
  xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null

/**
 * 按时间窗把原始快照聚合成曲线点（时间升序，桶键升序）。
 * 不聚合时返回原数组的浅拷贝，不修改调用方数据。
 */
export function downsample(rows: TrendRow[], hours: number): TrendRow[] {
  const minutes = bucketMinutesFor(hours)
  if (!minutes || rows.length === 0) return rows.slice()

  const buckets = new Map<string, Acc>()
  for (const r of rows) {
    const key = bucketKey(r.snap_time || '', minutes)
    let acc = buckets.get(key)
    if (!acc) {
      acc = { load: [], solar: [], soc: [] }
      buckets.set(key, acc)
    }
    push(acc, 'load', r.load_power)
    push(acc, 'solar', r.solar_power)
    push(acc, 'soc', r.battery_soc)
  }

  return [...buckets.entries()]
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([snap_time, acc]) => ({
      snap_time,
      load_power: mean(acc.load),
      solar_power: mean(acc.solar),
      battery_soc: mean(acc.soc),
    }))
}
