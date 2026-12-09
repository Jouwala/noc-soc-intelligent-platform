import { describe, expect, it } from 'vitest'

import {
  locationInitialZoomDelta,
  locationMapCardFlags,
  locationShowsPhoneSearch,
  locationShowsSiteSearch,
  readLocationEmbedMode,
} from '../locationEmbed'

describe('readLocationEmbedMode', () => {
  it('defaults to the full location page', () => {
    expect(readLocationEmbedMode('')).toBe('full')
    expect(readLocationEmbedMode('page=location&lang=zh')).toBe('full')
    expect(readLocationEmbedMode('?page=location&lang=zh')).toBe('full')
  })

  it('treats forceMapOnly as maponly (coverage page)', () => {
    expect(readLocationEmbedMode('', true)).toBe('maponly')
    expect(readLocationEmbedMode('page=coverage&embed=1', true)).toBe('maponly')
    /* locmap must not override coverage / forceMapOnly */
    expect(readLocationEmbedMode('locmap=1', true)).toBe('maponly')
  })

  it('treats maponly=1 or true as maponly', () => {
    expect(readLocationEmbedMode('page=location&maponly=1&embed=1')).toBe('maponly')
    expect(readLocationEmbedMode('?maponly=true')).toBe('maponly')
  })

  it('does not treat other maponly values as maponly', () => {
    expect(readLocationEmbedMode('maponly=loc')).toBe('full')
    expect(readLocationEmbedMode('maponly=0')).toBe('full')
  })

  it('treats locmap=1 or true as locmap', () => {
    expect(readLocationEmbedMode('page=location&locmap=1&embed=1&lang=zh')).toBe('locmap')
    expect(readLocationEmbedMode('?locmap=true')).toBe('locmap')
  })

  it('does not treat other locmap values as locmap', () => {
    expect(readLocationEmbedMode('locmap=0')).toBe('full')
    expect(readLocationEmbedMode('locmap=yes')).toBe('full')
  })

  it('lets maponly win when both flags are present', () => {
    expect(readLocationEmbedMode('maponly=1&locmap=1')).toBe('maponly')
    expect(readLocationEmbedMode('locmap=1&maponly=true')).toBe('maponly')
  })
})

describe('locationMapCardFlags', () => {
  it('full page keeps the sidebar and hides LAYERS', () => {
    expect(locationMapCardFlags('full')).toEqual({ canvasOnly: false, bare: false, hideChrome: true })
  })

  it('maponly / coverage is canvas-only with LAYERS (RSRP default on via !hideChrome)', () => {
    expect(locationMapCardFlags('maponly')).toEqual({ canvasOnly: true, bare: true, hideChrome: false })
  })

  it('locmap is canvas-only with the full-page map chrome hidden', () => {
    expect(locationMapCardFlags('locmap')).toEqual({ canvasOnly: true, bare: true, hideChrome: true })
  })
})

describe('CCH Location (locmap) only extras', () => {
  it('boosts the initial country view by one zoom level, and only for locmap', () => {
    expect(locationInitialZoomDelta('locmap')).toBe(1)
    expect(locationInitialZoomDelta('full')).toBe(0)
    expect(locationInitialZoomDelta('maponly')).toBe(0)
  })

  it('shows the map phone-search overlay, and only for locmap', () => {
    expect(locationShowsPhoneSearch('locmap')).toBe(true)
    expect(locationShowsPhoneSearch('full')).toBe(false)
    expect(locationShowsPhoneSearch('maponly')).toBe(false)
  })
})

describe('full-page site search box (2026-12-09)', () => {
  it('shows the site search box only on the full location page', () => {
    expect(locationShowsSiteSearch('full')).toBe(true)
    expect(locationShowsSiteSearch('maponly')).toBe(false)
    expect(locationShowsSiteSearch('locmap')).toBe(false)
  })
})
