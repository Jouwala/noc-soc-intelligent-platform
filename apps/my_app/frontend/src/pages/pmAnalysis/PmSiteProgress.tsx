import { useEffect, useId, useMemo, useRef, useState, type MouseEvent } from 'react'
import { Alert, Button, Input, Pagination, Segmented, Space, Table, Tag, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { getPmSiteProgress } from '../../api'
import { useI18n } from '../../i18n'
import { CardBase, CardTitle } from '../../components/cards'
import CalcChainNote from '../../components/CalcChainNote'
import ColumnFilterControl from '../../components/ColumnFilterControl'
import DraggableClickModal from '../../components/DraggableClickModal'
import { ExplainIcon, ExplainPopover } from '../../components/MetricExplain'
import { exportAoaReport } from '../../utils/excelReport'
import {
  filterProgressRows, orderProgressWeeks, progressPercent, progressSummaryRow, selectProgressTickets,
  updateProgressFilter, visibleProgressFields,
  type ProgressField, type SiteProgressDrill, type SiteProgressResponse,
  type SiteProgressSummary, type SiteProgressTableRow, type SiteProgressTicket,
} from './pmSiteProgressData'

const { Text } = Typography
const dash = (value: unknown) => value == null || value === '' ? '—' : String(value)
const regionStyle = { maxWidth: '100%', overflowX: 'auto' as const }
const DEFAULT_PAGE_SIZE = 15

function exportProgress<Row>(title: string, name: string, rows: Row[], fields: ProgressField<Row>[]) {
  void exportAoaReport({
    filename: `${name}_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`, sheetName: name.slice(0, 31), title,
    header: fields.map(field => field.label),
    rows: rows.map(row => fields.map(field => {
      const value = field.value(row)
      return typeof value === 'number' ? value : dash(value)
    })),
    numericCols: fields.flatMap((field, index) => field.numeric ? [index] : []),
  })
}

function ProgressTickets({ tickets }: { tickets: SiteProgressTicket[] }) {
  const { t } = useI18n()
  const searchId = useId()
  const [query, setQuery] = useState('')
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const fields: ProgressField<SiteProgressTicket>[] = [
    { key: 'pmt_no', label: t('pm.progress.pmt'), width: 205, value: row => row.pmt_no },
    { key: 'pmp_no', label: t('pm.progress.pmp'), width: 205, value: row => row.pmp_no },
    { key: 'site_id', label: t('pm.site.id'), width: 130, value: row => row.site_id },
    { key: 'site_name', label: t('pm.site.name'), width: 210, value: row => row.site_name },
    { key: 'county', label: t('pm.site.county'), width: 160,
      value: row => row.county ?? t('pm.progress.unmatched') },
    { key: 'status', label: t('pm.progress.status'), width: 150, value: row => row.status },
    { key: 'completed_at', label: t('pm.progress.completedAt'), width: 190, value: row => row.completed_at },
    { key: 'completed_week', label: t('pm.progress.completedWeek'), width: 145, value: row => row.completed_week },
  ]
  const searchable = visibleProgressFields(tickets, fields)
  const filtered = filterProgressRows(tickets, searchable, query, filters)
  const pageRows = filtered.slice((page - 1) * pageSize, page * pageSize)
  const visible = visibleProgressFields(pageRows, fields)
  const columns: ColumnsType<SiteProgressTicket> = visible.map(field => ({
    key: field.key, width: field.width,
    title: <Space size={2}>{field.label}<ColumnFilterControl label={field.label}
      value={filters[field.key]} onChange={value => {
        setFilters(previous => updateProgressFilter(previous, field.key, value)); setPage(1)
      }} /></Space>,
    render: (_value, row) => dash(field.value(row)),
  }))
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Space wrap>
      <label htmlFor={searchId}>{t('pm.progress.searchTicketsLabel')}</label>
      <Input id={searchId} autoFocus prefix={<SearchOutlined />} allowClear maxLength={200} value={query}
        onChange={event => { setQuery(event.target.value); setPage(1) }}
        placeholder={t('pm.progress.searchTickets')} style={{ width: '23rem', maxWidth: '100%' }} />
      {!!Object.keys(filters).length && <Button size="small" onClick={() => { setFilters({}); setPage(1) }}>
        {t('table.colFilterClearAll')} ({Object.keys(filters).length})
      </Button>}
      <Text type="secondary">{t('pm.progress.ticketCount', { n: filtered.length })}</Text>
      <Button icon={<DownloadOutlined />} disabled={!pageRows.length}
        onClick={() => exportProgress(t('pm.progress.ticketTitle'), 'Site_PM_Tickets', pageRows, visible)}>
        {t('common.exportExcel')}
      </Button>
    </Space>
    <div role="region" aria-label={t('pm.progress.ticketTitle')} tabIndex={0} style={regionStyle}>
      <Table<SiteProgressTicket> rowKey="pmt_no" columns={columns} dataSource={filtered} size="small"
        scroll={{ x: visible.reduce((sum, field) => sum + field.width, 0), y: 420 }}
        pagination={{ current: page, pageSize, total: filtered.length, showSizeChanger: true,
          pageSizeOptions: ['10', '20', '50', '100'],
          showTotal: n => t('pm.progress.ticketCount', { n }),
          onChange: (nextPage, nextSize) => {
            setPage(nextSize === pageSize ? nextPage : 1); setPageSize(nextSize)
          } }} />
    </div>
  </Space>
}

export default function PmSiteProgress({ refreshKey }: { refreshKey: number }) {
  const { t } = useI18n()
  const searchId = useId()
  const [data, setData] = useState<SiteProgressResponse | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [query, setQuery] = useState('')
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE)
  const [weekRange, setWeekRange] = useState<'recent7' | 'all'>('recent7')
  const drillTrigger = useRef<HTMLElement | null>(null)
  const [drill, setDrill] = useState<(SiteProgressDrill & {
    label: string; anchor: { x: number; y: number } | null
  }) | null>(null)

  // 此接口只随刷新重取；季度由后端按实际计划标签/计划号确定，与顶部筛选无关。
  useEffect(() => {
    const controller = new AbortController()
    let alive = true
    setLoading(true); setError(''); setData(null); setDrill(null); setPage(1)
    getPmSiteProgress(controller.signal).then(response => {
      if (alive) setData(response.data)
    }).catch((err: any) => {
      if (!alive || controller.signal.aborted || err?.code === 'ERR_CANCELED') return
      const detail = err?.response?.data?.detail
      setError(typeof detail === 'string' ? detail : err?.message || String(err))
      setData(null)
    }).finally(() => { if (alive) setLoading(false) })
    return () => { alive = false; controller.abort() }
  }, [refreshKey, retry])

  const orderedWeeks = useMemo(() => orderProgressWeeks(data?.weeks || [], weekRange), [data, weekRange])
  const fields: ProgressField<SiteProgressTableRow>[] = [
    { key: 'county', label: t('pm.site.county'), width: 185,
      value: row => row.county ?? t('pm.progress.unmatched') },
    { key: 'planned', label: t('pm.site.globalPlan'), width: 155, numeric: true, value: row => row.planned },
    { key: 'closed', label: t('pm.progress.closed'), width: 150, numeric: true, value: row => row.closed },
    { key: 'progress', label: `${t('pm.site.globalProgress')} (%)`, width: 175,
      numeric: true, value: row => row.progress },
    ...orderedWeeks.map(week => ({
      key: week.key, label: week.key, width: 128,
      numeric: true, value: (row: SiteProgressTableRow) => row.weekly[week.key],
    })),
  ]
  const searchable = visibleProgressFields(data?.rows || [], fields)
  const filtered = filterProgressRows(data?.rows || [], searchable, query, filters)
  const pageRows = filtered.slice((page - 1) * pageSize, page * pageSize)
  const showSummary = !!data?.meta.quarter && filtered.length > 0
  const tableRows: SiteProgressTableRow[] = showSummary
    ? [progressSummaryRow(data.summary, t('pm.progress.quarterSummary')), ...pageRows] : pageRows
  const visible = visibleProgressFields(tableRows, fields)
  const countyLabel = (county: string | null | undefined) => county === undefined
    ? t('pm.progress.allCounties') : county ?? t('pm.progress.unmatched')
  const metricNote = (key: string) => {
    if (key === 'planned') return t('pm.progress.plannedNote')
    if (key === 'closed') return t('pm.progress.closedNote')
    if (key === 'progress') return t('pm.progress.rateNote')
    const week = data?.weeks.find(item => item.key === key)
    return `${t('pm.progress.weekNote')}${week ? `\n${week.start} – ${week.end}` : ''}`
  }
  const openDrill = (event: MouseEvent<HTMLElement>, selection: SiteProgressDrill, label: string) => {
    drillTrigger.current = event.currentTarget
    setDrill({ ...selection, label,
      anchor: event.detail === 0 ? null : { x: event.clientX, y: event.clientY } })
  }
  const metric = (value: number | null, key: string, summary: SiteProgressSummary,
    county?: string | null, wholeQuarter = false) => {
    const label = fields.find(field => field.key === key)?.label || key
    const scope = wholeQuarter ? t('pm.progress.quarterSummary') : countyLabel(county)
    const text = `${label}: ${key === 'progress' ? progressPercent(value) : dash(value)}\n` + t('pm.progress.cellNote', {
      scope, quarter: data?.meta.quarter || '—', planned: summary.planned, closed: summary.closed,
      progress: progressPercent(summary.progress),
    }) + `\n${metricNote(key)}`
    if (value == null) return <ExplainPopover text={text}><span>—</span></ExplainPopover>
    const kind = key === 'closed' ? 'closed' : key === 'planned' || key === 'progress' ? 'planned' : 'week'
    return <ExplainPopover text={text}>
      <Button className="pm-progress-link" type="link" size="small"
        style={{ padding: '0 4px', minWidth: 24, minHeight: 24 }}
        aria-label={`${scope} · ${label}: ${key === 'progress' ? progressPercent(value) : value} · ${t('pm.drill.clickHint')}`}
        onClick={event => openDrill(event, {
          county: wholeQuarter ? undefined : county, kind, week: kind === 'week' ? key : undefined,
        }, `${scope} · ${label}`)}>
        {key === 'progress' ? progressPercent(value) : value}
      </Button>
    </ExplainPopover>
  }
  const columns: ColumnsType<SiteProgressTableRow> = visible.map(field => ({
    key: field.key, width: field.width, fixed: field.key === 'county' ? 'left' : undefined,
    rowScope: field.key === 'county' ? 'row' : undefined,
    title: <Space size={2}>{field.label}
      {field.numeric && <ExplainIcon text={metricNote(field.key)} />}
      <ColumnFilterControl label={field.label} value={filters[field.key]} onChange={value => {
        setFilters(previous => updateProgressFilter(previous, field.key, value)); setPage(1)
      }} />
    </Space>,
    render: (_value, row) => field.key === 'county'
      ? (row.summaryRow ? <Text strong>{field.value(row) as string}</Text> : field.value(row) as string)
      : metric(field.value(row) as number | null, field.key, row, row.county, !!row.summaryRow),
  }))
  const warningTexts = useMemo(() => (data?.meta.warnings || []).map(code => {
    switch (code) {
      case 'site_progress_completion_time_missing':
        return t('pm.progress.warnCompletionTime', { n: data?.meta.closed_without_time || 0 })
      case 'site_progress_county_unmatched':
        return t('pm.progress.warnCounty', { n: data?.meta.unmatched_sites || 0 })
      case 'site_progress_unclassified_plan': return t('pm.progress.warnPlan')
      case 'site_progress_site_reference_unavailable': return t('pm.progress.warnReference')
      case 'site_progress_duplicate_ticket': return t('pm.progress.warnDuplicate')
      default: return code
    }
  }), [data, t])
  const drillTickets = useMemo(() => drill && data ? selectProgressTickets(data.tickets, drill) : [], [data, drill])

  return <>
    <CardBase className="pm-progress-card" title={<Space size={4} wrap>
      <CardTitle>{t('pm.site.progressTitle')}</CardTitle>
      <Tag>{data?.meta.quarter || '—'}</Tag>
    </Space>} extra={<Space wrap>
      <Button icon={<ReloadOutlined />} loading={loading} onClick={() => setRetry(value => value + 1)}>
        {t('pm.filter.refresh')}
      </Button>
      <Button icon={<DownloadOutlined />} disabled={loading || !pageRows.length}
        onClick={() => exportProgress(`${t('pm.site.progressTitle')} · ${data?.meta.quarter || '—'}`,
          'Site_PM_Progress', tableRows, visible)}>{t('common.exportExcel')}</Button>
    </Space>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {error && <Alert showIcon type="error" message={t('pm.progress.loadError')} description={error} />}
        {!!warningTexts.length && <Alert showIcon type="warning" message={warningTexts.join('; ')} />}
        <CalcChainNote title={t('pm.progress.notesTitle')} sections={[
          { title: t('pm.site.progressTitle'), lines: [t('pm.site.progressNote'), t('pm.progress.filterNote')] },
          { title: t('pm.progress.pmp'), lines: [data?.meta.plans.join(', ') || '—'] },
        ]} />
        <Space wrap>
          <label htmlFor={searchId}>{t('pm.progress.searchCountiesLabel')}</label>
          <Input id={searchId} prefix={<SearchOutlined />} allowClear maxLength={200} value={query}
            onChange={event => { setQuery(event.target.value); setPage(1) }}
            placeholder={t('pm.site.searchProgress')} style={{ width: '23rem', maxWidth: '100%' }} />
          <Text>{t('pm.progress.weekRange')}</Text>
          <Segmented className="wh-seg" size="small" value={weekRange} options={[
            { label: t('pm.progress.weekRangeRecent'), value: 'recent7' },
            { label: t('pm.progress.weekRangeAll'), value: 'all' },
          ]} onChange={value => {
            setWeekRange(value as 'recent7' | 'all'); setFilters({}); setPage(1)
          }} />
          {!!Object.keys(filters).length && <Button size="small" onClick={() => { setFilters({}); setPage(1) }}>
            {t('table.colFilterClearAll')} ({Object.keys(filters).length})
          </Button>}
        </Space>
        <div role="region" aria-label={t('pm.site.progressTitle')} tabIndex={0} style={regionStyle}>
          <Table<SiteProgressTableRow> rowKey={row => row.summaryRow ? '__summary__' : JSON.stringify(row.county)}
            columns={columns} dataSource={tableRows} loading={loading} size="small"
            rowClassName={row => row.summaryRow ? 'pm-progress-summary-row' : ''}
            locale={{ emptyText: t(data && !data.meta.quarter ? 'pm.progress.noPlan' : 'pm.progress.noRows') }}
            scroll={{ x: visible.reduce((sum, field) => sum + field.width, 0), y: 700 }}
            pagination={false} />
          {/* 汇总行置顶后由外层分页切页：交给 antd Table 内置分页会把多出的汇总行当数据再切一次，漏掉末行县。 */}
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 8 }}>
            <Pagination current={page} pageSize={pageSize} total={filtered.length} showSizeChanger
              pageSizeOptions={[String(DEFAULT_PAGE_SIZE), '20', '50']}
              showTotal={n => t('pm.progress.countyCount', { n })}
              onChange={(nextPage, nextSize) => {
                setPage(nextSize === pageSize ? nextPage : 1); setPageSize(nextSize)
              }} />
          </div>
        </div>
      </Space>
    </CardBase>
    <DraggableClickModal open={!!drill} title={`${t('pm.progress.ticketTitle')} · ${drill?.label || ''}`}
      anchor={drill?.anchor} onClose={() => { setDrill(null); drillTrigger.current?.focus() }} width="94%">
      {drill && <ProgressTickets
        key={JSON.stringify([drill.county === undefined ? { all: true } : drill.county, drill.kind, drill.week])}
        tickets={drillTickets} />}
    </DraggableClickModal>
  </>
}
