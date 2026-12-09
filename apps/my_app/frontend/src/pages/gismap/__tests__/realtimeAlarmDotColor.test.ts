/* ============================================================================
 * 实时告警页圆点取色 单测（2026-12-09，vitest）
 * ============================================================================
 * 用户要求（原话）：「页面的地图 Legend 不要显示，有告警就显示红色就行了」。
 * 这条需求有两个容易改错的点，本文件各守一条：
 *
 *   1. **判定必须看「有没有告警」，不能看分档 key。**
 *      `siteLegendKey()` 的优先级是 overdue > wo > tt > ontime > vip > normal，
 *      一个「有未超时告警、同时带 WO」的站会被分到 `wo`。若按分档 key 上色，
 *      这种站会被画成绿色（工单色），用户看到的就不是「有告警就红」。
 *   2. **不能顺手改 `siteLegendKey()` / `LEGEND_COLORS`。**
 *      人员页（`?page=person`）复用同一套分档与图例，仍要求超时深红 / 未超时橙
 *      两档区分。把实时页的「统一红」写进公共分档，会把人员页一起改掉。
 *
 * 只测纯函数（零 DOM、零网络），与 useGISAdaptiveLayout.test.ts 同一套做法。
 * ========================================================================== */

import { describe, expect, it } from 'vitest'

import {
  REALTIME_ALARM_DOT_COLOR,
  SITE_COLORS,
  realtimeAlarmDotColor,
  siteLegendKey,
} from '../types'
import type { LayerKey, Site } from '../types'

/** 只填本组用例用得到的字段；`siteLegendKey()` 需要 vip_site 等字段兜底。 */
function site(patch: Partial<Site>): Site {
  return {
    site_id: 'S1',
    site_name: 'Test Site',
    region: 'Montserrado',
    province_county: 'Montserrado',
    lat: 6.3,
    lng: -10.7,
    site_type: 'OUTDOOR',
    network_type: '4G',
    rt_alarm_count: 0,
    rt_alarm_overdue: 0,
    rt_alarm_ontime: 0,
    rt_tt_count: 0,
    rt_wo_count: 0,
    his_alarm_count: 0,
    tt_count: 0,
    open_tt: 0,
    closed_tt: 0,
    wo_count: 0,
    vip_site: 'N',
    ...patch,
  } as Site
}

const REALTIME_LAYERS = new Set<LayerKey>(['rt_alarm', 'tt', 'wo'])

describe('realtimeAlarmDotColor（实时告警页取色）', () => {
  it('有活动告警（超时）→ 统一红', () => {
    const s = site({ rt_alarm_count: 2, rt_alarm_overdue: 2 })
    expect(realtimeAlarmDotColor(s)).toBe(REALTIME_ALARM_DOT_COLOR)
    expect(REALTIME_ALARM_DOT_COLOR).toBe(SITE_COLORS.rt_alarm_overdue)
  })

  it('有活动告警（未超时）→ 也是同一种红，不再是橙', () => {
    const s = site({ rt_alarm_count: 1, rt_alarm_ontime: 1 })
    expect(realtimeAlarmDotColor(s)).toBe(REALTIME_ALARM_DOT_COLOR)
    expect(realtimeAlarmDotColor(s)).not.toBe(SITE_COLORS.rt_alarm_ontime)
  })

  it('有未超时告警 + 关联 WO（分档落到 wo）→ 仍取红色', () => {
    const s = site({ rt_alarm_count: 1, rt_alarm_ontime: 1, rt_wo_count: 3 })
    // 先坐实「分档确实会落到 wo」这个前提，否则本用例就没有守住第 1 条。
    expect(siteLegendKey(s, 'realtime', REALTIME_LAYERS)).toBe('wo')
    expect(realtimeAlarmDotColor(s)).toBe(REALTIME_ALARM_DOT_COLOR)
  })

  it('没有活动告警 → 返回 null，交给 colorFor() 常规分档', () => {
    expect(realtimeAlarmDotColor(site({}))).toBeNull()
    expect(realtimeAlarmDotColor(site({ rt_tt_count: 5 }))).toBeNull()
    expect(realtimeAlarmDotColor(site({ rt_wo_count: 5 }))).toBeNull()
  })

  it('计数字段缺失 / undefined 视作无告警（不抛错）', () => {
    expect(realtimeAlarmDotColor({ rt_alarm_count: undefined } as never)).toBeNull()
  })

  it('人员页分档不受影响：超时 / 未超时仍是两档', () => {
    const overdue = site({ rt_alarm_count: 1, rt_alarm_overdue: 1 })
    const ontime = site({ rt_alarm_count: 1, rt_alarm_ontime: 1 })
    expect(siteLegendKey(overdue, 'realtime', REALTIME_LAYERS)).toBe('rt_alarm_overdue')
    expect(siteLegendKey(ontime, 'realtime', REALTIME_LAYERS)).toBe('rt_alarm_ontime')
  })
})
