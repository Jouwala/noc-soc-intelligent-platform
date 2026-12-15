import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Image, Input, Space, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  getPmSiteDirectory, getPmSiteSnags, getPmSnagAttachmentUrl,
} from '../../api'
import { useI18n } from '../../i18n'
import { CardBase, CardTitle } from '../../components/cards'
import CalcChainNote from '../../components/CalcChainNote'
import ColumnFilterControl from '../../components/ColumnFilterControl'
import { ExplainIcon } from '../../components/MetricExplain'
import { exportAoaReport } from '../../utils/excelReport'
import { filterProgressCounties, hasCellData } from './pmTableSearch'

type Props = { start?: string; end?: string; plans: string[]; refreshKey: number }
type SnagAttachment = { id: string; kind: string; name?: string | null; size?: number | null }
type SnagRow = {
  row_key: string; serial: number; wo_id: number; wo_num: string; parent_wo_num: string
  site_name: string | null; site_id: string | null; county: string | null
  category: string | null; site_matched: boolean
  pm_date: string | null; plan_date: string | null
  check_item_id: string | null; check_item: string | null
  snag_description: string | null; action_taken: string | null
  status: string | null; severity: string | null
  auditor: string | null; spare_needed: string | null
  assigned_to: string[]; processed_by: string[]; attachments: SnagAttachment[]
}
type SnagPage = {
  meta?: { warnings?: string[]; failed_details?: number }
  total?: number; rows?: SnagRow[]
}
type SiteDir = { site_id?: string | number; province_county?: string | null }

const WEEKS = [43, 44, 45, 46, 47, 48]
const { Text } = Typography
const dash = (value: unknown) => value == null || value === '' ? '—' : String(value)
const joinDash = (values: string[]) => values.length ? values.join(', ') : '—'

export default function PmSiteTables({ start, end, plans, refreshKey }: Props) {
  const { t } = useI18n()
  const plansKey = plans.join(',')
  const [rows, setRows] = useState<SnagRow[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [warnings, setWarnings] = useState<string[]>([])
  const [failedDetails, setFailedDetails] = useState(0)
  const [retry, setRetry] = useState(0)
  const [counties, setCounties] = useState<string[]>([])
  const [countyLoading, setCountyLoading] = useState(false)
  const [countyError, setCountyError] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [query, setQuery] = useState('')
  const [colFilters, setColFilters] = useState<Record<string, string>>({})
  const [countySearch, setCountySearch] = useState('')
  const [countyColFilters, setCountyColFilters] = useState<Record<string, string>>({})

  // 日期或计划筛选变化后回到第一页；refreshKey 来自父页面刷新。
  useEffect(() => { setPage(1) }, [start, end, plansKey, refreshKey])
  // 模糊搜索短暂防抖；服务端在分页前筛完整命中集，不是在当前页上做二次过滤。
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(searchInput.trim())
      setPage(1)
    }, 250)
    return () => window.clearTimeout(timer)
  }, [searchInput])
  const colFiltersKey = useMemo(() => JSON.stringify(
    Object.fromEntries(Object.entries(colFilters).sort(([a], [b]) => a.localeCompare(b))),
  ), [colFilters])

  useEffect(() => {
    if (!start || !end) return
    const controller = new AbortController()
    let alive = true
    setLoading(true)
    setError('')
    setWarnings([])
    setFailedDetails(0)
    getPmSiteSnags({
      start, end, page, page_size: pageSize, plans: plansKey || undefined,
      q: query || undefined, col_filters: colFiltersKey === '{}' ? undefined : colFiltersKey,
    }, controller.signal).then(response => {
      if (!alive) return
      const data = response.data as SnagPage
      setRows(data.rows || [])
      setTotal(Number(data.total) || 0)
      setWarnings(data.meta?.warnings || [])
      setFailedDetails(Number(data.meta?.failed_details) || 0)
    }).catch((err: any) => {
      if (!alive || controller.signal.aborted || err?.code === 'ERR_CANCELED') return
      setRows([])
      setTotal(0)
      const detail = err?.response?.data?.detail
      setError(typeof detail === 'string' ? detail : (err?.message || String(err)))
    }).finally(() => { if (alive) setLoading(false) })
    return () => { alive = false; controller.abort() }
  }, [start, end, plansKey, page, pageSize, refreshKey, retry, query, colFiltersKey])

  // Progress 暂时只列出现有县名；计划/进度/周完成字段尚未拿到，不推算。
  useEffect(() => {
    const controller = new AbortController()
    let alive = true
    setCountyLoading(true)
    setCountyError('')
    async function loadDirectory() {
      const first = (await getPmSiteDirectory(1, controller.signal)).data
      const pages = Number(first.total_pages)
      if (!Number.isInteger(pages) || pages < 0 || pages > 10) throw new Error('PM_SITE_DIRECTORY_LIMIT')
      const directory: SiteDir[] = [...(first.data || [])]
      for (let n = 2; n <= pages; n++) {
        const next = (await getPmSiteDirectory(n, controller.signal)).data
        directory.push(...(next.data || []))
      }
      if (directory.length !== Number(first.total)) throw new Error('PM_SITE_DIRECTORY_INCOMPLETE')
      return directory
    }
    loadDirectory().then(directory => {
      if (!alive) return
      const values = [...new Set(directory
        .map(site => String(site.province_county || '').trim()).filter(Boolean))].sort()
      setCounties(values)
    }).catch((err: any) => {
      if (!alive || controller.signal.aborted || err?.code === 'ERR_CANCELED') return
      setCountyError(err?.message || String(err))
    }).finally(() => { if (alive) setCountyLoading(false) })
    return () => { alive = false; controller.abort() }
  }, [retry, refreshKey])

  const warningTexts = useMemo(() => warnings.map(code => {
    if (code === 'snag_list_truncated') return t('pm.site.warnListTruncated')
    if (code === 'snag_site_reference_unavailable') return t('pm.site.warnSiteReference')
    if (code === 'snag_detail_failed') return t('pm.site.warnDetailFailed', { n: failedDetails })
    return code
  }), [warnings, failedDetails, t])

  const kindLabel = (kind: string) => kind === 'before'
    ? t('pm.site.photoBefore') : (kind === 'after' ? t('pm.site.photoAfter') : t('pm.site.photoOther'))
  const explain = (title: string, note: string) => <>{title} <ExplainIcon text={note} /></>
  const setColumnFilter = (key: string, value: string) => {
    setColFilters(previous => {
      const next = { ...previous }
      if (value.trim()) next[key] = value.trim()
      else delete next[key]
      return next
    })
    setPage(1)
  }
  const filteredHeading = (title: string, key: string, note?: string) => <Space size={2}>
    {note ? explain(title, note) : title}
    <ColumnFilterControl label={title} value={colFilters[key]}
      onChange={value => setColumnFilter(key, value)} />
  </Space>
  const activeFilterCount = Object.keys(colFilters).length
  type SnagColumn = ColumnsType<SnagRow>[number]
  const anyValue = (pick: (row: SnagRow) => unknown) => rows.some(row => hasCellData(pick(row)))
  // 当前页没有任何值的列不占宽度；无结果显示空态时保留表头，避免看起来像字段丢失。
  const maybe = (populated: boolean, column: SnagColumn): SnagColumn[] => !rows.length || populated ? [column] : []
  const columns: ColumnsType<SnagRow> = [
    {
      title: t('pm.site.serial'), key: 'serial', width: 65,
      render: (_v, row) => row.serial,
    },
    ...maybe(anyValue(row => row.site_name), {
      title: filteredHeading(t('pm.site.name'), 'site_name'), dataIndex: 'site_name', fixed: 'left', width: 180, render: dash,
    }),
    ...maybe(anyValue(row => row.county), {
      title: filteredHeading(t('pm.site.county'), 'county'), dataIndex: 'county', width: 160, render: dash,
    }),
    ...maybe(anyValue(row => row.site_id), {
      title: filteredHeading(t('pm.site.id'), 'site_id'), dataIndex: 'site_id', width: 112, render: dash,
    }),
    ...maybe(anyValue(row => row.category), {
      title: filteredHeading(t('pm.site.category'), 'category', t('pm.site.categoryNote')),
      dataIndex: 'category', width: 150, render: dash,
    }),
    ...maybe(anyValue(row => row.auditor), {
      title: t('pm.site.auditor'), dataIndex: 'auditor', width: 150, render: dash,
    }),
    ...maybe(anyValue(row => row.pm_date), {
      title: filteredHeading(t('pm.site.pmDate'), 'pm_date'), dataIndex: 'pm_date', width: 135, render: dash,
    }),
    ...maybe(anyValue(row => row.snag_description || row.check_item), {
      title: filteredHeading(t('pm.site.snag'), 'snag_description'),
      dataIndex: 'snag_description', width: 300,
      render: (value, row) => <Space direction="vertical" size={0}>
        <span style={{ whiteSpace: 'pre-line' }}>{dash(value)}</span>
        {row.check_item && <Text type="secondary" style={{ fontSize: 11, whiteSpace: 'pre-line' }}>
          {row.check_item_id ? `${row.check_item_id} · ` : ''}{row.check_item}
        </Text>}
      </Space>,
    }),
    ...maybe(anyValue(row => row.action_taken), {
      title: t('pm.site.action'), dataIndex: 'action_taken', width: 170, render: dash,
    }),
    ...maybe(anyValue(row => row.status), {
      title: filteredHeading(t('pm.site.status'), 'status', t('pm.site.statusNote')),
      dataIndex: 'status', width: 155, render: dash,
    }),
    ...maybe(anyValue(row => row.spare_needed), {
      title: t('pm.site.spare'), dataIndex: 'spare_needed', width: 160, render: dash,
    }),
    ...maybe(anyValue(row => row.plan_date), {
      title: filteredHeading(t('pm.site.planDate'), 'plan_date'), dataIndex: 'plan_date', width: 140, render: dash,
    }),
    ...maybe(anyValue(row => row.attachments.length), {
      title: t('pm.site.photos'), key: 'photos', width: 155,
      render: (_v, row) => row.attachments.length
        ? <Space size={8} wrap>{row.attachments.map(att => <span key={att.id}
          style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
          <Image width={40} height={40}
            src={getPmSnagAttachmentUrl(row.wo_id, att.id)}
            alt={t('pm.site.photoAlt', { kind: kindLabel(att.kind), no: row.wo_num })}
            style={{ objectFit: 'cover', borderRadius: 4 }} />
          <Text type="secondary" style={{ fontSize: 10 }}>{kindLabel(att.kind)}</Text>
        </span>)}</Space>
        : '—',
    }),
    ...maybe(anyValue(row => row.wo_num || row.parent_wo_num), {
      title: filteredHeading(t('pm.site.workOrder'), 'work_order'), key: 'workOrder', width: 220,
      render: (_v, row) => <Space direction="vertical" size={0}>
        <span>{dash(row.wo_num)}</span>
        <Text type="secondary" style={{ fontSize: 11 }}>{row.parent_wo_num || '—'}</Text>
      </Space>,
    }),
    ...maybe(anyValue(row => row.processed_by.length ? row.processed_by : row.assigned_to), {
      title: explain(t('pm.site.assigned'), t('pm.site.assignedNote')),
      key: 'assigned', width: 190,
      render: (_v, row) => joinDash(row.processed_by.length ? row.processed_by : row.assigned_to),
    }),
  ]
  const snagScrollX = columns.reduce((sum, column) => sum + (typeof column.width === 'number' ? column.width : 0), 0)

  const progressColumns: ColumnsType<{ county: string }> = [
    {
      title: <Space size={2}>{t('pm.site.county')}<ColumnFilterControl label={t('pm.site.county')}
        value={countyColFilters.county}
        onChange={value => setCountyColFilters(previous => {
          const next = { ...previous }
          if (value.trim()) next.county = value.trim()
          else delete next.county
          return next
        })} /></Space>,
      dataIndex: 'county', fixed: 'left', width: 205,
    },
    { title: explain(t('pm.site.globalPlan'), t('pm.site.progressNote')), key: 'plan', width: 145, render: () => '—' },
    { title: explain(t('pm.site.globalProgress'), t('pm.site.progressNote')), key: 'progress', width: 160, render: () => '—' },
    ...WEEKS.map(week => ({
      title: `W${week}`, key: `week${week}`, width: 125,
      children: [{ title: t('pm.site.completed'), key: `completed${week}`, width: 125, render: () => '—' }],
    })),
  ]
  const progressRows = useMemo(
    () => filterProgressCounties(counties, countySearch, countyColFilters.county || '').map(county => ({ county })),
    [counties, countySearch, countyColFilters],
  )

  const exportSnags = () => {
    if (!rows.length) return
    // 导出列跟随当前可见表头，空列不导出成全“—”；行仍只含当前已加载页。
    const visibleKeys = new Set(columns.map(column => String(
      column.key ?? ('dataIndex' in column ? column.dataIndex ?? '' : ''),
    )))
    const definitions: { key: string; header: string; numeric?: boolean; value: (row: SnagRow) => string | number }[] = [
      { key: 'serial', header: t('pm.site.serial'), numeric: true, value: row => row.serial },
      { key: 'site_name', header: t('pm.site.name'), value: row => dash(row.site_name) },
      { key: 'county', header: t('pm.site.county'), value: row => dash(row.county) },
      { key: 'site_id', header: t('pm.site.id'), value: row => dash(row.site_id) },
      { key: 'category', header: t('pm.site.category'), value: row => dash(row.category) },
      { key: 'auditor', header: t('pm.site.auditor'), value: row => dash(row.auditor) },
      { key: 'pm_date', header: t('pm.site.pmDate'), value: row => dash(row.pm_date) },
      { key: 'snag_description', header: t('pm.site.snag'), value: row => [
        row.snag_description || '—', row.check_item ? `[${row.check_item}]` : '',
      ].filter(Boolean).join(' ') },
      { key: 'action_taken', header: t('pm.site.action'), value: row => dash(row.action_taken) },
      { key: 'status', header: t('pm.site.status'), value: row => dash(row.status) },
      { key: 'spare_needed', header: t('pm.site.spare'), value: row => dash(row.spare_needed) },
      { key: 'plan_date', header: t('pm.site.planDate'), value: row => dash(row.plan_date) },
      { key: 'photos', header: t('pm.site.photos'), numeric: true, value: row => row.attachments.length },
      { key: 'workOrder', header: t('pm.site.workOrder'), value: row => `${row.wo_num} / ${row.parent_wo_num}` },
      { key: 'assigned', header: t('pm.site.assigned'),
        value: row => joinDash(row.processed_by.length ? row.processed_by : row.assigned_to) },
    ]
    const shown = definitions.filter(definition => visibleKeys.has(definition.key))
    void exportAoaReport({
      filename: `Site_PM_Snag_Tracker_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`,
      sheetName: 'Site PM Snag Tracker', title: t('pm.site.trackerTitle'),
      header: shown.map(definition => definition.header),
      rows: rows.map(row => shown.map(definition => definition.value(row))),
      numericCols: shown.flatMap((definition, index) => definition.numeric ? [index] : []),
    })
  }
  const exportProgress = () => {
    if (!progressRows.length) return
    void exportAoaReport({
      filename: `Site_PM_Progress_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`,
      sheetName: 'Site PM Progress', title: t('pm.site.progressTitle'),
      header: [t('pm.site.county'), t('pm.site.globalPlan'), t('pm.site.globalProgress'),
        ...WEEKS.map(week => `W${week} ${t('pm.site.completed')}`)],
      rows: progressRows.map(row => [row.county, ...Array(8).fill('—')]),
    })
  }
  const clearColumnFilters = () => {
    setColFilters({})
    setPage(1)
  }
  const snagNoticeSections = [
    { title: t('pm.site.pendingSection'), lines: [t('pm.site.snagPartial')] },
    { title: t('pm.site.trackerTitle'), lines: [
      t('pm.site.trackerNote'), t('pm.site.categoryNote'), t('pm.site.statusNote'), t('pm.site.assignedNote'),
    ] },
  ]
  const progressNoticeSections = [
    { title: t('pm.site.pendingSection'), lines: [t('pm.site.progressPending')] },
    { title: t('pm.site.progressTitle'), lines: [t('pm.site.progressNote')] },
  ]

  return <>
    <CardBase title={<Space size={2} align="center">
      <CardTitle>{t('pm.site.trackerTitle')}</CardTitle>
      <CalcChainNote trigger="icon" tone="warning" placement="bottomLeft"
        title={t('pm.site.notesTitle')} sections={snagNoticeSections} />
    </Space>} extra={<Space wrap>
      <Text type="secondary" style={{ fontSize: 12 }}>{t('pm.site.total', { n: total })}</Text>
      <Button icon={<ReloadOutlined />} onClick={() => setRetry(value => value + 1)} loading={loading}>{t('pm.filter.refresh')}</Button>
      <Button icon={<DownloadOutlined />} onClick={exportSnags} disabled={loading || !rows.length}>{t('common.exportExcel')}</Button>
    </Space>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {error && <Alert showIcon type="error" message={t('pm.site.snagLoadError')} description={error} />}
        {!!warningTexts.length && <Alert showIcon type="warning" message={warningTexts.join('; ')} />}
        <Space wrap size="small">
          <Input
            prefix={<SearchOutlined />}
            allowClear
            size="small"
            maxLength={200}
            value={searchInput}
            onChange={event => setSearchInput(event.target.value)}
            placeholder={t('pm.site.searchSnag')}
            aria-label={t('pm.site.searchSnag')}
            style={{ width: '22rem', maxWidth: '100%' }}
          />
          {activeFilterCount > 0 && <Button type="link" size="small" onClick={clearColumnFilters}>
            {t('table.colFilterClearAll')} ({activeFilterCount})
          </Button>}
        </Space>
        <div role="region" aria-label={t('pm.site.trackerTitle')} tabIndex={0} style={{ maxWidth: '100%', overflowX: 'auto' }}>
          <Table<SnagRow> rowKey="row_key" columns={columns} dataSource={rows}
            loading={loading} size="small" scroll={{ x: snagScrollX, y: 480 }}
            pagination={{
              current: page, pageSize, total, showSizeChanger: true,
              pageSizeOptions: ['10', '20', '50'], showTotal: (n: number) => t('pm.site.total', { n }),
              onChange: (nextPage, nextSize) => {
                if (nextSize !== pageSize) { setPageSize(nextSize); setPage(1) }
                else setPage(nextPage)
              },
            }} />
        </div>
      </Space>
    </CardBase>
    <CardBase title={<Space size={2} align="center">
      <CardTitle>{t('pm.site.progressTitle')}</CardTitle>
      <CalcChainNote trigger="icon" tone="warning" placement="bottomLeft"
        title={t('pm.site.notesTitle')} sections={progressNoticeSections} />
    </Space>} extra={<Space wrap>
      <Button icon={<ReloadOutlined />} onClick={() => setRetry(value => value + 1)} loading={countyLoading}>{t('pm.filter.refresh')}</Button>
      <Button icon={<DownloadOutlined />} onClick={exportProgress} disabled={countyLoading || !progressRows.length}>{t('common.exportExcel')}</Button>
    </Space>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        {countyError && <Alert showIcon type="error" message={t('pm.site.countyLoadError')} description={countyError} />}
        <Space wrap size="small">
          <Input
            prefix={<SearchOutlined />}
            allowClear
            size="small"
            value={countySearch}
            onChange={event => setCountySearch(event.target.value)}
            placeholder={t('pm.site.searchProgress')}
            aria-label={t('pm.site.searchProgress')}
            style={{ width: '18rem', maxWidth: '100%' }}
          />
          {!!countyColFilters.county && <Button type="link" size="small"
            onClick={() => setCountyColFilters({})}>{t('table.colFilterClear')}</Button>}
        </Space>
        <div role="region" aria-label={t('pm.site.progressTitle')} tabIndex={0} style={{ maxWidth: '100%', overflowX: 'auto' }}>
          <Table<{ county: string }> rowKey="county" columns={progressColumns} dataSource={progressRows}
            loading={countyLoading} size="small" scroll={{ x: 1280 }} pagination={false} />
        </div>
      </Space>
    </CardBase>
  </>
}
