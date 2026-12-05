import { describe, expect, it } from 'vitest'

import { buildIndex, layoutNms, TOPO_H, TOPO_W } from '../layouts'
import type { TopoNode } from '../types'

function node(id: string, nms: [number, number] | null): TopoNode {
  return {
    id, name: id, site: id, tier: 2, model: '5960X-56QU-HF', ip: '', up: 1,
    crit: 0, major: 0, minor: 0, warn: 0, sev: 'ok',
    lat: null, lon: null, geo: 'ext', geoName: '', nms, deg: 0,
  }
}

describe('layoutNms', () => {
  it('把网管坐标铺进画布且保持相对位置', () => {
    const nodes = [
      node('a', [0, 0]),
      node('b', [1000, 0]),
      node('c', [0, 800]),
      node('d', [1000, 800]),
    ]
    const idx = buildIndex(nodes, [])
    const { pos } = layoutNms(nodes, idx, [])

    for (const p of pos) {
      expect(p.x).toBeGreaterThanOrEqual(0)
      expect(p.x).toBeLessThanOrEqual(1900)
      expect(p.y).toBeGreaterThanOrEqual(0)
      expect(p.y).toBeLessThanOrEqual(1050)
    }
    // 网管上左右/上下的相对关系不能被布局打乱
    expect(pos[0].x).toBeLessThan(pos[1].x)
    expect(pos[0].y).toBeLessThan(pos[2].y)
    expect(pos[2].y).toBeCloseTo(pos[3].y, 6)
  })

  it('没有网管坐标时退回力导向（仍在 760×540 画布内）', () => {
    const nodes = [node('a', null), node('b', null), node('c', null)]
    const idx = buildIndex(nodes, [])
    const { pos } = layoutNms(nodes, idx, [])

    for (const p of pos) {
      expect(p.x).toBeGreaterThanOrEqual(0)
      expect(p.x).toBeLessThanOrEqual(TOPO_W)
      expect(p.y).toBeGreaterThanOrEqual(0)
      expect(p.y).toBeLessThanOrEqual(TOPO_H)
    }
  })
})
