/* ============================================================================
 * 百分比坐标轴的语义边界单测（2026-12-11，vitest）
 * ============================================================================
 * 用户在 ?page=realtime_alarm 的 Site Drill-down → Trend 图里看到：
 *   · 指标 100% 时自动坐标轴顶到 105%（`buildAvailabilityOption` 原先把上界写死 105）；
 *   · 指标 0 时 `scale: true` 的比率轴会外扩出负刻度。
 * 要求所有百分比轴最大 100%、最小 0%。
 *
 * 本文件直接调用 option 构建函数，把 ECharts 回调 `min/max({min,max})`
 * 用数据边界喂进去，断言返回值落在 [0, 100]；纯函数，零 DOM 依赖。
 * ========================================================================== */
import { describe, expect, it } from 'vitest'

import {
  buildAvailabilityOption,
  buildMicrowaveCurrentOption,
  buildMicrowaveOption,
  buildPacketLossOption,
  buildRatKpiOption,
} from '../chartOptions'
import type { RatKpiSeries } from '../types'

const t = (key: string) => key

/** ECharts 的 min/max 可以是回调，也可能被写成数字；这里统一求值 */
function bounds(axis: Record<string, any> | undefined) {
  const at = { min: 0, max: 100 }
  return {
    min: typeof axis?.min === 'function' ? axis.min(at) : axis?.min,
    max: typeof axis?.max === 'function' ? axis.max(at) : axis?.max,
  }
}

const availRows = (value: number) => [
  { tech: '4G', day: '2026-12-01', availability: value },
  { tech: '4G', day: '2026-12-02', availability: value },
]

describe('Site Drill-down 百分比坐标轴边界', () => {
  it('可用率 100% 时上界是 100，不再画出 105%', () => {
    const opt: any = buildAvailabilityOption(availRows(1), { isDark: false, threshold: 0.9965, t })
    expect(bounds(opt.yAxis).max).toBe(100)
    expect(bounds(opt.yAxis).min).toBeGreaterThanOrEqual(0)
  })

  it('可用率 0% 时下界是 0，不出现负刻度', () => {
    const opt: any = buildAvailabilityOption(availRows(0), { isDark: false, threshold: 0.9965, t })
    expect(bounds(opt.yAxis).min).toBe(0)
    expect(bounds(opt.yAxis).max).toBeLessThanOrEqual(100)
  })

  it('丢包率 0% 时左轴下界是 0；100% 时上界是 100', () => {
    const zero: any = buildPacketLossOption(
      [{ day: '2026-12-01', max_packet_loss: 0, avg_packet_loss: 0, samples: 10 }],
      { isDark: false, t },
    )
    expect(bounds(zero.yAxis[0]).min).toBe(0)
    expect(bounds(zero.yAxis[0]).max).toBeLessThanOrEqual(100)

    const full: any = buildPacketLossOption(
      [{ day: '2026-12-01', max_packet_loss: 100, avg_packet_loss: 100, samples: 10 }],
      { isDark: false, t },
    )
    expect(bounds(full.yAxis[0]).max).toBe(100)
  })

  it('微波利用率趋势 100% 时上界是 100', () => {
    const opt: any = buildMicrowaveOption([{
      source: 'A', target: 'B',
      history: [{ day: '2026-12-01', max_util: 100 }],
    }], { isDark: false, t })
    expect(bounds(opt.yAxis).max).toBe(100)
  })

  it('微波当前利用率条形图 0% 时值轴下界是 0', () => {
    const opt: any = buildMicrowaveCurrentOption(
      [{ source: 'A', target: 'B', tx_utilization: 0, rx_utilization: 0 }],
      { isDark: false, t },
    )
    expect(bounds(opt.xAxis).min).toBe(0)
    expect(bounds(opt.xAxis).max).toBeLessThanOrEqual(100)
  })

  it('制式 KPI 比率轴（单轴）100% 时上界是 100', () => {
    const series: RatKpiSeries = {
      metrics: [{ key: 'rate', label: 'Rate', is_rate: true, unit: '%', group: 'quality' }],
      daily: [
        { day: '2026-12-01', rate: 1 },
        { day: '2026-12-02', rate: 0.98 },
      ],
      days: 2,
    }
    const opt: any = buildRatKpiOption(series, ['rate'], { isDark: false, t })
    expect(bounds(opt.yAxis[0]).max).toBe(100)
    expect(bounds(opt.yAxis[0]).min).toBeGreaterThanOrEqual(0)
  })

  it('制式 KPI 双轴时只夹比率轴，业务量轴保持自动缩放', () => {
    const series: RatKpiSeries = {
      metrics: [
        { key: 'rate', label: 'Rate', is_rate: true, unit: '%', group: 'quality' },
        { key: 'vol', label: 'Volume', is_rate: false, unit: 'Erl', group: 'volume' },
      ],
      daily: [
        { day: '2026-12-01', rate: 1, vol: 1200 },
        { day: '2026-12-02', rate: 0.99, vol: 1300 },
      ],
      days: 2,
    }
    const opt: any = buildRatKpiOption(series, ['rate', 'vol'], { isDark: false, t })
    expect(bounds(opt.yAxis[0]).max).toBe(100)
    expect(opt.yAxis[1].scale).toBe(true)
    expect(opt.yAxis[1].max).toBeUndefined()
  })
})
