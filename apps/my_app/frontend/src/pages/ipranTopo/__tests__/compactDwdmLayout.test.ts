import { describe, expect, it } from 'vitest'
import { COMPACT_DWDM_STYLE as S, DWDM_ROWS, compactDwdmLayout, dwdmDisplayName, fitDwdmBounds } from '../compactDwdmLayout'
import { compactDwdmLinkStyle } from '../dwdmLinkStyle'
import { dwdmLinkGeometry } from '../dwdmLinkGeometry'
import type { LayoutResult, TopoNode } from '../types'

function node(name: string, i: number): TopoNode {
  return { id: name, name, site: name, tier: 2, model: '9700', ip: '', up: 1,
    crit: 0, major: 0, minor: 0, warn: 0, sev: 'ok', lat: null, lon: null,
    geo: 'ext', geoName: '', nms: [i * 23, i * 57], deg: 0 }
}
const graph = ['RIA', 'Kakata', 'Buchanan', 'ODC', 'Gbarnga', 'Orange', 'Danane', 'Botota', 'Sanniqueline', 'Tokadeh'].map(node)
const source: LayoutResult = { pos: graph.map((v) => ({ x: v.nms![0], y: v.nms![1] })), bands: [] }

describe('DWDM 确定性两行五列', () => {
  for (const [width, height] of [[1212, 867], [998, 608], [840, 540], [720, 360], [1858, 940]]) {
    it(`${width}×${height} 两排分别同 Y、五列等距、严格指定顺序`, () => {
      const { pos } = compactDwdmLayout(source, graph, { width, height })
      const at = (name: string) => pos[graph.findIndex((v) => dwdmDisplayName(v.name) === name)]
      for (const row of DWDM_ROWS) {
        for (let i = 0; i < 5; i++) {
          expect(at(row[i]).y).toBe(at(row[0]).y)
          if (i > 0) expect(at(row[i]).x - at(row[i - 1]).x).toBeCloseTo(at(row[1]).x - at(row[0]).x, 8)
          expect(at(row[i]).x).toBe(at(DWDM_ROWS[0][i]).x)
        }
      }
      expect(at('Orange').y).toBeLessThan(at('ODC').y)
      expect((at('Orange').x + at('Danane').x) / 2).toBeCloseTo(width / 2)
      expect((at('Orange').y - 85 + at('ODC').y + 46) / 2).toBeCloseTo(height / 2)
    })
  }
  it('与 API 数组顺序/原始坐标无关，且不修改源数据', () => {
    const snapshot = structuredClone({ source, graph })
    const first = compactDwdmLayout(source, graph, { width: 1000, height: 650 })
    const reversed = [...graph].reverse()
    const next = compactDwdmLayout({ ...source, pos: source.pos.map(() => ({ x: NaN, y: -9999 })) }, reversed, { width: 1000, height: 650 })
    expect(next.pos.reverse()).toEqual(first.pos)
    expect({ source, graph }).toEqual(snapshot)
  })
  it('未知节点、重复别名、无坐标节点都保留，并追加到已知站点下方', () => {
    const more = [...graph, node('New site', 10), node('Sanniquellie', 11)]
    const { pos } = compactDwdmLayout(source, more, { width: 1000, height: 800 })
    expect(pos).toHaveLength(12)
    expect(pos.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))).toBe(true)
    expect(pos[10].y).toBeGreaterThan(pos[0].y)
    expect(pos[11].y).toBeGreaterThan(pos[0].y)
  })
  it('空画布和空数据安全返回，不改缓存', () => {
    expect(compactDwdmLayout(source, graph, { width: 0, height: 0 })).toEqual(source)
    expect(compactDwdmLayout({ pos: [], bands: [] }, [], { width: 1000, height: 650 }).pos).toEqual([])
  })
  it('Fit 使用传入的实际内容边界而非 NMS 坐标或固定零点', () => {
    const bounds = { x: 70, y: -90, w: 830, h: 510 }
    const fit = fitDwdmBounds(bounds, { width: 1000, height: 700 })
    expect(fit.x + fit.w / 2).toBeCloseTo(bounds.x + bounds.w / 2)
    expect(fit.y + fit.h / 2).toBeCloseTo(bounds.y + bounds.h / 2)
    expect(fit.w / fit.h).toBeCloseTo(1000 / 700)
    expect(bounds.w / fit.w).toBeLessThanOrEqual(.8)
    expect(bounds.h / fit.h).toBeLessThanOrEqual(.64)
  })
  it('图标46px、站名13px，正常/低光/NA线宽均在2.5–3px范围', () => {
    expect(S.iconSize).toBe(46)
    expect(S.nameFontSize).toBe(13)
    for (const dbm of [-19, -15, -8, 0, null]) {
      const style = compactDwdmLinkStyle('optical', dbm, 'normal', false, true)
      expect(style.width).toBeGreaterThanOrEqual(2.5)
      expect(style.width).toBeLessThanOrEqual(3)
    }
  })
  it('自环有非零曲线和可见标签，跨行路径避开端点站名、同排使用水平线', () => {
    const a = { x: 100, y: 100 }, b = { x: 300, y: 350 }
    const loop = dwdmLinkGeometry(a, a, graph[0], graph[0])
    expect(loop.d).toContain('C')
    expect(loop.label.y).toBe(24)
    const cross = dwdmLinkGeometry(a, b, graph[0], graph[1])
    expect(cross.d).toContain('L')
    expect(cross.d).not.toContain('M100 100')
    const horizontal = dwdmLinkGeometry(a, { x: 300, y: 100 }, graph[0], graph[1])
    expect(horizontal.d).toBe('M124 100 L276 100')
  })
})
