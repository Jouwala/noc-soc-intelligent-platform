import { describe, expect, it } from 'vitest'

import { COMPACT_DWDM_STYLE, chooseDwdmColumns, compactDwdmLayout } from '../compactDwdmLayout'
import { compactDwdmLinkStyle } from '../dwdmLinkStyle'
import type { LayoutResult, TopoNode } from '../types'

function node(name: string, x: number, y: number, model = 'ZXONE 9700'): TopoNode {
  return {
    id: name, name, site: name, tier: 2, model, ip: '', up: 1,
    crit: 0, major: 0, minor: 0, warn: 0, sev: 'ok',
    lat: null, lon: null, geo: 'ext', geoName: '', nms: [x, y], deg: 0,
  }
}

const graph = [
  node('RIA', 464.9, 358), node('Kakata', 464.7, 160.5),
  node('Buchanan', 611.4, 361.5), node('ODC', 211.8, 344.4),
  node('Gbarnga', 719, 159.7), node('Orange', 208.4, 164.7),
  node('Danane', 1179.1, 157.3), node('Botota', 724.4, 360.7),
  node('Sanniqueline', 955.2, 160.4), node('Tokadeh', 958.3, 389.3),
]
const links = [
  ['Botota', 'Gbarnga'], ['Botota', 'Buchanan'], ['Botota', 'Tokadeh'],
  ['Danane', 'Sanniqueline'], ['Danane', 'Tokadeh'], ['Gbarnga', 'Kakata'],
  ['Gbarnga', 'Sanniqueline'], ['Kakata', 'Orange'], ['ODC', 'Orange'],
  ['RIA', 'Buchanan'], ['RIA', 'Kakata'], ['RIA', 'Orange'], ['Sanniqueline', 'Tokadeh'],
]
const edges = links.map(([s, t]) => ({ s, t, n: 1, gb: null, down: 0, crit: 0, major: 0, ports: [] }))

describe('紧凑居中 DWDM 布局', () => {
  it('视觉尺度落在需求范围内', () => {
    expect(COMPACT_DWDM_STYLE.iconSize).toBe(40)
    expect(COMPACT_DWDM_STYLE.nameFontSize).toBe(12.5)
    expect(COMPACT_DWDM_STYLE.linkWidth).toBe(2.8)
    expect(COMPACT_DWDM_STYLE.weakLinkWidth).toBe(3.5)
  })

  it('普通链路为 2.8px，较低两档收光功率加粗发光，NA 保留虚线宽度', () => {
    expect(compactDwdmLinkStyle('optical', -8, 'normal', false, true)).toEqual({ width: 2.8, emphasize: false, opacity: 0.9 })
    expect(compactDwdmLinkStyle('optical', -14.1, 'normal', false, true)).toEqual({ width: 3.5, emphasize: true, opacity: 1 })
    expect(compactDwdmLinkStyle('optical', -19, 'normal', false, true)).toEqual({ width: 3.5, emphasize: true, opacity: 1 })
    expect(compactDwdmLinkStyle('optical', null, 'normal', false, true)).toEqual({ width: 2.4, emphasize: false, opacity: 0.55 })
    expect(compactDwdmLinkStyle('optical', -19, 'normal', true, true).width).toBe(5)
    expect(compactDwdmLinkStyle('optical', -19, 'normal', false, false).opacity).toBe(0.08)
  })

  it('根据节点数量和画布比例动态选择行列', () => {
    expect(chooseDwdmColumns(10, 998, 608)).toBe(4)
    expect(chooseDwdmColumns(10, 328, 414)).toBe(3)
    expect(chooseDwdmColumns(10, 1400, 500)).toBe(5)
    expect(chooseDwdmColumns(1, 500, 300)).toBe(1)
  })

  it('按原 x 连续分列、列数左右对称，列满时避免边从中间节点背后穿过', () => {
    const source: LayoutResult = { pos: graph.map((v) => ({ x: v.nms![0], y: v.nms![1] })), bands: [] }
    const snapshot = structuredClone(source.pos)
    const { pos } = compactDwdmLayout(source, graph, { width: 998, height: 608 }, edges)
    const at = (name: string) => pos[graph.findIndex((v) => v.name === name)]

    for (const left of ['Orange', 'Kakata', 'Sanniqueline', 'Danane']) {
      expect(Math.abs(at(left).y - at('Orange').y)).toBeLessThan(1)
    }
    for (const right of ['ODC', 'Buchanan', 'Botota', 'Tokadeh']) {
      expect(Math.abs(at(right).y - at('Tokadeh').y)).toBeLessThan(1)
    }
    // 三节点列把与首尾都相连的 RIA / Gbarnga 放中间，两条边都落在相邻行。
    expect(at('RIA').y).toBeGreaterThan(at('Kakata').y)
    expect(at('RIA').y).toBeLessThan(at('Buchanan').y)
    expect(at('Gbarnga').y).toBeGreaterThan(at('Sanniqueline').y)
    expect(at('Gbarnga').y).toBeLessThan(at('Botota').y)
    expect(at('RIA').x).toBe(at('Kakata').x)
    expect(at('RIA').x).toBe(at('Buchanan').x)
    expect(at('Gbarnga').x).toBe(at('Sanniqueline').x)
    expect(at('Gbarnga').x).toBe(at('Botota').x)
    // 右缘站名比图标宽、左缘不超宽，图标整体略向左补偿半个站名外伸量。
    expect((at('Orange').x + at('Danane').x) / 2).toBeCloseTo(499 - (7 * 12.5 * 0.52 / 2 - 20) / 2, 6)
    expect(source.pos).toEqual(snapshot)
    expect(pos[0]).not.toBe(source.pos[0])
  })

  it('内容包围盒在宽高约 80% 范围内且相对画布中心对齐', () => {
    const source: LayoutResult = { pos: graph.map((v) => ({ x: v.nms![0], y: v.nms![1] })), bands: [] }
    const width = 998
    const height = 608
    const { pos } = compactDwdmLayout(source, graph, { width, height }, edges)
    const xs = pos.map((p) => p.x)
    const ys = pos.map((p) => p.y)
    // 图标 ±20；型号文字上方约 38.025、名称下方约 42；包围盒包括图标实际宽度。
    const rightOverhang = 7 * 12.5 * 0.52 / 2 - 20
    const boxW = Math.max(...xs) + 20 + rightOverhang - (Math.min(...xs) - 20)
    const boxH = Math.max(...ys) + 42 - (Math.min(...ys) - 38.025)
    expect(boxW / width).toBeGreaterThanOrEqual(0.75)
    expect(boxW / width).toBeLessThanOrEqual(0.85)
    expect(boxH / height).toBeGreaterThanOrEqual(0.75)
    expect(boxH / height).toBeLessThanOrEqual(0.85)
    expect((Math.min(...xs) - 20 + Math.max(...xs) + 20 + rightOverhang) / 2).toBeCloseTo(width / 2, 6)
    expect((Math.min(...ys) - 38.025 + Math.max(...ys) + 42) / 2).toBeCloseTo(height / 2, 6)
  })

  it('单个、隐藏与尚未量到画布时返回有限且保留的坐标', () => {
    const single: LayoutResult = { pos: [{ x: 50, y: 50 }], bands: [] }
    const centered = compactDwdmLayout(single, [graph[0]], { width: 500, height: 300 })
    expect(centered.pos[0].x).toBe(250)
    expect(centered.pos[0].y).toBeGreaterThan(100)
    expect(centered.pos[0].y).toBeLessThan(200)

    const hidden: LayoutResult = { pos: [{ x: 50, y: 50 }, { x: -9999, y: -9999 }], bands: [] }
    const result = compactDwdmLayout(hidden, [graph[0], node('outside', 0, 0)], { width: 500, height: 300 })
    expect(result.pos[1]).toEqual({ x: -9999, y: -9999 })
    expect(compactDwdmLayout(hidden, [graph[0]], { width: 0, height: 0 }).pos).toEqual(hidden.pos)
  })
})
