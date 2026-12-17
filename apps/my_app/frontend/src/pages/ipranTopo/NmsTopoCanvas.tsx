/* ============================================================================
 * 网管视图（?page=ipranTopo&layout=nms&layer=…）
 * ============================================================================
 * 目标：把 UME 网管页面上那张逻辑拓扑**按原样**搬过来 —— 设备图标 + 型号在图标
 * 上方、名称在图标下方、绿色链路、`+N` 折叠标、告警圆点、按人工布局摆位。
 *
 * 坐标：后端 `node.nms` 已由 UME 的 `global-topo-layout` 换算到画布坐标
 * （布局键是节点 lid，见后端 `_project_nms_layout`）。层外设备没有布局条目，
 * 后端用邻居质心兜底并标 `nmsFallback`，这里只负责画。
 *
 * 为什么单独一个画布、不并进 TopoCanvas：
 *   TopoCanvas 的视觉契约是「颜色只服务故障态、圆点 + 贪心标签排版」，与网管视图
 *   （图标、图标下方标签、链路）是两套语义；硬塞进去会把两边都改坏。
 *   交互（缩放/平移/悬停/点击聚焦）与 TopoCanvas 保持一致，便于用户切换。
 *
 * 着色（2026-12-08 起网管视图也支持，默认「按流量负载」）：
 *   链路：`traffic` 按收发方向在中点拆两段上 Weathermap 8 档色（与 TopoCanvas /
 *   Weathermap 视图同一份 `trafficScale.ts`，缺数据灰虚线）；`optical` 整条边按最差
 *   收光上 5 档色；其余档位沿用网管导出的绿/黄/红三态。
 *   图标：`tier / sev / up` 直接把三维机框按层级 / 告警级 / 在线状态染色（用底色 +
 *   明暗两层叠加做出立体感，不另写一套十六进制）；`traffic / optical` 保留按型号分族的
 *   原色 —— 流量图要看的是链路，不是设备型号。
 * ========================================================================== */
import { useEffect, useMemo, useRef, useState } from 'react'

import { WH, useTheme } from '../../theme'
import { useI18n } from '../../i18n'
import type { ColorMode, LayoutResult, Pt, Sev, TopoEdge, TopoIndex, TopoNode } from './types'
import { linkStateOf } from './graphAlgorithms'
import { widthOf } from './layouts'
import { TRAFFIC_NA_COLOR, weathermapColor } from './trafficScale'
import { OPTICAL_NA_COLOR, opticalColor } from './opticalScale'
import { DEVICE_PALETTE as PALETTE, familyOf, shortModel, wrapName } from './deviceGlyphModel'
import DwdmTopoNode from './DwdmTopoNode'
import { COMPACT_DWDM_STYLE, type DwdmCanvasSize } from './compactDwdmLayout'
import { compactDwdmLinkStyle } from './dwdmLinkStyle'
import { dwdmLinkGeometry } from './dwdmLinkGeometry'
import { useDwdmFit } from './useDwdmFit'

interface Props {
  nodes: TopoNode[]
  edges: TopoEdge[]
  idx: TopoIndex
  layout: LayoutResult
  colorMode: ColorMode
  focus: number
  dimmed?: boolean[] | null
  impacted?: ReadonlySet<number> | null
  selectedEdge?: number
  onToggleFocus: (i: number) => void
  onSelectEdge?: (i: number) => void
  onBackgroundClick?: () => void
  viewCmd?: { seq: number; kind: 'in' | 'out' | 'fit' } | null
  resetKey?: string
  fill?: boolean
  /** 流量 / 光功率的采样时刻，只进悬停面板（画布上不标数字，避免网管图被标签糊满） */
  trafficAt?: string | null
  opticalAt?: string | null
  /** DWDM 专页：位置由 compactDwdmLayout 按画布像素计算；图标/文字/线宽锁定屏幕像素。 */
  dwdmCompact?: boolean
  viewport?: DwdmCanvasSize
}

interface Box { x: number; y: number; w: number; h: number }

/**
 * 滚轮放大靠缩小 viewBox，用户单位会一起变大。
 * 返回 ≤1：放大时把线宽和备注的用户单位按同样比例缩小，屏幕尺寸就停在
 * 「适应窗口」时的大小；缩小视图时不补偿（返回 1），备注跟着变小，
 * 避免缩略图上字叠成一团。适应窗口时 vb≈home，系数为 1，默认样子不变。
 */
function fitCap(vb: Box, home: Box): number {
  if (!(home.w > 0) || !(vb.w > 0)) return 1
  return Math.min(1, vb.w / home.w)
}

/** 网管链路绿；断链红、部分故障黄（与 NMS 导出一致） */
const LINK_OK = '#2EB240'
const LINK_BAD = '#de4040'
const LINK_PART = '#e9d426'

/** 告警级 → 机框底色。与 TopoCanvas 的 `SEV_VAR` 同一套令牌，不另定颜色。 */
const SEV_FILL: Record<Sev, string> = {
  crit: WH.sev.Critical,
  major: WH.sev.Major,
  minor: WH.sev.Warning,
  warn: WH.sev.Info,
  ok: WH.ok,
}

/** 按当前着色档给出机框底色；`null` = 保留按型号分族的原色（流量 / 光功率档）。 */
function glyphFill(v: TopoNode, mode: ColorMode, tierColors: string[]): string | null {
  if (v.tier === 0) return WH.textDim
  if (mode === 'tier') return tierColors[v.tier] ?? WH.textDim
  if (mode === 'sev') return SEV_FILL[v.sev] ?? WH.textDim
  if (mode === 'up') return v.up ? WH.ok : WH.danger
  return null
}

function DeviceGlyph({ x, y, v, fill }: { x: number; y: number; v: TopoNode; fill?: string | null }) {
  const fam = familyOf(v)
  const c = PALETTE[fam]
  const tall = fam === 'router' || fam === 'dwdm'
  const h = tall ? 36 : 26
  const w = 22
  const top = y - h * 0.55
  const mid = y + h * 0.1
  const bot = mid + h * 0.55
  const faceTop = fill ?? c.top
  const faceLeft = fill ?? c.left
  const faceRight = fill ?? c.right
  const topFace = `${x - w},${top} ${x},${mid} ${x + w},${top} ${x},${top - h * 0.55}`
  const leftFace = `${x - w},${top} ${x},${mid} ${x},${bot} ${x - w},${top + h * 0.55}`
  const rightFace = `${x + w},${top} ${x},${mid} ${x},${bot} ${x + w},${top + h * 0.55}`
  return (
    <g>
      {/* 立式设备（M6000 / DWDM）多画一层“机框”，与交换机区分 */}
      {tall && (
        <polygon points={`${x - w},${top + 4} ${x},${mid + 4} ${x + w},${top + 4} ${x},${top - 4}`}
          fill={faceTop} stroke="rgba(0,0,0,.22)" strokeWidth={0.8} />
      )}
      <polygon points={topFace} fill={faceTop} stroke="rgba(0,0,0,.28)" strokeWidth={0.9} />
      <polygon points={leftFace} fill={faceLeft} stroke="rgba(0,0,0,.28)" strokeWidth={0.9} />
      <polygon points={rightFace} fill={faceRight} stroke="rgba(0,0,0,.28)" strokeWidth={0.9} />
      {/* 单色底（按层级 / 告警级 / 在线状态）时用明暗两层叠出立体感，
          不额外维护一套十六进制；按型号分族时原本就是三个面色，不叠。 */}
      {fill && (
        <>
          <polygon points={topFace} fill="rgba(255,255,255,.26)" />
          <polygon points={rightFace} fill="rgba(0,0,0,.24)" />
        </>
      )}
      {/* 面板细节：三条竖缝，远看像机框端口 */}
      {[0.35, 0.5, 0.65].map((t) => (
        <line key={t} x1={x - w + 2 * w * t * 0.5} y1={top + (mid - top) * t + 1}
          x2={x - w + 2 * w * t * 0.5} y2={top + (mid - top) * t + h * 0.42}
          stroke="rgba(255,255,255,.45)" strokeWidth={1.1} />
      ))}
    </g>
  )
}

export default function NmsTopoCanvas({
  nodes, edges, idx, layout, colorMode, focus, dimmed, impacted, selectedEdge = -1,
  onToggleFocus, onSelectEdge, onBackgroundClick, viewCmd, resetKey, fill,
  trafficAt, opticalAt, dwdmCompact = false, viewport,
}: Props) {
  const { t } = useI18n()
  const { colors } = useTheme()
  const tierColors = useMemo(() => [WH.textDim, colors[0], colors[1], colors[2]], [colors])
  const [tip, setTip] = useState<{ x: number; y: number; node?: number; edge?: number } | null>(null)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{ sx: number; sy: number; vb: Box; moved: boolean } | null>(null)
  const skipClick = useRef(false)
  const { pos } = layout
  const measuredHome = useDwdmFit(wrapRef, dwdmCompact, viewport, nodes, pos)

  /** 覆盖所有节点的包围盒 + 边距；布局本身已经是网管坐标，不再二次排版 */
  const home = useMemo<Box>(() => {
    if (dwdmCompact && viewport && viewport.width > 0 && viewport.height > 0) {
      return measuredHome ?? { x: 0, y: 0, w: viewport.width, h: viewport.height }
    }
    const pts = pos.filter((p) => Number.isFinite(p.x) && Number.isFinite(p.y) && p.x > -9990)
    if (!pts.length) return { x: 0, y: 0, w: 1400, h: 1150 }
    const pad = 40
    const xs = pts.map((p) => p.x)
    const ys = pts.map((p) => p.y)
    return {
      x: Math.min(...xs) - pad, y: Math.min(...ys) - pad,
      w: Math.max(...xs) - Math.min(...xs) + pad * 2,
      h: Math.max(...ys) - Math.min(...ys) + pad * 2,
    }
  }, [pos, dwdmCompact, viewport, measuredHome])

  const [vb, setVb] = useState<Box>(home)
  useEffect(() => { setVb(home) }, [resetKey, home])

  const seenView = useRef(0)
  useEffect(() => {
    if (!viewCmd || viewCmd.seq === seenView.current) return
    seenView.current = viewCmd.seq
    setVb((prev) => {
      if (viewCmd.kind === 'fit') return home
      const factor = viewCmd.kind === 'in' ? 0.8 : 1.25
      const cx = prev.x + prev.w / 2
      const cy = prev.y + prev.h / 2
      const w = Math.min(home.w * 4, Math.max(home.w * 0.2, prev.w * factor))
      const h = Math.min(home.h * 4, Math.max(home.h * 0.2, prev.h * factor))
      return { x: cx - w / 2, y: cy - h / 2, w, h }
    })
  }, [viewCmd, home])

  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const onWheel = (ev: WheelEvent) => {
      ev.preventDefault()
      const svg = el.querySelector('svg')
      if (!svg) return
      const rect = svg.getBoundingClientRect()
      setVb((prev) => {
        const factor = ev.deltaY > 0 ? 1.12 : 0.88
        const w = Math.min(home.w * 4, Math.max(home.w * 0.2, prev.w * factor))
        const h = Math.min(home.h * 4, Math.max(home.h * 0.2, prev.h * factor))
        const px = rect.width ? (ev.clientX - rect.left) / rect.width : 0.5
        const py = rect.height ? (ev.clientY - rect.top) / rect.height : 0.5
        const ax = prev.x + prev.w * px
        const ay = prev.y + prev.h * py
        return { x: ax - w * px, y: ay - h * py, w, h }
      })
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [home])

  const nbSet = useMemo(() => {
    if (focus < 0) return null
    const s: Record<number, 1> = { [focus]: 1 }
    idx.adj[focus]?.forEach((a) => { s[a.n] = 1 })
    return s
  }, [focus, idx])

  const showTip = (e: React.MouseEvent, patch: Omit<{ x: number; y: number; node?: number; edge?: number }, 'x' | 'y'>) => {
    const el = wrapRef.current
    if (!el) return
    const box = el.getBoundingClientRect()
    setTip({ x: e.clientX - box.left, y: e.clientY - box.top, ...patch })
  }

  const tipNode = tip?.node != null ? nodes[tip.node] : null
  const tipEdge = tip?.edge != null ? edges[tip.edge] : null
  /* cap：可见线宽 / 备注。hit：点选热区，两个方向都保持适应窗口时的屏幕宽度，放大后仍点得中。 */
  /* 紧凑专页的图标、文字和线宽随缩放反向补偿，始终保持初始 Fit View 的屏幕尺寸。 */
  const cap = dwdmCompact && viewport ? vb.w / viewport.width : fitCap(vb, home)
  const hit = home.w > 0 && vb.w > 0 ? vb.w / home.w : 1

  return (
    <div ref={wrapRef} style={{
      position: 'relative', width: '100%', height: fill ? '100%' : undefined, touchAction: 'none',
      background: WH.mapBg,
    }}>
      <svg viewBox={`${vb.x} ${vb.y} ${vb.w} ${vb.h}`}
        style={{ width: '100%', height: fill ? '100%' : 'auto', display: 'block', cursor: 'grab' }}
        onPointerDown={(ev) => {
          if (ev.button !== 0) return
          const svg = ev.currentTarget
          svg.setPointerCapture(ev.pointerId)
          dragRef.current = { sx: ev.clientX, sy: ev.clientY, vb: { ...vb }, moved: false }
        }}
        onPointerMove={(ev) => {
          const drag = dragRef.current
          if (!drag) return
          const dx = ev.clientX - drag.sx
          const dy = ev.clientY - drag.sy
          if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true
          const rect = wrapRef.current?.getBoundingClientRect()
          if (!rect?.width || !rect.height) return
          setVb({
            x: drag.vb.x - dx * (drag.vb.w / rect.width),
            y: drag.vb.y - dy * (drag.vb.h / rect.height),
            w: drag.vb.w, h: drag.vb.h,
          })
        }}
        onPointerUp={() => {
          if (dragRef.current?.moved) skipClick.current = true
          dragRef.current = null
        }}
        onClick={() => {
          if (skipClick.current) { skipClick.current = false; return }
          onBackgroundClick?.()
        }}>

        {/* 链路 */}
        {dwdmCompact && <g visibility="hidden" aria-hidden="true" pointerEvents="none">
          {edges.map((edge, i) => {
            const s = idx.byId[edge.s], t = idx.byId[edge.t]
            if (!pos[s] || !pos[t]) return null
            const route = dwdmLinkGeometry(pos[s], pos[t], nodes[s], nodes[t])
            return <g key={i}>
              <path data-dwdm-fit d={route.d} fill="none" />
              {edge.n > 1 && <rect data-dwdm-fit x={route.label.x - 18} y={route.label.y - 9} width={36} height={18} />}
            </g>
          })}
        </g>}
        <g>
          {edges.map((e, i) => {
            const a = pos[idx.byId[e.s]]
            const b = pos[idx.byId[e.t]]
            if (!a || !b || a.x < -9990 || b.x < -9990) return null
            const sIdx = idx.byId[e.s]
            const tIdx = idx.byId[e.t]
            const active = nbSet ? !!(nbSet[sIdx] && nbSet[tIdx]) : !(dimmed?.[sIdx] && dimmed?.[tIdx])
            const state = linkStateOf(e)
            const picked = i === selectedEdge
            const route = dwdmCompact ? dwdmLinkGeometry(a, b, nodes[sIdx], nodes[tIdx], cap) : null
            const path = route?.d ?? `M${a.x} ${a.y} L${b.x} ${b.y}`
            const mx = route?.label.x ?? (a.x + b.x) / 2
            const my = route?.label.y ?? (a.y + b.y) / 2
            const dbm = e.rxDbm
            const compactLook = dwdmCompact ? compactDwdmLinkStyle(colorMode, dbm, state, picked, active) : null
            const emphasize = !!compactLook?.emphasize
            const baseWidth = compactLook?.width ?? (picked ? widthOf(e.gb) + 1.4 : widthOf(e.gb) * 1.2)
            const sw = baseWidth * cap
            const naDash = `${4 * cap} ${3 * cap}`
            /* 三态链路（断链红 / 部分故障黄）只在非流量、非光功率档可见：
               这两档是用户主动切来看业务量的，链路状态仍由红色断链虚线表达，
               但不能再整条盖成绿/黄/红，否则和色阶分不开。 */
            const stateStroke = state === 'failed' ? LINK_BAD : state === 'partial' ? LINK_PART : LINK_OK
            const stateDash = state === 'failed' ? `${6 * cap} ${4 * cap}`
              : state === 'partial' ? `${10 * cap} ${4 * cap}` : undefined
            const tx = typeof e.txUtil === 'number' ? e.txUtil : null
            const rx = typeof e.rxUtil === 'number' ? e.rxUtil : null
            const op = active ? 0.92 : 0.08
            let painted
            if (colorMode === 'traffic') {
              if (tx == null && rx == null) {
                painted = (
                  <path d={path} fill="none" strokeLinejoin="round"
                    stroke={TRAFFIC_NA_COLOR} strokeWidth={sw}
                    strokeOpacity={active ? 0.5 : 0.08} strokeDasharray={naDash} />
                )
              } else {
                /* 与 TopoCanvas / Weathermap 同一口径：前半段 = 源→宿（txUtil），
                   后半段 = 宿→源（rxUtil）。缺一个方向时那半段画灰虚线，不拿 0% 冒充。 */
                painted = (
                  <>
                    <path d={route?.d1 ?? `M${a.x} ${a.y} L${mx} ${my}`} fill="none" strokeLinejoin="round"
                      stroke={weathermapColor(tx)} strokeWidth={sw} strokeOpacity={op}
                      strokeDasharray={tx == null ? naDash : undefined} />
                    <path d={route?.d2 ?? `M${mx} ${my} L${b.x} ${b.y}`} fill="none" strokeLinejoin="round"
                      stroke={weathermapColor(rx)} strokeWidth={sw} strokeOpacity={op}
                      strokeDasharray={rx == null ? naDash : undefined} />
                  </>
                )
              }
            } else if (colorMode === 'optical') {
              painted = (
                <path data-dwdm-link={i} d={path} fill="none" strokeLinejoin="round"
                  stroke={opticalColor(dbm)} strokeWidth={sw}
                  strokeOpacity={compactLook?.opacity ?? (active ? (dbm == null ? 0.45 : 0.92) : 0.08)}
                  strokeDasharray={dbm == null ? naDash : undefined} />
              )
            } else {
              painted = (
                <path d={path} fill="none" strokeLinejoin="round"
                  stroke={stateStroke} strokeWidth={sw}
                  strokeOpacity={active ? (state === 'normal' ? 0.9 : 0.95) : 0.08}
                  strokeDasharray={stateDash} />
              )
            }
            return (
              <g key={i}>
                {dwdmCompact && emphasize && active && (
                  <path d={path} fill="none" strokeLinejoin="round"
                    stroke={colorMode === 'optical' ? opticalColor(dbm) : stateStroke}
                    strokeWidth={(sw + COMPACT_DWDM_STYLE.linkGlowExtra * cap)} strokeOpacity={0.18}
                    strokeLinecap="round" strokeDasharray={colorMode === 'optical' ? (dbm == null ? naDash : undefined) : stateDash} />
                )}
                {painted}
                <path d={path} fill="none" stroke="transparent" strokeWidth={12 * hit}
                  data-dwdm-hit={dwdmCompact ? i : undefined}
                  style={{ cursor: 'pointer' }}
                  onPointerDown={(ev) => ev.stopPropagation()}
                  onMouseEnter={(ev) => showTip(ev, { edge: i })}
                  onMouseMove={(ev) => showTip(ev, { edge: i })}
                  onMouseLeave={() => setTip(null)}
                  onClick={(ev) => { ev.stopPropagation(); onSelectEdge?.(i) }} />
                {e.n > 1 && active && (
                  <g data-dwdm-badge={dwdmCompact ? i : undefined} pointerEvents={dwdmCompact ? undefined : 'none'}
                    transform={`translate(${mx} ${my}) scale(${cap})`}
                    style={{ cursor: 'pointer' }} onPointerDown={(ev) => ev.stopPropagation()}
                    onMouseEnter={(ev) => showTip(ev, { edge: i })} onMouseLeave={() => setTip(null)}
                    onClick={(ev) => { ev.stopPropagation(); onSelectEdge?.(i) }}>
                    <rect x={dwdmCompact ? -18 : -13} y={dwdmCompact ? -9 : -8}
                      width={dwdmCompact ? 36 : 26} height={dwdmCompact ? 18 : 16} rx={dwdmCompact ? 9 : 8}
                      fill={WH.mapBg} stroke={dwdmCompact && colorMode === 'optical' ? opticalColor(dbm) : LINK_OK}
                      strokeWidth={dwdmCompact ? 1.4 : 1} />
                    <text x={0} y={dwdmCompact ? 4 : 3.5} fontSize={dwdmCompact ? COMPACT_DWDM_STYLE.linkLabelFontSize : 10}
                      fontWeight={dwdmCompact ? 600 : 400} textAnchor="middle" fill={WH.text}>
                      +{e.n}
                    </text>
                  </g>
                )}
              </g>
            )
          })}
        </g>

        {/* 节点：图标 + 型号（上）+ 名称（下） */}
        <g>
          {nodes.map((v, i) => {
            const p: Pt = pos[i]
            if (!Number.isFinite(p.x) || p.x < -9990) return null
            const dim = nbSet ? (nbSet[i] ? 1 : 0.16) : (dimmed?.[i] ? 0.16 : 1)
            const lines = wrapName(v.name)
            return (
              <g key={v.id} opacity={dim} style={{ cursor: 'pointer' }}
                onPointerDown={(ev) => ev.stopPropagation()}
                onMouseEnter={(ev) => showTip(ev, { node: i })}
                onMouseMove={(ev) => showTip(ev, { node: i })}
                onMouseLeave={() => setTip(null)}
                onClick={(ev) => { ev.stopPropagation(); onToggleFocus(i) }}>
                {dwdmCompact ? (
                  <DwdmTopoNode x={p.x} y={p.y} v={v} cap={cap} fill={glyphFill(v, colorMode, tierColors)}
                    focused={i === focus} impacted={!!impacted?.has(i)} />
                ) : <DeviceGlyph x={p.x} y={p.y} v={v} fill={glyphFill(v, colorMode, tierColors)} />}
                {!dwdmCompact && (<>
                {v.crit > 0 && (
                  <circle cx={p.x + 18} cy={p.y - 18} r={4.2} fill={WH.sev.Critical}
                    stroke={WH.mapBg} strokeWidth={1} />
                )}
                {v.crit === 0 && v.major > 0 && (
                  <circle cx={p.x + 18} cy={p.y - 18} r={3.8} fill={WH.sev.Major}
                    stroke={WH.mapBg} strokeWidth={1} />
                )}
                {i === focus && (
                  <circle cx={p.x} cy={p.y} r={28} fill="none" stroke={WH.teal}
                    strokeWidth={2} strokeDasharray="4 3" />
                )}
                {impacted?.has(i) && i !== focus && (
                  <circle cx={p.x} cy={p.y} r={32} fill="none" stroke={WH.sev.Major} strokeWidth={1.2} />
                )}
                {/* 锚点留在地图坐标上（贴着会变大的图标），字形按 cap 缩回屏幕尺寸 */}
                <g transform={`translate(${p.x} ${p.y - 27}) scale(${cap})`}>
                  <text x={0} y={0} fontSize={12} textAnchor="middle" fill={WH.textMuted}
                    stroke={WH.mapBg} strokeWidth={3} strokeLinejoin="round" paintOrder="stroke">
                    {shortModel(v.model)}
                  </text>
                </g>
                <g transform={`translate(${p.x} ${p.y + 36}) scale(${cap})`}>
                  {lines.map((line, k) => (
                    <text key={k} x={0} y={k * 15} fontSize={14} textAnchor="middle"
                      fill={WH.text} fontWeight={v.tier === 1 ? 600 : 400}
                      stroke={WH.mapBg} strokeWidth={3} strokeLinejoin="round" paintOrder="stroke">
                      {line}
                    </text>
                  ))}
                </g>
                <rect x={p.x - 26} y={p.y - 24} width={52} height={64} fill="transparent" />
                </>)}
              </g>
            )
          })}
        </g>
      </svg>

      {tip && (tipNode || tipEdge) && (
        <div style={{
          position: 'absolute',
          left: Math.min(tip.x + 14, 560),
          top: Math.max(8, tip.y - 10),
          pointerEvents: 'none', zIndex: 5,
          background: WH.cardBg, border: WH.cardBorder, borderRadius: 'var(--wh-radius-sm)',
          padding: 'var(--wh-space-sm) var(--wh-space-md)', fontSize: 12,
          color: WH.text, boxShadow: 'var(--wh-card-shadow)', maxWidth: 400, lineHeight: 1.7,
        }}>
          {tipNode && (
            <>
              <div style={{ fontWeight: 600 }}>{tipNode.name}</div>
              <div style={{ color: WH.textMuted }}>{tipNode.model || '-'}</div>
              {tipNode.ip && <div style={{ color: WH.textMuted }}>IP {tipNode.ip}</div>}
              <div style={{ color: WH.textMuted }}>
                {t('ipranTopo.tip.links', { n: tipNode.deg, k: idx.adj[tip.node as number].length })}
              </div>
              <div style={{ color: tipNode.up ? WH.ok : WH.danger }}>
                {tipNode.up ? t('ipranTopo.tip.up') : t('ipranTopo.tip.down')}
              </div>
              {tipNode.tier > 0 && (
                <div style={{ color: WH.textMuted }}>
                  {t('ipranTopo.tip.alarms', {
                    crit: tipNode.crit, major: tipNode.major,
                    minor: tipNode.minor, warn: tipNode.warn,
                  })}
                </div>
              )}
              {tipNode.tier === 0 && (
                <div style={{ color: WH.textDim }}>{t('ipranTopo.nms.extHint')}</div>
              )}
            </>
          )}
          {tipEdge && (
            <>
              <div style={{ fontWeight: 600 }}>
                {nodes[idx.byId[tipEdge.s]].name} ↔ {nodes[idx.byId[tipEdge.t]].name}
              </div>
              <div style={{ color: WH.textMuted }}>
                {t('ipranTopo.tip.edgeMeta', { n: tipEdge.n, gb: tipEdge.gb ?? '-' })}
              </div>
              {/* 端口流量只有点开链路（或切到流量着色）后才在响应里；没取到就不显示这一行，
                  不写 N/A —— 悬停面板不是详情页，不解释「为什么没有」。 */}
              {(tipEdge.rxUtil != null || tipEdge.txUtil != null) && (
                <div style={{ color: WH.textMuted }}>
                  {t('ipranTopo.detail.util', {
                    rx: typeof tipEdge.rxUtil === 'number' ? `${tipEdge.rxUtil}%` : t('ipranTopo.detail.na'),
                    tx: typeof tipEdge.txUtil === 'number' ? `${tipEdge.txUtil}%` : t('ipranTopo.detail.na'),
                  })}
                </div>
              )}
              {colorMode === 'traffic' && tipEdge.rxUtil == null && tipEdge.txUtil == null && (
                <div style={{ color: WH.textDim }}>{t('ipranTopo.legend.trafficNa')}</div>
              )}
              {colorMode === 'traffic' && trafficAt && (
                <div style={{ color: WH.textDim, fontSize: 11 }}>
                  {t('ipranTopo.tip.trafficAt', { at: trafficAt })}
                </div>
              )}
              {colorMode === 'optical' && opticalAt && (
                <div style={{ color: WH.textDim, fontSize: 11 }}>
                  {t('ipranTopo.tip.opticalAt', { at: opticalAt })}
                </div>
              )}
              {tipEdge.down > 0 && (
                <div style={{ color: WH.danger }}>{t('ipranTopo.tip.edgeDown', { n: tipEdge.down })}</div>
              )}
              <div style={{ color: WH.textDim, fontSize: 11, whiteSpace: 'pre-line' }}>
                {tipEdge.ports.slice(0, 4).join('\n')}
                {tipEdge.ports.length > 4 ? `\n… ${t('ipranTopo.tip.more', { n: tipEdge.ports.length - 4 })}` : ''}
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
