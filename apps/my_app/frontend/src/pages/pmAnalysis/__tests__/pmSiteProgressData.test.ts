import { describe, expect, it } from 'vitest'
import {
  filterProgressRows, orderProgressWeeks, progressPercent, progressSummaryRow, selectProgressTickets,
  visibleProgressFields, type ProgressField, type SiteProgressRow, type SiteProgressTicket,
  type SiteProgressWeek,
} from '../pmSiteProgressData'

const rows: SiteProgressRow[] = [
  { county: 'Grand GédéH', planned: 80, closed: 50, progress: 62.5, weekly: { '2026-W40': null, '2027-W01': 0 } },
  { county: 'Grand Bassa', planned: 26, closed: 0, progress: 0, weekly: { '2026-W40': null, '2027-W01': 0 } },
  { county: null, planned: 17, closed: 9, progress: 52.9, weekly: { '2026-W40': null, '2027-W01': null } },
]
const fields: ProgressField<SiteProgressRow>[] = [
  { key: 'county', label: 'County', width: 100, value: row => row.county ?? '县未匹配' },
  { key: 'planned', label: 'Planned', width: 100, value: row => row.planned },
  { key: 'closed', label: 'Closed', width: 100, value: row => row.closed },
  { key: 'progress', label: 'Progress', width: 100, value: row => row.progress },
  { key: '2026-W40', label: 'W40', width: 100, value: row => row.weekly['2026-W40'] },
  { key: '2027-W01', label: 'W01', width: 100, value: row => row.weekly['2027-W01'] },
]
const ticket = (pmt_no: string, county: string | null, closed: boolean,
  completed_week: string | null = null): SiteProgressTicket => ({
  pmt_no, pmp_no: 'PMP202610010001', county, closed, completed_week,
  status: closed ? ' Closed ' : 'WaitProcess', site_id: pmt_no, site_name: `站点 ${pmt_no}`,
  completed_at: completed_week ? '2026-10-01' : null,
})

describe('Site PM Progress 展示与完整下钻', () => {
  const weeks: SiteProgressWeek[] = Array.from({ length: 14 }, (_unused, index) => {
    const week = 40 + index
    const start = new Date(Date.UTC(2026, 8, 28 + index * 7)).toISOString().slice(0, 10)
    const end = new Date(Date.UTC(2026, 8, 28 + index * 7 + 6)).toISOString().slice(0, 10)
    return { key: `2026-W${week}`, week, start, end }
  })

  it('周列默认最近 7 周倒序，最新周在最前；可切换全部周；未到数据期时退回已有最近 7 周', () => {
    expect(orderProgressWeeks(weeks, 'recent7', new Date(2026, 11, 16)).map(week => week.key)).toEqual([
      '2026-W51', '2026-W50', '2026-W49', '2026-W48', '2026-W47', '2026-W46', '2026-W45',
    ])
    const all = orderProgressWeeks(weeks, 'all', new Date(2026, 11, 16))
    expect(all[0].key).toBe('2026-W53')
    expect(all[all.length - 1].key).toBe('2026-W40')
    expect(orderProgressWeeks(weeks, 'recent7', new Date(2026, 8, 1)).map(week => week.key))
      .toEqual(['2026-W53', '2026-W52', '2026-W51', '2026-W50', '2026-W49', '2026-W48', '2026-W47'])
    expect(orderProgressWeeks([], 'recent7')).toEqual([])
  })

  it('置顶汇总行原样采用后端全季度 summary 与每周合计，不随县行重算', () => {
    const summary = { planned: 826, closed: 517, progress: 62.6,
      weekly: { '2026-W48': 100, '2026-W49': 133 } }
    const row = progressSummaryRow(summary, '全季度汇总')
    expect(row.summaryRow).toBe(true)
    expect(row).toMatchObject({ county: '全季度汇总', planned: 826, closed: 517, progress: 62.6,
      weekly: { '2026-W48': 100, '2026-W49': 133 } })
    expect(row.weekly).toBe(summary.weekly)
  })

  it('在全量县行上做多词、重音和数值搜索，同时 AND 每列条件', () => {
    const visible = visibleProgressFields(rows, fields)
    expect(filterProgressRows(rows, visible, '50 grand gedeh', { planned: '80', progress: '62.5' })).toEqual([rows[0]])
    expect(filterProgressRows(rows, visible, 'grand', { planned: '26', closed: '50' })).toEqual([])
    expect(filterProgressRows(rows, visible, '县未匹配 17', {})).toEqual([rows[2]])
    expect(filterProgressRows(rows, visible, 'Grand', { county: 'BASSA' })).toEqual([rows[1]])
    expect(filterProgressRows(rows, visible, '', { '2026-W40': '1' })).toEqual([])
  })

  it('保持后端聚合对象和值，不因工单或筛选重算进度', () => {
    const result = filterProgressRows(rows, fields, '', { county: 'gedeh' })
    expect(result[0]).toBe(rows[0])
    expect(result[0].planned).toBe(80)
    expect(result[0].progress).toBe(62.5)
    expect(progressPercent(null)).toBe('—')
    expect(progressPercent(0)).toBe('0.0%')
  })

  it('全空周列隐藏，真实 0 保留，跨年同周号不混淆；空结果保留表头', () => {
    expect(visibleProgressFields(rows, fields).map(field => field.key))
      .toEqual(['county', 'planned', 'closed', 'progress', '2027-W01'])
    expect(visibleProgressFields([], fields)).toEqual(fields)
  })

  it('县、闭单、ISO周精确下钻，未匹配县不与全季度合并，缺时间的闭单仍保留', () => {
    const tickets = [ticket('1', 'Bong', true, '2026-W40'), ticket('2', 'Bong', false),
      ticket('3', null, true), ticket('4', 'Bong', true, '2027-W40')]
    expect(selectProgressTickets(tickets, { county: 'Bong', kind: 'planned' }).map(row => row.pmt_no)).toEqual(['1', '2', '4'])
    expect(selectProgressTickets(tickets, { county: 'Bong', kind: 'closed' }).map(row => row.pmt_no)).toEqual(['1', '4'])
    expect(selectProgressTickets(tickets, { county: 'Bong', kind: 'week', week: '2026-W40' }).map(row => row.pmt_no)).toEqual(['1'])
    expect(selectProgressTickets(tickets, { county: null, kind: 'closed' })).toEqual([tickets[2]])
    expect(selectProgressTickets(tickets, { kind: 'closed' })).toHaveLength(3)
  })

  it('下钻不截断完整季度工单，并支持分页以外的站点搜索', () => {
    const tickets = Array.from({ length: 826 }, (_unused, i) => ticket(`PMT${i}`, 'Bong', i < 517))
    const all = selectProgressTickets(tickets, { county: 'Bong', kind: 'planned' })
    expect(all).toHaveLength(826)
    expect(selectProgressTickets(tickets, { county: 'Bong', kind: 'closed' })).toHaveLength(517)
    expect(filterProgressRows(all, [
      { key: 'site_name', label: 'Site Name', width: 100, value: row => row.site_name },
      { key: 'pmp_no', label: 'Plan', width: 100, value: row => row.pmp_no },
    ], '站点 PMT825', {})).toEqual([tickets[825]])
  })
})
