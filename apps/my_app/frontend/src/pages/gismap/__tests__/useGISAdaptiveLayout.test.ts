/* ============================================================================
 * useGISAdaptiveLayout 单测（2026-11-30，GIS 1080p 自适应，vitest）
 * ============================================================================
 * 只测纯函数（档位判定 / 迟滞 / 档位档案 / 安全 zoom），不挂 React、不发请求 ——
 * 与 vmaxWorkspaceRules.test.ts 同一套「规则层纯函数、CI 零环境依赖」做法。
 *
 * 守护四件事：
 *   1. 档位阈值：好屏画布 860px 进 A 档（不是 ChatGPT 原稿的 ≥920）；
 *      门户 1080p 画布约 800px 进 B 档；直开 574px 进 D 档。
 *   2. 迟滞：边界附近 ±20px 内不跳档（820–840 之间 A 档不跌、B 档不升）。
 *   3. 档位档案：每档的 zoom / 排名行数 / 图例折叠 / 宽度与综合方案一致。
 *   4. 安全 zoom：zoom 8 装全境需 789px（含余量），矮画布逐级降到 7.5 / 7。
 * ========================================================================== */

import { describe, expect, it } from 'vitest'

import {
  gisLayoutProfileForTier,
  gisLayoutTierForHeight,
  gisSafeZoom,
  resolveGISLayoutTier,
} from '../useGISAdaptiveLayout'

describe('gisLayoutTierForHeight（原始档位）', () => {
  it('好屏画布 860px 进 A 档', () => {
    expect(gisLayoutTierForHeight(860)).toBe('A')
    expect(gisLayoutTierForHeight(840)).toBe('A')
  })
  it('门户 1080p 画布约 800px 进 B 档', () => {
    expect(gisLayoutTierForHeight(800)).toBe('B')
    expect(gisLayoutTierForHeight(700)).toBe('B')
  })
  it('620–699 进 C 档', () => {
    expect(gisLayoutTierForHeight(699)).toBe('C')
    expect(gisLayoutTierForHeight(620)).toBe('C')
  })
  it('620 以下进 D 档；直开 574px 进 D 档', () => {
    expect(gisLayoutTierForHeight(619)).toBe('D')
    expect(gisLayoutTierForHeight(574)).toBe('D')
  })
  it('未测到（0 / 负数）回 A 档 = 改动前行为', () => {
    expect(gisLayoutTierForHeight(0)).toBe('A')
    expect(gisLayoutTierForHeight(-1)).toBe('A')
  })
})

describe('resolveGISLayoutTier（20px 迟滞）', () => {
  it('A 档在 820–840 之间不跌（边界 840，下跌要低于 820）', () => {
    expect(resolveGISLayoutTier(830, 'A')).toBe('A')
    expect(resolveGISLayoutTier(820, 'A')).toBe('A')
    expect(resolveGISLayoutTier(819, 'A')).toBe('B')
  })
  it('B 档在 820–840 之间不升（回升要达到 840）', () => {
    expect(resolveGISLayoutTier(830, 'B')).toBe('B')
    expect(resolveGISLayoutTier(839, 'B')).toBe('B')
    expect(resolveGISLayoutTier(840, 'B')).toBe('A')
  })
  it('C 档在 600–620 之间不跌，B 档在 680–700 之间不跌', () => {
    expect(resolveGISLayoutTier(610, 'C')).toBe('C')
    expect(resolveGISLayoutTier(599, 'C')).toBe('D')
    expect(resolveGISLayoutTier(690, 'B')).toBe('B')
    expect(resolveGISLayoutTier(679, 'B')).toBe('C')
  })
  it('未测到时保持当前档', () => {
    expect(resolveGISLayoutTier(0, 'C')).toBe('C')
  })
})

describe('gisLayoutProfileForTier（档位档案）', () => {
  it('A 档：zoom 8、排名 8 行、图例展开、宽 240/240', () => {
    expect(gisLayoutProfileForTier('A')).toEqual({
      tier: 'A', zoom: 8, rankRows: 8,
      legendCollapsed: false, legendCompact: false,
      legendWidthPx: 240, rankWidthPx: 240,
    })
  })
  it('B 档：zoom 7.5、排名 5 行、图例折叠、宽 210/190', () => {
    expect(gisLayoutProfileForTier('B')).toEqual({
      tier: 'B', zoom: 7.5, rankRows: 5,
      legendCollapsed: true, legendCompact: false,
      legendWidthPx: 210, rankWidthPx: 190,
    })
  })
  it('C 档：zoom 7.5、排名 3 行、图例折叠+紧凑、宽 180/164', () => {
    expect(gisLayoutProfileForTier('C')).toEqual({
      tier: 'C', zoom: 7.5, rankRows: 3,
      legendCollapsed: true, legendCompact: true,
      legendWidthPx: 180, rankWidthPx: 164,
    })
  })
  it('D 档：zoom 7、排名 0 行（仅总数+入口）、图例折叠+紧凑', () => {
    expect(gisLayoutProfileForTier('D')).toEqual({
      tier: 'D', zoom: 7, rankRows: 0,
      legendCollapsed: true, legendCompact: true,
      legendWidthPx: 180, rankWidthPx: 0,
    })
  })
})

describe('gisSafeZoom（全境装得下的最大 zoom）', () => {
  it('860px 高画布保得住 zoom 8（需 789px 含余量）', () => {
    expect(gisSafeZoom(860, 8)).toBe(8)
  })
  it('780px 高画布 zoom 8 装不下，降到 7.5', () => {
    expect(gisSafeZoom(780, 8)).toBe(7.5)
  })
  it('550px 高画布一路降到 7', () => {
    expect(gisSafeZoom(550, 8)).toBe(7)
    expect(gisSafeZoom(550, 7.5)).toBe(7)
  })
  it('期望值已合要求时原样返回；不升档', () => {
    expect(gisSafeZoom(900, 7)).toBe(7)
  })
  it('未测到时原样返回', () => {
    expect(gisSafeZoom(0, 8)).toBe(8)
  })
})
