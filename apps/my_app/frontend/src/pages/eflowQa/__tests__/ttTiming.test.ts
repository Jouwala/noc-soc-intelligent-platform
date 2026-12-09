import { describe, expect, it } from 'vitest'

import { parseTtTime, ttLagSeconds } from '../ttTiming'

describe('ttLagSeconds', () => {
  it('按后端同一口径算差值（0 小时 15 分 33 秒 = 933 秒）', () => {
    expect(ttLagSeconds('2026-12-09 13:31:03', '2026-12-09 13:46:36')).toBe(933)
  })

  it('跨天/跨月按实际时刻算，不按 24 小时取模', () => {
    expect(ttLagSeconds('2026-12-31 23:50:00', '2027-01-01 00:10:30')).toBe(1230)
  })

  it('兼容 .毫秒 / 斜杠 / T 三种写法', () => {
    expect(ttLagSeconds('2026-12-09 13:31:03.0', '2026-12-09 13:46:36')).toBe(933)
    expect(ttLagSeconds('2026/12/09 13:31:03', '2026-12-09 13:46:36')).toBe(933)
    expect(ttLagSeconds('2026-12-09T13:31:03', '2026-12-09 13:46:36')).toBe(933)
  })

  it('缺失 / 不可解析 / “—” 返回 null（交给调用方回退）', () => {
    expect(ttLagSeconds('', '2026-12-09 13:46:36')).toBeNull()
    expect(ttLagSeconds('—', '2026-12-09 13:46:36')).toBeNull()
    expect(ttLagSeconds('2026-12-09 13:31:03', null)).toBeNull()
    expect(parseTtTime('not a time')).toBeNull()
  })

  it('派单早于告警时返回负数，不吞成 0', () => {
    expect(ttLagSeconds('2026-12-09 13:46:36', '2026-12-09 13:31:03')).toBe(-933)
  })
})
