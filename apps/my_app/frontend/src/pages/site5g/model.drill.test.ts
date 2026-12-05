/* 告警统计卡下钻：弹窗行数必须等于卡片上的数字。 */
import { describe, expect, it } from 'vitest'

import {
  alarmStats, drillAlarms, drillSites, indexAlarms,
  type Alarm5gRow, type Site5gSite,
} from './model'

function site(id: string, name: string): Site5gSite {
  return { id, name, lat: 0, lon: 0, cells: [{ name: `${name}-1` } as Site5gSite['cells'][number]] }
}

const sites = [site('1001', 'Alpha'), site('1002', 'Beta'), site('1003', 'Gamma')]

const alarms: Alarm5gRow[] = [
  { site_id: '1001', site_name: 'Alpha', severity: 'Critical', alarm_title: 'a' },
  { site_id: '1001', site_name: 'Alpha', severity: 'Minor', alarm_title: 'b' },
  { site_name: 'Beta', severity: 'Major', alarm_title: 'c' },
  { site_id: '9999', site_name: 'Not 5G', severity: 'Critical', alarm_title: 'drop' },
]

describe('site5g alarm card drill counts', () => {
  const index = indexAlarms(alarms, sites)
  const stats = alarmStats(index)

  it('当前告警行数等于卡片数字，未命中的告警不进下钻', () => {
    expect(stats.total).toBe(3)
    expect(drillAlarms(index, 'total')).toHaveLength(stats.total)
  })

  it('受影响站点是一行一站，5G 站点清单是全部工参站', () => {
    expect(drillSites(index, sites, 'affected')).toHaveLength(stats.affected)
    expect(stats.affected).toBe(2)
    expect(drillSites(index, sites, 'inventory')).toHaveLength(sites.length)
  })

  it('严重 / 主要只含 Critical 与 Major', () => {
    const severe = stats.critical + stats.major
    const rows = drillAlarms(index, 'severe')
    expect(rows).toHaveLength(severe)
    expect(severe).toBe(2)
    expect(rows.map(r => r.severity).sort()).toEqual(['Critical', 'Major'])
  })
})
