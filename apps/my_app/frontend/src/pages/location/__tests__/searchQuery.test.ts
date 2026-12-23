import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

import { phoneCandidateOf, searchEnterAction, SITE_SEARCH_DEBOUNCE_MS } from '../searchQuery'

describe('phoneCandidateOf', () => {
  it('accepts domestic and E.164-like numbers, ignoring spaces and hyphens', () => {
    expect(phoneCandidateOf('0771234567')).toBe('0771234567')
    expect(phoneCandidateOf(' +231 77 123 4567 ')).toBe('+231771234567')
    expect(phoneCandidateOf('077-123-4567')).toBe('0771234567')
  })

  it('keeps short numeric site IDs and non-numeric keywords out of the phone candidates', () => {
    /* 4–5 位数字更可能是站点 ID：仍会查站点，只是不给「按号码查询」动作。 */
    expect(phoneCandidateOf('4067')).toBeNull()
    expect(phoneCandidateOf('12345')).toBeNull()
    /* 站名 / 字母数字混合（站点 ID 可能带字母）只查站点。 */
    expect(phoneCandidateOf('Monrovia')).toBeNull()
    expect(phoneCandidateOf('4067ABC')).toBeNull()
    expect(phoneCandidateOf('')).toBeNull()
  })

  it('rejects numeric strings longer than the 24-character phone input limit', () => {
    expect(phoneCandidateOf('1'.repeat(25))).toBeNull()
  })
})

describe('SITE_SEARCH_DEBOUNCE_MS', () => {
  it('keeps the existing 250 ms debounce for site search', () => {
    expect(SITE_SEARCH_DEBOUNCE_MS).toBe(250)
  })
})

/* 回归守住 PR #481 审查退回问题：号码形态按 Enter 必须真正触发订户查询，
   不能因为 antd AutoComplete combobox 默认 activeIndex=-1 只关闭下拉。 */
describe('searchEnterAction（号码形态 Enter 路径）', () => {
  const base = {
    key: 'Enter',
    phoneCandidate: '0771234567',
    composing: false,
    loading: false,
    locked: false,
    open: true,
    activeValue: 'phone:0771234567' as string | null,
  }

  it('fires the phone query for a phone-shaped keyword, even when no option is active or the list is closed', () => {
    expect(searchEnterAction(base)).toBe('phone')
    expect(searchEnterAction({ ...base, activeValue: null })).toBe('phone')
    expect(searchEnterAction({ ...base, open: false })).toBe('phone')
    /* rc-select 可能沿用上一次站点高亮；下拉收起时不应交给原生行为。 */
    expect(searchEnterAction({ ...base, open: false, activeValue: 'site:4067' })).toBe('phone')
  })

  it('keeps normal non-phone Enter and keyboard site selection on the native AutoComplete path', () => {
    expect(searchEnterAction({ ...base, key: 'a' })).toBe('pass')
    expect(searchEnterAction({ ...base, phoneCandidate: null, activeValue: null })).toBe('pass')
    /* 号码形态下用方向键把高亮移到站点候选：Enter 仍选中该站点。 */
    expect(searchEnterAction({ ...base, activeValue: 'site:4067' })).toBe('pass')
  })

  it('returns a separate composing action so IME confirmation is never cancelled', () => {
    expect(searchEnterAction({ ...base, composing: true })).toBe('composing')
    /* 组合态优先于号码 / 非号码形态：站点名输入的中文 IME 确认同样不能被阻断。 */
    expect(searchEnterAction({ ...base, phoneCandidate: null, composing: true })).toBe('composing')
  })

  it('blocks in-flight queries and repeated Enter without firing another query', () => {
    expect(searchEnterAction({ ...base, loading: true })).toBe('block')
    expect(searchEnterAction({ ...base, locked: true })).toBe('block')
  })
})

/* 无 DOM 渲染依赖时做最小接线验证：确认纯函数真的接在组件键盘路径上，
   且号码形态开启首项高亮、Enter 走后不再让 rc-select 二次选中。 */
describe('UnifiedLocationSearch 组件接线', () => {
  /* 先统一行尾：GitHub Actions windows-latest checkout 默认可能是 CRLF，
     而下面有跨行字符串断言（e.preventDefault()\n    e.stopPropagation()）；
     不归一化会让同一份源码在本地 LF 通过、CI CRLF 失败。 */
  const src = readFileSync(new URL('../UnifiedLocationSearch.tsx', import.meta.url), 'utf8')
    .replace(/\r\n?/g, '\n')

  it('wires searchEnterAction on the capture phase and enables defaultActiveFirstOption for phone candidates', () => {
    expect(src).toContain('searchEnterAction({')
    expect(src).toContain('onKeyDownCapture={handleKeyDownCapture}')
    expect(src).toContain('onKeyUpCapture={handleKeyUpCapture}')
    expect(src).toContain('defaultActiveFirstOption={!!phoneCandidate}')
    expect(src).toContain('onActive={(v) => { activeValueRef.current = v == null ? null : String(v) }}')
    expect(src).toContain('phoneEnterLockRef.current = true')
    expect(src).toContain('pickPhone(phoneCandidate)')
  })

  it('routes both Enter and option click through the same pickPhone -> onPickPhone path', () => {
    expect(src).toContain('const pickPhone = (msisdn: string) => {')
    expect(src).toContain('onPickPhone(msisdn)')
    expect(src).toContain('pickPhone(opt.phone)')
    /* 防止后续改动把 Enter 拦截又去掉、退回到只依赖 rc-select 默认 activeIndex。 */
    expect(src).toContain("e.preventDefault()\n    e.stopPropagation()")
  })

  it('only stops propagation for IME composition and never calls preventDefault there', () => {
    const start = src.indexOf("if (action === 'composing')")
    expect(start).toBeGreaterThanOrEqual(0)
    const end = src.indexOf('e.preventDefault()', start)
    expect(end).toBeGreaterThan(start)
    const composingBranch = src.slice(start, end)
    expect(composingBranch).toContain('e.stopPropagation()')
    expect(composingBranch).toContain('return')
    expect(composingBranch).not.toContain('e.preventDefault()')
  })
})
