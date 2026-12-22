/* VMAX Top APP 流量对比：复用 CXO Summary 的 trend_91 与 APP 比例。 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Col, Empty, Row, Space, Spin, Tabs, Tag } from 'antd'
import {
  FacebookFilled,
  InstagramFilled,
  ReloadOutlined,
  TikTokFilled,
  WhatsAppOutlined,
  YoutubeFilled,
} from '@ant-design/icons'
import ReactECharts from '../components/ECharts'
import CalcChainNote from '../components/CalcChainNote'
import { CardBase } from '../components/cards'
import api from '../api'
import { useI18n } from '../i18n'
import { axisLabel, axisLine, darkTooltip, useTheme } from '../theme'
import { formatSharePercent, TOP_APPS_BY_SHARE, TOP_APP_SHARE_TOTAL_PERCENT } from './vmaxTopAppShare'

type TrendSeries = { name?: string; data?: unknown[] }
type SummaryResponse = {
  source?: string
  updated_at?: string | null
  summary?: { trends?: Record<string, { xData?: unknown[]; option?: { xAxis?: { data?: unknown[] }; series?: TrendSeries[] } }> }
}
// @ant-design/icons 未提供这两个品牌图标，路径取自 simple-icons@16.41.0（CC0-1.0）。
const NETFLIX_PATH = 'm5.398 0 8.348 23.602c2.346.059 4.856.398 4.856.398L10.113 0H5.398zm8.489 0v9.172l4.715 13.33V0h-4.715zM5.398 1.5V24c1.873-.225 2.81-.312 4.715-.398V14.83L5.398 1.5z'
const GOOGLE_PLAY_PATH = 'M22.018 13.298l-3.919 2.218-3.515-3.493 3.543-3.521 3.891 2.202a1.49 1.49 0 0 1 0 2.594zM1.337.924a1.486 1.486 0 0 0-.112.568v21.017c0 .217.045.419.124.6l11.155-11.087L1.337.924zm12.207 10.065l3.258-3.238L3.45.195a1.466 1.466 0 0 0-.946-.179l11.04 10.973zm0 2.067l-11 10.933c.298.036.612-.016.906-.183l13.324-7.54-3.23-3.21z'

function appBrandIcon(name: string) {
  const iconStyle = { 'aria-hidden': true, style: { fontSize: 16 } } as const
  if (name === 'Facebook' || name === 'Facebook Social') {
    return <FacebookFilled {...iconStyle} style={{ ...iconStyle.style, color: 'var(--wh-blue)' }} />
  }
  if (name === 'TikTok') {
    return <TikTokFilled {...iconStyle} style={{ ...iconStyle.style, color: 'var(--wh-text)' }} />
  }
  if (name === 'YouTube' || name === 'YouTube Social') {
    return <YoutubeFilled {...iconStyle} style={{ ...iconStyle.style, color: 'var(--wh-danger)' }} />
  }
  if (name === 'WhatsApp') {
    return <WhatsAppOutlined {...iconStyle} style={{ ...iconStyle.style, color: 'var(--wh-ok)' }} />
  }
  if (name === 'Instagram') {
    return <InstagramFilled {...iconStyle} style={{ ...iconStyle.style, color: 'var(--wh-indigo)' }} />
  }
  if (name === 'Netflix') {
    return (
      <svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="currentColor" style={{ display: 'block', flex: 'none', color: 'var(--wh-danger)' }}>
        <path d={NETFLIX_PATH} />
      </svg>
    )
  }
  if (name === 'Google Play') {
    return (
      <svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="currentColor" style={{ display: 'block', flex: 'none', color: 'var(--wh-ok)' }}>
        <path d={GOOGLE_PLAY_PATH} />
      </svg>
    )
  }
  return null
}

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
  const [activeCategory, setActiveCategory] = useState<'video' | 'social'>('video')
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
    return TOP_APPS_BY_SHARE.map((app) => ({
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

      <CalcChainNote
        title={t('vmaxTopApp.shareNote.title', { total: TOP_APP_SHARE_TOTAL_PERCENT })}
        sections={[{
          lines: [
            t('vmaxTopApp.shareNote.detail', { total: TOP_APP_SHARE_TOTAL_PERCENT }),
            t('vmaxTopApp.shareNote.notTotal'),
          ],
        }]}
      />
      {error && <Alert type="error" showIcon message={t('vmaxTopApp.loadFailed')} description={error} style={{ marginBottom: 12 }} />}
      {loading && !loaded.current ? (
        <div style={{ textAlign: 'center', padding: 60 }}><Spin size="large" /></div>
      ) : !hasData ? (
        <Empty description={t('vmaxTopApp.empty')} />
      ) : (
        <Tabs
          activeKey={activeCategory}
          onChange={(key) => setActiveCategory(key as 'video' | 'social')}
          tabBarExtraContent={{ left: <Tag color="blue">{t('vmaxTopApp.top')}</Tag> }}
          items={[
            { key: 'video', label: t('vmaxTopApp.tab.video', { count: options.filter((app) => app.category === 'video').length }) },
            { key: 'social', label: t('vmaxTopApp.tab.social', { count: options.filter((app) => app.category === 'social').length }) },
          ].map((tab) => ({
            ...tab,
            children: (
              <Row gutter={[12, 12]}>
                {options.filter((app) => app.category === tab.key).map((app) => (
                  <Col key={app.name} xs={24} md={12} xl={8}>
                    <CardBase
                      size="small"
                      title={(
                        <Space size={8}>
                          {appBrandIcon(app.name)}
                          <span>{t('vmaxTopApp.traffic', { app: app.name })}</span>
                        </Space>
                      )}
                      extra={<Tag>{t('vmaxTopApp.share', { percent: formatSharePercent(app.share) })}</Tag>}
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
            ),
          }))}
        />
      )}
    </div>
  )
}
