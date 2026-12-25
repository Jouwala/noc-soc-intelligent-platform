/* ============================================================================
 * site5g/SiteKpiModal —— 点 5G 站点后的扇区级指标弹窗（?page=site5g）
 * ============================================================================
 * 数据走与 `?page=site_kpi_rt` **完全同一个接口**（POST /api/site-kpi-rt/query,
 * tech=5G），结果按扇区分页、把 9 个指标全部铺开（本页不做指标勾选）。
 * 图表构造共用 `pages/siteKpiRt/chart.ts`，所以同一站在两个入口的曲线名、
 * 载波配色、tooltip 单位一致。
 *
 * 交互对齐位置页「点扇面 → 右侧抽屉」的取数体验：点开就查、显示进度、
 * 可关闭；区别只是这里用项目统一的下钻弹窗（AGENTS 三.3：弹窗走
 * components/DraggableClickModal），且默认窗口取近 2 天（站点查询按天切片，
 * 8 天窗口会明显更慢；需要长窗口时弹窗内可改 1/2/3/7/8 天）。
 * ========================================================================== */
import { useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Col, Empty, Progress, Row, Select, Space, Tag, Typography } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'

import { siteKpiRtJob, siteKpiRtQuery } from '../../api'
import ReactECharts from '../../components/ECharts'
import DraggableClickModal from '../../components/DraggableClickModal'
import { ChartCard } from '../../components/cards'
import { useI18n } from '../../i18n'
import { useTheme, WH } from '../../theme'
import {
  buildMetricOption, cellColorMap, groupBySector, metricLabelKey,
  type CellMeta, type MetricMeta,
} from '../siteKpiRt/chart'
import { severityKey, sortAlarms, type Alarm5gRow, type Site5gSite } from './model'

const { Text } = Typography

type SiteKpiResult = {
  site: { enodeb_id: string; name: string }
  tech?: string
  granularity_note?: string
  range: { start: string; end: string; days: number; gran: string }
  generated_at: string
  elapsed_ms: number
  row_count: number
  grid: string[]
  cells: CellMeta[]
  metrics: MetricMeta[]
  series: Record<string, Record<string, [string, number | null][]>>
  warnings: string[]
}

const DAY_OPTIONS = [1, 2, 3, 7, 8]

const SEV_COLOR: Record<string, string> = {
  critical: 'red', major: 'orange', minor: 'gold', warning: 'blue', event: 'default',
}

export default function SiteKpiModal({
  site, alarms, onClose,
}: {
  site: Site5gSite | null
  alarms: Alarm5gRow[]
  onClose: () => void
}) {
  const { t } = useI18n()
  const { isDark, colors } = useTheme()

  const [days, setDays] = useState(2)
  const [reload, setReload] = useState(0)
  const [status, setStatus] = useState<'idle' | 'running' | 'done' | 'error'>('idle')
  const [progress, setProgress] = useState(0)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [result, setResult] = useState<SiteKpiResult | null>(null)
  const [activeSector, setActiveSector] = useState('0')
  const timer = useRef<number | null>(null)

  useEffect(() => {
    if (timer.current) window.clearInterval(timer.current)
    timer.current = null
    if (!site) {
      setStatus('idle')
      setResult(null)
      setError('')
      return
    }
    let cancelled = false
    const stop = () => {
      if (timer.current) window.clearInterval(timer.current)
      timer.current = null
    }
    const fail = (msg: string) => {
      if (cancelled) return
      setStatus('error')
      setError(msg)
      stop()
    }
    const poll = (jobId: string) => {
      const tick = async () => {
        try {
          const r = await siteKpiRtJob(jobId)
          const d = r.data || {}
          if (cancelled) return
          setProgress(Number(d.progress) || 0)
          setMessage(String(d.message || ''))
          if (d.status === 'done') {
            setStatus('done')
            setResult(d.result || null)
            stop()
          } else if (d.status === 'error') {
            fail(String(d.message || t('siteKpiRt.failed')))
          }
        } catch (e: unknown) {
          const err = e as { response?: { data?: { detail?: string } }; message?: string }
          fail(err?.response?.data?.detail || err?.message || String(e))
        }
      }
      void tick()
      timer.current = window.setInterval(tick, 3000)
    }
    const run = async () => {
      if (!site.id) {
        fail(t('site5g.modal.noId'))
        return
      }
      setStatus('running')
      setProgress(0)
      setMessage('')
      setError('')
      setResult(null)
      try {
        const started = await siteKpiRtQuery({
          site: site.id, days, gran: 'auto', tech: '5G', force: reload > 0,
        })
        const jobId = started.data?.job_id
        if (!jobId) {
          fail(t('siteKpiRt.badResponse'))
          return
        }
        if (!cancelled) poll(String(jobId))
      } catch (e: unknown) {
        const err = e as { response?: { data?: { detail?: string } }; message?: string }
        fail(err?.response?.data?.detail || err?.message || String(e))
      }
    }
    void run()
    return () => {
      cancelled = true
      stop()
    }
  }, [site?.id, days, reload, t])

  const sectors = useMemo(() => (result ? groupBySector(result.cells) : []), [result])
  const sector = useMemo(
    () => sectors.find(s => String(s.sector) === activeSector) || sectors[0],
    [sectors, activeSector],
  )
  useEffect(() => {
    if (sectors.length) setActiveSector(String(sectors[0].sector))
  }, [sectors])

  const colorOf = useMemo(() => {
    const map = cellColorMap(sector?.cells || [], colors)
    return (cellName: string) => map.get(cellName) || colors[0]
  }, [sector, colors])

  const siteAlarms = useMemo(() => sortAlarms(alarms), [alarms])

  return (
    <DraggableClickModal
      open={!!site}
      onClose={onClose}
      placement="top"
      width="min(96vw, 84rem)"
      maxWidth="96vw"
      title={site ? `${site.name} (${site.id}) · ${t('site5g.modal.title')}` : ''}
      headerExtra={(
        <Space size={6} wrap>
          <Tag color="purple">5G</Tag>
          <Select
            size="small"
            value={days}
            onChange={setDays}
            style={{ width: 104 }}
            options={DAY_OPTIONS.map(d => ({ value: d, label: t('site5g.modal.days', { n: d }) }))}
          />
          <Button size="small" icon={<ReloadOutlined />} onClick={() => setReload(v => v + 1)}>
            {t('siteKpiRt.refresh')}
          </Button>
        </Space>
      )}
    >
      {status === 'running' && (
        <div style={{ padding: '8px 0' }}>
          <Text strong>{t('siteKpiRt.running')}</Text>
          <Progress percent={progress} status="active" style={{ marginTop: 8 }} />
          <Text type="secondary" style={{ fontSize: 12 }}>{message || t('siteKpiRt.preparing')}</Text>
        </div>
      )}

      {status === 'error' && (
        <Alert type="error" showIcon message={t('siteKpiRt.failed')} description={error} />
      )}

      {status === 'done' && result && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <Space wrap size={8}>
            <Text strong style={{ fontSize: 14 }}>{result.site.name} ({result.site.enodeb_id})</Text>
            <Tag>{t('siteKpiRt.sectorCount', { n: sectors.length })}</Tag>
            <Tag>{t('siteKpiRt.cellCount', { n: result.cells.length })}</Tag>
            <Tag color="blue">{t('siteKpiRt.rows', { n: result.row_count })}</Tag>
            <Tag color="default">{t('siteKpiRt.elapsed', { s: (result.elapsed_ms / 1000).toFixed(1) })}</Tag>
            <Text type="secondary" style={{ fontSize: 11 }}>
              {t('siteKpiRt.range', {
                start: result.range.start.replace('T', ' ').slice(0, 16),
                end: result.range.end.replace('T', ' ').slice(0, 16),
              })}
            </Text>
          </Space>

          {result.warnings.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={t('siteKpiRt.warnTitle')}
              description={(
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {result.warnings.map((w, i) => <li key={i} style={{ fontSize: 12 }}>{w}</li>)}
                </ul>
              )}
            />
          )}

          {/* 站点当前告警：这是「状态 / 异常」，常驻可见，不收起 */}
          <div style={{ border: WH.cardBorder, borderRadius: 6, padding: '8px 10px' }}>
            <Space wrap size={8}>
              <Text style={{ fontSize: 12 }} strong>{t('site5g.modal.alarms')}</Text>
              {siteAlarms.length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>{t('site5g.modal.noAlarm')}</Text>
              ) : siteAlarms.map((a, i) => (
                <Tag key={i} color={SEV_COLOR[severityKey(a.severity) || ''] || 'default'} style={{ fontSize: 11 }}>
                  {a.alarm_title || '—'}
                  {a.duration ? ` · ${a.duration}` : ''}
                  {a.tt_id && a.tt_id !== '--' ? ` · ${a.tt_id}` : ''}
                </Tag>
              ))}
            </Space>
          </div>

          <Text type="secondary" style={{ fontSize: 11 }}>{t('site5g.modal.source')}</Text>

          {sectors.length === 0 ? (
            <Empty description={t('siteKpiRt.needMetric')} />
          ) : (
            <>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {sectors.map(s => (
                  <Button
                    key={s.sector}
                    size="small"
                    type={String(s.sector) === String(sector?.sector) ? 'primary' : 'default'}
                    onClick={() => setActiveSector(String(s.sector))}
                  >
                    {t('siteKpiRt.sector')} {s.sector} · {t('siteKpiRt.cellCount', { n: s.cells.length })}
                  </Button>
                ))}
              </div>

              {sector && (
                <Row gutter={[10, 10]}>
                  {result.metrics
                    .filter(m => metricLabelKey(m.key))
                    .map((m) => (
                      <Col key={m.key} xs={24} md={12} xl={8}>
                        <ChartCard
                          title={(
                            <span style={{ fontSize: 12 }}>
                              {t(metricLabelKey(m.key))}{m.unit ? ` (${m.unit})` : ''}
                            </span>
                          )}
                          bodyStyle={{ padding: '6px 8px' }}
                        >
                          <ReactECharts
                            option={buildMetricOption(m, sector.cells, result, isDark, colorOf)}
                            style={{ height: 190 }}
                            notMerge
                            opts={{ renderer: 'canvas' }}
                          />
                        </ChartCard>
                      </Col>
                    ))}
                </Row>
              )}
            </>
          )}
        </div>
      )}
    </DraggableClickModal>
  )
}
