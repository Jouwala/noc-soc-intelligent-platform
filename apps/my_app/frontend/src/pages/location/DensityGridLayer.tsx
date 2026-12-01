/* ============================================================================
 * location/DensityGridLayer —— 位置页「用户分布」热力云图图层（NGI 200 m 网格）
 * ============================================================================
 *
 * 数据：`app.ngi_coverage_grid.total_sample_points` 按 200 m 见方聚合（见
 * `location/useDensityGrid.ts`、`backend/services/ngi_data/ngi_coverage_api.py`）。
 *
 * 画法（2026-11-30 用户要求「不要 grid 的边框」）：
 *   · 不画方块、不描边：每格画一团柔和径向圆斑（`drawDensityTile`，半径 ≈ 1.6 格），
 *     相邻圆斑互相叠压成连续的云；这样既保留 200 m 的空间尺度，又没有棋盘格边。
 *   · 圆斑用「预制精灵 + drawImage」：一个瓦片上几千格，逐格建渐变会卡主线程。
 *   · 放在 locBizPane（zIndex 4）：压在州界之上、「覆盖 RSRP」(5)、
 *     小区扇面 (6/7) 与站点 / 链路之下，两层同时打开时互不遮挡图例。
 *
 * 图例（右下角停靠区，与「覆盖 RSRP」同一套 `mapDock`）：色带 + P99 上界 +
 * 网格数 / 采样点总数 / 同步日期 +「定位到覆盖区」。
 * 本图层不接收点击（点格查采样点由「覆盖 RSRP」的弹窗负责，那里已有 total 值）。
 * ========================================================================== */
import { useEffect, useRef } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { createPortal } from 'react-dom'
import L from 'leaflet'

import { isMapAlive, useMap } from '../../components/LeafletMap'
import { useI18n } from '../../i18n'
import { WH } from '../../theme'
import { bboxToBounds } from './coverageGrid'
import {
  densityAlpha, densityColor, drawDensityTile, rampCss, rgba, type Splat,
} from './densityGrid'
import { ensureLocBizPane, LOC_BIZ_PANE, useRightDock } from './mapDock'
import type { DensityState } from './useDensityGrid'

/** 精灵缓存：色阶 0~24 档 × 半径（0.5 px 一档）× dpr；上限约 2000 个，够用且不会无限长 */
const spriteCache = new Map<string, Splat>()

function spriteFor(level: number, radius: number): Splat {
  const bucket = Math.min(24, Math.max(0, Math.round(level * 24)))
  const r = Math.max(2, Math.round(radius * 2) / 2)
  const dpr = Math.min(2, window.devicePixelRatio || 1)
  const key = `${bucket}:${r}:${dpr}`
  const hit = spriteCache.get(key)
  if (hit) return hit

  const size = Math.ceil(r * 2 + 2)
  const canvas = document.createElement('canvas')
  canvas.width = Math.max(1, Math.ceil(size * dpr))
  canvas.height = Math.max(1, Math.ceil(size * dpr))
  const g = canvas.getContext('2d')
  if (g) {
    g.scale(dpr, dpr)
    const c = size / 2
    const color = densityColor(bucket / 24)
    const alpha = densityAlpha(bucket / 24)
    const grad = g.createRadialGradient(c, c, 0, c, c, r)
    grad.addColorStop(0, rgba(color, alpha))
    grad.addColorStop(0.6, rgba(color, alpha * 0.55))
    grad.addColorStop(1, rgba(color, 0))
    g.fillStyle = grad
    g.beginPath()
    g.arc(c, c, r, 0, Math.PI * 2)
    g.fill()
  }
  const sprite = { img: canvas, size }
  spriteCache.set(key, sprite)
  return sprite
}

export function DensityGridLayer({ state, opacity = 0.9 }: { state: DensityState; opacity?: number }) {
  const map = useMap()
  const { index, scale, cellM } = state

  useEffect(() => {
    if (!isMapAlive(map) || !index || !scale) return
    const CanvasLayer = L.GridLayer.extend({
      createTile(this: L.GridLayer, coords: L.Coords) {
        const tile = document.createElement('canvas')
        const size = this.getTileSize()
        const dpr = Math.min(2, window.devicePixelRatio || 1)
        tile.width = size.x * dpr
        tile.height = size.y * dpr
        tile.style.width = `${size.x}px`
        tile.style.height = `${size.y}px`
        const ctx = tile.getContext('2d')
        if (ctx) {
          ctx.scale(dpr, dpr)
          drawDensityTile(ctx, index, scale, coords.z, coords.x, coords.y, size.x, cellM, spriteFor)
        }
        return tile
      },
    })
    ensureLocBizPane(map)
    const layer = new (CanvasLayer as unknown as new (o: L.GridLayerOptions) => L.GridLayer)({
      pane: LOC_BIZ_PANE,
      opacity,
      zIndex: 4,
      // 缩放动画中不重画（每帧重排几万格没有意义），落定后再画
      updateWhenZooming: false,
      keepBuffer: 2,
      maxZoom: 22,
    })
    layer.addTo(map)
    return () => { layer.remove() }
  }, [map, index, scale, cellM, opacity])

  return <DensityLegend state={state} />
}

function DensityLegend({ state }: { state: DensityState }) {
  const map = useMap()
  const { t } = useI18n()
  const host = useRightDock(map)
  const boxRef = useRef<HTMLDivElement | null>(null)

  // 原生阻断：React 合成事件的 stopPropagation 拦不住 Leaflet 挂在容器上的原生监听
  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    L.DomEvent.disableClickPropagation(el)
    L.DomEvent.disableScrollPropagation(el)
  }, [host])

  if (!host) return null
  const { meta, kpi, loading, error, scale } = state
  const kpis = meta?.kpis || []
  const cellM = state.cellM
  const cells = state.index?.grid.count || 0
  const bounds = bboxToBounds(kpi?.bbox)

  const box: CSSProperties = {
    pointerEvents: 'auto',
    minWidth: 190, maxWidth: 240, padding: '7px 9px', borderRadius: 8,
    background: WH.cardBg, border: WH.cardBorder, boxShadow: '0 2px 8px rgba(0,0,0,0.16)',
    color: WH.text, fontSize: 11, lineHeight: 1.6,
  }
  const dim: CSSProperties = { color: WH.textDim }
  const btn: CSSProperties = {
    marginTop: 4, padding: '1px 8px', fontSize: 11, borderRadius: 4, cursor: 'pointer',
    border: WH.cardBorder, background: 'transparent', color: WH.text,
  }
  const fmt = (v: number) => v.toLocaleString(undefined, { maximumFractionDigits: 0 })

  let body: ReactNode
  if (error) {
    body = <div style={{ color: '#d7191c' }}>{t('loc.den.error', { msg: error })}</div>
  } else if (meta && !meta.available) {
    body = <div style={dim}>{t('loc.den.unavailable', { msg: meta.reason || '' })}</div>
  } else if (!kpi || !scale || (loading && !state.index)) {
    body = <div style={dim}>{t('loc.den.loading')}</div>
  } else {
    body = (
      <>
        {kpis.length > 1 && (
          <select
            value={kpi.kpi}
            onChange={(e) => state.setKpi(e.target.value)}
            style={{ width: '100%', fontSize: 11, marginBottom: 4 }}
          >
            {kpis.map((k) => <option key={k.kpi} value={k.kpi}>{k.kpi}</option>)}
          </select>
        )}
        <div style={{ height: 8, borderRadius: 4, background: rampCss(), margin: '2px 0 1px' }} />
        <div style={{ display: 'flex', justifyContent: 'space-between', ...dim }}>
          <span>{t('loc.den.low')}</span>
          <span>P99 = {fmt(scale.p99)}</span>
          <span>{t('loc.den.high')}</span>
        </div>
        <div style={{ ...dim, marginTop: 3 }}>
          {t('loc.den.summary', {
            n: cells.toLocaleString(),
            total: fmt(scale.total),
            at: meta?.synced_at ? String(meta.synced_at).slice(0, 10) : '—',
          })}
        </div>
        <div style={dim}>{t('loc.den.scaleNote')}</div>
        {bounds && (
          <button
            type="button"
            style={btn}
            onClick={() => map.fitBounds(bounds, { padding: [30, 30], maxZoom: 14 })}
          >
            {t('loc.cov.fit')}
          </button>
        )}
      </>
    )
  }

  return createPortal(
    <div ref={boxRef} className="loc-den-legend" style={box}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>{t('loc.den.title', { cell: cellM })}</div>
      {body}
    </div>,
    host,
  )
}
