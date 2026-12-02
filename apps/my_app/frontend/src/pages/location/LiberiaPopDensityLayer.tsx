/* ============================================================================
 * location/LiberiaPopDensityLayer —— 利比里亚人口密度栅格叠加层（两个版本，可同时开着对比）
 * ============================================================================
 *
 * km1  WorldPop 2020 UN-adjusted 1 km 人口密度（人/km²），WGS84，
 *      https://hub.worldpop.org/geodata/summary?id=47186 ，CC BY 4.0。
 *      资产 public/layers/liberia_pd_2020_1km.png（494×505）。
 * hrsl Meta × CIESIN High Resolution Settlement Layer（HRSL）2020，约 30 m 人数，
 *      按 6×6 求和成约 185 m 格（0.001667°），除以格面积换成人/km²，CC BY 4.0。
 *      资产 public/layers/liberia_pd_2020_200m_hrsl.png（2470×2512），
 *      用 1 km 栅格的国界做掩膜，不含邻国。
 * 两个 PNG 同一色阶：YlOrRd，对数 1~10000 人/km²，<1 人/km² 与国界外透明。
 * 画法：L.imageOverlay 贴到 locBizPane（zIndex 1 / 2，压在「用户分布」之下），
 *   不接收点击；图例停靠在右下角 mapDock，与其它图层同一套。
 * ========================================================================== */
import { useEffect, useRef } from 'react'
import type { CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import L from 'leaflet'

import { isMapAlive, useMap } from '../../components/LeafletMap'
import { useI18n } from '../../i18n'
import { WH } from '../../theme'
import { ensureLocBizPane, LOC_BIZ_PANE, useRightDock } from './mapDock'

type Variant = 'km1' | 'hrsl'

/** bounds 为 [[south, west], [north, east]]，取自各自栅格的范围。 */
const VARIANTS: Record<Variant, { url: string; bounds: L.LatLngBoundsLiteral; z: number; alt: string; k: string }> = {
  km1: {
    url: `${import.meta.env.BASE_URL}layers/liberia_pd_2020_1km.png`,
    bounds: [
      [4.3495835220576735, -11.484583288675935],
      [8.557916838557674, -7.367916638475935],
    ],
    z: 1,
    alt: 'Liberia population density (WorldPop 2020, 1 km)',
    k: 'loc.lbrpd.',
  },
  hrsl: {
    url: `${import.meta.env.BASE_URL}layers/liberia_pd_2020_200m_hrsl.png`,
    bounds: [
      [4.355138888835013, -11.485138888753367],
      [8.541805555505046, -7.36847222208339],
    ],
    z: 2,
    alt: 'Liberia population density (Meta HRSL 2020, ~185 m)',
    k: 'loc.lbrpdhi.',
  },
}
const RAMP_CSS =
  'linear-gradient(to right,#ffeda0,#fed976,#feb24c,#fd8d3c,#fc4e2a,#e31a1c,#bd0026,#800026)'

export function LiberiaPopDensityLayer({ variant = 'km1', opacity = 0.85 }: { variant?: Variant; opacity?: number }) {
  const map = useMap()
  const v = VARIANTS[variant]

  useEffect(() => {
    if (!isMapAlive(map)) return
    ensureLocBizPane(map)
    const layer = L.imageOverlay(v.url, v.bounds, {
      pane: LOC_BIZ_PANE,
      opacity,
      interactive: false,
      zIndex: v.z,
      alt: v.alt,
    })
    layer.addTo(map)
    // 栅格放大后保持方块边界，不做双线性模糊
    const img = layer.getElement()
    if (img) img.style.imageRendering = 'pixelated'
    return () => { layer.remove() }
  }, [map, opacity, v])

  return <LiberiaPopLegend variant={variant} />
}

function LiberiaPopLegend({ variant }: { variant: Variant }) {
  const map = useMap()
  const { t } = useI18n()
  const host = useRightDock(map)
  const boxRef = useRef<HTMLDivElement | null>(null)
  const v = VARIANTS[variant]

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    L.DomEvent.disableClickPropagation(el)
    L.DomEvent.disableScrollPropagation(el)
  }, [host])

  if (!host) return null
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
  return createPortal(
    <div ref={boxRef} className={`loc-lbrpd-legend loc-lbrpd-legend-${variant}`} style={box}>
      <div style={{ fontWeight: 600, marginBottom: 2 }}>{t(`${v.k}title`)}</div>
      <div style={{ height: 8, borderRadius: 4, background: RAMP_CSS, margin: '2px 0 1px' }} />
      <div style={{ display: 'flex', justifyContent: 'space-between', ...dim }}>
        <span>1</span><span>10</span><span>100</span><span>1,000</span><span>10,000+</span>
      </div>
      <div style={dim}>{t(`${v.k}unit`)}</div>
      <div style={dim}>{t(`${v.k}attrib`)}</div>
      <button type="button" style={btn} onClick={() => map.fitBounds(v.bounds, { padding: [30, 30] })}>
        {t(`${v.k}fit`)}
      </button>
    </div>,
    host,
  )
}