import { describe, expect, it } from 'vitest'

import { boardOf, buildDesignByBoardPair, resolveRowDesignDb } from '../designValue'
import type { OpticalDesignDirection, OpticalDesignLink, OpticalDesignMeta, OpticalPort } from '../types'

function link(linkName: string, designDb: number, directions: [string, string][]): OpticalDesignLink {
  const dirs: OpticalDesignDirection[] = directions.map(([src, dst]) => ({
    src, dst, lossDb: 30, deltaDb: 30 - designDb,
    status: 'normal', inferred: false, match: 'exact',
  }))
  return {
    link: linkName, a: 'A', b: 'B', designDb,
    lossDb: 30, deltaDb: 30 - designDb, status: 'normal', directions: dirs,
  }
}

function designOf(links: OpticalDesignLink[]): OpticalDesignMeta {
  return {
    total: links.length, normal: links.length, high: 0, noData: 0, abnormal: 0,
    toleranceDb: 0, reportDate: '2026-10-28', links,
  }
}

function row(over: Partial<OpticalPort>): OpticalPort {
  return {
    port: '', me: '', side: 'src', peerPort: '', peerMe: '',
    outDbm: null, inDbm: null, minInDbm: null, peerInDbm: null, lossDb: null,
    ...over,
  }
}

function mapFor(design: OpticalDesignMeta) {
  return buildDesignByBoardPair(design)
}

describe('DWDM Link details 设计值列', () => {
  const design = designOf([
    link('Kakata-EONA2520[0-2-28]-OTS_TTP_So:1(OUT)_Gbarnga-EONA3120[0-1-6]-OTS_TTP_Si:1(IN)',
      42.2, [
        ['Kakata-EONA2520[0-2-28]', 'Gbarnga-EONA3120[0-1-6]'],
        ['Gbarnga-EONA3120[0-1-6]', 'Kakata-EONA2520[0-2-28]'],
      ]),
    link('ODC-A_40', 40.0, [['ODC-SEOBA2220[0-1-12]', 'Orange-EONA1820[0-1-6]']]),
    link('ODC-B_32', 32.0, [['ODC-SEOBA2220[0-2-4]', 'Orange-EONA1820[0-2-6]']]),
  ])

  it('boardOf 与后端同口径解析板卡串', () => {
    expect(boardOf('Kakata', 'EONA2520[0-2-28]-OTS_TTP_So:1(OUT)'))
      .toBe('Kakata-EONA2520[0-2-28]')
    expect(boardOf('', 'EONA2520[0-2-28]-OTS_TTP_So:1(OUT)')).toBeNull()
    expect(boardOf('Kakata', 'BadPort')).toBeNull()
  })

  it('新响应优先用后端贴好的 designDb（含无实测 loss=None 的端侧行）', () => {
    const m = mapFor(design)
    const r = row({
      me: 'Gbarnga', port: 'EONA3120[0-1-6]-OTS_TTP_Si:1(IN)',
      peerMe: 'Kakata', peerPort: 'EONA2520[0-2-28]-OTS_TTP_So:1(OUT)',
      designDb: 42.2, inferred: false,
    })
    expect(resolveRowDesignDb(r, m)).toBe(42.2)
    // 后端给了与回查表不同的值时，以后端字段为准
    expect(resolveRowDesignDb({ ...r, designDb: 7.7 }, m)).toBe(7.7)
  })

  it('旧响应缺 designDb 时按后端已判定的方向板卡对回查（推断方向与 loss=None 行同样命中）', () => {
    const m = mapFor(design)
    const direct = row({
      me: 'Kakata', port: 'EONA2520[0-2-28]-OTS_TTP_So:1(OUT)',
      peerMe: 'Gbarnga', peerPort: 'EONA3120[0-1-6]-OTS_TTP_Si:1(IN)',
    })
    const peerEnd = row({
      me: 'Gbarnga', port: 'EONA3120[0-1-6]-OTS_TTP_Si:1(IN)',
      peerMe: 'Kakata', peerPort: 'EONA2520[0-2-28]-OTS_TTP_So:1(OUT)',
    })
    const inferred = row({
      me: 'Gbarnga', port: 'EONA3120[0-1-6]-OTS_TTP_So:1(OUT)',
      peerMe: 'Kakata', peerPort: 'EONA2520[0-2-28]-OTS_TTP_Si:1(IN)',
      inferred: true,
    })
    expect(resolveRowDesignDb(direct, m)).toBe(42.2)
    expect(resolveRowDesignDb(peerEnd, m)).toBe(42.2)
    expect(resolveRowDesignDb(inferred, m)).toBe(42.2)
  })

  it('同站点对并行链路按板卡对各取各的设计值，不按站点合并', () => {
    const m = mapFor(design)
    const l40 = row({
      me: 'ODC', port: 'SEOBA2220[0-1-12]-OTS_TTP_So:1(OUT)',
      peerMe: 'Orange', peerPort: 'EONA1820[0-1-6]-OTS_TTP_Si:1(IN)',
    })
    const l32 = row({
      me: 'ODC', port: 'SEOBA2220[0-2-4]-OTS_TTP_So:1(OUT)',
      peerMe: 'Orange', peerPort: 'EONA1820[0-2-6]-OTS_TTP_Si:1(IN)',
    })
    expect(resolveRowDesignDb(l40, m)).toBe(40.0)
    expect(resolveRowDesignDb(l32, m)).toBe(32.0)
  })

  it('没有设计值的链路或解析不出板卡的行返回 null（界面 N/A，不是 0 dB）', () => {
    const m = mapFor(design)
    expect(resolveRowDesignDb(row({
      me: 'Botota', port: 'EONA1820[0-3-6]-OTS_TTP_Si:1(IN)',
      peerMe: 'Botota', peerPort: 'SEOBA2220[0-3-8]-OTS_TTP_So:1(OUT)',
    }), m)).toBeNull()
    expect(resolveRowDesignDb(row({
      me: 'A', port: 'BadPort', peerMe: 'B', peerPort: 'BadPort2',
    }), m)).toBeNull()
  })
})
