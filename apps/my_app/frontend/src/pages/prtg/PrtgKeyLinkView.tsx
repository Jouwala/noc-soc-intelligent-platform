/* ============================================================================
 * PRTG Key Link 页签（?page=prtg_links&view=key）
 * ----------------------------------------------------------------------------
 * 数据：GET /api/prtg/key-link，来自 PRTG 地图 control1（id 2389）上的流量图。
 * 图的样子对齐 PRTG Live Graph（2 小时）：白底、青色面积 = Traffic In、
 * 粉色线 = Traffic Out、Min/Max 只标在 In 上。纵轴上下界用接口的
 * y_min_kbit_s / y_max_kbit_s，前端不另算口径。
 *
 * 2026-12-05 用户要求：原来「2 天」的归档页签改为「7 天」（5 分钟粒度，
 * 只读本机 prtg_keylink_points，不在这条请求里向 PRTG 拉 7 天历史）。
 * 7 天窗口的横轴带 MM-DD 日期，否则只会显示同一串时刻、跨天看不出来。
 *
 * 2026-12-06 用户要求：图按名字排（同一站点的图排在一块），不再按 PRTG
 * 地图对象位置铺 —— 排序规则在 prtgKeyLinkOrder.ts，只改顺序、不改标题。
 * 2026-12-07 用户要求改为倒序（Z → A）：YAKRO 等排在最前。
 * ========================================================================== */

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Alert, Button, Divider, Empty, Popover, Segmented, Spin } from 'antd'
import { MoreOutlined } from '@ant-design/icons'

import { getPrtgKeyLink } from '../../api'
import { CalcChainBody } from '../../components/CalcChainNote'
import { CardBase } from '../../components/cards'
import { ExplainPopover } from '../../components/MetricExplain'
import { useI18n } from '../../i18n'
import { useTheme, WH } from '../../theme'
import { NA } from './prtgModels'
import { orderKeyLinkGraphs } from './prtgKeyLinkOrder'

export interface KeyLinkPoint {
  t: string
  in_kbit_s: number | null
  out_kbit_s: number | null
}

export interface KeyLinkGraph {
  sensor_id: number
  graph_id: number | null
  top?: number | null
  left?: number | null
  name: string | null
  group_name: string | null
  device_name: string | null
  points: KeyLinkPoint[]
  in_min_kbit_s: number | null
  in_max_kbit_s: number | null
  y_min_kbit_s: number | null
  y_max_kbit_s: number | null
  window_hours?: number | null
  window_label?: string | null
}

interface KeyLinkPayload {
  generated_at?: string | null
  names_available?: boolean
  count?: number
  window?: string | null
  filling?: boolean
  graphs?: KeyLinkGraph[]
}

/** 浅色保持 PRTG 白底；深色跟 --wh-map-bg，线色换亮，避免海军蓝糊在深底上。 */
function palette(isDark: boolean) {
  if (isDark) {
    return {
      bg: '#050d22',
      title: '#f5f7ff',
      axis: '#aebbd4',
      baseline: 'rgba(174,187,212,0.35)',
      area: 'rgba(94,234,212,0.38)',
      inLine: '#5eead4',
      outLine: '#f9a8d4',
    }
  }
  return {
    bg: '#ffffff',
    title: '#1a1a1a',
    axis: '#5c6b7a',
    baseline: '#d5dee8',
    area: '#b7ebe4',
    inLine: '#1e3a6e',
    outLine: '#e06aa0',
  }
}

function fmtKbit(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return NA
  // 10 以下保留小数，否则 0.35 kbit/s 会被显示成 0
  if (Math.abs(value) < 10) {
    return value.toLocaleString('en-US', { maximumFractionDigits: 2 })
  }
  return Math.round(value).toLocaleString('en-US')
}

/** 接口时间是 PRTG 时钟加 Z，按 UTC 字段取出，避免再被浏览器时区挪一次。 */
function fmtClock(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  let hour = date.getUTCHours()
  const minute = String(date.getUTCMinutes()).padStart(2, '0')
  const suffix = hour >= 12 ? 'PM' : 'AM'
  hour = hour % 12 || 12
  return `${hour}:${minute} ${suffix}`
}

/** 7 天窗口的横轴必须带日期：只写 10:05 AM 会让人以为是同一天的多个时刻。 */
function fmtTick(iso: string, withDate: boolean): string {
  if (!withDate) return fmtClock(iso)
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  const month = String(date.getUTCMonth() + 1).padStart(2, '0')
  const day = String(date.getUTCDate()).padStart(2, '0')
  const hour = String(date.getUTCHours()).padStart(2, '0')
  const minute = String(date.getUTCMinutes()).padStart(2, '0')
  return `${month}-${day} ${hour}:${minute}`
}

function tickIndexes(count: number): number[] {
  if (count <= 1) return [0]
  const slots = Math.min(6, count)
  const indexes = new Set<number>()
  for (let i = 0; i < slots; i += 1) {
    indexes.add(Math.round((i * (count - 1)) / (slots - 1)))
  }
  return [...indexes].sort((a, b) => a - b)
}

function LiveGraph({ graph, spanLabel }: { graph: KeyLinkGraph, spanLabel?: string | null }) {
  const { t } = useI18n()
  const { isDark } = useTheme()
  const color = palette(isDark)
  const points = graph.points || []
  const yMin = graph.y_min_kbit_s
  const yMax = graph.y_max_kbit_s
  const sensorTitle = graph.name
    ? t('prtg.key.sensor', { name: graph.name })
    : t('prtg.key.sensorId', { id: graph.sensor_id })
  const pathLabel = [graph.group_name, graph.device_name].filter(Boolean).join(' / ') || NA
  const caption = spanLabel || graph.window_label || t('prtg.key.live')
  // 7 天归档的 window_hours 被后端统一写成 168；横轴要带上日期。
  const showDate = (graph.window_hours ?? 0) > 24
  const hasScale = yMin != null && yMax != null && yMax > yMin
    && points.some(p => p.in_kbit_s != null || p.out_kbit_s != null)

  const W = 980
  const H = 310
  const pad = { l: 92, r: 18, t: 72, b: 32 }
  const plotW = W - pad.l - pad.r
  const plotH = H - pad.t - pad.b
  const xAt = (index: number) => pad.l + (points.length <= 1 ? plotW / 2 : (index / (points.length - 1)) * plotW)
  const yAt = (value: number) => {
    const span = (yMax as number) - (yMin as number)
    return pad.t + plotH - ((value - (yMin as number)) / span) * plotH
  }

  const runs = (key: 'in_kbit_s' | 'out_kbit_s') => {
    const pieces: string[] = []
    let current = ''
    points.forEach((point, index) => {
      const value = point[key]
      if (value == null) {
        if (current) pieces.push(current.trim())
        current = ''
        return
      }
      current += `${current ? 'L' : 'M'}${xAt(index).toFixed(1)},${yAt(value).toFixed(1)} `
    })
    if (current) pieces.push(current.trim())
    return pieces
  }

  const area = () => {
    const pieces: string[] = []
    let run: number[] = []
    const flush = () => {
      if (run.length < 1) return
      const base = yAt(yMin as number).toFixed(1)
      const line = run.map(index => {
        const value = points[index].in_kbit_s as number
        return `${xAt(index).toFixed(1)},${yAt(value).toFixed(1)}`
      })
      const end = xAt(run[run.length - 1]).toFixed(1)
      const start = xAt(run[0]).toFixed(1)
      pieces.push(`M${line[0]} L${line.slice(1).join(' L')} L${end},${base} L${start},${base} Z`)
      run = []
    }
    points.forEach((point, index) => {
      if (point.in_kbit_s == null) flush()
      else run.push(index)
    })
    flush()
    return pieces
  }

  const mark = (target: number | null) => {
    if (target == null) return null
    const index = points.findIndex(point => point.in_kbit_s === target)
    if (index < 0 || points[index].in_kbit_s == null) return null
    return { index, value: points[index].in_kbit_s as number }
  }
  const minMark = mark(graph.in_min_kbit_s)
  const maxMark = mark(graph.in_max_kbit_s)
  const lastIn = [...points].reverse().find(point => point.in_kbit_s != null)
  const lastInIndex = lastIn ? points.lastIndexOf(lastIn) : -1

  return (
    <CardBase bodyStyle={{ padding: 8 }}>
      {!hasScale ? (
        <Empty description={t('prtg.key.noSeries')} />
      ) : (
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${sensorTitle}. ${pathLabel}`} style={{ width: '100%', height: 'auto', display: 'block', background: color.bg }}>
          <rect width={W} height={H} fill={color.bg} />
          <text x={W / 2} y={18} textAnchor="middle" fill={color.title} fontSize={15} fontWeight={600}>
            {sensorTitle}
          </text>
          <text x={W / 2} y={36} textAnchor="middle" fill={color.axis} fontSize={13}>
            {pathLabel} · {caption}
          </text>
          <g transform={`translate(${pad.l},58)`}>
            <rect x={0} y={-8} width={16} height={8} fill={color.area} stroke={color.inLine} />
            <text x={20} y={0} fill={color.axis} fontSize={12}>{t('prtg.key.in')}</text>
            <line x1={148} y1={-4} x2={170} y2={-4} stroke={color.outLine} strokeWidth={2} />
            <text x={176} y={0} fill={color.axis} fontSize={12}>{t('prtg.key.out')}</text>
          </g>
          <line x1={pad.l} y1={yAt(yMin as number)} x2={W - pad.r} y2={yAt(yMin as number)} stroke={color.baseline} />
          <text x={pad.l - 8} y={pad.t + 4} textAnchor="end" fill={color.axis} fontSize={12} style={{ fontVariantNumeric: 'tabular-nums' }}>
            {fmtKbit(yMax)}
          </text>
          <text x={pad.l - 8} y={pad.t + plotH} textAnchor="end" fill={color.axis} fontSize={12} style={{ fontVariantNumeric: 'tabular-nums' }}>
            {fmtKbit(yMin)}
          </text>
          {area().map((d, index) => <path key={`area-${index}`} d={d} fill={color.area} stroke="none" />)}
          {runs('in_kbit_s').map((d, index) => (
            <path key={`in-${index}`} d={d} fill="none" stroke={color.inLine} strokeWidth={1.6} />
          ))}
          {runs('out_kbit_s').map((d, index) => (
            <path key={`out-${index}`} d={d} fill="none" stroke={color.outLine} strokeWidth={1.6} />
          ))}
          {lastInIndex >= 0 && lastIn?.in_kbit_s != null && (
            <circle cx={xAt(lastInIndex)} cy={yAt(lastIn.in_kbit_s)} r={3.5} fill={color.inLine} />
          )}
          {minMark && (
            <g>
              <circle cx={xAt(minMark.index)} cy={yAt(minMark.value)} r={2.5} fill={color.inLine} />
              {/* 7 天窗口里 Min 常常贴底：默认标签会压住横轴日期，
                  贴底时改画在点上方。 */}
              <text
                x={xAt(minMark.index)}
                y={yAt(minMark.value) + 16 > pad.t + plotH - 6
                  ? yAt(minMark.value) - 8
                  : Math.min(yAt(minMark.value) + 16, H - 6)}
                textAnchor="middle"
                fill={color.axis}
                fontSize={11}
              >
                {t('prtg.key.min')}: {fmtKbit(minMark.value)} {t('prtg.key.unit')}
              </text>
            </g>
          )}
          {maxMark && (
            <g>
              <circle cx={xAt(maxMark.index)} cy={yAt(maxMark.value)} r={2.5} fill={color.inLine} />
              <text x={Math.min(xAt(maxMark.index) + 8, W - pad.r)} y={Math.max(yAt(maxMark.value) - 8, pad.t + 12)} textAnchor="end" fill={color.axis} fontSize={11}>
                {t('prtg.key.max')}: {fmtKbit(maxMark.value)} {t('prtg.key.unit')}
              </text>
            </g>
          )}
          {tickIndexes(points.length).map(index => (
            <text
              key={`x-${index}`}
              x={xAt(index)}
              y={H - 8}
              textAnchor={index === 0 ? 'start' : index === points.length - 1 ? 'end' : 'middle'}
              fill={color.axis}
              fontSize={11}
            >
              {fmtTick(points[index].t, showDate)}
            </text>
          ))}
          {points.map((point, index) => {
            // 7 天约 2016 个点，每点一个圆会让 24 张图的 DOM 过重。最多留约 80 个悬停点。
            const step = Math.max(1, Math.ceil(points.length / 80))
            if (index !== points.length - 1 && index % step !== 0) return null
            return (
              <circle key={`${point.t}-${index}`} cx={xAt(index)} cy={yAt(point.in_kbit_s ?? yMin as number)} r={point.in_kbit_s == null ? 0 : 6} fill="transparent">
                <title>{`${fmtTick(point.t, showDate)} · In ${fmtKbit(point.in_kbit_s)} · Out ${fmtKbit(point.out_kbit_s)} ${t('prtg.key.unit')}`}</title>
              </circle>
            )
          })}
        </svg>
      )}
      <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 16, fontSize: 12, color: color.axis, padding: '0 8px 4px' }}>
        <ExplainPopover text={t('prtg.key.explainMin')}>
          <span style={{ fontVariantNumeric: 'tabular-nums' }}>{t('prtg.key.min')}: {fmtKbit(graph.in_min_kbit_s)} {t('prtg.key.unit')}</span>
        </ExplainPopover>
        <ExplainPopover text={t('prtg.key.explainMax')}>
          <span style={{ fontVariantNumeric: 'tabular-nums' }}>{t('prtg.key.max')}: {fmtKbit(graph.in_max_kbit_s)} {t('prtg.key.unit')}</span>
        </ExplainPopover>
      </div>
    </CardBase>
  )
}

export default function PrtgKeyLinkView({ viewSwitcher }: { viewSwitcher?: ReactNode }) {
  const { t } = useI18n()
  const [span, setSpan] = useState<'2h' | '7d'>('2h')
  // 「更多」气泡：2026-12-03 起页签行与口径说明都不再常驻，统一收进这里。
  const [moreOpen, setMoreOpen] = useState(false)
  const [data, setData] = useState<KeyLinkPayload | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  // 每次请求一个序号：只让**最新**那次响应写 state。
  // 7 天补数（每 5 秒一次）与切回 2 小时可能同时在途；旧响应晚到若直接
  // setData，会把用户刚切到的窗口又盖回旧窗口。
  const requestRef = useRef(0)
  // 卸载后任何响应都不再写 state（含 silent 轮询，它的 cleanup 不一定被调用）。
  const mountedRef = useRef(true)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      requestRef.current += 1
    }
  }, [])

  const load = useCallback((silent = false) => {
    const requestId = ++requestRef.current
    if (!silent) {
      setLoading(true)
      setError('')
    }
    getPrtgKeyLink(span)
      .then(res => {
        if (!mountedRef.current || requestId !== requestRef.current) return
        setData(res.data || null)
      })
      .catch((reason: unknown) => {
        if (!mountedRef.current || requestId !== requestRef.current) return
        if (!silent) setError(reason instanceof Error ? reason.message : String(reason))
      })
      .finally(() => {
        if (!mountedRef.current || requestId !== requestRef.current) return
        // 最新一次响应无论是否 silent 都要收掉 loading：silent 轮询可能
        // 顶掉一个还没回来的非 silent 请求，否则 loading 会一直挂着。
        setLoading(false)
      })
    return () => {
      // 组件卸载 / span 变化时让在途响应失效
      if (requestRef.current === requestId) requestRef.current += 1
    }
  }, [span])

  useEffect(() => load(false), [load])

  // 7 天还在后台补数时，只轮询本地接口（不再打 PRTG），补齐后停。
  useEffect(() => {
    if (span !== '7d' || !data?.filling) return undefined
    const timer = window.setInterval(() => { load(true) }, 5000)
    return () => window.clearInterval(timer)
  }, [span, data?.filling, load])

  // 排序只发生在渲染前：接口仍按地图位置下发（top/left 还要用来定位）。
  // 2026-12-07 用户要求倒序（Z → A）：YAKRO 等排在最前，同站点图相邻。
  const graphs = orderKeyLinkGraphs(Array.isArray(data?.graphs) ? data.graphs : [], 'desc')
  const spanLabel = data?.window === '7d' ? t('prtg.key.span7d') : null

  const noteSections = [
    { title: t('prtg.key.note.sourceTitle'), lines: [t('prtg.key.note.source')] },
    { title: t('prtg.key.note.unitTitle'), lines: [t('prtg.key.note.unit')] },
    { title: t('prtg.key.note.nameTitle'), lines: [t('prtg.key.note.name')] },
  ]

  const moreContent = (
    <div style={{ width: 'min(86vw, 24rem)' }}>
      {viewSwitcher && (
        <>
          <div style={{ marginBottom: 'var(--wh-space-sm)' }}>{viewSwitcher}</div>
          <Divider style={{ margin: '0 0 var(--wh-space-sm)' }} />
        </>
      )}
      <div style={{ fontSize: 13, fontWeight: 600, color: WH.text, marginBottom: 4 }}>
        {t('prtg.key.note.title')}
      </div>
      <div style={{ maxHeight: 'min(60vh, 26rem)', overflowY: 'auto', paddingRight: 4 }}>
        <CalcChainBody sections={noteSections} />
      </div>
    </div>
  )

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)' }}>
      {/* 页签行已整行隐藏：视图切换与口径说明都收进本行最右边的「更多」气泡，平时不占行。 */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
        <Segmented
          className="wh-seg"
          value={span}
          onChange={value => setSpan(value as '2h' | '7d')}
          options={[
            { label: t('prtg.key.window2h'), value: '2h' },
            { label: t('prtg.key.window7d'), value: '7d' },
          ]}
        />
        <Popover
          trigger="click"
          placement="bottomRight"
          open={moreOpen}
          onOpenChange={setMoreOpen}
          content={moreContent}
        >
          <Button
            type="text"
            shape="circle"
            aria-label={t('prtg.key.more')}
            title={t('prtg.key.more')}
            icon={<MoreOutlined style={{ fontSize: 16 }} />}
          />
        </Popover>
      </div>
      {error && <Alert type="error" showIcon message={t('prtg.key.error')} description={error} />}
      {data?.filling && <Alert type="info" showIcon message={t('prtg.key.filling')} />}
      {data && data.names_available === false && graphs.length > 0 && (
        <Alert type="warning" showIcon message={t('prtg.key.namesMissing')} />
      )}
      {loading && graphs.length === 0 ? (
        <div style={{ textAlign: 'center', padding: 32 }}>
          <Spin />
          <div style={{ marginTop: 8 }}>{t('prtg.key.loading')}</div>
        </div>
      ) : null}
      {!loading && !error && graphs.length === 0 ? (
        <Empty description={t('prtg.key.empty')} />
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(520px, 1fr))', gap: 12 }}>
          {graphs.map(graph => (
            <LiveGraph key={`${graph.sensor_id}-${graph.graph_id ?? 0}-${graph.top ?? 0}-${graph.left ?? 0}`} graph={graph} spanLabel={spanLabel} />
          ))}
        </div>
      )}
    </div>
  )
}
