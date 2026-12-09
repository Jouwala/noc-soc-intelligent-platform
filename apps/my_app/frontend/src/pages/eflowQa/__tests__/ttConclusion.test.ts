import { describe, expect, it } from 'vitest'

import { trimTtConclusion } from '../ttConclusion'

const EN = [
  '## TT severity verdict (programmatic / rule engine)',
  '',
  '> computed by the local rule engine.',
  '',
  '### 1. Ticket fields / 工单关键字段',
  '',
  '| Field | Value |',
  '| --- | --- |',
  '| Site | SITE-A |',
  '',
  '### 2. Verdict / 判定结论',
  '',
  '- **Verdict: Needs adjustment**',
  '',
  '### 3. Rule source & owners / 规则来源与责任人',
  '',
  '- Rule source file: `tt_rules.xlsx`',
  '',
  '#### Push order rule (TT Push Order Rule, triggerStep=FOAccept)',
  '',
  '- No ACTIVE push order rule matched at FOAccept',
  '',
  '### 4. Recommended actions / 处置建议',
  '',
  '1. Adjust the ticket severity from **P3** to **P2**.',
  '',
].join('\n')

const ZH = [
  '## TT 工单级别判定（程序化 · 本地规则引擎）',
  '',
  '### 1. 工单关键字段',
  '',
  '| 字段 | 取值 |',
  '| --- | --- |',
  '',
  '### 2. 判定结论',
  '',
  '- **判定：需调整**',
  '',
  '### 3. 规则来源与责任人',
  '',
  '### 4. 处置建议',
  '',
].join('\n')

describe('trimTtConclusion', () => {
  it('英文：去掉 3/4 节，并把标题里的中文后缀去掉', () => {
    const out = trimTtConclusion(EN, 'en')
    expect(out).toContain('## TT severity verdict (programmatic / rule engine)')
    expect(out).toContain('### 1. Ticket fields\n')
    expect(out).toContain('### 2. Verdict\n')
    expect(out).not.toContain('工单关键字段')
    expect(out).not.toContain('判定结论')
    expect(out).not.toContain('Rule source & owners')
    expect(out).not.toContain('Recommended actions')
    expect(out).not.toContain('Push order rule')
    expect(out).toContain('| Site | SITE-A |')
  })

  it('中文：去掉 3/4 节，标题保持原样', () => {
    const out = trimTtConclusion(ZH, 'zh')
    expect(out).toContain('### 1. 工单关键字段')
    expect(out).toContain('### 2. 判定结论')
    expect(out).not.toContain('规则来源与责任人')
    expect(out).not.toContain('处置建议')
  })

  it('没有 3/4 节时原样返回（仅去掉尾部空白）', () => {
    const md = '## T\n\n### 1. Ticket fields / 工单关键字段\n\n- a\n\n'
    expect(trimTtConclusion(md, 'zh')).toBe('## T\n\n### 1. Ticket fields / 工单关键字段\n\n- a')
  })

  it('第 3 节省略、只剩第 4 节时也能截断', () => {
    const md = '## T\n\n### 1. Ticket fields / 工单关键字段\n\n### 4. Recommended actions / 处置建议\n\n1. do it'
    const out = trimTtConclusion(md, 'en')
    expect(out).toBe('## T\n\n### 1. Ticket fields')
  })

  it('空输入返回空串', () => {
    expect(trimTtConclusion('', 'en')).toBe('')
    expect(trimTtConclusion(undefined as unknown as string, 'zh')).toBe('')
  })
})
