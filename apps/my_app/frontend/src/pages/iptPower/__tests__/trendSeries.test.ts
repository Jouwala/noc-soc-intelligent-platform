import { describe, expect, it } from 'vitest'

import { bucketKey, bucketMinutesFor, downsample } from '../trendSeries'
import type { TrendRow } from '../trendSeries'

const row = (
  snap_time: string,
  load_power: number | null = 1000,
  solar_power: number | null = 2000,
  battery_soc: number | null = 0.8,
): TrendRow => ({ snap_time, load_power, solar_power, battery_soc })

describe('bucketMinutesFor', () => {
  it('24 小时以内保持原始 5 分钟快照（不聚合）', () => {
    expect(bucketMinutesFor(6)).toBe(0)
    expect(bucketMinutesFor(24)).toBe(0)
  })

  it('72 小时按 30 分钟聚合，7 天按 1 小时聚合', () => {
    expect(bucketMinutesFor(72)).toBe(30)
    expect(bucketMinutesFor(168)).toBe(60)
  })

  it('非法窗口退回不聚合（不抛错）', () => {
    expect(bucketMinutesFor(Number.NaN)).toBe(0)
    expect(bucketMinutesFor(0)).toBe(0)
  })
})

describe('bucketKey', () => {
  it('小时桶对齐到整点，保留库里的文本格式', () => {
    expect(bucketKey('2026-12-09 14:16:28', 60)).toBe('2026-12-09 14:00:00')
    expect(bucketKey('2026-12-09 14:00:00', 60)).toBe('2026-12-09 14:00:00')
  })

  it('30 分钟桶按 :00 / :30 归位', () => {
    expect(bucketKey('2026-12-09 14:29:59', 30)).toBe('2026-12-09 14:00:00')
    expect(bucketKey('2026-12-09 14:30:00', 30)).toBe('2026-12-09 14:30:00')
    expect(bucketKey('2026-12-09 14:55:00', 30)).toBe('2026-12-09 14:30:00')
  })

  it('不聚合或格式异常时原样返回（不把点丢到别的时区/年份）', () => {
    expect(bucketKey('2026-12-09 14:16:28', 0)).toBe('2026-12-09 14:16:28')
    expect(bucketKey('bad-value', 60)).toBe('bad-value')
    expect(bucketKey('', 60)).toBe('')
  })
})

describe('downsample', () => {
  it('24 小时窗口原样返回（浅拷贝，不改调用方数组）', () => {
    const rows = [row('2026-12-09 14:00:00'), row('2026-12-09 14:05:00')]
    const out = downsample(rows, 24)
    expect(out).toEqual(rows)
    expect(out).not.toBe(rows)
  })

  it('7 天窗口按小时求均值，并保持时间升序', () => {
    const rows = [
      row('2026-12-09 14:05:00', 1000, 0, 0.5),
      row('2026-12-09 14:10:00', 3000, 0, 1.0),
      row('2026-12-09 15:00:00', 2000, 500, 0.9),
    ]
    const out = downsample(rows, 168)
    expect(out.map(r => r.snap_time)).toEqual([
      '2026-12-09 14:00:00',
      '2026-12-09 15:00:00',
    ])
    expect(out[0].load_power).toBe(2000)
    expect(out[0].battery_soc).toBeCloseTo(0.75)
    expect(out[1].load_power).toBe(2000)
    expect(out[1].solar_power).toBe(500)
  })

  it('空值不参与均值；整桶为空时保留 null（曲线断线，不拿 0 顶替）', () => {
    const rows = [
      row('2026-12-09 14:05:00', null, null, null),
      row('2026-12-09 14:10:00', 4000, null, 0.4),
      row('2026-12-09 15:00:00', null, null, null),
    ]
    const out = downsample(rows, 168)
    expect(out[0].load_power).toBe(4000)
    expect(out[0].battery_soc).toBeCloseTo(0.4)
    expect(out[0].solar_power).toBeNull()
    expect(out[1].load_power).toBeNull()
    expect(out[1].solar_power).toBeNull()
    expect(out[1].battery_soc).toBeNull()
  })

  it('空输入返回空数组', () => {
    expect(downsample([], 168)).toEqual([])
  })

  it('7 天一天 288 条快照聚合成 24 个小时点', () => {
    const rows: TrendRow[] = []
    for (let h = 0; h < 24; h++) {
      for (let m = 0; m < 60; m += 5) {
        rows.push(row(`2026-12-09 ${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:00`))
      }
    }
    const out = downsample(rows, 168)
    expect(out).toHaveLength(24)
    expect(out[0].snap_time).toBe('2026-12-09 00:00:00')
    expect(out[23].snap_time).toBe('2026-12-09 23:00:00')
  })
})
