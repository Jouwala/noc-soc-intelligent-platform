/* ============================================================================
 * 链路流量趋势 —— 点链路后下钻抽屉里的面积图（2026-12-07 新增）
 * ----------------------------------------------------------------------------
 * 形态照 PRTG 看板那张趋势图（`pages/prtg/PrtgCharts.tsx`）来的：
 *   自绘 SVG、不引图表依赖、三条 X 刻度 + 五条 Y 网格 + 图例 + 「N 个采样点」脚注；
 *   深/浅两套**实值**（SVG 图元不解析 CSS 变量，不要写 WH.xxx）。
 *
 * 两条序列：「源→宿」= 源端 Send（tx），「宿→源」= 源端 Receive（rx），
 * **面积填充**，缺一个方向就不画那一段（不画成 0）—— 与图上的「无数据 ≠ 0%」
 * 同一约定。口径全部由后端 `topo_trend.py` 算好（同一套 parse_link_ports /
 * speed_gb / 折叠边取组内最大），前端只负责画，不重算。
 * ========================================================================== */
import { useEffect, useMemo, useState } from 'react'
import { Empty, Spin } from 'antd'

import { useI18n } from '../../i18n'
import { useTheme } from '../../theme'
import { formatDateTime } from '../../datetime'
import { getIpranTopoLinkTrend } from '../../api'
import { niceMax, segments } from './trendScale'
import type { LayerKey, LinkTrendResp } from './types'

interface Props {
  layer: LayerKey
  /** 边两端的网元名（与 edges 的端点同名，后端拿它们卡链路名首尾） */
  sName: string
  tName: string
  /** 该边的物理链路名（edges[].ports，最多 12 条） */
  ports: string[]
  /** 回看小时数，默认 24 */
  hours?: number
}

export default function TopoTrendChart({ layer, sName, tName, ports, hours = 24 }: Props) {
  const { t } = useI18n()
  const { isDark, palette } = useTheme()
  const [data, setData] = useState<LinkTrendResp | null>(null)
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')

  /* 同一对立端 + 同一批端口 = 同一份趋势；切换链路时清掉上一份，不显示别人的图 */
  const key = `${layer}|${sName}|${tName}|${ports.join(',')}|${hours}`
  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr('')
    setData(null)
    getIpranTopoLinkTrend(layer, sName, tName, ports, hours)
      .then((r) => { if (alive) setData(r.data as LinkTrendResp) })
      .catch((e) => {
        if (!alive) return
        /* 404 = 这个后端还没有 /link-trend（代码已提交但进程没重启）。
           单独给一句人话，别把 "Request failed with status code 404" 甩给用户。 */
        setErr(e?.response?.status === 404 ? 'notDeployed' : (e?.message || String(e)))
      })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
    // key 已经覆盖了全部依赖（ports 是数组，直接进依赖会每次渲染都变）
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps

  const points = data?.points || []
  const colors = useMemo(() => ({
    tx: palette.teal,
    rx: isDark ? '#7c8ff0' : '#6366f1',
    grid: isDark ? 'rgba(255,255,255,0.13)' : 'rgba(0,0,0,0.09)',
    axis: isDark ? 'rgba(255,255,255,0.26)' : 'rgba(0,0,0,0.20)',
    text: isDark ? '#aebbd4' : '#3f5468',
  }), [isDark, palette.teal])

  if (loading) {
    return (
      <div style={{ fontSize: 12, display: 'flex', alignItems: 'center', gap: 6, padding: '6px 0' }}>
        <Spin size="small" />
        <span>{t('ipranTopo.trend.loading')}</span>
      </div>
    )
  }
  if (err) {
    return (
      <div style={{ fontSize: 12, color: 'var(--wh-warn)' }}>
        {err === 'notDeployed' ? t('ipranTopo.trend.notDeployed') : t('ipranTopo.trend.failed', { msg: err })}
      </div>
    )
  }
  if (!data || !points.length) {
    const warn = data?.warnings?.[0] || ''
    const text = warn.startsWith('trend_no_ports')
      ? t('ipranTopo.trend.noPorts')
      : t('ipranTopo.trend.empty', { hours })
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={<span style={{ fontSize: 12 }}>{text}</span>} />
  }

  /* ---------- 画布几何 ---------- */
  const W = 560
  const H = 190
  const pad = { l: 42, r: 12, t: 16, b: 26 }
  const plotW = W - pad.l - pad.r
  const plotH = H - pad.t - pad.b
  const all = points.flatMap((p) => [p.rx, p.tx]).filter((v): v is number => typeof v === 'number')
  const yMax = niceMax(Math.max(...all, 0) * 1.1)
  const x = (i: number) => pad.l + (points.length === 1 ? plotW / 2 : (i / (points.length - 1)) * plotW)
  const y = (v: number) => pad.t + plotH - (v / yMax) * plotH
  const base = pad.t + plotH
  const ticks = points.length === 1 ? [0] : [0, Math.floor((points.length - 1) / 2), points.length - 1]
    .filter((v, i, arr) => arr.indexOf(v) === i)
  const axisTime = (iso: string) => {
    const txt = formatDateTime(iso, { seconds: false, fallback: '' })
    return hours > 48 ? txt.slice(5) : txt.slice(11)
  }

  const series = [
    { key: 'tx' as const, color: colors.tx, label: t('ipranTopo.trend.tx'), gid: 'tt-tx' },
    { key: 'rx' as const, color: colors.rx, label: t('ipranTopo.trend.rx'), gid: 'tt-rx' },
  ]

  return (
    <div>
      {/* 图例 */}
      <div style={{ display: 'flex', gap: 14, alignItems: 'center', fontSize: 12, color: colors.text, margin: '2px 0 4px' }}>
        <span style={{ color: 'var(--wh-text-muted)' }}>{t('ipranTopo.trend.title', { hours })}</span>
        {series.map((s) => (
          <span key={s.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <span style={{ width: 10, height: 10, borderRadius: 2, background: s.color, display: 'inline-block' }} />
            {s.label}
          </span>
        ))}
      </div>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        style={{ width: '100%', height: 'auto', display: 'block' }}
        role="img"
        aria-label={t('ipranTopo.trend.title', { hours })}
      >
        <defs>
          {series.map((s) => (
            <linearGradient key={s.gid} id={s.gid} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={s.color} stopOpacity={0.34} />
              <stop offset="100%" stopColor={s.color} stopOpacity={0.02} />
            </linearGradient>
          ))}
        </defs>

        {/* Y 网格 + 刻度 */}
        {[0, 1, 2, 3, 4].map((i) => {
          const v = (yMax * i) / 4
          const yy = y(v)
          return (
            <g key={`y-${i}`}>
              <line x1={pad.l} y1={yy} x2={W - pad.r} y2={yy}
                stroke={i === 0 ? colors.axis : colors.grid} strokeWidth={1} />
              <text x={pad.l - 6} y={yy + 4} textAnchor="end" fill={colors.text} fontSize={10}>
                {v >= 10 ? v.toFixed(0) : v.toFixed(1)}
              </text>
            </g>
          )
        })}

        {/* X 刻度 */}
        {ticks.map((i) => (
          <g key={`x-${i}`}>
            <line x1={x(i)} y1={base} x2={x(i)} y2={base + 3} stroke={colors.axis} />
            <text x={x(i)} y={base + 15}
              textAnchor={i === 0 ? 'start' : i === points.length - 1 ? 'end' : 'middle'}
              fill={colors.text} fontSize={10}>
              {axisTime(points[i].t)}
            </text>
          </g>
        ))}

        {/* 面积 + 折线：按连续区间分段画 */}
        {series.map((s) => segments(points, s.key).map(([a, b], si) => {
          const line = points.slice(a, b + 1)
            .map((p, k) => `${k === 0 ? 'M' : 'L'}${x(a + k).toFixed(1)},${y(p[s.key] as number).toFixed(1)}`)
            .join(' ')
          if (a === b) {
            return <circle key={`${s.key}-${si}`} cx={x(a)} cy={y(points[a][s.key] as number)} r={2} fill={s.color} />
          }
          const area = `${line} L${x(b).toFixed(1)},${base} L${x(a).toFixed(1)},${base} Z`
          return (
            <g key={`${s.key}-${si}`}>
              <path d={area} fill={`url(#${s.gid})`} stroke="none" />
              {/* 线宽 1.5px + non-scaling-stroke：口径对齐门户「RAN KPI 15分钟」那页的
                  趋势图（`pages/ranKpi15m/helpers.tsx` 的 `lineStyle: { width: 1.5 }`，
                  ECharts 的宽度是屏幕像素，不随容器缩放）。
                  ⚠️ 这里**必须**带 vectorEffect：本 SVG 的 viewBox 固定 560 宽、外层用
                  `width:100%`，链路抽屉最宽到 64rem（≈900px 内容宽，缩放 ≈1.6 倍）——
                  只写字面宽度时，1.8 会画成约 2.9px，看上去比参考图粗一倍。
                  non-scaling-stroke 让描边始终是 1.5 个 CSS 像素，与 ECharts 那页同观感。 */}
              <path d={line} fill="none" stroke={s.color} strokeWidth={1.5}
                vectorEffect="non-scaling-stroke"
                strokeLinejoin="round" strokeLinecap="round" />
            </g>
          )
        }))}

        {/* 悬停：每列一条不可见热区，气泡里给这一列的时刻与两个方向 */}
        {points.map((p, i) => (
          <rect key={`h-${i}`}
            x={x(i) - (points.length === 1 ? plotW / 2 : plotW / (points.length - 1) / 2)}
            y={pad.t}
            width={points.length === 1 ? plotW : plotW / (points.length - 1)}
            height={plotH} fill="transparent">
            <title>{`${formatDateTime(p.t, { fallback: '' })} · ${t('ipranTopo.trend.tx')} ${p.tx == null ? 'N/A' : `${p.tx}%`} · ${t('ipranTopo.trend.rx')} ${p.rx == null ? 'N/A' : `${p.rx}%`}`}</title>
          </rect>
        ))}
      </svg>
      <div style={{ fontSize: 11, color: colors.text, marginTop: 2 }}>
        {t('ipranTopo.trend.points', {
          n: points.length,
          at: formatDateTime(points[points.length - 1].t, { fallback: '' }),
        })}
        {data.ports.length > 0 && ` · ${t('ipranTopo.trend.ports', { n: data.ports.length })}`}
      </div>
    </div>
  )
}
