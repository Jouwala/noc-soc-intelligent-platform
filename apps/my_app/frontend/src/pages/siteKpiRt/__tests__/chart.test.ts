/* 站点 KPI 折线图配色：一条曲线一个小区，颜色必须按小区区分。
 * 回归背景：2026-12-08 位置页点站下钻，Goodridge 的 S0/S1/S2 都跑 3450 MHz，
 * 旧实现按载波取色 → 三条曲线同一个颜色，图例只有文字不同。 */
import { describe, expect, it } from 'vitest'

import { cellColorMap, type CellMeta } from '../chart'

const COLORS = ['#c0', '#c1', '#c2', '#c3']

function cell(
  cell_name: string,
  sector: number,
  carrier_mhz: number,
  carrier_label: string,
): CellMeta {
  return { cell_name, sector, carrier_mhz, carrier_label, source: 'test' }
}

function colorMapOf(cells: CellMeta[]) {
  const map = cellColorMap(cells, COLORS)
  return (name: string) => map.get(name)
}

describe('cellColorMap', () => {
  it('同一频点的多个扇区各自一种颜色', () => {
    const cells = [
      cell('Goodridge-S0', 0, 3450, '3450 MHz'),
      cell('Goodridge-S1', 1, 3450, '3450 MHz'),
      cell('Goodridge-S2', 2, 3450, '3450 MHz'),
    ]
    const color = colorMapOf(cells)
    const got = ['Goodridge-S0', 'Goodridge-S1', 'Goodridge-S2'].map((n) => color(n))
    expect(new Set(got).size).toBe(3)
  })

  it('同一扇区多载波也各自一种颜色', () => {
    const cells = [
      cell('S1-1800', 1, 1800, '1800 MHz'),
      cell('S1-2100', 1, 2100, '2100 MHz'),
    ]
    const color = colorMapOf(cells)
    expect(color('S1-1800')).not.toBe(color('S1-2100'))
  })

  it('输入顺序变化不影响同一小区的颜色', () => {
    const a = [cell('S0-A', 0, 3450, '3450 MHz'), cell('S0-B', 0, 3450, '3450 MHz')]
    const b = [a[1], a[0]]
    expect(colorMapOf(a)('S0-A')).toBe(colorMapOf(b)('S0-A'))
    expect(colorMapOf(a)('S0-B')).toBe(colorMapOf(b)('S0-B'))
  })
})
