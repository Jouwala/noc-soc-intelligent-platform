/* ============================================================================
 * Key Link 图表排序单测（2026-12-06 按名字排；2026-12-07 改为倒序 Z → A）
 * ========================================================================== */

import { describe, expect, it } from 'vitest'

import {
  compareKeyLinkGraphs,
  keyLinkSortName,
  orderKeyLinkGraphs,
  type KeyLinkOrderRow,
} from '../prtgKeyLinkOrder'

/** 2026-12-06 线上 `/api/prtg/key-link` 的真实图名（map 2389，共 24 张） */
const LIVE_NAMES = [
  'FACEBOOK_NEW_100G__LINK',
  '1G_LINK_ERA',
  'YAKRO_LAG(20Gbps)',
  'TOTAL TRAFFIC ON AAA eth12',
  'YAKRO-1 LINK',
  'GGC_CACHE E1/19',
  'NEW-FW-4G/3G/TDD',
  '(005) to YAKRO-2 LINK',
  'OCI-40Gbps_ACE',
  '(008) to SONATEL-10Gbps',
  'YAKRO-3-ID OT-2025 001',
  'OCI_1ST_10G_LINK',
  '(007) SONATEL_2ND_LINK',
  '(002) AML_TOKADEH_ISP Link',
  'OCI_2ND_10G_LINK',
  'SONATEL_3RD_LINK',
  'AML_BUCHANA_ISP_FIBER_UPLINK',
  '(006) to OCI_3RD_10G_LINK',
  'DALOA_DARK_FIBER  OT 202_2024',
  'TELECEL_2Gbps',
  'OCI_4TH_10G_LINK',
  'SIP-OCI-DOWNLINK',
  'AML_BUCHANA_IPRAN-FIBER',
  'MTN_2ND_LINK_TO_DWDM_(OT-2025 019)',
]

function rows(names: string[]): KeyLinkOrderRow[] {
  return names.map((name, index) => ({
    sensor_id: 1000 + index,
    name,
    top: index * 10,
    left: index,
  }))
}

describe('keyLinkSortName', () => {
  it('剥掉地图对象编号前缀，(005) to YAKRO-2 的排序名就是 YAKRO-2', () => {
    expect(keyLinkSortName('(005) to YAKRO-2 LINK')).toBe('YAKRO-2 LINK')
    expect(keyLinkSortName('(007) SONATEL_2ND_LINK')).toBe('SONATEL_2ND_LINK')
    expect(keyLinkSortName('(002) AML_TOKADEH_ISP Link')).toBe('AML_TOKADEH_ISP Link')
  })

  it('名字中间的括号不是编号前缀，原样保留', () => {
    expect(keyLinkSortName('YAKRO_LAG(20Gbps)')).toBe('YAKRO_LAG(20Gbps)')
    expect(keyLinkSortName('MTN_2ND_LINK_TO_DWDM_(OT-2025 019)'))
      .toBe('MTN_2ND_LINK_TO_DWDM_(OT-2025 019)')
  })

  it('空 / null → 空串（排序时排最后）', () => {
    expect(keyLinkSortName(null)).toBe('')
    expect(keyLinkSortName(undefined)).toBe('')
    expect(keyLinkSortName('   ')).toBe('')
  })
})

describe('orderKeyLinkGraphs', () => {
  it('YAKRO 的四张图排在一起，编号前缀不影响位置', () => {
    const ordered = orderKeyLinkGraphs(rows(LIVE_NAMES)).map(row => row.name)
    const yakro = ordered.filter((name): name is string => (name || '').includes('YAKRO'))
    expect(yakro).toHaveLength(4)
    const first = ordered.indexOf(yakro[0])
    expect(ordered.slice(first, first + 4)).toEqual(yakro)
    // 同组内按名字：1 → 2（来自 (005) to）→ 3 → LAG
    expect(yakro).toEqual([
      'YAKRO-1 LINK',
      '(005) to YAKRO-2 LINK',
      'YAKRO-3-ID OT-2025 001',
      'YAKRO_LAG(20Gbps)',
    ])
  })

  it('前缀剥掉后 SONATEL 的三张图也聚在一起', () => {
    const ordered = orderKeyLinkGraphs(rows(LIVE_NAMES)).map(row => row.name)
    const sonatel = ordered.filter((name): name is string => (name || '').includes('SONATEL'))
    expect(sonatel).toHaveLength(3)
    const first = ordered.indexOf(sonatel[0])
    expect(ordered.slice(first, first + 3)).toEqual(sonatel)
  })

  it('整体按名字升序（不分大小写）', () => {
    const ordered = orderKeyLinkGraphs(rows(LIVE_NAMES))
    const keys = ordered.map(row => keyLinkSortName(row.name).toLowerCase())
    expect(keys).toEqual([...keys].sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)))
    expect(ordered).toHaveLength(LIVE_NAMES.length)
  })

  it('没有图名的排最后（标题会退回 Sensor <id>）', () => {
    const ordered = orderKeyLinkGraphs([
      { sensor_id: 2, name: null },
      { sensor_id: 1, name: 'B LINK' },
      { sensor_id: 3, name: 'A LINK' },
    ])
    expect(ordered.map(row => row.sensor_id)).toEqual([3, 1, 2])
  })

  it('同名时按地图位置、sensor_id 兜底，轮询刷新不会换位置', () => {
    const same = [
      { sensor_id: 9, name: 'SAME LINK', top: 300, left: 5 },
      { sensor_id: 3, name: 'SAME LINK', top: 100, left: 50 },
      { sensor_id: 7, name: 'SAME LINK', top: 100, left: 20 },
      { sensor_id: 1, name: 'SAME LINK', top: 100, left: 20 },
    ]
    expect(orderKeyLinkGraphs(same).map(row => row.sensor_id)).toEqual([1, 7, 3, 9])
    expect(compareKeyLinkGraphs(same[0], same[0])).toBe(0)
  })

  it('不修改入参数组', () => {
    const input = rows(['B LINK', 'A LINK'])
    const ordered = orderKeyLinkGraphs(input)
    expect(ordered).not.toBe(input)
    expect(input.map(row => row.name)).toEqual(['B LINK', 'A LINK'])
  })
})

describe('orderKeyLinkGraphs 倒序（2026-12-07 用户要求）', () => {
  it('整体 Z → A：YAKRO 块在最前，组内也是倒序', () => {
    const ordered = orderKeyLinkGraphs(rows(LIVE_NAMES), 'desc').map(row => row.name)
    expect(ordered.slice(0, 4)).toEqual([
      'YAKRO_LAG(20Gbps)',
      'YAKRO-3-ID OT-2025 001',
      '(005) to YAKRO-2 LINK',
      'YAKRO-1 LINK',
    ])
    expect(ordered[ordered.length - 1]).toBe('1G_LINK_ERA')
    const keys = ordered.map(name => keyLinkSortName(name).toLowerCase())
    expect(keys).toEqual([...keys].sort((a, b) => (a > b ? -1 : a < b ? 1 : 0)))
  })

  it('倒序时没有图名的仍排最后（空值位置与方向无关）', () => {
    const ordered = orderKeyLinkGraphs([
      { sensor_id: 2, name: null },
      { sensor_id: 1, name: 'B LINK' },
      { sensor_id: 3, name: 'A LINK' },
    ], 'desc')
    expect(ordered.map(row => row.sensor_id)).toEqual([1, 3, 2])
  })

  it('倒序同名时兜底顺序不变（地图位置、sensor_id 升序）', () => {
    const same = [
      { sensor_id: 9, name: 'SAME LINK', top: 300, left: 5 },
      { sensor_id: 3, name: 'SAME LINK', top: 100, left: 50 },
      { sensor_id: 7, name: 'SAME LINK', top: 100, left: 20 },
      { sensor_id: 1, name: 'SAME LINK', top: 100, left: 20 },
    ]
    expect(orderKeyLinkGraphs(same, 'desc').map(row => row.sensor_id)).toEqual([1, 7, 3, 9])
    expect(compareKeyLinkGraphs(same[1], same[2], 'desc')).toBeGreaterThan(0)
  })
})
