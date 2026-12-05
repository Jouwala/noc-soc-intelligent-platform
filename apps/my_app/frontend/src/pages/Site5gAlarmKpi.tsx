/* ============================================================================
 * Site5gAlarmKpi —— 5G 站点告警与指标（?page=site5g，2026-12-05 新增）
 * ============================================================================
 * 用户要求（2026-12-05）：
 *   · 左地图、右指标；默认显示全部 5G 站点（工参里的 5G CELLS）；
 *   · 指标用项目里「按站点查询的指标」，默认 ALL（全部 9 项）；
 *   · 点站点后弹窗看该站点的扇区级指标（参考位置页地图点击）。
 *
 * 实现要点：
 *   · 地图 / 扇面 / 点击仲裁全部复用位置页那套（见 site5g/Site5gMap.tsx），
 *     不再写第二套 5G 图层；点扇面与点站点圆点都会打开 SiteKpiModal。
 *   · 右栏两张数据来源不同的图：
 *       - 告警 = `realtime_alarm` 里落到 5G 工参站点上的当前告警（按站聚合）；
 *       - 指标 = `ran_kpi_15mins` 的 5G 页签（Object Group = all，即全部站点汇总），
 *         与 ?page=ran_kpi_15mins 同一份数据；指标 id 与站点查询的 5G 指标一致。
 *   · 站点弹窗走 `POST /api/site-kpi-rt/query`（tech=5G），和 ?page=site_kpi_rt
 *     同一个接口、同一套扇区/载波映射，图表构造共用 siteKpiRt/chart.ts。
 *   · 本页不新增后端路由，因此不需要重启 7038；改完只重建前端。
 * ========================================================================== */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Select, Space, Tag, Typography } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'

import api, { getRanKpi15minsOverview } from '../api'
import { CardBase } from '../components/cards'
import CalcChainNote from '../components/CalcChainNote'
import { useI18n } from '../i18n'
import { pageWrap, useIsMobile } from '../theme'
import { useNrCells } from './location/useLteCells'
import type { Overview15 } from './ranKpi15m/helpers'
import { setSectorClickHandler } from './siteKpiJump'
import Site5gMap from './site5g/Site5gMap'
import NetworkKpiPanel from './site5g/NetworkKpiPanel'
import SiteKpiModal from './site5g/SiteKpiModal'
import { groupSites, indexAlarms, normKey, type Alarm5gRow, type Site5gSite } from './site5g/model'

const { Text, Title } = Typography

export default function Site5gAlarmKpi() {
  const { t } = useI18n()
  const isMobile = useIsMobile()

  /* 工参 5G 小区：与位置页右上「工参 → 5G 小区」同一数据源、同一套画法。 */
  const cells = useNrCells(true)
  const sites = useMemo(() => groupSites(cells.data?.index.cells || []), [cells.data])
  const siteCount = sites.length
  const cellCount = cells.data?.index.cells.length || 0
  const snapshot = (cells.data?.snapshotDate || '').slice(0, 10)

  /* 右侧：实时告警 + 全网 5G KPI */
  const [alarmRows, setAlarmRows] = useState<Alarm5gRow[]>([])
  const [alarmTotal, setAlarmTotal] = useState(0)
  const [alarmError, setAlarmError] = useState('')
  const [overview, setOverview] = useState<Overview15 | null>(null)
  const [kpiError, setKpiError] = useState('')
  const [kpiLoading, setKpiLoading] = useState(true)
  const [loading, setLoading] = useState(false)
  const seq = useRef(0)

  const load = useCallback(async (opts?: { silent?: boolean; force?: boolean }) => {
    const my = ++seq.current
    if (!opts?.silent) setLoading(true)
    const [a, k] = await Promise.allSettled([
      api.get('/alarm-dashboard/realtime-drilldown', { params: { dimension: 'all', limit: 5000 } }),
      getRanKpi15minsOverview({ tech: '5G', force: !!opts?.force }),
    ])
    if (my !== seq.current) return
    if (a.status === 'fulfilled') {
      const body = (a.value.data || {}) as { data?: Alarm5gRow[]; total?: number }
      setAlarmRows(Array.isArray(body.data) ? body.data : [])
      setAlarmTotal(Number(body.total) || 0)
      setAlarmError('')
    } else {
      const err = a.reason as { response?: { data?: { detail?: string } }; message?: string }
      setAlarmError(err?.response?.data?.detail || err?.message || String(a.reason))
    }
    if (k.status === 'fulfilled') {
      setOverview(k.value.data as Overview15)
      setKpiError('')
    } else {
      const err = k.reason as { response?: { data?: { detail?: string } }; message?: string }
      setKpiError(err?.response?.data?.detail || err?.message || String(k.reason))
    }
    setKpiLoading(false)
    setLoading(false)
  }, [])

  useEffect(() => { void load() }, [load])

  /* 原地自动刷新：整页重挂载会重建 Leaflet 地图并把视野打回国界，
     与 location / person 同因，登记在 App.tsx 的 AR_INPLACE_REFRESH_PAGES。 */
  useEffect(() => {
    const onRefresh = () => void load({ silent: true })
    document.addEventListener('myapp-refresh', onRefresh)
    return () => document.removeEventListener('myapp-refresh', onRefresh)
  }, [load])

  const alarms = useMemo(() => indexAlarms(alarmRows, sites), [alarmRows, sites])

  /* 点扇面（LteCellLayer 的 claimSectorClick）→ 按 gNB ID / 站名找回站点 → 开弹窗。 */
  const [selected, setSelected] = useState<Site5gSite | null>(null)
  useEffect(() => {
    setSectorClickHandler((target) => {
      const found = sites.find(s => s.id === target.id)
        || sites.find(s => normKey(s.name) === normKey(target.name))
      setSelected(found || { id: target.id, name: target.name || target.id, lat: 0, lon: 0, cells: [] })
    })
    return () => setSectorClickHandler(null)
  }, [sites])

  const truncated = alarmTotal > alarmRows.length

  return (
    <div style={{
      ...pageWrap,
      height: 'var(--wh-page-min-height)',
      minHeight: 0,
      display: 'flex',
      flexDirection: 'column',
      gap: 'var(--wh-space-sm)',
      overflow: 'hidden',
    }}>
      {/* 页头：标题 + 数据新鲜度 + 站点跳转 + 刷新 */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
        <div style={{ minWidth: 0 }}>
          {/* 标题 + 口径说明问号：口径说明不再单独占一行（2026-12-05 如意要求），
              改成标题右侧一个问号，点开在气泡里读；载体仍是 CalcChainNote（AGENTS 三.3b）。 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 2 }}>
            <Title level={4} style={{ margin: 0, fontSize: '1.0625rem' }}>{t('site5g.title')}</Title>
            <CalcChainNote
              trigger="icon"
              placement="bottomLeft"
              style={{ display: 'inline-flex' }}
              title={t('site5g.note.title')}
              sections={[
                { title: t('site5g.note.sec.sites'), lines: [t('site5g.note.sites')] },
                { title: t('site5g.note.sec.alarm'), lines: [t('site5g.note.alarm')] },
                { title: t('site5g.note.sec.kpi'), lines: [t('site5g.note.kpi'), t('site5g.note.kpiUnits')] },
                { title: t('site5g.note.sec.site'), lines: [t('site5g.note.site')] },
              ]}
            />
          </div>
          <Space size={6} wrap style={{ marginTop: 4 }}>
            <Tag color="purple">5G</Tag>
            <Tag>{t('site5g.meta.sites', { n: siteCount })}</Tag>
            <Tag>{t('site5g.meta.cells', { n: cellCount })}</Tag>
            {snapshot && <Tag color="default">{t('site5g.meta.snapshot', { d: snapshot })}</Tag>}
            {overview?.meta?.latest && (
              <Text type="secondary" style={{ fontSize: 11 }}>{t('site5g.kpi.latest', { t: overview.meta.latest })}</Text>
            )}
          </Space>
        </div>
        <Space size={6} wrap>
          <Select
            showSearch
            allowClear
            size="small"
            style={{ width: isMobile ? 190 : 240 }}
            placeholder={t('site5g.pickSite')}
            optionFilterProp="label"
            disabled={!sites.length}
            onChange={(v) => setSelected(sites.find(s => s.id === v) || null)}
            options={sites.map(s => ({ value: s.id, label: `${s.name} (${s.id})` }))}
          />
          <Button size="small" icon={<ReloadOutlined />} loading={loading} onClick={() => void load({ force: true })}>
            {t('site5g.refresh')}
          </Button>
        </Space>
      </div>

      {/* 告警取数失败属于「异常」而非「解释」，必须常驻可见（AGENTS 三.3b 的唯一例外） */}
      {alarmError && (
        <Alert type="error" showIcon message={t('site5g.alarm.failed')} description={alarmError} />
      )}

      {truncated && (
        <Alert
          type="warning"
          showIcon
          message={t('site5g.alarm.truncated', { shown: alarmRows.length, total: alarmTotal })}
        />
      )}

      <div style={{
        display: 'flex',
        flexDirection: isMobile ? 'column' : 'row',
        gap: 'var(--wh-space-sm)',
        flex: '1 1 auto',
        minHeight: 0,
      }}>
        <CardBase
          as="div"
          title={t('site5g.map.title')}
          style={{
            flex: isMobile ? '0 0 360px' : '1 1 58%',
            minWidth: 0,
            minHeight: 0,
            display: 'flex',
            flexDirection: 'column',
          }}
        >
          <div style={{ flex: '1 1 auto', minHeight: isMobile ? 300 : 0, position: 'relative' }}>
            <Site5gMap state={cells} sites={sites} alarms={alarms} onSelect={setSelected} />
          </div>
        </CardBase>

        <div style={{
          flex: isMobile ? '1 1 auto' : '1 1 42%',
          minWidth: 0,
          minHeight: 0,
          overflow: 'auto',
          paddingRight: 2,
        }}>
          <NetworkKpiPanel
            overview={overview}
            overviewError={kpiError}
            overviewLoading={kpiLoading}
            alarms={alarms}
            sites={sites}
            onOpenSite={setSelected}
            alarmTruncation={truncated ? { shown: alarmRows.length, total: alarmTotal } : null}
          />
        </div>
      </div>

      <SiteKpiModal
        site={selected}
        alarms={selected ? (alarms.bySite.get(selected.id) || []) : []}
        onClose={() => setSelected(null)}
      />
    </div>
  )
}
