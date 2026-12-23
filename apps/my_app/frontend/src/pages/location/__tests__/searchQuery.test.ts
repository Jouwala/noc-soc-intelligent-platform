import { describe, expect, it } from 'vitest'

import { phoneCandidateOf, SITE_SEARCH_DEBOUNCE_MS } from '../searchQuery'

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
