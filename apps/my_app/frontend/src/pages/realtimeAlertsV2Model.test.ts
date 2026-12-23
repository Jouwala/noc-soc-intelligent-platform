import { describe, expect, it } from 'vitest'
import {
  chunkAlertIds, filterAlerts, formatUtcTimestamp, hasActiveColumnFilters,
  readableApiError, type AlertItem,
} from './realtimeAlertsV2Model'

function alert(partial: Partial<AlertItem> & Pick<AlertItem, 'id'>): AlertItem {
  return {
    raised_at: '2026-12-22T13:21:43.000Z', raised_at_ms: 1797945703000,
    severity: 'CRITICAL', severity_source: 'Critical', status: 'FIRING',
    triage_updated_at: null, triage_updated_by: null, site_id: '1001',
    site_name: 'Buchanan Street', region: 'Montserrado', tech: '3G',
    network_type: 'RAN', vendor: 'ZTE', rule_name: '3G site down',
    message: 'Alarm Object:CELL', duration: '30 s', tt_id: null,
    alarm_code: '9990', alarm_type: 'Communication Alarm', object_name: '1001',
    alarm_key: 'key', upstream_ack: 'Unack', assignee: null,
    metrics: { alarm_code: 9990 }, raw: {},
    ...partial,
  }
}

const rows = [
  alert({ id: 'A1', site_name: 'San José', region: 'Lofa', severity: 'CRITICAL', rule_name: '3G site down' }),
  alert({ id: 'A2', site_name: 'Gbarnga', region: 'Bong', severity: 'HIGH', status: 'ACKED', rule_name: 'Fiber break', tt_id: 'TT-9', duration: '12min 3s' }),
  alert({ id: 'A3', site_name: 'Buchanan', region: 'Montserrado', severity: 'LOW', status: 'RESOLVED', rule_name: 'Battery low' }),
]

describe('realtimeAlertsV2 filters', () => {
  it('matches all whitespace terms across columns and ignores accents/case', () => {
    const out = filterAlerts(rows, {
      severity: 'ALL', status: 'ALL', query: 'JOSE 3g', columns: {},
    })
    expect(out.map(row => row.id)).toEqual(['A1'])
  })

  it('defaults to active and combines severity, column contains and all-column filters with AND', () => {
    expect(filterAlerts(rows, { severity: 'ALL', status: 'ACTIVE', query: '', columns: {} }).map(r => r.id))
      .toEqual(['A1', 'A2'])
    const out = filterAlerts(rows, {
      severity: 'HIGH', status: 'ACTIVE', query: 'fiber',
      columns: { region: 'bon', rule: 'FIBER', site: 'gbar', duration: 'MIN' },
    })
    expect(out.map(row => row.id)).toEqual(['A2'])
  })

  it('does not let a column match spill into another column', () => {
    expect(filterAlerts(rows, {
      severity: 'ALL', status: 'ALL', query: '',
      columns: { site: 'Fiber break' },
    })).toEqual([])
  })

  it('status quick filter RESOLVED is separate from ACTIVE', () => {
    expect(filterAlerts(rows, { severity: 'ALL', status: 'RESOLVED', query: '', columns: {} }).map(r => r.id))
      .toEqual(['A3'])
  })

  it('reports whether any column filter is active', () => {
    expect(hasActiveColumnFilters({})).toBe(false)
    expect(hasActiveColumnFilters({ region: '  ' })).toBe(false)
    expect(hasActiveColumnFilters({ region: ' lofa ' })).toBe(true)
  })

  it('formats UTC deterministically without local timezone drift', () => {
    expect(formatUtcTimestamp('2026-12-22T13:21:43.000Z')).toBe('2026-12-22 13:21:43Z')
    expect(formatUtcTimestamp(null)).toBe('—')
  })

  it('splits a large select-all into ordered 500-id request batches', () => {
    const ids = Array.from({ length: 1203 }, (_, index) => `A${index}`)
    const batches = chunkAlertIds(ids)
    expect(batches.map(batch => batch.length)).toEqual([500, 500, 203])
    expect(batches.flat()).toEqual(ids)
    expect(chunkAlertIds([])).toEqual([])
  })

  it('turns FastAPI validation detail arrays into readable text', () => {
    const error = {
      response: { data: { detail: [{ loc: ['body', 'alert_ids'], msg: 'List should have at most 5000 items' }] } },
    }
    expect(readableApiError(error, 'fallback')).toBe('List should have at most 5000 items')
    expect(readableApiError({ response: { data: { detail: '一次最多处置 500 条告警' } } }, 'fallback'))
      .toBe('一次最多处置 500 条告警')
    expect(readableApiError(new Error('network down'), 'fallback')).toBe('network down')
    expect(readableApiError({}, 'fallback')).toBe('fallback')
  })
})
