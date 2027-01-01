/* ============================================================================
 * International Traffic by Trunk（?page=international_traffic_by_trunk）
 * ----------------------------------------------------------------------------
 * 数据源：本机 PG 的 cn_kpi."International_Traffic"（外部脚本
 *   D:\01_RPA\Task\PS_CS_CORE_Scripts\international_traffic_hourly.py 入库）。
 * 页面结构：日期区间选择 + MO / 指标过滤器 + 两个页签：
 *   - by MO：7 张面积图，每张图 = 一个指标，每个 MO Location 一条线；
 *   - by KPI：每个 MO Location 一张面积图，每条线 = 一个指标。
 * 约定：卡片走 components/cards，ECharts 用实值配色，口径说明默认收起（CalcChainNote）。
 * ========================================================================== */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Col, DatePicker, Empty, Row, Select, Space, Spin, Tabs, Tag, Typography } from 'antd'
import { InfoCircleOutlined, ReloadOutlined } from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import ReactECharts from '../components/ECharts'
import { ChartCard, CardBase } from '../components/cards'
import CalcChainNote from '../components/CalcChainNote'
import { ExplainLabel, ExplainPopover } from '../components/MetricExplain'
import { getInternationalTrafficByTrunk } from '../api'
import { useI18n } from '../i18n'
import { axisLabel, axisLine, darkTooltip, useTheme } from '../theme'

const { Text } = Typography
const { RangePicker } = DatePicker

interface TrafficMeta {
  source: string
  start: string
  end: string
  latest: string
  row_count: number
  mo_count: number
  days: number
  metrics: string[]
  truncated: boolean
}
interface TrafficResp {
  meta: TrafficMeta
  rows: (string | number | null)[][]
}

// 每个 MO Location 的线色（实值：canvas 解析不了 CSS 变量；深浅各一套）
const SERIES_COLORS_DARK = [
  '#08bd83', '#2b8cff', '#00d9ff', '#f6cf00', '#ff5c6c', '#9254de', '#fa8c16',
  '#13c2c2', '#eb2f96', '#a0d911', '#597ef7', '#ffc53d', '#73d13d', '#ff7a45',
  '#36cfc9', '#f759ab', '#b37feb', '#ffec3d', '#69b1ff', '#95de64', '#d3adf7',
  '#ffa39e', '#87e8de', '#ffd591', '#b7eb8f', '#adc6ff',
]
const SERIES_COLORS_LIGHT = [
  '#0e9f6e', '#2563eb', '#0e7490', '#d97706', '#dc2626', '#7c3aed', '#ea580c',
  '#0891b2', '#db2777', '#65a30d', '#4f46e5', '#b45309', '#16a34a', '#c2410c',
  '#0d9488', '#be185d', '#7e22ce', '#a16207', '#1d4ed8', '#15803d', '#6d28d9',
  '#b91c1c', '#0f766e', '#92400e', '#3f6212', '#3730a3',
]

function shortTime(t: string): string {
  // "2026-12-31 14:00:00" -> "12-31 14:00"
  return t.length >= 16 ? t.slice(5, 16) : t
}

/** 在首末有数据时刻之间补齐连续小时：整小时全网无数据时仍保留空白刻。 */
function buildHourlyCats(resp: TrafficResp): string[] {
  const times = resp.rows.map(r => String(r[0])).filter(Boolean).sort()
  if (!times.length) return []
  const parse = (s: string) => Date.UTC(
    Number(s.slice(0, 4)), Number(s.slice(5, 7)) - 1, Number(s.slice(8, 10)),
    Number(s.slice(11, 13)), Number(s.slice(14, 16)), Number(s.slice(17, 19)),
  )
  const start = parse(times[0])
  const end = parse(times[times.length - 1])
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) {
    return [...new Set(times)]
  }
  const cats: string[] = []
  for (let t = start; t <= end; t += 3600_000) {
    cats.push(new Date(t).toISOString().slice(0, 19).replace('T', ' '))
  }
  return cats
}

function buildOption(resp: TrafficResp, metricIdx: number, isDark: boolean, t: (k: string) => string,
  selectedMos: Set<string> | null = null) {
  const cats = buildHourlyCats(resp)
  const allNames: string[] = []
  const nameSeen = new Set<string>()
  for (const r of resp.rows) {
    const mo = String(r[1] ?? '')
    if (mo && !nameSeen.has(mo)) { nameSeen.add(mo); allNames.push(mo) }
  }
  allNames.sort()
  const names = allNames.filter(mo => !selectedMos || selectedMos.has(mo))
  const lookup = new Map<string, (number | null)[]>()
  for (const mo of names) lookup.set(mo, new Array(cats.length).fill(null))
  const catIdx = new Map<string, number>()
  cats.forEach((c, i) => catIdx.set(c, i))
  for (const r of resp.rows) {
    const i = catIdx.get(String(r[0]))
    const mo = String(r[1] ?? '')
    const arr = lookup.get(mo)
    if (i === undefined || !arr) continue
    const v = r[2 + metricIdx]
    arr[i] = v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? null : Number(v)
  }
  const palette = isDark ? SERIES_COLORS_DARK : SERIES_COLORS_LIGHT
  const dense = cats.length > 240
  return {
    tooltip: { ...darkTooltip(isDark), trigger: 'axis' as const },
    legend: {
      type: 'scroll' as const, top: 2, icon: 'roundRect' as const, show: names.length > 0,
      textStyle: { color: isDark ? '#aebbd4' : '#3f5468', fontSize: 10 },
      itemWidth: 14, itemHeight: 8, itemGap: 10, data: names,
    },
    grid: { left: 12, right: 16, top: 38, bottom: 28, containLabel: true },
    xAxis: {
      type: 'category' as const, data: cats.map(shortTime), boundaryGap: false,
      axisLabel: { ...axisLabel(isDark), hideOverlap: true },
      axisLine: axisLine(isDark), axisTick: { show: false },
    },
    yAxis: {
      type: 'value' as const, scale: true, splitLine: { show: false },
      axisLabel: { ...axisLabel(isDark) },
      name: t('intlTraffic.yAxis'),
      nameTextStyle: { color: isDark ? '#aebbd4' : '#3f5468', fontSize: 10 },
    },
    series: names.map((mo) => {
      // 颜色按完整 MO 列表取，筛选后仍保持每个 MO 的颜色稳定
      const color = palette[allNames.indexOf(mo) % palette.length]
      return {
        name: mo, type: 'line' as const, smooth: false, showSymbol: false,
        // 缺失小时显示为空白，不跨缺口强行连线（by MO / by KPI 同一口径）
        connectNulls: false, sampling: dense ? ('lttb' as const) : undefined,
        color, lineStyle: { width: 1.6 },
        // 与 MTN MOU Daily Traffic 邮件同款面积图：折线下方填充半透明面积
        areaStyle: { color, opacity: isDark ? 0.18 : 0.14 },
        emphasis: { focus: 'series' as const },
        data: lookup.get(mo) ?? [],
      }
    }),
  }
}

/** by KPI：每个 MO Location 一张图，x=时间，每条线=一个指标（与 by MO 同款面积图）。 */
function buildKpiOption(resp: TrafficResp, mo: string, isDark: boolean, t: (k: string) => string,
  selectedMetrics: Set<string> | null = null) {
  const allMetrics = resp.meta.metrics ?? []
  const metricItems = allMetrics
    .map((metric, mi) => ({ metric, mi }))
    .filter(({ metric }) => !selectedMetrics || selectedMetrics.has(metric))
  // 所有 MO 共用连续小时轴：缺失小时（包括整小时全网无数据）保留为空值
  const cats = buildHourlyCats(resp)
  const catIdx = new Map<string, number>()
  cats.forEach((c, i) => catIdx.set(c, i))
  const values: (number | null)[][] = allMetrics.map(() => new Array(cats.length).fill(null))
  for (const r of resp.rows) {
    if (String(r[1] ?? '') !== mo) continue
    const i = catIdx.get(String(r[0]))
    if (i === undefined) continue
    allMetrics.forEach((_, mi) => {
      const v = r[2 + mi]
      values[mi][i] = v === null || v === undefined || v === '' || !Number.isFinite(Number(v))
        ? null : Number(v)
    })
  }
  const palette = isDark ? SERIES_COLORS_DARK : SERIES_COLORS_LIGHT
  const dense = cats.length > 240
  return {
    tooltip: { ...darkTooltip(isDark), trigger: 'axis' as const },
    legend: {
      type: 'scroll' as const, top: 2, icon: 'roundRect' as const, show: metricItems.length > 0,
      textStyle: { color: isDark ? '#aebbd4' : '#3f5468', fontSize: 10 },
      itemWidth: 14, itemHeight: 8, itemGap: 10, data: metricItems.map(({ metric }) => metric),
    },
    grid: { left: 12, right: 16, top: 38, bottom: 28, containLabel: true },
    xAxis: {
      type: 'category' as const, data: cats.map(shortTime), boundaryGap: false,
      axisLabel: { ...axisLabel(isDark), hideOverlap: true },
      axisLine: axisLine(isDark), axisTick: { show: false },
    },
    yAxis: {
      type: 'value' as const, scale: true, splitLine: { show: false },
      axisLabel: { ...axisLabel(isDark) },
      name: t('intlTraffic.yAxis'),
      nameTextStyle: { color: isDark ? '#aebbd4' : '#3f5468', fontSize: 10 },
    },
    series: metricItems.map(({ metric, mi }) => {
      const color = palette[mi % palette.length]
      return {
        name: metric, type: 'line' as const, smooth: false, showSymbol: false,
        // 缺失小时显示为空白，不跨缺口强行连线
        connectNulls: false, sampling: dense ? ('lttb' as const) : undefined,
        color, lineStyle: { width: 1.6 },
        // 与 by MO、MTN MOU Daily Traffic 保持同款面积图
        areaStyle: { color, opacity: isDark ? 0.18 : 0.14 },
        emphasis: { focus: 'series' as const },
        data: values[mi] ?? [],
      }
    }),
  }
}

function MetricCard({ metric, metricIdx, resp, selectedMos, height }: {
  metric: string; metricIdx: number; resp: TrafficResp; selectedMos: Set<string> | null; height: number
}) {
  const { isDark } = useTheme()
  const { t } = useI18n()
  const option = useMemo(
    () => buildOption(resp, metricIdx, isDark, t, selectedMos),
    [resp, metricIdx, isDark, t, selectedMos],
  )
  return (
    <ChartCard
      size="small"
      style={{ height, display: 'flex', flexDirection: 'column' }}
      bodyStyle={{ flex: 1, minHeight: 0, padding: 8, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
      title={<ExplainLabel label={<span style={{ fontSize: 13 }}>{metric}</span>} text={t('intlTraffic.metricTip')} />}
    >
      <div style={{ flex: '1 1 auto', minHeight: 0 }}>
        <ReactECharts option={option} notMerge style={{ width: '100%', height: '100%' }} opts={{ renderer: 'canvas' }} />
      </div>
    </ChartCard>
  )
}

function MoCard({ mo, resp, selectedMetrics, height }: {
  mo: string; resp: TrafficResp; selectedMetrics: Set<string> | null; height: number
}) {
  const { isDark } = useTheme()
  const { t } = useI18n()
  const option = useMemo(
    () => buildKpiOption(resp, mo, isDark, t, selectedMetrics),
    [resp, mo, isDark, t, selectedMetrics],
  )
  return (
    <ChartCard
      size="small"
      style={{ height, display: 'flex', flexDirection: 'column' }}
      bodyStyle={{ flex: 1, minHeight: 0, padding: 8, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
      title={<ExplainLabel label={<span style={{ fontSize: 13 }}>{mo}</span>} text={t('intlTraffic.kpiTip')} />}
    >
      <div style={{ flex: '1 1 auto', minHeight: 0 }}>
        <ReactECharts option={option} notMerge style={{ width: '100%', height: '100%' }} opts={{ renderer: 'canvas' }} />
      </div>
    </ChartCard>
  )
}

export default function InternationalTrafficByTrunk() {
  const { t } = useI18n()
  const [range, setRange] = useState<[Dayjs, Dayjs] | null>(null)
  const [data, setData] = useState<TrafficResp | null>(null)
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [view, setView] = useState<'mo' | 'kpi'>('mo')
  const [selectedMos, setSelectedMos] = useState<string[]>([])
  const [selectedMetrics, setSelectedMetrics] = useState<string[]>([])
  const reqSeq = useRef(0)
  const rangeRef = useRef<[Dayjs, Dayjs] | null>(null)
  rangeRef.current = range

  const load = useCallback(async (opts?: { silent?: boolean; range?: [Dayjs, Dayjs] }) => {
    const silent = !!opts?.silent
    const r = opts?.range ?? rangeRef.current
    const seq = ++reqSeq.current
    if (!silent) { setLoading(true); setErr('') }
    try {
      const params = r
        ? { start: r[0].format('YYYY-MM-DD'), end: r[1].format('YYYY-MM-DD') }
        : { days: 7 }
      const res = await getInternationalTrafficByTrunk(params)
      if (seq !== reqSeq.current) return
      const body = res.data as TrafficResp
      setData(body)
      setErr('')
      if (!r && body.meta.start && body.meta.end) {
        setRange([dayjs(body.meta.start), dayjs(body.meta.end)])
      }
    } catch (e: unknown) {
      if (seq !== reqSeq.current) return
      if (!silent) setErr(e instanceof Error ? e.message : String(e))
    } finally {
      if (seq === reqSeq.current) setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    const onInplaceRefresh = () => { void load({ silent: true }) }
    document.addEventListener('myapp-refresh', onInplaceRefresh)
    return () => document.removeEventListener('myapp-refresh', onInplaceRefresh)
  }, [load])

  const onRangeChange = useCallback((vals: unknown) => {
    const v = vals as [Dayjs, Dayjs] | null
    if (!v || !v[0] || !v[1]) return
    const next: [Dayjs, Dayjs] = [v[0].startOf('day'), v[1].startOf('day')]
    setRange(next)
    void load({ range: next })
  }, [load])

  const metrics = data?.meta.metrics ?? []
  const rows = data?.rows ?? []
  const showEmpty = !loading && !err && rows.length === 0
  const moNames = useMemo(() => {
    const seen = new Set<string>()
    for (const r of data?.rows ?? []) {
      const mo = String(r[1] ?? '')
      if (mo) seen.add(mo)
    }
    return [...seen].sort()
  }, [data])
  const selectedMoSet = useMemo(
    () => selectedMos.length ? new Set(selectedMos) : null,
    [selectedMos],
  )
  const selectedMetricSet = useMemo(
    () => selectedMetrics.length ? new Set(selectedMetrics) : null,
    [selectedMetrics],
  )
  const visibleMetrics = metrics
    .map((metric, metricIdx) => ({ metric, metricIdx }))
    .filter(({ metric }) => !selectedMetricSet || selectedMetricSet.has(metric))
  const visibleMos = moNames.filter(mo => !selectedMoSet || selectedMoSet.has(mo))
  const visibleRowCount = selectedMoSet
    ? rows.reduce((n, r) => selectedMoSet.has(String(r[1] ?? '')) ? n + 1 : n, 0)
    : rows.length

  useEffect(() => {
    if (!data) return
    const validMos = new Set(moNames)
    const validMetrics = new Set(data.meta.metrics ?? [])
    setSelectedMos(prev => prev.filter(mo => validMos.has(mo)))
    setSelectedMetrics(prev => prev.filter(metric => validMetrics.has(metric)))
  }, [data, moNames])

  return (
    <div style={{ padding: 4 }}>
      <CardBase size="small" style={{ marginBottom: 12 }} bodyStyle={{ padding: '8px 12px' }}>
        <Row align="middle" justify="space-between" gutter={[12, 8]}>
          <Col>
            <Space size={10} wrap>
              <RangePicker
                value={range}
                onChange={onRangeChange}
                allowClear={false}
                disabledDate={(d) => d.isAfter(dayjs(), 'day')}
                presets={[
                  { label: t('intlTraffic.range1'), value: [dayjs().subtract(0, 'day'), dayjs()] },
                  { label: t('intlTraffic.range3'), value: [dayjs().subtract(2, 'day'), dayjs()] },
                  { label: t('intlTraffic.range7'), value: [dayjs().subtract(6, 'day'), dayjs()] },
                  { label: t('intlTraffic.range31'), value: [dayjs().subtract(30, 'day'), dayjs()] },
                ]}
                size="small"
              />
              <Select
                mode="multiple"
                allowClear
                showSearch
                optionFilterProp="label"
                maxTagCount="responsive"
                size="small"
                aria-label={t('intlTraffic.filter.mo')}
                placeholder={t('intlTraffic.filter.moAll')}
                style={{ minWidth: 220, maxWidth: 300 }}
                popupMatchSelectWidth={false}
                value={selectedMos}
                onChange={(vals) => setSelectedMos(vals as string[])}
                options={moNames.map(mo => ({ value: mo, label: mo }))}
              />
              <Select
                mode="multiple"
                allowClear
                showSearch
                optionFilterProp="label"
                maxTagCount="responsive"
                size="small"
                aria-label={t('intlTraffic.filter.metric')}
                placeholder={t('intlTraffic.filter.metricAll')}
                style={{ minWidth: 220, maxWidth: 300 }}
                popupMatchSelectWidth={false}
                value={selectedMetrics}
                onChange={(vals) => setSelectedMetrics(vals as string[])}
                options={metrics.map(metric => ({ value: metric, label: metric }))}
              />
              {data && (
                <ExplainPopover placement="bottom"
                  text={t('intlTraffic.summaryTip', { rows: visibleRowCount, mo: visibleMos.length, source: data.meta.source })}>
                  <Tag icon={<InfoCircleOutlined />} color="blue" style={{ cursor: 'help' }}>
                    {t('intlTraffic.summary', { mo: visibleMos.length, rows: visibleRowCount })}
                  </Tag>
                </ExplainPopover>
              )}
              {data?.meta?.start && data?.meta?.end && (
                <Tag>{data.meta.start} ~ {data.meta.end}</Tag>
              )}
              {data?.meta.truncated && <Tag color="warning">{t('intlTraffic.truncated')}</Tag>}
              <CalcChainNote
                trigger="icon"
                placement="bottomLeft"
                style={{ display: 'inline-flex' }}
                title={t('intlTraffic.note.title')}
                sections={[
                  { title: t('intlTraffic.note.sec.source'), lines: [t('intlTraffic.note.source')] },
                  { title: t('intlTraffic.note.sec.scope'), lines: [t('intlTraffic.note.scope')] },
                ]}
              />
            </Space>
          </Col>
          <Col>
            <Button icon={<ReloadOutlined />} onClick={() => void load()} loading={loading} size="small">
              {t('intlTraffic.refresh')}
            </Button>
          </Col>
        </Row>
      </CardBase>

      {err && (
        <Alert type="error" showIcon message={t('intlTraffic.loadFail')}
          description={<Text style={{ fontSize: 12 }}>{err}</Text>} style={{ marginBottom: 12 }} />
      )}

      {loading && !data ? (
        <div style={{ textAlign: 'center', padding: 60 }}><Spin size="large" /></div>
      ) : showEmpty ? (
        <CardBase size="small" bodyStyle={{ padding: 40 }}>
          <Empty description={t('intlTraffic.noData')} />
        </CardBase>
      ) : data ? (
        <Tabs
          activeKey={view}
          onChange={(k) => setView(k as 'mo' | 'kpi')}
          size="small"
          destroyOnHidden
          style={{ marginBottom: 8 }}
          items={[
            {
              key: 'mo',
              label: t('intlTraffic.tab.byMo'),
              children: (
                <Row gutter={[12, 12]}>
                  {visibleMetrics.map(({ metric, metricIdx }) => (
                    <Col key={metric} xs={24} xl={12}>
                      <MetricCard metric={metric} metricIdx={metricIdx} resp={data} selectedMos={selectedMoSet} height={380} />
                    </Col>
                  ))}
                </Row>
              ),
            },
            {
              key: 'kpi',
              label: t('intlTraffic.tab.byKpi'),
              children: (
                <Row gutter={[12, 12]}>
                  {visibleMos.map((mo) => (
                    <Col key={mo} xs={24} xl={12}>
                      <MoCard mo={mo} resp={data} selectedMetrics={selectedMetricSet} height={380} />
                    </Col>
                  ))}
                </Row>
              ),
            },
          ]}
        />
      ) : null}
    </div>
  )
}
