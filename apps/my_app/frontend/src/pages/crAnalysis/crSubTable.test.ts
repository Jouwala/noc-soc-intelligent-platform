import { describe, expect, it } from 'vitest'
import {
  filterSubApplicant, filterSubCategory, filterSubNeType, filterSubRows, subApplicantOptions,
  SUB_COLUMN_WIDTHS, SUB_TABLE_WIDTH,
} from './crSubTable'
import type { SubRow } from './crTypes'

const rows: SubRow[] = [
  { category: 'RAN', sub_category: 'ZTE_BTS_Bé', creator: 'u001', creator_name: 'Alice Ng', total: 12, executed: 8 },
  { category: 'RAN', sub_category: 'Huawei BTS', creator: 'u002', creator_name: 'Élodie', total: 5, executed: 0 },
  { category: 'Transport', sub_category: 'MW Router', creator: 'alice', creator_name: 'Alice Ng', total: 7, executed: 3 },
]

describe('CR 子类别表', () => {
  it('所有列都有宽度，总计与 scroll.x 同源', () => {
    expect(Object.values(SUB_COLUMN_WIDTHS).every(width => width > 0)).toBe(true)
    expect(SUB_TABLE_WIDTH).toBe(1000)
    expect(SUB_COLUMN_WIDTHS.neType).toBeLessThan(SUB_COLUMN_WIDTHS.category + SUB_COLUMN_WIDTHS.applicant)
  })

  it('全局搜索跨列匹配、忽略重音和大小写、多词 AND', () => {
    expect(filterSubRows(rows, 'zte_bts_be', '').map(r => r.creator)).toEqual(['u001'])
    expect(filterSubRows(rows, 'RAN ZTE', '').map(r => r.creator)).toEqual(['u001'])
    expect(filterSubRows(rows, 'RAN 12', '').map(r => r.creator)).toEqual(['u001'])
    expect(filterSubRows(rows, 'RAN 999999', '')).toEqual([])
    expect(filterSubRows(rows, 'no-such-value', '')).toEqual([])
  })

  it('NE Type 列过滤是包含匹配，并与搜索及申请人过滤同时生效', () => {
    expect(filterSubRows(rows, '', '').filter(r => filterSubNeType(r, 'bts')).map(r => r.creator)).toEqual(['u001', 'u002'])
    expect(filterSubRows(rows, '', '', 'bts').map(r => r.creator)).toEqual(['u001', 'u002'])
    expect(filterSubRows(rows, 'ZTE', 'Alice Ng', 'bts').map(r => r.creator)).toEqual(['u001'])
    expect(filterSubRows(rows, '', '').filter(r => filterSubNeType(r, 'BE'))[0].creator).toBe('u001')
    expect(filterSubRows(rows, 'ZTE', 'Alice Ng').map(r => r.creator)).toEqual(['u001'])
    expect(filterSubRows(rows, '', 'u001').map(r => r.creator)).toEqual(['u001'])
    // 列头过滤统一为包含匹配：输入 alice 同时命中展示名 Alice Ng 的两行
    expect(filterSubRows(rows, '', 'alice').map(r => r.creator)).toEqual(['u001', 'alice'])
    expect(filterSubRows(rows, '', 'Élodie')).toHaveLength(1)
  })

  it('类别列与申请人列都是包含匹配，并与其它列过滤 AND', () => {
    const core: SubRow = {
      category: 'Core', sub_category: 'MW Router', creator: 'u009', creator_name: 'Bob', total: 1, executed: 0,
    }
    const all = [...rows, core]
    expect(filterSubRows(all, '', '', '', 'Core').map(r => r.creator)).toEqual(['u009'])
    expect(filterSubRows(all, '', '', '', 'core').map(r => r.creator)).toEqual(['u009'])
    expect(filterSubRows(all, '', '', '', 'no-such')).toEqual([])
    expect(filterSubCategory(rows[0], 'ran')).toBe(true)
    expect(filterSubCategory(rows[0], 'transport')).toBe(false)
    expect(filterSubApplicant(rows[2], 'alice')).toBe(true)
    expect(filterSubApplicant(rows[2], 'u001')).toBe(false)
    expect(filterSubRows(rows, '', 'alice', 'MW', 'Trans').map(r => r.creator)).toEqual(['alice'])
    expect(filterSubRows(rows, 'RAN', 'Alice Ng', 'bts').map(r => r.creator)).toEqual(['u001'])
  })

  it('申请人候选取当前结果集去重并排序，不把两个工号混为一人', () => {
    expect(subApplicantOptions(rows)).toEqual(['Alice Ng', 'Élodie'])
    expect(subApplicantOptions(filterSubRows(rows, 'Transport', ''))).toEqual(['Alice Ng'])
    expect(filterSubRows(rows, '', 'Alice Ng').map(r => r.creator)).toEqual(['u001', 'alice'])
  })
})
