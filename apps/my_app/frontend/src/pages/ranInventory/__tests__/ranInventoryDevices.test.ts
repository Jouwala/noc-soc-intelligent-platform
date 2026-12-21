import { describe, expect, it } from 'vitest'

import {
  buildDeviceGroups, buildDeviceIndex, deviceSummaryCount, deviceSummaryText,
} from '../ranInventoryDevices'
import type { DeviceDef, NeRow } from '../ranInventoryTypes'

const defs: DeviceDef[] = [
  { cat: 'pack', name: 'VBPe3p', family: 'VBP', n: 5 },
  { cat: 'pack', name: 'VBPe2', family: 'VBP', n: 1 },
  { cat: 'pack', name: 'VSWd1', family: 'VSW', n: 3 },
  { cat: 'RRU', name: 'R9242E M8090', family: 'R9242E', n: 2 },
  { cat: 'antenna', name: 'AIMM20M11S0v03', family: 'RETC', n: 1 },
]

function row(id: string, dc: [number, number][]): NeRow {
  return {
    id, state: 'online', site: id, display: id, nbi: id, moc: 'ITBBU', sub: '',
    ip: '', proto: '', ver: '', maint: '',
    hw: 1, u: { pack: 1 }, mc: {}, dc,
    opt: 0, sw: 0, patch: 0, launch: '', oldest: '', age: null,
    hw_bad: 0, opt_bad: 0,
  }
}

describe('buildDeviceGroups', () => {
  it('按 板卡/射频/天馈 分组，组内按当前筛选数量降序，没出现的型号不留列', () => {
    const rows = [
      row('a', [[0, 2], [2, 1], [3, 1]]),
      row('b', [[0, 1], [4, 1]]),
    ]
    const groups = buildDeviceGroups(rows, buildDeviceIndex(rows), defs)
    expect(groups.map(g => g.cat)).toEqual(['pack', 'RRU', 'antenna'])
    expect(groups[0].cols.map(c => c.name)).toEqual(['VBPe3p', 'VSWd1'])
    expect(groups[0].cols.map(c => c.n)).toEqual([3, 1])
    expect(groups[0].total).toBe(4)
    expect(groups[1].cols.map(c => [c.name, c.n])).toEqual([['R9242E M8090', 1]])
    expect(groups[2].cols.map(c => [c.name, c.n])).toEqual([['AIMM20M11S0v03', 1]])
  })

  it('BP / RRU 摘要输出「数量*型号+…」，按台数降序、型号名升序', () => {
    const m = new Map<number, number>([[0, 1], [1, 2], [2, 1], [3, 1], [4, 1]])
    expect(deviceSummaryText(m, defs, 'pack')).toBe('2*VBPe2+1*VBPe3p+1*VSWd1')
    expect(deviceSummaryText(m, defs, 'RRU')).toBe('1*R9242E M8090')
    expect(deviceSummaryText(m, defs, 'antenna')).toBe('1*AIMM20M11S0v03')
    expect(deviceSummaryText(new Map(), defs, 'pack')).toBe('')
  })

  it('BP 只收名字含 BP 的板卡，其余进 BBU Other', () => {
    const extra: DeviceDef[] = [
      ...defs,
      { cat: 'pack', name: 'UBPG3', family: 'UBPG', n: 1 },
      { cat: 'pack', name: 'vbpd0', family: 'VBP', n: 1 },
    ]
    const m = new Map<number, number>([[0, 1], [1, 2], [2, 1], [5, 2], [6, 1]])
    // 同台数时按 localeCompare：小写 v 排在大写 V 前面
    expect(deviceSummaryText(m, extra, 'pack', 'bp')).toBe('2*UBPG3+2*VBPe2+1*vbpd0+1*VBPe3p')
    expect(deviceSummaryText(m, extra, 'pack', 'other')).toBe('1*VSWd1')
    expect(deviceSummaryCount(m, extra, 'pack', 'bp')).toBe(6)
    expect(deviceSummaryCount(m, extra, 'pack', 'other')).toBe(1)
    expect(deviceSummaryText(m, extra, 'RRU', 'bp')).toBe('')
  })

  it('没有 dc 时不造列', () => {
    const bare = row('a', [])
    delete bare.dc
    const groups = buildDeviceGroups([bare], buildDeviceIndex([bare]), defs)
    expect(groups).toEqual([])
  })
})
