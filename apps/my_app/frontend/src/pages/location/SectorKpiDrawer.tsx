/* ============================================================================
 * location/SectorKpiDrawer —— 点扇面后的右侧 PRB 抽屉
 * ============================================================================
 * 形态对齐位置页的 MwLinkDrawer / ?page=mwRealTime 的右边抽屉：
 * 从右侧滑出，点遮罩或 Esc 关闭。
 *
 * 默认只画 PRB（下行 + 上行）。用户数、流量、吞吐不在这里铺开。
 * 标题下有一条链接，在新标签页打开完整的 ?page=site_kpi_rt，并带上站名，
 * 完整页会自动开始查询。
 *
 * 取数复用站点 KPI 实时接口（不落库）。点开就查，进度条停在抽屉里。
 * ========================================================================== */
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Drawer, Empty, Progress, Spin, Tag, Typography } from 'antd'

import { siteKpiRtJob, siteKpiRtQuery, siteKpiRtSites } from '../../api'
import { useI18n } from '../../i18n'
import { axisLabel, axisLine, darkTooltip, useTheme } from '../../theme'
import { ChartCard } from '../../components/cards'
import { siteKpiPageUrl, type SectorTarget } from '../siteKpiJump'
import { cellColorMap } from '../siteKpiRt/chart'

const ReactECharts = lazy(() => import('../../components/ECharts'))
const { Text } = Typography

const PRB_KEYS = ['dl_prb', 'ul_prb'] as const

type CellMeta = {
  cell_name: string
  sector: number
  carrier_label: string
  carrier_mhz?: number | null
}
type MetricMeta = { key: string; unit: string }
type KpiResult = {
  site: { name: string; enodeb_id: string }
  tech?: string
  grid: string[]
  cells: CellMeta[]
  metrics: MetricMeta[]
  series: Record<string, Record<string, [string, number | null][]>>
  warnings: string[]
}

function prbLabelKey(key: string): string {
  if (key === 'dl_prb') return 'siteKpiRt.m.dlPrb'
  if (key === 'ul_prb') return 'siteKpiRt.m.ulPrb'
  return ''
}

function chartOption(
  metric: MetricMeta,
  cells: CellMeta[],
  result: KpiResult,
  isDark: boolean,
  colorOf: (label: string) => string,
) {
  const cats = result.grid.map((g) => g.slice(5, 16))
  const series = cells.map((c) => {
    const raw = result.series[c.cell_name]?.[metric.key] || []
    const lookup = new Map(raw.map((p) => [p[0], p[1]]))
    return {
      name: `${c.cell_name}${c.carrier_mhz != null ? ` · ${c.carrier_label}` : ''}`,
      type: 'line' as const,
      showSymbol: false,
      connectNulls: true,
      sampling: cats.length > 240 ? ('lttb' as const) : undefined,
      lineStyle: { width: 1.6, color: colorOf(c.cell_name) },
      itemStyle: { color: colorOf(c.cell_name) },
      data: result.grid.map((g) => {
        const v = lookup.get(g)
        return v === undefined ? null : v
      }),
    }
  })
  return {
    backgroundColor: 'transparent',
    tooltip: {
      ...darkTooltip(isDark),
      trigger: 'axis' as const,
      valueFormatter: (v: unknown) =>
        v == null || v === '' ? '—' : `${Number(v).toFixed(2)}${metric.unit ? ` ${metric.unit}` : ''}`,
    },
    legend: { top: 0, type: 'scroll' as const, textStyle: { ...axisLabel(isDark), fontSize: 10 } },
    grid: { left: 8, right: 12, top: 28, bottom: 4, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: cats,
      boundaryGap: false,
      axisLabel: { ...axisLabel(isDark), hideOverlap: true, fontSize: 10 },
      axisLine: axisLine(isDark),
    },
    yAxis: {
      type: 'value' as const,
      scale: true,
      splitLine: { show: false },
      axisLabel: { ...axisLabel(isDark), fontSize: 10 },
    },
    series,
  }
}

export default function SectorKpiDrawer({
  target, onClose,
}: {
  target: SectorTarget | null
  onClose: () => void
}) {
  const { t } = useI18n()
  const { isDark, colors } = useTheme()
  const [status, setStatus] = useState<'idle' | 'running' | 'done' | 'error'>('idle')
  const [progress, setProgress] = useState(0)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [result, setResult] = useState<KpiResult | null>(null)
  const timer = useRef<number | null>(null)

  useEffect(() => {
    if (timer.current) window.clearInterval(timer.current)
    timer.current = null
    if (!target) {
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
      setStatus('running')
      setProgress(0)
      setMessage('')
      setError('')
      setResult(null)
      try {
        const q = target.name.trim() || target.id.trim()
        const found = await siteKpiRtSites({ q, limit: 30, tech: target.tech })
        const list: { enodeb_id: string; name: string }[] = found.data?.sites || []
        const pick = list.find((s) => String(s.enodeb_id) === target.id.trim())
          || list.find((s) => (s.name || '').trim().toLowerCase() === target.name.trim().toLowerCase())
          || (list.length === 1 ? list[0] : undefined)
        if (!pick) {
          fail(t('siteKpiRt.notFound', { kw: q }))
          return
        }
        const started = await siteKpiRtQuery({
          site: String(pick.enodeb_id), days: 8, gran: 'auto', tech: target.tech,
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
  }, [target, t])

  const cells = useMemo(() => {
    if (!result) return []
    if (target?.sector == null) return result.cells
    const same = result.cells.filter((c) => Number(c.sector) === target.sector)
    return same.length ? same : result.cells
  }, [result, target])

  const prb = useMemo(
    () => (result?.metrics || []).filter((m) => (PRB_KEYS as readonly string[]).includes(m.key)),
    [result],
  )

  const colorOf = useMemo(() => {
    const map = cellColorMap(cells, colors)
    return (cellName: string) => map.get(cellName) || colors[0]
  }, [cells, colors])

  const href = target ? siteKpiPageUrl({ name: target.name, id: target.id, tech: target.tech }) : ''
  const titleName = result?.site.name || target?.name || target?.id || ''

  return (
    <Drawer
      open={!!target}
      onClose={onClose}
      placement="right"
      width="min(95vw, 46rem)"
      destroyOnHidden
      title={titleName ? `${titleName} · PRB` : 'PRB'}
    >
      {!target ? null : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Tag color={target.tech === '5G' ? 'purple' : 'blue'}>{target.tech}</Tag>
            {target.sector != null && <Tag>{t('siteKpiRt.sector')} {target.sector}</Tag>}
            <a href={href} target="_blank" rel="noopener noreferrer">
              {t('loc.sectorKpi.openFull')}
            </a>
          </div>
          <Text type="secondary" style={{ fontSize: 12 }}>{t('loc.sectorKpi.prbNote')}</Text>

          {status === 'running' && (
            <div>
              <Text strong>{t('siteKpiRt.running')}</Text>
              <Progress percent={progress} status="active" style={{ marginTop: 8 }} />
              <Text type="secondary" style={{ fontSize: 12 }}>{message || t('siteKpiRt.preparing')}</Text>
            </div>
          )}
          {status === 'error' && (
            <Alert type="error" showIcon message={t('siteKpiRt.failed')} description={error} />
          )}
          {status === 'done' && result && !prb.length && (
            <Empty description={t('loc.sectorKpi.noPrb')} />
          )}
          {result && prb.map((m) => (
            <ChartCard
              key={m.key}
              title={(
                <span style={{ fontSize: 12 }}>
                  {t(prbLabelKey(m.key))}{m.unit ? ` (${m.unit})` : ''}
                </span>
              )}
            >
              <Suspense fallback={<div style={{ textAlign: 'center', padding: 24 }}><Spin /></div>}>
                <ReactECharts
                  option={chartOption(m, cells, result, isDark, colorOf)}
                  style={{ height: 240 }}
                  notMerge
                  opts={{ renderer: 'canvas' }}
                />
              </Suspense>
            </ChartCard>
          ))}
          {!!result?.warnings?.length && (
            <Alert
              type="warning"
              showIcon
              message={t('siteKpiRt.warnTitle')}
              description={result.warnings.join(' ')}
            />
          )}
        </div>
      )}
    </Drawer>
  )
}
