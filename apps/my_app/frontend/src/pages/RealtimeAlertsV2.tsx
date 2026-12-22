import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { CloseOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import api from '../api'
import { useI18n } from '../i18n'
import ColumnFilterControl from '../components/ColumnFilterControl'
import RealtimeAlertsV2Drawer from './RealtimeAlertsV2Drawer'
import {
  ALERT_COLUMNS, chunkAlertIds, countAlerts, filterAlerts, formatUtcTimestamp,
  hasActiveColumnFilters, type AlertColumnFilters, type AlertColumnKey,
  type AlertItem, type AlertsV2Response, type AlertStatus, type SeverityFilter,
  readableApiError, type StatusFilter, type TriageResponse,
} from './realtimeAlertsV2Model'
import './realtimeAlertsV2.css'

const EMPTY_ALERTS: AlertItem[] = []
const SEVERITY_TABS: SeverityFilter[] = ['ALL', 'CRITICAL', 'HIGH', 'MEDIUM', 'LOW']
const STATUS_TABS: StatusFilter[] = ['ACTIVE', 'FIRING', 'ACKED', 'RESOLVED', 'ALL']

function StatusRow({ children }: { children: ReactNode }) {
  return (
    <tr className="alerts-v2-state-row">
      <td colSpan={9}>{children}</td>
    </tr>
  )
}

export default function RealtimeAlertsV2() {
  const { t } = useI18n()
  const [data, setData] = useState<AlertsV2Response | null>(null)
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const [severity, setSeverity] = useState<SeverityFilter>('ALL')
  const [status, setStatus] = useState<StatusFilter>('ACTIVE')
  const [query, setQuery] = useState('')
  const [columns, setColumns] = useState<AlertColumnFilters>({})
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set())
  const [focusedId, setFocusedId] = useState<string | null>(null)
  const [drawerId, setDrawerId] = useState<string | null>(null)
  const [pendingAction, setPendingAction] = useState<'ACKED' | 'RESOLVED' | null>(null)
  const [noteOpen, setNoteOpen] = useState(false)

  const requestSeq = useRef(0)
  const selectAllRef = useRef<HTMLInputElement>(null)
  const noteRef = useRef<HTMLDivElement>(null)
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>())

  const load = useCallback(async (silent = false) => {
    const seq = ++requestSeq.current
    if (silent) setRefreshing(true)
    else setLoading(true)
    setLoadError(null)
    try {
      const response = await api.get<AlertsV2Response>('/alerts-v2')
      if (seq === requestSeq.current) setData(response.data)
    } catch (error) {
      if (seq === requestSeq.current) setLoadError(readableApiError(error, t('alertsV2.loadFailed')))
    } finally {
      if (seq === requestSeq.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [t])

  useEffect(() => {
    void load()
    const onRefresh = () => { void load(true) }
    document.addEventListener('myapp-refresh', onRefresh)
    return () => {
      requestSeq.current += 1
      document.removeEventListener('myapp-refresh', onRefresh)
    }
  }, [load])

  const alerts = data?.items ?? EMPTY_ALERTS
  const filteredAlerts = useMemo(
    () => filterAlerts(alerts, { severity, status, query, columns }),
    [alerts, severity, status, query, columns],
  )
  const visibleKey = useMemo(() => filteredAlerts.map(alert => alert.id).join('\u0001'), [filteredAlerts])
  const focusedAlert = filteredAlerts.find(alert => alert.id === focusedId) ?? null
  const drawerAlert = drawerId ? alerts.find(alert => alert.id === drawerId) ?? null : null
  const drawerVisible = Boolean(drawerAlert)
  const selectedAlerts = alerts.filter(alert => selectedIds.has(alert.id))
  const selectedVisibleCount = filteredAlerts.reduce(
    (sum, alert) => sum + (selectedIds.has(alert.id) ? 1 : 0), 0,
  )
  const allVisibleSelected = filteredAlerts.length > 0 && selectedVisibleCount === filteredAlerts.length
  const partlySelected = selectedVisibleCount > 0 && !allVisibleSelected
  const canAckSelected = selectedAlerts.length > 0 && selectedAlerts.every(alert => alert.status !== 'RESOLVED')
  const hasColumnFilters = hasActiveColumnFilters(columns)
  const hasAnyFilter = severity !== 'ALL' || status !== 'ACTIVE' || query.trim() !== '' || hasColumnFilters

  // 筛选/刷新后只保留仍可见的选中项；焦点行和已关闭的抽屉同步收敛。
  useEffect(() => {
    const visible = new Set(filteredAlerts.map(alert => alert.id))
    setFocusedId(previous => (previous && visible.has(previous) ? previous : filteredAlerts[0]?.id ?? null))
    setSelectedIds(previous => {
      let changed = false
      const next = new Set<string>()
      previous.forEach(id => {
        if (visible.has(id)) next.add(id)
        else changed = true
      })
      return changed ? next : previous
    })
    setDrawerId(previous => (previous && !visible.has(previous) ? null : previous))
  }, [visibleKey, filteredAlerts])

  useEffect(() => {
    if (selectAllRef.current) selectAllRef.current.indeterminate = partlySelected
  }, [partlySelected, allVisibleSelected, visibleKey])

  useEffect(() => {
    if (!noteOpen) return
    const onPointerDown = (event: MouseEvent) => {
      if (noteRef.current && !noteRef.current.contains(event.target as Node)) setNoteOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown)
    return () => document.removeEventListener('mousedown', onPointerDown)
  }, [noteOpen])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return
      // 口径说明的 Esc 先于输入框判断处理；抽屉自己的 Esc 由原生 dialog 负责。
      if (event.key === 'Escape' && noteOpen) {
        setNoteOpen(false)
        return
      }
      const target = event.target as HTMLElement | null
      const tag = target?.tagName.toLowerCase()
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || target?.isContentEditable) return
      const next = event.key === 'j' || event.key === 'J' || event.key === 'ArrowDown'
      const previous = event.key === 'k' || event.key === 'K' || event.key === 'ArrowUp'
      if (next || previous) {
        if (!filteredAlerts.length) return
        event.preventDefault()
        const current = filteredAlerts.findIndex(alert => alert.id === focusedId)
        const nextIndex = current < 0
          ? (next ? 0 : filteredAlerts.length - 1)
          : Math.min(Math.max(current + (next ? 1 : -1), 0), filteredAlerts.length - 1)
        const nextId = filteredAlerts[nextIndex].id
        setFocusedId(nextId)
        if (drawerId) setDrawerId(nextId)
        if (!drawerVisible) {
          window.requestAnimationFrame(() => {
            const row = rowRefs.current.get(nextId)
            row?.focus({ preventScroll: true })
            row?.scrollIntoView({ block: 'nearest' })
          })
        }
        return
      }
      if (event.key === 'Enter') {
        if (drawerVisible) return
        if (target?.closest('button,a,input,textarea,select,summary,[role="button"],[contenteditable="true"]')) return
        if (!focusedId || !filteredAlerts.some(alert => alert.id === focusedId)) return
        event.preventDefault()
        setDrawerId(focusedId)
        return
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [filteredAlerts, focusedId, drawerId, drawerVisible, noteOpen])

  const openDrawer = (id: string) => {
    setFocusedId(id)
    setDrawerId(id)
  }

  const toggleSelect = (id: string) => {
    setSelectedIds(previous => {
      const next = new Set(previous)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const toggleSelectAll = () => {
    setSelectedIds(previous => {
      const next = new Set(previous)
      if (allVisibleSelected) filteredAlerts.forEach(alert => next.delete(alert.id))
      else filteredAlerts.forEach(alert => next.add(alert.id))
      return next
    })
  }

  const clearFilters = () => {
    setSeverity('ALL')
    setStatus('ACTIVE')
    setQuery('')
    setColumns({})
  }

  const setColumnFilter = (key: AlertColumnKey, value: string) => {
    setColumns(previous => ({ ...previous, [key]: value }))
  }

  const handleBulkAction = async (action: 'ACKED' | 'RESOLVED') => {
    const ids = [...selectedIds]
    if (!ids.length || pendingAction) return
    if (action === 'ACKED' && !canAckSelected) {
      setActionError(t('alertsV2.bulk.ackBlocked'))
      return
    }
    setPendingAction(action)
    setActionError(null)
    setNotice('')
    const doneIds: string[] = []
    let failure: unknown = null
    try {
      // 后端单次上限 500；顺序提交，前面批次成功、后续批次失败时保留未处理项选中态，
      // 并在界面明确说明“成功 N / 剩余 M”，不把部分成功伪装成全部失败或全部成功。
      for (const batch of chunkAlertIds(ids)) {
        let response: { data: TriageResponse }
        try {
          response = await api.post<TriageResponse>('/alerts-v2/triage', { alert_ids: batch, action })
        } catch (error) {
          failure = error
          break
        }
        const updated = response.data
        doneIds.push(...updated.alert_ids)
        setData(previous => {
          if (!previous) return previous
          const updatedIds = new Set(updated.alert_ids)
          const items = previous.items.map(alert => updatedIds.has(alert.id)
            ? {
                ...alert, status: updated.status,
                triage_updated_at: updated.updated_at, triage_updated_by: updated.updated_by,
              }
            : alert)
          return { ...previous, items, counts: countAlerts(items) }
        })
      }
      const done = doneIds.length
      const doneSet = new Set(doneIds)
      const remaining = ids.filter(id => !doneSet.has(id))
      if (done > 0) {
        const doneKey = action === 'ACKED' ? 'alertsV2.notice.ackDone' : 'alertsV2.notice.resolveDone'
        setNotice(t(doneKey, { n: done }))
      }
      setSelectedIds(new Set(remaining))
      if (failure) {
        const reason = readableApiError(failure, t('alertsV2.actionFailed'))
        setActionError(done > 0
          ? t('alertsV2.bulk.partial', { done, remaining: remaining.length, reason })
          : reason)
      }
      if (done > 0) void load(true)
    } finally {
      setPendingAction(null)
    }
  }

  const counts = data?.counts
  const kpi = (value: number | undefined) => (value === undefined ? '—' : value)
  const colLabel = (key: AlertColumnKey) => t(`alertsV2.col.${key}`)

  return (
    <section className="alerts-v2" aria-label={t('nav.alarmV2')}>
      <header className="alerts-v2-kpi-strip">
        <div className="alerts-v2-kpi-main">
          <h2 className="alerts-v2-kpi-title">{t('alertsV2.kpiTitle')}</h2>
          <div className="alerts-v2-kpis">
            <span className="alerts-v2-kpi alerts-v2-kpi--critical">{t('alertsV2.kpi.critical')} <strong>{kpi(counts?.critical)}</strong></span>
            <span className="alerts-v2-kpi alerts-v2-kpi--firing">{t('alertsV2.kpi.firing')} <strong>{kpi(counts?.firing)}</strong></span>
            <span className="alerts-v2-kpi alerts-v2-kpi--acked">{t('alertsV2.kpi.acked')} <strong>{kpi(counts?.acked)}</strong></span>
            <span className="alerts-v2-kpi alerts-v2-kpi--resolved">{t('alertsV2.kpi.resolved')} <strong>{kpi(counts?.resolved)}</strong></span>
            <span className="alerts-v2-kpi alerts-v2-kpi--total">{t('alertsV2.kpi.total')} <strong>{kpi(counts?.total)}</strong></span>
          </div>
        </div>
        <div className="alerts-v2-kpi-actions">
          {data?.updated_at && <span className="alerts-v2-sync-time">{t('alertsV2.syncAt', { at: formatUtcTimestamp(data.updated_at) })}</span>}
          <button
            type="button" className="alerts-v2-icon-button"
            onClick={() => void load(Boolean(data))}
            disabled={refreshing || loading}
            aria-label={t('alertsV2.refresh')} title={t('alertsV2.refresh')}
          >
            <ReloadOutlined spin={refreshing} aria-hidden />
          </button>
          <div ref={noteRef} className="alerts-v2-note-wrap">
            <button
              type="button" className="alerts-v2-link-button"
              aria-expanded={noteOpen} aria-controls="alerts-v2-scope-note"
              onClick={() => setNoteOpen(open => !open)}
            >
              {noteOpen ? t('alertsV2.note.hide') : t('alertsV2.note.show')}
            </button>
            {noteOpen && (
              <div id="alerts-v2-scope-note" className="alerts-v2-note" role="note">
                <ul>
                  <li>{t('alertsV2.note.source')}</li>
                  <li>{t('alertsV2.note.severity')}</li>
                  <li>{t('alertsV2.note.triage')}</li>
                </ul>
              </div>
            )}
          </div>
        </div>
      </header>

      <div className="alerts-v2-toolbar">
        <div className="alerts-v2-filter-group" role="group" aria-label={t('alertsV2.filter.severity')}>
          <span className="alerts-v2-filter-label">{t('alertsV2.filter.sevShort')}</span>
          {SEVERITY_TABS.map(value => (
            <button
              key={value} type="button"
              className={`alerts-v2-filter-button ${severity === value ? 'is-active' : ''}`}
              aria-pressed={severity === value}
              onClick={() => setSeverity(value)}
            >
              {value}
            </button>
          ))}
        </div>
        <div className="alerts-v2-filter-group" role="group" aria-label={t('alertsV2.filter.status')}>
          <span className="alerts-v2-filter-label">{t('alertsV2.filter.statusShort')}</span>
          {STATUS_TABS.map(value => (
            <button
              key={value} type="button"
              className={`alerts-v2-filter-button ${status === value ? 'is-active' : ''}`}
              aria-pressed={status === value}
              onClick={() => setStatus(value)}
            >
              {value}
            </button>
          ))}
        </div>
        <label className="alerts-v2-search">
          <SearchOutlined aria-hidden />
          <span className="alerts-v2-sr">{t('alertsV2.search.label')}</span>
          <input
            type="search" value={query}
            onChange={event => setQuery(event.target.value)}
            placeholder={t('alertsV2.search.placeholder')}
            aria-label={t('alertsV2.search.label')}
            autoComplete="off" spellCheck={false}
          />
          {query && (
            <button type="button" className="alerts-v2-search-clear" onClick={() => setQuery('')} aria-label={t('alertsV2.search.clear')}>
              <CloseOutlined aria-hidden />
            </button>
          )}
        </label>
        {hasAnyFilter && (
          <button type="button" className="alerts-v2-link-button" onClick={clearFilters}>
            {t('alertsV2.filter.clearAll')}
          </button>
        )}
        {selectedAlerts.length > 0 && (
          <div className="alerts-v2-bulk" role="group" aria-label={t('alertsV2.bulk.label')}>
            <span>{t('alertsV2.bulk.selected', { n: selectedAlerts.length })}</span>
            <button
              type="button" className="alerts-v2-action-button is-ack"
              disabled={Boolean(pendingAction) || !canAckSelected}
              title={canAckSelected ? undefined : t('alertsV2.bulk.ackBlocked')}
              onClick={() => void handleBulkAction('ACKED')}
            >
              {t('alertsV2.bulk.ack')}
            </button>
            <button
              type="button" className="alerts-v2-action-button is-resolve"
              disabled={Boolean(pendingAction)}
              onClick={() => void handleBulkAction('RESOLVED')}
            >
              {t('alertsV2.bulk.resolve')}
            </button>
          </div>
        )}
      </div>

      {loadError && (
        <div className="alerts-v2-banner is-error" role="alert">
          <span>{t('alertsV2.loadFailed')}: {loadError}</span>
          <button type="button" className="alerts-v2-link-button" onClick={() => void load(Boolean(data))}>{t('alertsV2.retry')}</button>
        </div>
      )}
      {actionError && (
        <div className="alerts-v2-banner is-error" role="alert">
          <span>{actionError}</span>
          <button type="button" className="alerts-v2-link-button" onClick={() => setActionError(null)}>{t('alertsV2.dismiss')}</button>
        </div>
      )}
      <div className={notice ? 'alerts-v2-notice' : 'alerts-v2-sr'} role="status" aria-live="polite">{notice}</div>

      <div
        className="alerts-v2-table-wrap" role="region" tabIndex={0}
        aria-label={t('alertsV2.table.region')} aria-describedby="alerts-v2-keyboard-hint"
      >
        <table className="alerts-v2-table">
          <caption className="alerts-v2-sr">{t('alertsV2.table.caption')}</caption>
          <thead>
            <tr>
              <th scope="col" className="alerts-v2-col-check">
                <input
                  ref={selectAllRef} type="checkbox"
                  checked={allVisibleSelected}
                  disabled={filteredAlerts.length === 0}
                  onChange={toggleSelectAll}
                  aria-label={t('alertsV2.selectAll')}
                />
              </th>
              {ALERT_COLUMNS.map(key => (
                <th key={key} scope="col" className={`alerts-v2-col-${key} alerts-v2-th`}>
                  <span className="alerts-v2-th-inner">
                    {colLabel(key)}
                    <ColumnFilterControl
                      label={colLabel(key)}
                      value={columns[key] ?? ''}
                      onChange={value => setColumnFilter(key, value)}
                    />
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {loading && !data ? (
              <StatusRow><span className="alerts-v2-state-loading" role="status">{t('alertsV2.loading')}</span></StatusRow>
            ) : filteredAlerts.length === 0 ? (
              <StatusRow>{hasAnyFilter ? t('alertsV2.emptyFiltered') : t('alertsV2.emptyAll')}</StatusRow>
            ) : filteredAlerts.map(alert => {
              const selected = selectedIds.has(alert.id)
              return (
                <tr
                  key={alert.id}
                  ref={element => {
                    if (element) rowRefs.current.set(alert.id, element)
                    else rowRefs.current.delete(alert.id)
                  }}
                  tabIndex={-1}
                  className={`alerts-v2-row ${focusedId === alert.id ? 'is-focused' : ''} ${selected ? 'is-selected' : ''}`}
                  onClick={event => {
                    if ((event.target as HTMLElement).closest('button,input,a')) return
                    openDrawer(alert.id)
                  }}
                  title={alert.message}
                >
                  <td className="alerts-v2-col-check">
                    <input
                      type="checkbox" checked={selected}
                      onChange={() => toggleSelect(alert.id)}
                      onClick={event => event.stopPropagation()}
                      aria-label={t('alertsV2.selectOne', { id: alert.id })}
                    />
                  </td>
                  <td className="alerts-v2-col-severity">
                    <span className={`alerts-v2-sev alerts-v2-sev--${alert.severity.toLowerCase()}`}>{alert.severity}</span>
                  </td>
                  <td className="alerts-v2-col-raised_at">{formatUtcTimestamp(alert.raised_at)}</td>
                  <td className="alerts-v2-col-id">{alert.id}</td>
                  <td className="alerts-v2-col-site">
                    <span className="alerts-v2-site-name">{alert.site_name}</span>
                    <span className="alerts-v2-site-id">@{alert.site_id}</span>
                  </td>
                  <td className="alerts-v2-col-region">{alert.region}</td>
                  <td className="alerts-v2-col-rule">{alert.rule_name}</td>
                  <td className="alerts-v2-col-duration">{alert.duration}</td>
                  <td className="alerts-v2-col-status">
                    <span className={`alerts-v2-status alerts-v2-status--${alert.status.toLowerCase()}`}>{alert.status}</span>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>

      <footer className="alerts-v2-statusbar">
        <span className="alerts-v2-count" aria-live="polite">
          {t('alertsV2.statusbar.count', { shown: filteredAlerts.length, total: alerts.length })}
        </span>
        {refreshing && <span>{t('alertsV2.statusbar.refreshing')}</span>}
        <span id="alerts-v2-keyboard-hint" className="alerts-v2-kbd-hint">{t('alertsV2.keyboardHint')}</span>
        <span>{t('alertsV2.keyboardFocus', { id: focusedAlert?.id ?? '—' })}</span>
      </footer>

      <RealtimeAlertsV2Drawer alert={drawerAlert} onClose={() => setDrawerId(null)} />
    </section>
  )
}
