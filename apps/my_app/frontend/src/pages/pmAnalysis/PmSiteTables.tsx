import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Image, Space, Table, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined, ReloadOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  getPmSiteDirectory, getPmSiteSnags, getPmSnagAttachmentUrl,
} from '../../api'
import { useI18n } from '../../i18n'
import { CardBase } from '../../components/cards'
import CalcChainNote from '../../components/CalcChainNote'
import { ExplainIcon } from '../../components/MetricExplain'
import { exportAoaReport } from '../../utils/excelReport'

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

  // 日期或计划筛选变化后回到第一页；refreshKey 来自父页面刷新。
  useEffect(() => { setPage(1) }, [start, end, plansKey, refreshKey])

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
  }, [start, end, plansKey, page, pageSize, refreshKey, retry])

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
  const columns: ColumnsType<SnagRow> = [
    {
      title: t('pm.site.serial'), key: 'serial', width: 65,
      render: (_v, row) => row.serial,
    },
    { title: t('pm.site.name'), dataIndex: 'site_name', fixed: 'left', width: 160, render: dash },
    { title: t('pm.site.county'), dataIndex: 'county', width: 140, render: dash },
    { title: t('pm.site.id'), dataIndex: 'site_id', width: 90, render: dash },
    {
      title: explain(t('pm.site.category'), t('pm.site.categoryNote')),
      dataIndex: 'category', width: 130, render: dash,
    },
    { title: t('pm.site.auditor'), dataIndex: 'auditor', width: 150, render: dash },
    { title: t('pm.site.pmDate'), dataIndex: 'pm_date', width: 110, render: dash },
    {
      title: t('pm.site.snag'), dataIndex: 'snag_description', width: 280,
      render: (value, row) => <Space direction="vertical" size={0}>
        <span style={{ whiteSpace: 'pre-line' }}>{dash(value)}</span>
        {row.check_item && <Text type="secondary" style={{ fontSize: 11, whiteSpace: 'pre-line' }}>
          {row.check_item_id ? `${row.check_item_id} · ` : ''}{row.check_item}
        </Text>}
      </Space>,
    },
    { title: t('pm.site.action'), dataIndex: 'action_taken', width: 170, render: dash },
    {
      title: explain(t('pm.site.status'), t('pm.site.statusNote')),
      dataIndex: 'status', width: 130, render: dash,
    },
    { title: t('pm.site.spare'), dataIndex: 'spare_needed', width: 160, render: dash },
    { title: t('pm.site.planDate'), dataIndex: 'plan_date', width: 115, render: dash },
    {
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
    },
    {
      title: t('pm.site.workOrder'), key: 'workOrder', width: 190,
      render: (_v, row) => <Space direction="vertical" size={0}>
        <span>{dash(row.wo_num)}</span>
        <Text type="secondary" style={{ fontSize: 11 }}>{row.parent_wo_num || '—'}</Text>
      </Space>,
    },
    {
      title: explain(t('pm.site.assigned'), t('pm.site.assignedNote')),
      key: 'assigned', width: 190,
      render: (_v, row) => joinDash(row.processed_by.length ? row.processed_by : row.assigned_to),
    },
  ]

  const progressColumns: ColumnsType<{ county: string }> = [
    { title: t('pm.site.county'), dataIndex: 'county', fixed: 'left', width: 180 },
    { title: explain(t('pm.site.globalPlan'), t('pm.site.progressNote')), key: 'plan', width: 145, render: () => '—' },
    { title: explain(t('pm.site.globalProgress'), t('pm.site.progressNote')), key: 'progress', width: 160, render: () => '—' },
    ...WEEKS.map(week => ({
      title: `W${week}`, key: `week${week}`, width: 125,
      children: [{ title: t('pm.site.completed'), key: `completed${week}`, width: 125, render: () => '—' }],
    })),
  ]
  const progressRows = useMemo(() => counties.map(county => ({ county })), [counties])

  const exportSnags = () => {
    if (!rows.length) return
    void exportAoaReport({
      filename: `Site_PM_Snag_Tracker_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`,
      sheetName: 'Site PM Snag Tracker', title: t('pm.site.trackerTitle'),
      header: [t('pm.site.serial'), t('pm.site.name'), t('pm.site.county'), t('pm.site.id'),
        t('pm.site.category'), t('pm.site.auditor'), t('pm.site.pmDate'), t('pm.site.snag'),
        t('pm.site.action'), t('pm.site.status'), t('pm.site.spare'), t('pm.site.planDate'),
        t('pm.site.photos'), t('pm.site.workOrder'), t('pm.site.assigned')],
      rows: rows.map(row => [
        row.serial, dash(row.site_name), dash(row.county), dash(row.site_id),
        dash(row.category), dash(row.auditor), dash(row.pm_date),
        [row.snag_description || '—', row.check_item ? `[${row.check_item}]` : ''].filter(Boolean).join(' '),
        dash(row.action_taken), dash(row.status), dash(row.spare_needed), dash(row.plan_date),
        row.attachments.length, `${row.wo_num} / ${row.parent_wo_num}`,
        joinDash(row.processed_by.length ? row.processed_by : row.assigned_to),
      ]),
      numericCols: [0, 12],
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

  return <>
    <CardBase title={t('pm.site.trackerTitle')} extra={<Space wrap>
      <Text type="secondary" style={{ fontSize: 12 }}>{t('pm.site.total', { n: total })}</Text>
      <Button icon={<ReloadOutlined />} onClick={() => setRetry(value => value + 1)} loading={loading}>{t('pm.filter.refresh')}</Button>
      <Button icon={<DownloadOutlined />} onClick={exportSnags} disabled={loading || !rows.length}>{t('common.exportExcel')}</Button>
    </Space>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Alert showIcon type="warning" message={t('pm.site.snagPartial')} />
        {error && <Alert showIcon type="error" message={t('pm.site.snagLoadError')} description={error} />}
        {!!warningTexts.length && <Alert showIcon type="warning" message={warningTexts.join('; ')} />}
        <CalcChainNote title={t('pm.site.notesTitle')} sections={[
          { title: t('pm.site.trackerTitle'), lines: [
            t('pm.site.trackerNote'), t('pm.site.categoryNote'), t('pm.site.statusNote'), t('pm.site.assignedNote'),
          ] },
          { title: t('pm.site.progressTitle'), lines: [t('pm.site.progressNote')] },
        ]} />
        <div role="region" aria-label={t('pm.site.trackerTitle')} tabIndex={0} style={{ maxWidth: '100%', overflowX: 'auto' }}>
          <Table<SnagRow> rowKey="row_key" columns={columns} dataSource={rows}
            loading={loading} size="small" scroll={{ x: 2360, y: 480 }}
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
    <CardBase title={t('pm.site.progressTitle')} extra={<Space wrap>
      <Button icon={<ReloadOutlined />} onClick={() => setRetry(value => value + 1)} loading={countyLoading}>{t('pm.filter.refresh')}</Button>
      <Button icon={<DownloadOutlined />} onClick={exportProgress} disabled={countyLoading || !progressRows.length}>{t('common.exportExcel')}</Button>
    </Space>}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <Alert showIcon type="warning" message={t('pm.site.progressPending')} />
        {countyError && <Alert showIcon type="error" message={t('pm.site.countyLoadError')} description={countyError} />}
        <div role="region" aria-label={t('pm.site.progressTitle')} tabIndex={0} style={{ maxWidth: '100%', overflowX: 'auto' }}>
          <Table<{ county: string }> rowKey="county" columns={progressColumns} dataSource={progressRows}
            loading={countyLoading} size="small" scroll={{ x: 1235 }} pagination={false} />
        </div>
      </Space>
    </CardBase>
  </>
}
