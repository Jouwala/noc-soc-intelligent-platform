/* VMAX Top APP 流量对比：复用 CXO Summary 的 trend_91 与 APP 比例。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Col, Empty, Row, Space, Spin, Tag } from 'antd'
import { FacebookFilled, ReloadOutlined } from '@ant-design/icons'
import ReactECharts from '../components/ECharts'
import { CardBase } from '../components/cards'
import api from '../api'
import { useI18n } from '../i18n'
import { axisLabel, axisLine, darkTooltip, useTheme } from '../theme'

type TrendSeries = { name?: string; data?: unknown[] }
type SummaryResponse = {
  source?: string
  updated_at?: string | null
  summary?: { trends?: Record<string, { xData?: unknown[]; option?: { xAxis?: { data?: unknown[] }; series?: TrendSeries[] } }> }
}
type AppSpec = { name: string; share: number }

// 与 public/vmax_cxo_dashboard.html 的 #topApps data-share 保持一致。
const TOP_APPS: AppSpec[] = [
  { name: 'Facebook', share: 0.7085 },
  { name: 'TikTok', share: 0.0968 },
  { name: 'YouTube', share: 0.0528 },
  { name: 'WhatsApp', share: 0.0342 },
  { name: 'Instagram', share: 0.1382 },
  { name: 'Netflix', share: 0.035 },
  { name: 'Google Play', share: 0.018 },
  { name: 'Facebook Social', share: 0.042 },
  { name: 'YouTube Social', share: 0.025 },
]
const DAY_NAMES: Record<string, string> = {
  'day-0': 'D0', 'day-1': 'D1', 'day-7': 'D7', D0: 'D0', D1: 'D1', D7: 'D7',
}
const DAY_COLORS_DARK = ['#08bd83', '#2b8cff', '#00d9ff']
const DAY_COLORS_LIGHT = ['#0e9f6e', '#2563eb', '#0e7490']

function toNumber(value: unknown): number | null {
  if (value == null || value === '' || value === '-') return null
  const result = Number(value)
  return Number.isFinite(result) ? result : null
}

function latestValue(values: (number | null)[], share: number): string {
  const value = [...values].reverse().find((item) => item != null)
  return value == null ? '—' : `${(value * share).toFixed(2)} GB`
}

function readTrend(payload: SummaryResponse | null) {
  const trend = payload?.summary?.trends?.['91']
  const option = trend?.option
  const xAxis = Array.isArray(option?.xAxis) ? option?.xAxis[0] : option?.xAxis
  const x = (xAxis?.data ?? trend?.xData ?? []).map((v: unknown) => String(v ?? ''))
  const series = (option?.series ?? []).map((item) => ({
    name: DAY_NAMES[item.name ?? ''] ?? item.name ?? '',
    data: (item.data ?? []).map(toNumber),
  }))
  return { x, series }
}

export default function VmaxTopApp() {
  const { t } = useI18n()
  const { isDark } = useTheme()
  const [payload, setPayload] = useState<SummaryResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const requestId = useRef(0)
  const loaded = useRef(false)

  const load = useCallback(async (silent = false) => {
    const id = ++requestId.current
    if (!silent) { setLoading(true); setError('') }
    try {
      const response = await api.get<SummaryResponse>('/vmax-cxo-dashboard/summary')
      if (id !== requestId.current) return
      setPayload(response.data)
      loaded.current = true
      setError('')
    } catch (cause: unknown) {
      if (id !== requestId.current) return
      setError(cause instanceof Error ? cause.message : String(cause))
    } finally {
      if (id === requestId.current) setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const refresh = () => { void load(true) }
    document.addEventListener('myapp-refresh', refresh)
    return () => document.removeEventListener('myapp-refresh', refresh)
  }, [load])

  const trend = useMemo(() => readTrend(payload), [payload])
  const options = useMemo(() => {
    const colors = isDark ? DAY_COLORS_DARK : DAY_COLORS_LIGHT
    return TOP_APPS.map((app) => ({
      ...app,
      option: {
        animation: false,
        color: colors,
        tooltip: { ...darkTooltip(isDark), trigger: 'axis', valueFormatter: (v: unknown) => {
          const n = toNumber(v)
          return n == null ? '—' : `${n.toFixed(2)} GB`
        } },
        legend: { top: 2, data: trend.series.map((s) => s.name), textStyle: { color: isDark ? '#aebbd4' : '#3f5468', fontSize: 11 } },
        grid: { left: 48, right: 18, top: 36, bottom: 28 },
        xAxis: { type: 'category', data: trend.x, axisLabel: { ...axisLabel(isDark), interval: 7 }, axisLine: axisLine(isDark) },
        yAxis: { type: 'value', name: 'GB', nameTextStyle: { color: isDark ? '#aebbd4' : '#3f5468' }, axisLabel: axisLabel(isDark), splitLine: { show: false } },
        series: trend.series.map((series, index) => ({
          name: series.name,
          type: 'line' as const,
          smooth: true,
          showSymbol: false,
          connectNulls: false,
          data: series.data.map((value) => value == null ? null : Number((value * app.share).toFixed(2))),
          lineStyle: { width: index === 0 ? 2 : 1.5, type: index === 1 ? 'dashed' : index === 2 ? 'dotted' : 'solid' },
          areaStyle: index === 0 ? { opacity: 0.16 } : undefined,
        })),
      },
    }))
  }, [trend, isDark])

  const hasData = trend.x.length > 0 && trend.series.some((series) => series.data.some((value) => value != null))

  return (
    <div style={{ padding: 4 }}>
      <CardBase size="small" style={{ marginBottom: 12 }} bodyStyle={{ padding: '8px 12px' }}>
        <Row align="middle" justify="space-between" gutter={[12, 8]}>
          <Col>
            <Space wrap>
              <Tag color="blue">{t('vmaxTopApp.top')}</Tag>
              {['D0', 'D1', 'D7'].map((day, index) => (
                <Tag key={day} color={['green', 'blue', 'cyan'][index]}>{day}</Tag>
              ))}
              {payload?.updated_at && <Tag>{t('vmaxTopApp.updated', { time: payload.updated_at })}</Tag>}
            </Space>
          </Col>
          <Col>
            <Button icon={<ReloadOutlined />} onClick={() => void load()} loading={loading} size="small">
              {t('vmaxTopApp.refresh')}
            </Button>
          </Col>
        </Row>
      </CardBase>

      {error && <Alert type="error" showIcon message={t('vmaxTopApp.loadFailed')} description={error} style={{ marginBottom: 12 }} />}
      {loading && !loaded.current ? (
        <div style={{ textAlign: 'center', padding: 60 }}><Spin size="large" /></div>
      ) : !hasData ? (
        <Empty description={t('vmaxTopApp.empty')} />
      ) : (
        <Row gutter={[12, 12]}>
          {options.map((app) => (
            <Col key={app.name} xs={24} md={12} xl={8}>
              <CardBase
                size="small"
                title={(
                  <Space size={8}>
                    {app.name === 'Facebook' && (
                      <FacebookFilled aria-hidden="true" style={{ color: 'var(--wh-blue)' }} />
                    )}
                    <span>{t('vmaxTopApp.traffic', { app: app.name })}</span>
                  </Space>
                )}
                extra={<Tag>{t('vmaxTopApp.share', { percent: (app.share * 100).toFixed(2) })}</Tag>}
                style={{ height: 340 }}
                bodyStyle={{ height: 288, padding: 8 }}
              >
                <div
                  role="img"
                  aria-label={t('vmaxTopApp.chartDescription', {
                    app: app.name,
                    d0: latestValue(trend.series.find((series) => series.name === 'D0')?.data ?? [], app.share),
                    d1: latestValue(trend.series.find((series) => series.name === 'D1')?.data ?? [], app.share),
                    d7: latestValue(trend.series.find((series) => series.name === 'D7')?.data ?? [], app.share),
                  })}
                  style={{ width: '100%', height: '100%' }}
                >
                  <ReactECharts option={app.option} notMerge style={{ width: '100%', height: '100%' }} opts={{ renderer: 'canvas' }} />
                </div>
              </CardBase>
            </Col>
          ))}
        </Row>
      )}
    </div>
  )
}
