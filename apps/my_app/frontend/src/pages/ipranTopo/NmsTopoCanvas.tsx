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
 *   （图标、图标下方标签、绿色链路）是两套语义；硬塞进去会把两边都改坏。
 *   交互（缩放/平移/悬停/点击聚焦）与 TopoCanvas 保持一致，便于用户切换。
 * ========================================================================== */
import { useEffect, useMemo, useRef, useState } from 'react'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import type { LayoutResult, Pt, TopoEdge, TopoIndex, TopoNode } from './types'
import { linkStateOf } from './graphAlgorithms'
import { widthOf } from './layouts'

interface Props {
  nodes: TopoNode[]
  edges: TopoEdge[]
  idx: TopoIndex
  layout: LayoutResult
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

type Family = 'switch' | 'sdh' | 'router' | 'dwdm' | 'ext'

/** 设备图标的三个面：顶面最亮、左面主色、右面压暗。按型号分族，不按层级。 */
const PALETTE: Record<Family, { top: string; left: string; right: string }> = {
  switch: { top: '#ecd476', left: '#c9a227', right: '#a0801a' },
  sdh: { top: '#63c6b8', left: '#2f8f83', right: '#21695f' },
  router: { top: '#e28a84', left: '#c0504d', right: '#8f322e' },
  dwdm: { top: '#9b8ce8', left: '#6a5acd', right: '#4b3f9e' },
  ext: { top: '#dcc9a6', left: '#b08d57', right: '#85683d' },
}

function familyOf(v: TopoNode): Family {
  if (v.tier === 0) return 'ext'
  const m = (v.model || '').toLowerCase()
  if (m.includes('m6000')) return 'router'
  if (m.includes('zxone') || m.includes('dwdm') || m.includes('9700')) return 'dwdm'
  if (m.includes('9904') || m.includes('8902') || m.includes('9900')) return 'sdh'
  if (m.includes('9000')) return 'ext'
  return 'switch'
}

/** 图标上方只写型号族：`5960X-56QU-HF` → `5960X`，`15K-M6000-8S-Plus` → `M6000` */
function shortModel(model: string): string {
  const parts = (model || '').split('-').filter(Boolean)
  if (!parts.length) return ''
  if (parts[0].toLowerCase() === '15k' && parts[1]) return parts[1]
  return parts[0]
}

/** 名称按 `-`/`_` 断行（网管导出也是这么折的），最多 3 行，超长截断。 */
function wrapName(name: string, maxLines = 3): string[] {
  const raw = (name || '').trim()
  if (raw.length <= 16) return [raw]
  const chunks = raw.split(/(?<=[-_])/)
  const lines: string[] = []
  let cur = ''
  for (const c of chunks) {
    if ((cur + c).length > 16 && cur) { lines.push(cur); cur = c } else { cur += c }
  }
  if (cur) lines.push(cur)
  return lines.slice(0, maxLines).map((s, i, a) => (i === a.length - 1 && a.length === maxLines && s.length > 18
    ? `${s.slice(0, 17)}…` : s))
}

function DeviceGlyph({ x, y, v }: { x: number; y: number; v: TopoNode }) {
  const fam = familyOf(v)
  const c = PALETTE[fam]
  const tall = fam === 'router' || fam === 'dwdm'
  const h = tall ? 36 : 26
  const w = 22
  const top = y - h * 0.55
  const mid = y + h * 0.1
  const bot = mid + h * 0.55
  return (
    <g>
      {/* 立式设备（M6000 / DWDM）多画一层“机框”，与交换机区分 */}
      {tall && (
        <polygon points={`${x - w},${top + 4} ${x},${mid + 4} ${x + w},${top + 4} ${x},${top - 4}`}
          fill={c.top} stroke="rgba(0,0,0,.22)" strokeWidth={0.8} />
      )}
      <polygon points={`${x - w},${top} ${x},${mid} ${x + w},${top} ${x},${top - h * 0.55}`}
        fill={c.top} stroke="rgba(0,0,0,.28)" strokeWidth={0.9} />
      <polygon points={`${x - w},${top} ${x},${mid} ${x},${bot} ${x - w},${top + h * 0.55}`}
        fill={c.left} stroke="rgba(0,0,0,.28)" strokeWidth={0.9} />
      <polygon points={`${x + w},${top} ${x},${mid} ${x},${bot} ${x + w},${top + h * 0.55}`}
        fill={c.right} stroke="rgba(0,0,0,.28)" strokeWidth={0.9} />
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
  nodes, edges, idx, layout, focus, dimmed, impacted, selectedEdge = -1,
  onToggleFocus, onSelectEdge, onBackgroundClick, viewCmd, resetKey, fill,
}: Props) {
  const { t } = useI18n()
  const [tip, setTip] = useState<{ x: number; y: number; node?: number; edge?: number } | null>(null)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{ sx: number; sy: number; vb: Box; moved: boolean } | null>(null)
  const skipClick = useRef(false)
  const { pos } = layout

  /** 覆盖所有节点的包围盒 + 边距；布局本身已经是网管坐标，不再二次排版 */
  const home = useMemo<Box>(() => {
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
  }, [pos])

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
  const cap = fitCap(vb, home)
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
        <g>
          {edges.map((e, i) => {
            const a = pos[idx.byId[e.s]]
            const b = pos[idx.byId[e.t]]
            if (!a || !b || a.x < -9990 || b.x < -9990) return null
            const sIdx = idx.byId[e.s]
            const tIdx = idx.byId[e.t]
            const active = nbSet ? !!(nbSet[sIdx] && nbSet[tIdx]) : !(dimmed?.[sIdx] && dimmed?.[tIdx])
            const state = linkStateOf(e)
            const stroke = state === 'failed' ? LINK_BAD : state === 'partial' ? LINK_PART : LINK_OK
            const picked = i === selectedEdge
            const mx = (a.x + b.x) / 2
            const my = (a.y + b.y) / 2
            const sw = (picked ? widthOf(e.gb) + 1.4 : widthOf(e.gb) * 1.2) * cap
            const dash = state === 'failed' ? `${6 * cap} ${4 * cap}`
              : state === 'partial' ? `${10 * cap} ${4 * cap}` : undefined
            return (
              <g key={i}>
                <line x1={a.x} y1={a.y} x2={b.x} y2={b.y}
                  stroke={stroke} strokeWidth={sw}
                  strokeOpacity={active ? (state === 'normal' ? 0.9 : 0.95) : 0.08}
                  strokeDasharray={dash} />
                <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="transparent" strokeWidth={12 * hit}
                  style={{ cursor: 'pointer' }}
                  onPointerDown={(ev) => ev.stopPropagation()}
                  onMouseEnter={(ev) => showTip(ev, { edge: i })}
                  onMouseMove={(ev) => showTip(ev, { edge: i })}
                  onMouseLeave={() => setTip(null)}
                  onClick={(ev) => { ev.stopPropagation(); onSelectEdge?.(i) }} />
                {e.n > 1 && active && (
                  <g pointerEvents="none" transform={`translate(${mx} ${my}) scale(${cap})`}>
                    <rect x={-13} y={-8} width={26} height={16} rx={8}
                      fill={WH.mapBg} stroke={LINK_OK} strokeWidth={1} />
                    <text x={0} y={3.5} fontSize={10} textAnchor="middle" fill={WH.text}>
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
                <DeviceGlyph x={p.x} y={p.y} v={v} />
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
