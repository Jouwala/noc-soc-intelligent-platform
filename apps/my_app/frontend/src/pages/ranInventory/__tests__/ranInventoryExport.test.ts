import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../../utils/excelReport', () => ({ exportReport: vi.fn(async () => {}) }))

import { exportReport } from '../../../utils/excelReport'
import { exportDevice, exportLedger, exportPivot } from '../ranInventoryExport'
import { buildModelIndex, buildCatColumns } from '../ranInventoryModels'
import { buildDeviceGroups, buildDeviceIndex } from '../ranInventoryDevices'
import type { DeviceDef, ModelDef, NeRow } from '../ranInventoryTypes'

const t = (key: string) => key
const defs: Record<string, ModelDef[]> = {
  pack: [{ name: 'VBP', n: 1 }], RRU: [{ name: 'R9242E', n: 1 }], antenna: [],
}
const deviceDefs: DeviceDef[] = [
  { cat: 'pack', name: 'VBP', family: 'VBP', n: 1 },
  { cat: 'RRU', name: 'R9242E', family: 'R9242E', n: 1 },
]

function row(overrides: Partial<NeRow> = {}): NeRow {
  return {
    id: 'a', state: 'online', site: 'SiteA', display: 'SiteA(1)', nbi: '1',
    moc: 'ITBBU', sub: '', ip: '10.0.0.1', proto: '', ver: 'V1#F02', maint: '',
    hw: 2, u: { pack: 1, RRU: 1 }, mc: { pack: [[0, 1]], RRU: [[0, 1]], antenna: [] },
    dc: [[0, 1], [1, 1]], opt: 3, sw: 2, patch: 1, launch: '2020-01-01',
    oldest: '2019-01-01', age: 7.5, hw_bad: 0, opt_bad: 0,
    site_type: 'REGULAR', cap2g: '-', cap3g: '-', cap4g: '-', cap5g: '-',
    ...overrides,
  }
}

function lastSpec() {
  const calls = vi.mocked(exportReport).mock.calls
  return (calls[calls.length - 1][0] as any[])[0]
}

describe('ranInventoryExport 列对齐（新增「状态」列后下标不能错位）', () => {
  beforeEach(() => { vi.mocked(exportReport).mockClear() })

  it('站点汇总导出：表头/数据/合计行同宽，数值合计落到新下标', async () => {
    const rows = [row()]
    await exportLedger({
      t, rows, modelIndex: buildModelIndex(rows), defs, generatedAt: '2026-12-21T00:00:00',
    })
    const spec = lastSpec()
    expect(spec.header.length).toBe(25)
    expect(spec.rows[0].length).toBe(25)
    expect(spec.totalRow.length).toBe(25)
    expect(spec.header[1]).toBe('ranInv.col.state')
    expect(spec.rows[0][1]).toBe('ranInv.state.online')
    expect(spec.totalRow[7]).toBe(2)   // 硬件
    expect(spec.totalRow[18]).toBe(3)  // 光模块
    expect(spec.totalRow[20]).toBe(1)  // 补丁
    expect(spec.numericCols).toContain(24)
  })

  it('型号透视导出：两层表头等宽，数据行带状态列', async () => {
    const rows = [row({ state: 'disconnect' })]
    const index = buildModelIndex(rows)
    const cats = buildCatColumns(rows, index, defs, 10)
    await exportPivot({ t, rows, cats, modelIndex: index, generatedAt: 'g', topN: 10 })
    const spec = lastSpec()
    expect(spec.header[0].reduce((s: number, h: any) => s + (h.colSpan || 1), 0))
      .toBe(spec.rows[0].length)
    expect(spec.header[1].length).toBe(spec.rows[0].length)
    expect(spec.totalRow.length).toBe(spec.rows[0].length)
    expect(spec.rows[0][1]).toBe('ranInv.state.disconnect')
    expect(spec.header[0][1].text).toBe('ranInv.col.state')
  })

  it('按设备导出：列跨度与数据行等宽，硬件/光模块合计不偏列', async () => {
    const rows = [row()]
    const deviceIndex = buildDeviceIndex(rows)
    const groups = buildDeviceGroups(rows, deviceIndex, deviceDefs)
    await exportDevice({
      t, rows, groups, deviceIndex, deviceDefs, generatedAt: 'g',
    })
    const spec = lastSpec()
    const rowWidth = spec.rows[0].length
    expect(spec.header[0].reduce((s: number, h: any) => s + (h.colSpan || 1), 0)).toBe(rowWidth)
    expect(spec.totalRow.length).toBe(rowWidth)
    expect(spec.rows[0][1]).toBe('ranInv.state.online')
    expect(spec.totalRow[10]).toBe(2)  // 硬件
    expect(spec.totalRow[17]).toBe(3)  // 光模块
  })
})
