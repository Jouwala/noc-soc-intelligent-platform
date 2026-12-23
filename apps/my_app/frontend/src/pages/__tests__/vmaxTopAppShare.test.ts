import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  formatSharePercent,
  TOP_APPS,
  TOP_APPS_BY_SHARE,
  TOP_APP_SHARE_TOTAL_PERCENT,
} from '../vmaxTopAppShare'

describe('vmaxTopAppShare', () => {
  it('卡片按 Summary 比例降序，且来源清单保持原页顺序不变', () => {
    expect(TOP_APPS.map(({ name }) => name)).toEqual([
      'Facebook', 'TikTok', 'YouTube', 'WhatsApp', 'Instagram', 'Netflix', 'Google Play', 'Facebook Social', 'YouTube Social',
    ])
    expect(TOP_APPS_BY_SHARE.map(({ name }) => name)).toEqual([
      'Facebook', 'Instagram', 'TikTok', 'YouTube', 'Facebook Social', 'Netflix', 'WhatsApp', 'YouTube Social', 'Google Play',
    ])
    expect(TOP_APPS_BY_SHARE).toHaveLength(9)
    for (let i = 1; i < TOP_APPS_BY_SHARE.length; i++) {
      expect(TOP_APPS_BY_SHARE[i - 1].share).toBeGreaterThanOrEqual(TOP_APPS_BY_SHARE[i].share)
    }
    expect(new Set(TOP_APPS_BY_SHARE.map(({ name }) => name))).toEqual(new Set(TOP_APPS.map(({ name }) => name)))
  })

  it('九个非互斥占比合计 115.05%，展示格式与口径文案一致', () => {
    expect(TOP_APPS).toHaveLength(9)
    expect(TOP_APPS.reduce((sum, app) => sum + app.share, 0)).toBeCloseTo(1.1505, 10)
    expect(TOP_APP_SHARE_TOTAL_PERCENT).toBe('115.05')
    expect(formatSharePercent(0.1382)).toBe('13.82')
  })

  it('Video 与 Social Traffic 页签分组数量固定且覆盖全部 APP', () => {
    const video = TOP_APPS.filter(({ category }) => category === 'video')
    const social = TOP_APPS.filter(({ category }) => category === 'social')
    expect(video).toHaveLength(7)
    expect(social.map(({ name }) => name)).toEqual(['Facebook Social', 'YouTube Social'])
    expect(video.length + social.length).toBe(TOP_APPS.length)
  })

  it('页面去掉页签与顶部刷新卡，9 张 APP 流量图直接按比例顺序平铺', () => {
    const page = readFileSync(new URL('../VmaxTopApp.tsx', import.meta.url), 'utf8')
    expect(page).not.toMatch(/\bTabs\b/)
    expect(page).not.toContain('activeCategory')
    expect(page).not.toContain('vmaxTopApp.refresh')
    expect(page).not.toContain('vmaxTopApp.updated')
    expect(page).not.toMatch(/category\s*[!=]==/)
    expect(page).toContain('options.map((app) => (')
    expect(page).toContain('xs={24} md={12} xl={8}')
    expect(page).toContain('myapp-refresh')
  })
})
