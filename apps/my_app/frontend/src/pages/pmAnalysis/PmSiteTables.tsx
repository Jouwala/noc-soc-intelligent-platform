import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Image, Input, Space, Table, Typography, message } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined, ReloadOutlined, SearchOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  getPmSiteSnags, getPmSiteSnagsExport, getPmSnagAttachmentUrl,
} from '../../api'
import { useI18n } from '../../i18n'
import { CardBase, CardTitle } from '../../components/cards'
import CalcChainNote from '../../components/CalcChainNote'
import ColumnFilterControl from '../../components/ColumnFilterControl'
import { ExplainIcon } from '../../components/MetricExplain'
import { exportAoaReport } from '../../utils/excelReport'
import { snagColumnVisibility } from './pmTableSearch'
import PmSiteProgress from './PmSiteProgress'

type Props = { start?: string; end?: string; plans: string[]; refreshKey: number }
type SnagAttachment = { id: string; kind: string; name?: string | null; size?: number | null }
type SnagRow = {
  row_key: string; serial: number; wo_id: number; wo_num: string; parent_wo_num: string
  site_name: string | null; site_id: string | null; county: string | null
  category: string | null; site_matched: boolean
  pm_date: string | null; plan_date: string | null
  check_item_id: string | null; check_item: string | null
  snag_description: string | null; result: string | null; action_taken: string | null
  status: string | null; severity: string | null
  auditor: string | null; spare_needed: string | null
  assigned_to: string[]; processed_by: string[]; attachments: SnagAttachment[]
}
type SnagPage = {
  meta?: { warnings?: string[]; failed_details?: number }
  total?: number; rows?: SnagRow[]
}
const { Text } = Typography
const dash = (value: unknown) => value == null || value === '' ? '—' : String(value)
const joinDash = (values: string[]) => values.length ? values.join(', ') : '—'
const hasFormattedCheckItem = (row: { snag_description?: string | null; check_item_id?: string | null }) => {
  const ids = String(row.check_item_id || '').split(/\s*,\s*/).filter(Boolean)
  const description = String(row.snag_description || '')
  return ids.length > 0 && ids.every(id => description.includes(id))
}

export default function PmSiteTables({ start, end, plans, refreshKey }: Props) {
  const { t } = useI18n()
  const plansKey = plans.join(',')
  const [rows, setRows] = useState<SnagRow[]>([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [loading, setLoading] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState('')
  const [warnings, setWarnings] = useState<string[]>([])
  const [failedDetails, setFailedDetails] = useState(0)
  const [retry, setRetry] = useState(0)
  const [searchInput, setSearchInput] = useState('')
  const [query, setQuery] = useState('')
  const [colFilters, setColFilters] = useState<Record<string, string>>({})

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

  const warningTexts = useMemo(() => warnings.map(code => {
    if (code === 'snag_list_truncated') return t('pm.site.warnListTruncated')
    if (code === 'snag_site_reference_unavailable') return t('pm.site.warnSiteReference')
    if (code === 'snag_detail_failed') return t('pm.site.warnDetailFailed', { n: failedDetails })
    if (code === 'snag_sync_not_ready') return t('pm.site.warnSyncNotReady')
    if (code === 'snag_sync_stale') return t('pm.site.warnSyncStale')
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
  const populated = snagColumnVisibility(rows)
  // 当前页没有任何值的列不占宽度；无结果显示空态时保留表头，避免看起来像字段丢失。
  const maybe = (show: boolean, column: SnagColumn): SnagColumn[] => show ? [column] : []
  const columns: ColumnsType<SnagRow> = [
    {
      title: t('pm.site.serial'), key: 'serial', width: 65,
      render: (_v, row) => row.serial,
    },
    ...maybe(populated.site_name, {
      title: filteredHeading(t('pm.site.name'), 'site_name'), dataIndex: 'site_name', fixed: 'left', width: 180, render: dash,
    }),
    ...maybe(populated.county, {
      title: filteredHeading(t('pm.site.county'), 'county'), dataIndex: 'county', width: 160, render: dash,
    }),
    ...maybe(populated.site_id, {
      title: filteredHeading(t('pm.site.id'), 'site_id'), dataIndex: 'site_id', width: 112, render: dash,
    }),
    ...maybe(populated.category, {
      title: filteredHeading(t('pm.site.category'), 'category', t('pm.site.categoryNote')),
      dataIndex: 'category', width: 150, render: dash,
    }),
    ...maybe(populated.auditor, {
      title: t('pm.site.auditor'), dataIndex: 'auditor', width: 150, render: dash,
    }),
    ...maybe(populated.pm_date, {
      title: filteredHeading(t('pm.site.pmDate'), 'pm_date'), dataIndex: 'pm_date', width: 135, render: dash,
    }),
    ...maybe(populated.snag_description, {
      title: filteredHeading(t('pm.site.snag'), 'snag_description'),
      dataIndex: 'snag_description', width: 360,
      render: (value, row) => <Space direction="vertical" size={0}>
        <span style={{ whiteSpace: 'pre-line' }}>{dash(value)}</span>
        {row.check_item && !hasFormattedCheckItem(row) && <Text type="secondary" style={{ fontSize: 11, whiteSpace: 'pre-line' }}>
          {row.check_item_id ? `${row.check_item_id} · ` : ''}{row.check_item}
        </Text>}
      </Space>,
    }),
    ...maybe(populated.result, {
      title: filteredHeading(t('pm.site.result'), 'result'),
      dataIndex: 'result', width: 120, render: dash,
    }),
    ...maybe(populated.action_taken, {
      title: t('pm.site.action'), dataIndex: 'action_taken', width: 170, render: dash,
    }),
    ...maybe(populated.status, {
      title: filteredHeading(t('pm.site.status'), 'status', t('pm.site.statusNote')),
      dataIndex: 'status', width: 155, render: dash,
    }),
    ...maybe(populated.spare_needed, {
      title: t('pm.site.spare'), dataIndex: 'spare_needed', width: 160, render: dash,
    }),
    ...maybe(populated.plan_date, {
      title: filteredHeading(t('pm.site.planDate'), 'plan_date'), dataIndex: 'plan_date', width: 140, render: dash,
    }),
    ...maybe(populated.photos, {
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
    ...maybe(populated.work_order, {
      title: filteredHeading(t('pm.site.workOrder'), 'work_order'), key: 'workOrder', width: 220,
      render: (_v, row) => <Space direction="vertical" size={0}>
        <span>{dash(row.wo_num)}</span>
        <Text type="secondary" style={{ fontSize: 11 }}>{row.parent_wo_num || '—'}</Text>
      </Space>,
    }),
    ...maybe(populated.assigned, {
      title: explain(t('pm.site.assigned'), t('pm.site.assignedNote')),
      key: 'assigned', width: 190,
      render: (_v, row) => joinDash(row.processed_by.length ? row.processed_by : row.assigned_to),
    }),
  ]
  const snagScrollX = columns.reduce((sum, column) => sum + (typeof column.width === 'number' ? column.width : 0), 0)

  const exportSnags = async () => {
    if (exporting || !total) return
    setExporting(true)
    try {
      // 导出当前日期/计划/搜索/列过滤条件下的全部命中行，不受分页影响。
      const response = await getPmSiteSnagsExport({
        start, end, plans: plansKey || undefined,
        q: query || undefined, col_filters: colFiltersKey === '{}' ? undefined : colFiltersKey,
      })
      const allRows = (response.data?.rows || []) as SnagRow[]
      if (!allRows.length) {
        message.warning(t('pm.site.exportEmpty'))
        return
      }
      // 导出列取“全部命中行”中真实有值的列，避免当前页为空但其他页有数据的列被漏掉。
      const populatedAll = snagColumnVisibility(allRows)
      const columnPopulated: Record<string, boolean> = {
        ...populatedAll, workOrder: populatedAll.work_order,
      }
      const definitions: { key: string; header: string; numeric?: boolean; value: (row: SnagRow) => string | number }[] = [
        { key: 'serial', header: t('pm.site.serial'), numeric: true, value: row => row.serial },
        { key: 'site_name', header: t('pm.site.name'), value: row => dash(row.site_name) },
        { key: 'county', header: t('pm.site.county'), value: row => dash(row.county) },
        { key: 'site_id', header: t('pm.site.id'), value: row => dash(row.site_id) },
        { key: 'category', header: t('pm.site.category'), value: row => dash(row.category) },
        { key: 'auditor', header: t('pm.site.auditor'), value: row => dash(row.auditor) },
        { key: 'pm_date', header: t('pm.site.pmDate'), value: row => dash(row.pm_date) },
        { key: 'snag_description', header: t('pm.site.snag'), value: row => {
          const description = dash(row.snag_description)
          return row.check_item && !hasFormattedCheckItem(row)
            ? `${description} [${row.check_item}]` : description
        } },
        { key: 'result', header: t('pm.site.result'), value: row => dash(row.result) },
        { key: 'action_taken', header: t('pm.site.action'), value: row => dash(row.action_taken) },
        { key: 'status', header: t('pm.site.status'), value: row => dash(row.status) },
        { key: 'spare_needed', header: t('pm.site.spare'), value: row => dash(row.spare_needed) },
        { key: 'plan_date', header: t('pm.site.planDate'), value: row => dash(row.plan_date) },
        { key: 'photos', header: t('pm.site.photos'), numeric: true, value: row => row.attachments.length },
        { key: 'workOrder', header: t('pm.site.workOrder'), value: row => `${row.wo_num} / ${row.parent_wo_num}` },
        { key: 'assigned', header: t('pm.site.assigned'),
          value: row => joinDash(row.processed_by.length ? row.processed_by : row.assigned_to) },
      ]
      const shown = definitions.filter(definition =>
        definition.key === 'serial' || columnPopulated[definition.key] !== false)
      await exportAoaReport({
        filename: `Site_PM_Snag_Tracker_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`,
        sheetName: 'Site PM Snag Tracker', title: t('pm.site.trackerTitle'),
        header: shown.map(definition => definition.header),
        rows: allRows.map(row => shown.map(definition => definition.value(row))),
        numericCols: shown.flatMap((definition, index) => definition.numeric ? [index] : []),
      })
    } catch (err: any) {
      const detail = err?.response?.data?.detail
      message.error(t('pm.site.exportFailed') + (typeof detail === 'string' ? `: ${detail}` : ''))
    } finally {
      setExporting(false)
    }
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

  return <>
    <CardBase title={<Space size={2} align="center">
      <CardTitle>{t('pm.site.trackerTitle')}</CardTitle>
      <CalcChainNote trigger="icon" tone="warning" placement="bottomLeft"
        title={t('pm.site.notesTitle')} sections={snagNoticeSections} />
    </Space>} extra={<Space wrap>
      <Text type="secondary" style={{ fontSize: 12 }}>{t('pm.site.total', { n: total })}</Text>
      <Button icon={<ReloadOutlined />} onClick={() => setRetry(value => value + 1)} loading={loading}>{t('pm.filter.refresh')}</Button>
      <Button icon={<DownloadOutlined />} onClick={() => { void exportSnags() }}
        loading={exporting} disabled={loading || !total}>
        {exporting ? t('pm.site.exporting') : t('pm.site.exportAll', { n: total })}
      </Button>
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
    <PmSiteProgress refreshKey={refreshKey} />
  </>
}
