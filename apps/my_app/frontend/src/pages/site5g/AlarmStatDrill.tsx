/* ============================================================================
 * site5g/AlarmStatDrill —— 「5G 站点当前告警」四张统计卡的下钻
 * ============================================================================
 * 行数与卡片数字同一套函数（model.ts 的 drillAlarms / drillSites）：
 *   当前告警 = 命中行；受影响站点 = 一行一站；严重/主要 = Critical+Major；
 *   5G 站点 = 工参站点清单。点站点名打开该站的扇区指标（沿用右栏原来的去向）。
 * ========================================================================== */
import { useEffect, useId, useMemo, useState } from 'react'
import { Alert, Empty, Input, Table, Tag } from 'antd'
import type { ColumnsType } from 'antd/es/table'

import DraggableClickModal from '../../components/DraggableClickModal'
import { useI18n } from '../../i18n'
import {
  drillAlarms, drillSites,
  type AlarmDrillKind, type AlarmDrillRow, type AlarmIndex, type Site5gSite, type SiteDrillRow,
} from './model'

const SEV_COLOR: Record<string, string> = {
  critical: 'red',
  major: 'orange',
  minor: 'gold',
  warning: 'blue',
  event: 'default',
}

function cell(v: unknown): string {
  const s = v == null ? '' : String(v).trim()
  return s || '—'
}

export default function AlarmStatDrill({
  kind, anchor, alarms, sites, truncation, onClose, onOpenSite,
}: {
  kind: AlarmDrillKind | null
  anchor: { x: number; y: number } | null
  alarms: AlarmIndex
  sites: Site5gSite[]
  /** 告警接口被 5000 条上限截断时传入，弹窗里常驻（这是算不全，不是口径解释）。 */
  truncation: { shown: number; total: number } | null
  onClose: () => void
  onOpenSite: (site: Site5gSite) => void
}) {
  const { t } = useI18n()
  const searchId = useId()
  const [query, setQuery] = useState('')

  useEffect(() => { setQuery('') }, [kind])

  const siteById = useMemo(() => new Map(sites.map(s => [s.id, s])), [sites])
  const alarmRows = useMemo(
    () => (kind === 'total' || kind === 'severe' ? drillAlarms(alarms, kind) : []),
    [alarms, kind],
  )
  const siteRows = useMemo(
    () => (kind === 'affected' || kind === 'inventory' ? drillSites(alarms, sites, kind) : []),
    [alarms, sites, kind],
  )

  const q = query.trim().toLowerCase()
  const filteredAlarms = useMemo(() => {
    if (!q) return alarmRows
    return alarmRows.filter(r => [r.site_name, r.site_id, r.alarm_title, r.severity, r.duration, r.alarm_raised_time, r.tt_id]
      .some(v => String(v ?? '').toLowerCase().includes(q)))
  }, [alarmRows, q])
  const filteredSites = useMemo(() => {
    if (!q) return siteRows
    return siteRows.filter(r => [r.site.name, r.site.id, r.alarms, r.severe, r.site.cells.length]
      .some(v => String(v).toLowerCase().includes(q)))
  }, [siteRows, q])

  const openSite = (site: Site5gSite) => {
    onClose()
    onOpenSite(site)
  }

  const siteButton = (site: Site5gSite | undefined, label: string) => {
    if (!site) return cell(label)
    return (
      <button
        type="button"
        className="wh-drill-link"
        aria-label={t('site5g.alarm.openSite', { name: site.name })}
        onClick={() => openSite(site)}
      >
        {site.name || label}
      </button>
    )
  }

  const alarmColumns: ColumnsType<AlarmDrillRow> = [
    {
      title: t('site5g.alarm.colSite'),
      key: 'site',
      render: (_, r) => siteButton(siteById.get(r.siteKey), cell(r.site_name)),
    },
    { title: t('site5g.alarm.colSiteId'), dataIndex: 'site_id', render: cell },
    { title: t('site5g.alarm.colTitle'), dataIndex: 'alarm_title', render: cell },
    {
      title: t('site5g.alarm.colSeverity'),
      dataIndex: 'severity',
      render: (v: string | null | undefined) => {
        const label = cell(v)
        const color = SEV_COLOR[String(v ?? '').trim().toLowerCase()] || 'default'
        return label === '—' ? label : <Tag color={color} style={{ marginInlineEnd: 0 }}>{label}</Tag>
      },
    },
    { title: t('site5g.alarm.colRaised'), dataIndex: 'alarm_raised_time', render: cell },
    { title: t('site5g.alarm.colDuration'), dataIndex: 'duration', render: cell },
    { title: t('site5g.alarm.colTt'), dataIndex: 'tt_id', render: cell },
  ]

  const siteColumns: ColumnsType<SiteDrillRow> = [
    {
      title: t('site5g.alarm.colSite'),
      key: 'site',
      render: (_, r) => siteButton(r.site, r.site.name),
    },
    { title: t('site5g.alarm.colSiteId'), key: 'id', render: (_, r) => cell(r.site.id) },
    { title: t('site5g.alarm.colCells'), key: 'cells', render: (_, r) => r.site.cells.length },
    { title: t('site5g.alarm.colAlarms'), dataIndex: 'alarms' },
    { title: t('site5g.alarm.colSevere'), dataIndex: 'severe' },
  ]

  const titleKey = kind === 'affected' ? 'site5g.alarm.drillSites'
    : kind === 'severe' ? 'site5g.alarm.drillSevere'
      : kind === 'inventory' ? 'site5g.alarm.drillInventory'
        : 'site5g.alarm.drillTotal'
  const fullCount = kind === 'affected' || kind === 'inventory' ? siteRows.length : alarmRows.length
  const shown = kind === 'affected' || kind === 'inventory' ? filteredSites : filteredAlarms
  const isSite = kind === 'affected' || kind === 'inventory'

  return (
    <DraggableClickModal
      open={kind != null}
      anchor={anchor}
      onClose={onClose}
      title={(
        <span>
          {t(titleKey)}{' '}
          <Tag color="cyan" style={{ borderRadius: 10 }}>{t('common.records', { n: fullCount })}</Tag>
        </span>
      )}
    >
      {truncation && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 8 }}
          message={t('site5g.alarm.truncated', { shown: truncation.shown, total: truncation.total })}
        />
      )}
      <div style={{ marginBottom: 8 }}>
        <label htmlFor={searchId} style={{ display: 'block', fontSize: 12, marginBottom: 4 }}>
          {t('site5g.alarm.search')}
        </label>
        <Input
          id={searchId}
          allowClear
          size="small"
          value={query}
          style={{ width: 'min(100%, 22rem)' }}
          onChange={e => setQuery(e.target.value)}
        />
      </div>
      {shown.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('site5g.alarm.emptyDrill')} />
      ) : isSite ? (
        <div className="wh-table-responsive">
          <Table<SiteDrillRow>
            size="small"
            dataSource={filteredSites}
            columns={siteColumns}
            rowKey={r => r.site.id}
            pagination={{ pageSize: 12, size: 'small', showTotal: (n) => t('common.itemsTotal', { n }) }}
            scroll={{ x: 'max-content' }}
          />
        </div>
      ) : (
        <div className="wh-table-responsive">
          <Table<AlarmDrillRow>
            size="small"
            dataSource={filteredAlarms}
            columns={alarmColumns}
            rowKey={(r, i) => `${r.siteKey}|${r.tt_id ?? ''}|${r.alarm_raised_time ?? ''}|${r.alarm_title ?? ''}|${i}`}
            pagination={{ pageSize: 12, size: 'small', showTotal: (n) => t('common.itemsTotal', { n }) }}
            scroll={{ x: 'max-content' }}
          />
        </div>
      )}
    </DraggableClickModal>
  )
}
