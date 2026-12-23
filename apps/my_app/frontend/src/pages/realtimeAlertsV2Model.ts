import { foldTableText, matchesAllTableTerms } from './pmAnalysis/pmTableSearch'

export type AlertSeverity = 'CRITICAL' | 'HIGH' | 'MEDIUM' | 'LOW'
export type AlertStatus = 'FIRING' | 'ACKED' | 'RESOLVED'
export type SeverityFilter = 'ALL' | AlertSeverity
export type StatusFilter = 'ACTIVE' | 'ALL' | AlertStatus

export type AlertColumnKey =
  | 'severity'
  | 'raised_at'
  | 'id'
  | 'site'
  | 'region'
  | 'rule'
  | 'duration'
  | 'status'

export const ALERT_COLUMNS: readonly AlertColumnKey[] = [
  'severity', 'raised_at', 'id', 'site', 'region', 'rule', 'duration', 'status',
]

export type AlertColumnFilters = Partial<Record<AlertColumnKey, string>>
export const TRIAGE_BATCH_LIMIT = 500

export interface AlertItem {
  id: string
  raised_at: string | null
  raised_at_ms: number | null
  severity: AlertSeverity
  severity_source: string | null
  status: AlertStatus
  triage_updated_at: string | null
  triage_updated_by: string | null
  site_id: string
  site_name: string
  region: string
  tech: string
  network_type: string
  vendor: string | null
  rule_name: string
  message: string
  duration: string
  tt_id: string | null
  alarm_code: string | null
  alarm_type: string | null
  object_name: string | null
  alarm_key: string | null
  upstream_ack: string | null
  assignee: string | null
  metrics: Record<string, string | number>
  raw: Record<string, unknown>
}

export interface AlertCounts {
  total: number
  firing: number
  acked: number
  resolved: number
  critical: number
}

export interface AlertsV2Response {
  items: AlertItem[]
  counts: AlertCounts
  updated_at: string | null
  meta: { truncated: boolean; source: string }
}

export interface TriageResponse {
  updated: number
  alert_ids: string[]
  status: 'ACKED' | 'RESOLVED'
  updated_by: string
  updated_at: string
}

export interface AlertFilterState {
  severity: SeverityFilter
  status: StatusFilter
  query: string
  columns: AlertColumnFilters
}

/** 固定 UTC 展示，避免值班人员把不同时区的告警时间看混。 */
export function formatUtcTimestamp(iso: string | null | undefined): string {
  if (!iso) return '—'
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})/.exec(iso)
  return match ? `${match[1]} ${match[2]}Z` : iso
}

export function alertColumnText(alert: AlertItem, key: AlertColumnKey): string {
  switch (key) {
    case 'severity': return alert.severity
    case 'raised_at': return formatUtcTimestamp(alert.raised_at)
    case 'id': return alert.id
    case 'site': return `${alert.site_name} ${alert.site_id}`
    case 'region': return alert.region
    case 'rule': return alert.rule_name
    case 'duration': return alert.duration
    case 'status': return alert.status
  }
}

function searchValues(alert: AlertItem): string[] {
  return [
    alert.id, alert.rule_name, alert.message, alert.site_name, alert.site_id,
    alert.region, alert.severity, alert.severity_source ?? '', alert.status,
    alert.duration, alert.tt_id ?? '', alert.alarm_code ?? '', alert.tech,
    alert.network_type, alert.alarm_type ?? '', alert.object_name ?? '',
    alert.triage_updated_by ?? '',
  ]
}

/** 全量结果集上的本地筛选：快捷维度、逐列包含过滤、全局多词搜索，全部 AND。 */
export function filterAlerts(alerts: readonly AlertItem[], state: AlertFilterState): AlertItem[] {
  const columnTerms = ALERT_COLUMNS
    .map(key => [key, foldTableText(state.columns[key] ?? '')] as const)
    .filter(([, term]) => term.length > 0)
  const hasQuery = foldTableText(state.query).length > 0

  return alerts.filter(alert => {
    if (state.severity !== 'ALL' && alert.severity !== state.severity) return false
    if (state.status === 'ACTIVE' && alert.status === 'RESOLVED') return false
    if (state.status !== 'ALL' && state.status !== 'ACTIVE' && alert.status !== state.status) return false
    for (const [key, term] of columnTerms) {
      if (!foldTableText(alertColumnText(alert, key)).includes(term)) return false
    }
    if (hasQuery && !matchesAllTableTerms(searchValues(alert), state.query)) return false
    return true
  })
}

export function hasActiveColumnFilters(filters: AlertColumnFilters): boolean {
  return ALERT_COLUMNS.some(key => foldTableText(filters[key] ?? '').length > 0)
}

export function countAlerts(items: readonly AlertItem[]): AlertCounts {
  return {
    total: items.length,
    firing: items.filter(item => item.status === 'FIRING').length,
    acked: items.filter(item => item.status === 'ACKED').length,
    resolved: items.filter(item => item.status === 'RESOLVED').length,
    critical: items.filter(item => item.severity === 'CRITICAL' && item.status !== 'RESOLVED').length,
  }
}

/** 后端单次最多 500 条；全选超过上限时由调用方顺序分片并保留未处理项的选中态。 */
export function chunkAlertIds(ids: readonly string[], size = TRIAGE_BATCH_LIMIT): string[][] {
  const batchSize = Math.max(1, Math.floor(size))
  const chunks: string[][] = []
  for (let start = 0; start < ids.length; start += batchSize) {
    chunks.push(ids.slice(start, start + batchSize))
  }
  return chunks
}

/** FastAPI 422 的 detail 可能是字符串数组；统一压成可读文案，避免界面出现 [object Object]。 */
export function readableApiError(error: unknown, fallback: string): string {
  const value = error as { response?: { data?: { detail?: unknown } }; message?: string } | null
  const detail = value?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const messages = detail
      .map(item => {
        if (typeof item === 'string') return item
        if (item && typeof item === 'object') {
          const msg = (item as { msg?: unknown }).msg
          if (typeof msg === 'string') return msg
        }
        return ''
      })
      .filter(Boolean)
    if (messages.length) return messages.join('; ')
  }
  if (detail && typeof detail === 'object') {
    const msg = (detail as { message?: unknown }).message
    if (typeof msg === 'string' && msg.trim()) return msg
  }
  if (value?.message) return value.message
  return fallback
}
