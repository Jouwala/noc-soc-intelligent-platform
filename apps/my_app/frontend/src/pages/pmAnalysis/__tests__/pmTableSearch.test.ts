import { describe, expect, it } from 'vitest'
import { filterProgressCounties, foldTableText, hasCellData, matchesAllTableTerms } from '../pmTableSearch'

describe('pmTableSearch', () => {
  it('折叠大小写、重音与多余空白', () => {
    expect(foldTableText('  Grand GÉDÉH   City ')).toBe('grand gedeh city')
  })

  it('模糊搜索多词全部命中，不要求词序相连', () => {
    expect(matchesAllTableTerms(['Nimba', 'Node B not grounded', 'PL202612140018'], 'GROUNDED nimba')).toBe(true)
    expect(matchesAllTableTerms(['Nimba', 'Node B not grounded'], 'nimba lighting')).toBe(false)
  })

  it('县名同时受模糊搜索和该列包含过滤约束', () => {
    const counties = ['Bong', 'Grand Gedeh', 'Grand Bassa', 'Nimba', 'Gbárnga']
    expect(filterProgressCounties(counties, '', '')).toHaveLength(5)
    expect(filterProgressCounties(counties, 'GRAND', '')).toEqual(['Grand Gedeh', 'Grand Bassa'])
    expect(filterProgressCounties(counties, '', 'bassa')).toEqual(['Grand Bassa'])
    expect(filterProgressCounties(counties, 'grand', 'gedeh')).toEqual(['Grand Gedeh'])
    expect(filterProgressCounties(counties, 'gbarnga', '')).toEqual(['Gbárnga'])
  })

  it('空列判定把空串、空白、空数组都视为无数据', () => {
    expect(hasCellData('WaitProcess')).toBe(true)
    expect(hasCellData(0)).toBe(true)
    expect(hasCellData(['name'])).toBe(true)
    expect(hasCellData('   ')).toBe(false)
    expect(hasCellData('')).toBe(false)
    expect(hasCellData(null)).toBe(false)
    expect(hasCellData(undefined)).toBe(false)
    expect(hasCellData([])).toBe(false)
  })
})
