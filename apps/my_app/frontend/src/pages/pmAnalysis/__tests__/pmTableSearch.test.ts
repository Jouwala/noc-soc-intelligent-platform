import { describe, expect, it } from 'vitest'
import {
  filterProgressCounties, foldTableText, hasCellData, matchesAllTableTerms, snagColumnVisibility,
} from '../pmTableSearch'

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

  it('整页零附件时隐藏 Photos 列，有附件时自动恢复；空列含审核人/备件/本页无动作值', () => {
    const emptyPhotos = snagColumnVisibility([
      { site_name: 'A', status: 'WaitProcess', attachments: [], auditor: null, spare_needed: null, action_taken: null },
      { site_name: 'B', status: 'WaitProcess', attachments: [], auditor: '', spare_needed: '', action_taken: '' },
    ])
    expect(emptyPhotos.photos).toBe(false)
    expect(emptyPhotos.auditor).toBe(false)
    expect(emptyPhotos.spare_needed).toBe(false)
    expect(emptyPhotos.action_taken).toBe(false)
    expect(emptyPhotos.site_name).toBe(true)
    expect(emptyPhotos.status).toBe(true)
    const withPhoto = snagColumnVisibility([
      { site_name: 'A', status: 'WaitProcess', attachments: [] },
      { site_name: 'B', status: 'WaitProcess', attachments: [{ id: 'photo-1' }] },
    ])
    expect(withPhoto.photos).toBe(true)
    const withAction = snagColumnVisibility([{ attachments: [], action_taken: 'Replaced fan' }])
    expect(withAction.photos).toBe(false)
    expect(withAction.action_taken).toBe(true)
    const noRows = snagColumnVisibility([])
    expect(Object.values(noRows).every(Boolean)).toBe(true)
  })
})
