import { foldTableText, hasCellData, matchesAllTableTerms } from './pmTableSearch'

export type SiteProgressWeek = { key: string; week: number; start: string; end: string }
export type SiteProgressSummary = {
  planned: number; closed: number; progress: number | null
  weekly: Record<string, number | null>
}
export type SiteProgressRow = SiteProgressSummary & {
  county: string | null; weekly: Record<string, number | null>
}
export type SiteProgressTableRow = SiteProgressRow & { summaryRow?: true }
export type SiteProgressTicket = {
  pmt_no: string; pmp_no: string; site_id: string | null; site_name: string | null
  county: string | null; status: string | null; closed: boolean
  completed_at: string | null; completed_week: string | null
}
export type SiteProgressResponse = {
  meta: {
    quarter: string | null; quarter_start?: string; quarter_end_exclusive?: string
    plans: string[]; warnings: string[]; unmatched_sites: number; closed_without_time: number
  }
  weeks: SiteProgressWeek[]; rows: SiteProgressRow[]; tickets: SiteProgressTicket[]
  summary: SiteProgressSummary; total: number
}
export type SiteProgressDrill = {
  // undefined 表示全季度汇总；null 精确表示县未匹配组，不能按假值合并。
  county?: string | null; kind: 'planned' | 'closed' | 'week'; week?: string
}
export type ProgressField<Row> = {
  key: string; label: string; value: (row: Row) => unknown; numeric?: boolean; width: number
}

export const progressPercent = (value: number | null) => value == null ? '—' : `${value.toFixed(1)}%`

const isoWeekKey = (day: Date) => {
  // 以本地日历日定位“本周”，周一开始，与后端 _week 的 ISO 周年口径一致。
  const monday = new Date(day.getFullYear(), day.getMonth(), day.getDate())
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7))
  const thursday = new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 3)
  const year = thursday.getFullYear()
  const firstThursday = new Date(year, 0, 4)
  const firstMonday = new Date(firstThursday.getFullYear(), firstThursday.getMonth(),
    firstThursday.getDate() - ((firstThursday.getDay() + 6) % 7))
  const week = Math.round((monday.getTime() - firstMonday.getTime()) / 604800000) + 1
  return `${year}-W${String(week).padStart(2, '0')}`
}

/**
 * 周列只决定展示范围，不改后端周值。默认取不晚于本周的最近 7 周并倒序（最新在最前）；
 * 数据全部落在未来时退回已有最后 7 周，避免刷新到新季度前出现空表。
 */
export function orderProgressWeeks(
  weeks: readonly SiteProgressWeek[], range: 'recent7' | 'all', now: Date = new Date(),
): SiteProgressWeek[] {
  const ascending = [...weeks].sort((a, b) => a.start.localeCompare(b.start) || a.key.localeCompare(b.key))
  if (range === 'all') return ascending.reverse()
  const currentKey = isoWeekKey(now)
  const upToCurrent = ascending.filter(week => week.key <= currentKey)
  return (upToCurrent.length ? upToCurrent : ascending).slice(-7).reverse()
}

/** 置顶汇总行只取后端 summary，不用当前页/筛选后的县行重算全季度口径。 */
export function progressSummaryRow(summary: SiteProgressSummary, label: string): SiteProgressTableRow {
  return {
    county: label, planned: summary.planned, closed: summary.closed, progress: summary.progress,
    weekly: summary.weekly, summaryRow: true,
  }
}

/** 只筛后端已有聚合值；不拿隐藏的工单明细重新分县、计数或计算完成率。 */
export function filterProgressRows<Row>(
  rows: readonly Row[], fields: readonly ProgressField<Row>[], query: string,
  filters: Readonly<Record<string, string>>,
): Row[] {
  return rows.filter(row => matchesAllTableTerms(fields.map(field => field.value(row)), query)
    && Object.entries(filters).every(([key, value]) => {
      if (!value.trim()) return true
      const field = fields.find(item => item.key === key)
      // 刷新后某列可能整列缺值而隐藏；旧条件仍需约束结果，不能悄悄退回全量。
      return !!field && foldTableText(field.value(row)).includes(foldTableText(value))
    }))
}

/** 仅决定表头可见性，0 是真实数据；空结果保留原字段。 */
export function visibleProgressFields<Row>(rows: readonly Row[], fields: readonly ProgressField<Row>[]) {
  return fields.filter(field => !rows.length || rows.some(row => hasCellData(field.value(row))))
}

/** 下钻使用接口返回的完整季度 tickets，不添加抽样上限或浏览器日期推断。 */
export function selectProgressTickets(tickets: readonly SiteProgressTicket[], drill: SiteProgressDrill) {
  return tickets.filter(ticket => (drill.county === undefined || ticket.county === drill.county)
    && (drill.kind === 'planned' || ticket.closed)
    && (drill.kind !== 'week' || ticket.completed_week === drill.week))
}

export function updateProgressFilter(previous: Record<string, string>, key: string, value: string) {
  const next = { ...previous }
  if (value.trim()) next[key] = value.trim()
  else delete next[key]
  return next
}
