import { describe, expect, it } from 'vitest'

import { compactDwdmLayout } from '../compactDwdmLayout'
import type { LayoutResult } from '../types'

describe('compactDwdmLayout', () => {
  it('收紧到专页画布并保留相对位置、隐藏点与原始布局', () => {
    const input: LayoutResult = {
      pos: [
        { x: 50, y: 50 }, { x: 950, y: 50 },
        { x: 50, y: 390 }, { x: 950, y: 390 },
        { x: -9999, y: -9999 },
      ],
      bands: [],
      geoMatched: 4,
    }
    const original = structuredClone(input)
    const result = compactDwdmLayout(input)

    expect(result.pos.slice(0, 4)).toEqual([
      { x: 0, y: 0 }, { x: 900, y: 0 },
      { x: 0, y: 340 }, { x: 900, y: 340 },
    ])
    expect(result.pos[4]).toEqual({ x: -9999, y: -9999 })
    expect(result.pos[0]).not.toBe(input.pos[0])
    expect(result.geoMatched).toBe(4)
    expect(input).toEqual(original)
  })

  it('坐标重合或设备过少时仍输出有限坐标', () => {
    const same: LayoutResult = { pos: [{ x: 50, y: 50 }, { x: 50, y: 50 }], bands: [] }
    expect(compactDwdmLayout(same).pos).toEqual([{ x: 450, y: 170 }, { x: 450, y: 170 }])

    const single: LayoutResult = { pos: [{ x: 50, y: 50 }], bands: [] }
    expect(compactDwdmLayout(single)).toBe(single)
  })

  it('桌面两栏使用较高画布以填满可用高度，同时保持同一套相对位置', () => {
    const input: LayoutResult = {
      pos: [{ x: 0, y: 0 }, { x: 900, y: 0 }, { x: 0, y: 340 }, { x: 900, y: 340 }],
      bands: [],
    }
    const result = compactDwdmLayout(input, 'wide')
    expect(result.pos).toEqual([
      { x: 0, y: 0 }, { x: 700, y: 0 }, { x: 0, y: 550 }, { x: 700, y: 550 },
    ])
  })
})
