import { describe, expect, it } from 'vitest'

import { localizeTtMessage } from '../ttMessages'

describe('localizeTtMessage', () => {
  it('UME 未命中告警：保留站点名并翻成英文', () => {
    const s = 'UME 近期历史中未找到站点 HQ_Site 在告警时刻附近的告警（可能已滚出保留期或站点名不一致）'
    expect(localizeTtMessage(s, 'en')).toBe(
      'No UME alarm found around the alarm time for site HQ_Site in recent history '
      + '(it may have aged out of the retention window or the site name may differ)',
    )
  })

  it('规则引擎 / 推单规则 / inspect_tt 的固定句都能翻', () => {
    expect(localizeTtMessage('规则未命中', 'en')).toBe('No rule matched')
    expect(localizeTtMessage('规则匹配失败：ValueError: x', 'en')).toBe('Rule matching failed: ValueError: x')
    expect(localizeTtMessage('本地 eflow_tt 未找到该工单，规则引擎无法判定', 'en')).toBe(
      'This TT is not in the local eflow_tt mirror; the rule engine cannot judge it',
    )
    expect(localizeTtMessage('未找到工单 TT202612090054', 'en')).toBe('Ticket not found: TT202612090054')
  })

  it('中文模式不动原文', () => {
    const s = '规则未命中'
    expect(localizeTtMessage(s, 'zh')).toBe(s)
  })

  it('认不出的文案原样返回（不吞信息）', () => {
    const s = 'Some backend-only message'
    expect(localizeTtMessage(s, 'en')).toBe(s)
    expect(localizeTtMessage('未知中文提示', 'en')).toBe('未知中文提示')
  })

  it('空值返回空串', () => {
    expect(localizeTtMessage('', 'en')).toBe('')
    expect(localizeTtMessage(null, 'en')).toBe('')
  })
})
