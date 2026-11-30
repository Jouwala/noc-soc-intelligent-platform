/* ============================================================================
 * useGISAdaptiveLayout 单测（2026-11-30，GIS 1080p 自适应，vitest）
 * ============================================================================
 * 只测纯函数（档位判定 / 迟滞 / 档位档案），不挂 React、不发请求 ——
 * 与 vmaxWorkspaceRules.test.ts 同一套「规则层纯函数、CI 零环境依赖」做法。
 *
 * 守护三件事：
 *   1. 档位阈值：标定点是 Muse 1 的 Playwright 实测（2026-11-30，PR #338
 *      审核第 1 条），不是估算 —— 门户 1560×1440 画布 722 进 A 档（行为不变），
 *      1080p 门户画布 522 与 1560 宽 iframe 620 的 482 进 C 档；第一版拿 860
 *      当画布值标 A 档 ≥840，在门户内永远不可达，好屏会被误判进 B 档。
 *   2. 迟滞：边界（700/560/480）附近 ±20px 内不跳档。
 *   3. 档位档案：每档的 zoom / 排名行数 / 图例折叠 / 宽度与综合方案一致；
 *      A 档两值就是改动前旧值（208/240），D 档排名条给真宽度 180（入口可见），
 *      D 档 zoom 是 7.5（7 不在 ZOOM_LEVELS 里，写 7 会让控件无选中）。
 * ========================================================================== */

import { describe, expect, it } from 'vitest'

import {
  gisLayoutProfileForTier,
  gisLayoutTierForHeight,
  resolveGISLayoutTier,
} from '../useGISAdaptiveLayout'

describe('gisLayoutTierForHeight（原始档位）', () => {
  it('好屏画布 722（门户 1560×1440，iframe 858）进 A 档', () => {
    expect(gisLayoutTierForHeight(722)).toBe('A')
    expect(gisLayoutTierForHeight(700)).toBe('A')
  })
  it('1920 宽 iframe 860 的画布 762 进 A 档', () => {
    expect(gisLayoutTierForHeight(762)).toBe('A')
  })
  it('560–699 进 B 档', () => {
    expect(gisLayoutTierForHeight(699)).toBe('B')
    expect(gisLayoutTierForHeight(560)).toBe('B')
  })
  it('480–559 进 C 档：1080p 门户画布 522、1560 宽 482 都进 C', () => {
    expect(gisLayoutTierForHeight(559)).toBe('C')
    expect(gisLayoutTierForHeight(522)).toBe('C')
    expect(gisLayoutTierForHeight(482)).toBe('C')
    expect(gisLayoutTierForHeight(480)).toBe('C')
  })
  it('480 以下进 D 档', () => {
    expect(gisLayoutTierForHeight(479)).toBe('D')
  })
  it('未测到（0 / 负数）回 A 档 = 改动前行为', () => {
    expect(gisLayoutTierForHeight(0)).toBe('A')
    expect(gisLayoutTierForHeight(-1)).toBe('A')
  })
})

describe('resolveGISLayoutTier（20px 迟滞）', () => {
  it('A 档在 680–700 之间不跌（边界 700，下跌要低于 680）', () => {
    expect(resolveGISLayoutTier(690, 'A')).toBe('A')
    expect(resolveGISLayoutTier(680, 'A')).toBe('A')
    expect(resolveGISLayoutTier(679, 'A')).toBe('B')
  })
  it('B 档在 680–700 之间不升（回升要达到 700）', () => {
    expect(resolveGISLayoutTier(690, 'B')).toBe('B')
    expect(resolveGISLayoutTier(699, 'B')).toBe('B')
    expect(resolveGISLayoutTier(700, 'B')).toBe('A')
  })
  it('B 档在 540–560 之间不跌，C 档在 540–560 之间不升', () => {
    expect(resolveGISLayoutTier(550, 'B')).toBe('B')
    expect(resolveGISLayoutTier(539, 'B')).toBe('C')
    expect(resolveGISLayoutTier(550, 'C')).toBe('C')
    expect(resolveGISLayoutTier(560, 'C')).toBe('B')
  })
  it('C 档在 460–480 之间不跌，D 档在 460–480 之间不升', () => {
    expect(resolveGISLayoutTier(470, 'C')).toBe('C')
    expect(resolveGISLayoutTier(459, 'C')).toBe('D')
    expect(resolveGISLayoutTier(470, 'D')).toBe('D')
    expect(resolveGISLayoutTier(480, 'D')).toBe('C')
  })
  it('未测到时保持当前档', () => {
    expect(resolveGISLayoutTier(0, 'C')).toBe('C')
  })
})

describe('gisLayoutProfileForTier（档位档案）', () => {
  it('A 档：zoom 8、排名 8 行、图例展开、宽 208/240（= 改动前旧值）', () => {
    expect(gisLayoutProfileForTier('A')).toEqual({
      tier: 'A', zoom: 8, rankRows: 8,
      legendCollapsed: false, legendCompact: false,
      legendWidthPx: 208, rankWidthPx: 240,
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
  it('D 档：zoom 7.5、排名 0 行（仅总数+入口）、图例折叠+紧凑、排名条宽 180', () => {
    expect(gisLayoutProfileForTier('D')).toEqual({
      tier: 'D', zoom: 7.5, rankRows: 0,
      legendCollapsed: true, legendCompact: true,
      legendWidthPx: 180, rankWidthPx: 180,
    })
  })
})
