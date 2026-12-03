/* ============================================================================
 * location/CompositeAssessLayer —— 位置页「综合评估（200 米）」图层
 * ============================================================================
 *
 * 覆盖 RSRP × 用户样本 × 站点（2G/3G/4G/5G）× 人口 四个维度，落到同一张 UTM 29N 200 m 网格后分档、
 * 再按规则给每格一个综合标签（覆盖缺口 / 容量风险 / 拓展用户（促销）/ 无数据但有人 / 无数据 / 正常）。
 * 离线生成（backend/services/ngi_data/ngi_composite.py），这里只读静态文件，**不碰任何后端接口**：
 *   1. L.imageOverlay 贴 layers/composite_200m.png（locBizPane，zIndex 3，不接收点击）；
 *   2. 点击一格：前端把经纬度换成 UTM，在 layers/composite_200m_cells.bin（约 2 MB，开图层后才取）里
 *      查这一格的指标并弹窗，外加 200 m 外框；点到站点 / 链路 / 小区扇面 / 其它图层控件时让路；
 *   3. 图例（右下停靠区）：六类标签的颜色与格数、「定位到利比里亚」；低可信说明、
 *      分档规则、生成时间、点击提示与数据署名默认收起，点标题右侧的「?」展开（2026-12-03）。
 * 低可信（0 < 样本 < 10）只是标记：叠加图里以 55 % 透明度绘制，弹窗里注明，不隐藏。
 * 静态文件每周由任务重生成；URL 带 built_at 作缓存标识，meta 用 no-cache 重新协商。
 * ========================================================================== */
import { useEffect, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import L from 'leaflet'

import { isMapAlive, useMap } from '../../components/LeafletMap'
import { numLocale, useI18n } from '../../i18n'
import { WH } from '../../theme'
import { cellCorners, locateCell, parseCompositeCells, type CompositeCell, type CompositeCells, type CompositeMeta } from './compositeLayer'
import { CELL_HIT_KEY, ensureLocBizPane, LOC_BIZ_PANE, useRightDock } from './mapDock'

const BASE = `${import.meta.env.BASE_URL}layers/`

let metaCache: Promise<CompositeMeta> | null = null
const cellsCache = new Map<string, Promise<CompositeCells>>()

function loadMeta(): Promise<CompositeMeta> {
  if (metaCache) return metaCache
  const p = fetch(`${BASE}composite_200m.json`, { cache: 'no-cache' }).then((r) => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    return r.json() as Promise<CompositeMeta>
  })
  metaCache = p
  p.catch(() => { if (metaCache === p) metaCache = null })
  return p
}

function loadCells(meta: CompositeMeta): Promise<CompositeCells> {
  const key = `${meta.built_at}:${meta.cells_bytes}`
  const hit = cellsCache.get(key)
  if (hit) return hit
  const p = fetch(`${BASE}${meta.cells_file}?v=${encodeURIComponent(meta.built_at)}`).then((r) => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    return r.arrayBuffer()
  }).then(parseCompositeCells)
  cellsCache.set(key, p)
  p.catch(() => { if (cellsCache.get(key) === p) cellsCache.delete(key) })
  return p
}

const esc = (v: unknown) => String(v ?? '').replace(/[&<>"']/g, (c) => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' } as Record<string, string>
)[c])

const rgb = (c: number[] | undefined) => (c ? `rgb(${c[0]},${c[1]},${c[2]})` : '#999')

export function CompositeAssessLayer({ opacity = 0.9 }: { opacity?: number }) {
  const map = useMap()
  const { t, locale } = useI18n()
  const tRef = useRef(t)
  useEffect(() => { tRef.current = t }, [t])
  const [meta, setMeta] = useState<CompositeMeta | null>(null)
  const [cells, setCells] = useState<CompositeCells | null>(null)
  const [error, setError] = useState('')

  /* ---------------- 取数：先 meta，再逐格指标 ---------------- */
  useEffect(() => {
    let alive = true
    setError('')
    loadMeta()
      .then((m) => {
        if (!alive) return
        setMeta(m)
        return loadCells(m).then((c) => { if (alive) setCells(c) })
      })
      .catch((e: unknown) => { if (alive) setError(e instanceof Error ? e.message : String(e)) })
    return () => { alive = false }
  }, [])

  /* ---------------- 1. 叠加图 ---------------- */
  useEffect(() => {
    if (!isMapAlive(map) || !meta) return
    ensureLocBizPane(map)
    const layer = L.imageOverlay(`${BASE}composite_200m.png?v=${encodeURIComponent(meta.built_at)}`, meta.bounds, {
      pane: LOC_BIZ_PANE, opacity, interactive: false, zIndex: 3, alt: 'Composite assessment (200 m)',
    })
    layer.addTo(map)
    // 200 m 方格放大后保持方块边界，不做双线性模糊
    const img = layer.getElement()
    if (img) img.style.imageRendering = 'pixelated'
    return () => { layer.remove() }
  }, [map, meta, opacity])

  /* ---------------- 2. 点击一格 → 弹窗 ---------------- */
  useEffect(() => {
    if (!isMapAlive(map) || !meta || !cells) return
    let box: L.Polygon | null = null
    let current: L.Popup | null = null
    const clearBox = () => { if (box) { box.remove(); box = null } }

    const onClick = (e: L.LeafletMouseEvent) => {
      // 小区扇面在 preclick 里已命中时让路（见 mapDock.CELL_HIT_KEY）
      if ((e.originalEvent as (MouseEvent & Record<string, unknown>) | undefined)?.[CELL_HIT_KEY] != null) return
      const target = e.originalEvent?.target as Element | null
      if (target?.closest?.('.leaflet-interactive, .loc-cmp-legend, .loc-cov-legend, .loc-den-legend, .leaflet-popup, .loc-right-dock, #gis-layers-panel')) return
      const { ix, iy, cell } = locateCell(cells, e.latlng.lat, e.latlng.lng)
      const tt = tRef.current
      clearBox()
      box = L.polygon(cellCorners(ix, iy, cells.cellM), { color: '#111827', weight: 2, fill: false, interactive: false }).addTo(map)
      const popup = L.popup({ maxWidth: 340, autoPanPadding: [20, 20] })
        .setLatLng(e.latlng)
        .setContent(popupHtml(cell, ix, iy, meta, tt, numLocale(locale)))
      current = popup
      popup.on('remove', () => { if (current === popup) { current = null; clearBox() } })
      popup.openOn(map)
    }
    map.on('click', onClick)
    return () => {
      map.off('click', onClick)
      if (current) map.closePopup(current)
      clearBox()
    }
  }, [map, meta, cells, locale])

  return <CompositeLegend meta={meta} loading={!error && (!meta || !cells)} error={error} />
}

type TFn = (key: string, params?: Record<string, string | number>) => string

function popupHtml(c: CompositeCell | null, ix: number, iy: number, meta: CompositeMeta, t: TFn, nl: string): string {
  const row = (k: string, v: string) =>
    `<tr><td style="color:#6b7280;padding:1px 8px 1px 0;white-space:nowrap;vertical-align:top">${esc(k)}</td><td>${v}</td></tr>`
  const num = (v: number, d = 0) => v.toLocaleString(nl, { maximumFractionDigits: d })
  const head = (color: string, title: string, sub = '') =>
    `<div style="font-weight:600;margin-bottom:4px;display:flex;align-items:center;gap:6px">`
    + `<span style="width:10px;height:10px;border-radius:2px;background:${color};display:inline-block"></span>${esc(title)}</div>${sub}`
  if (!c) {
    return `<div style="font-size:12px;line-height:1.5">${head('#999', t('loc.cmp.popup.empty'))}`
      + `<div style="color:#6b7280">${esc(t('loc.cmp.popup.cell', { ix, iy }))}</div></div>`
  }
  const lm = meta.labels.find((l) => l.key === c.label)
  const km = (m: number) => (m >= 1000 ? `${num(m / 1000, 1)} km` : `${num(m)} m`)
  const rats = ['2G', '3G', '4G', '5G']
  const sites = rats.map((r, k) => `${r}: ${c.sitesInCell[k]} (${km(c.dist[k])})`).join('<br/>')
  const lc = c.lowConf
    ? `<div style="color:#b45309;margin-bottom:3px">${esc(t('loc.cmp.popup.lowConf', { n: meta.low_conf_n }))}</div>` : ''
  return `<div style="font-size:12px;line-height:1.5">`
    + head(rgb(lm?.rgba), t(`loc.cmp.lab.${c.label}`), lc)
    + `<table style="border-collapse:collapse">`
    + row(t('loc.cmp.popup.samples'), `${esc(num(c.samples))} · ${esc(t(`loc.cmp.cls.lvl.${c.user}`))}`)
    + row(t('loc.cmp.popup.rsrp'), c.rsrp == null ? esc(t('loc.cmp.cls.cov.nodata'))
      : `${esc(c.rsrp.toFixed(1))} dBm · ${esc(t(`loc.cmp.cls.cov.${c.cov}`))}`)
    + row(t('loc.cmp.popup.good'), c.goodShare == null ? '—' : `${esc(Math.round(c.goodShare * 100))}%`)
    + row(t('loc.cmp.popup.pop'), `${esc(num(c.pop))} · ${esc(t(`loc.cmp.cls.lvl.${c.popClass}`))}`)
    + row(t('loc.cmp.popup.popKm2'), esc(num(c.pop / ((meta.cell_m / 1000) ** 2))))
    + row(t('loc.cmp.popup.nearest'), `${esc(km(c.distAll))} · ${esc(t(`loc.cmp.cls.site.${c.site}`))}`)
    + row(t('loc.cmp.popup.sites1km', { r: num(meta.thresholds.dense_radius_m / 1000, 1) }), esc(c.sites1km))
    + row(t('loc.cmp.popup.sitesCell'), sites)
    + row(t('loc.cmp.popup.cellId'), esc(`${ix}, ${iy}`))
    + `</table></div>`
}

function CompositeLegend({ meta, loading, error }: { meta: CompositeMeta | null; loading: boolean; error: string }) {
  const map = useMap()
  const { t, locale } = useI18n()
  const host = useRightDock(map)
  const boxRef = useRef<HTMLDivElement | null>(null)
  /* 图例说明默认收起（2026-12-03 用户要求）：标题右侧一个「?」，点击才展开
     「浅色 = 低可信 / RSRP 分档 / 生成日期 / 点击提示 / 数据署名」五行说明。 */
  const [helpOpen, setHelpOpen] = useState(false)
  const helpId = 'loc-cmp-legend-help'

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    L.DomEvent.disableClickPropagation(el)
    L.DomEvent.disableScrollPropagation(el)
  }, [host])

  if (!host) return null
  const nl = numLocale(locale)
  const box: CSSProperties = {
    pointerEvents: 'auto', minWidth: 210, maxWidth: 270, padding: '7px 9px', borderRadius: 8,
    background: WH.cardBg, border: WH.cardBorder, boxShadow: '0 2px 8px rgba(0,0,0,0.16)',
    color: WH.text, fontSize: 11, lineHeight: 1.6,
  }
  const dim: CSSProperties = { color: WH.textDim }
  const btn: CSSProperties = {
    marginTop: 4, padding: '1px 8px', fontSize: 11, borderRadius: 4, cursor: 'pointer',
    border: WH.cardBorder, background: 'transparent', color: WH.text,
  }
  const helpBtn: CSSProperties = {
    width: 15, height: 15, padding: 0, borderRadius: '50%', flex: 'none',
    display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
    border: WH.cardBorder, background: 'transparent', color: WH.textDim,
    fontSize: 10, fontWeight: 700, lineHeight: 1, cursor: 'pointer',
  }
  return createPortal(
    <div ref={boxRef} className="loc-cmp-legend" style={box}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginBottom: 2 }}>
        <span style={{ fontWeight: 600 }}>{t('loc.cmp.title')}</span>
        <button
          type="button"
          style={helpBtn}
          aria-label={t('loc.cmp.help')}
          aria-expanded={helpOpen}
          aria-controls={helpOpen ? helpId : undefined}
          title={t('loc.cmp.help')}
          onClick={() => setHelpOpen((v) => !v)}
        >
          ?
        </button>
      </div>
      {loading && <div style={dim}>{t('loc.cmp.loading')}</div>}
      {error && <div style={{ color: '#d92d20' }}>{t('loc.cmp.error', { msg: error })}</div>}
      {meta && helpOpen && (
        <div id={helpId} style={{ margin: '2px 0 4px' }}>
          <div style={dim}>{t('loc.cmp.lowConf', { n: meta.low_conf_n, cells: meta.low_conf_cells.toLocaleString(nl) })}</div>
          <div style={dim}>{t('loc.cmp.rules', {
            good: meta.thresholds.good_dbm, weak: meta.thresholds.weak_dbm, near: meta.thresholds.near_m,
          })}</div>
          <div style={dim}>{t('loc.cmp.built', { date: meta.built_at.slice(0, 10) })}</div>
          <div style={dim}>{t('loc.cmp.clickHint')}</div>
          <div style={dim}>{t('loc.cmp.attrib')}</div>
        </div>
      )}
      {meta && meta.labels.map((l) => (
        <div key={l.key} title={t(`loc.cmp.hint.${l.key}`)} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{
            width: 14, height: 10, borderRadius: 2, flex: 'none', background: rgb(l.rgba),
            opacity: Math.max(0.35, (l.rgba[3] ?? 255) / 255), border: '1px solid rgba(0,0,0,0.25)',
          }} />
          <span style={{ flex: 1 }}>{t(`loc.cmp.lab.${l.key}`)}</span>
          <span style={dim}>{l.cells.toLocaleString(nl)}</span>
        </div>
      ))}
      {meta && (
        <button type="button" style={btn} onClick={() => map.fitBounds(meta.bounds, { padding: [30, 30] })}>
          {t('loc.cmp.fit')}
        </button>
      )}
    </div>,
    host,
  )
}
