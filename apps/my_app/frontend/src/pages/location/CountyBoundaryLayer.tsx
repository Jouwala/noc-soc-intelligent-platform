/* ============================================================================
 * location/CountyBoundaryLayer —— 位置页的县（州）界底衬
 * ============================================================================
 * 2026-11-30 用户要求「地图要显示州的边界」。利比里亚的一级行政区是
 * county（本仓库手册统一译作「县」，用户口语中的「州」= 这里的 county），
 * 数据直接复用 `/gis/county-boundaries`（GIS / 人员 / 丢包 / ipt / OLIB 拓扑
 * 五处同一份静态 GeoJSON，后端缓存 1 小时、前端 `cachedGet` 30 s）：
 *   15 个 county 多边形，已是 [lat, lng]，不需要前端再投影。
 *
 * 为什么除了描边还要一层**很淡的填充**：
 *   本机 PMTiles 瓦片（`config-basic.json`）只有 place / transportation /
 *   water / waterway / poi / building，**没有 earth 图层**；地名与道路默认
 *   关闭时，「陆地」和「海洋」共用同一个瓦片底色，深色主题下整张图是一片
 *   近乎纯黑的面板 —— 用户的原话就是「看不到任何地图」。县多边形连起来
 *   正好画出国土轮廓：淡填充托出陆地、虚线描出县界，深浅主题都靠这层把
 *   地图「立」起来。同类做法见 `networkTopologyV2/CountyLayer.tsx`。
 *
 * 层级与命中（2026-12-01 用户要求「州边界放在最下面，不要遮挡业务图层」）：
 *   · 多边形放在 locCountyPane（z 250）：高于 PMTiles 底图（tilePane 200），
 *     低于覆盖 / 用户分布 / 小区（locBizPane 320）和站点 / 链路（overlayPane 400）。
 *     此前多边形在默认 overlayPane，半透明填充会盖住 tilePane 里的业务瓦片，
 *     且数据晚到时后挂上的 SVG 还会压住已经画好的站点与链路。
 *   · `interactive: false` + pane `pointer-events: none` —— 不拦点击
 *     （人员页 2026-10-21 的命中链事故就是县界可交互）；
 *   · 县名在 locCountyLabelPane（z 260）：紧贴州界，仍低于业务图层。
 *     zoom ≥ NAME_MIN_ZOOM 时挂载。样式复用 `.gis-county-label`，不为本页另写 CSS。
 * ========================================================================== */
import { useEffect, useMemo, useState } from 'react'

import api from '../../api'
import { cachedGet } from '../../cache'
import { Marker, Pane, Polygon, Tooltip, isMapAlive, useMap } from '../../components/LeafletMap'
import type { CountyBoundary } from '../gismap/types'
import {
  LOC_BIZ_PANE, LOC_BIZ_PANE_Z, LOC_COUNTY_LABEL_PANE, LOC_COUNTY_LABEL_Z,
  LOC_COUNTY_PANE, LOC_COUNTY_PANE_Z,
} from './mapDock'

/** 县界线 / 填充色（深色主题用亮一档的蓝灰，浅色主题用中性灰蓝） */
const STROKE = { dark: '#5b7fb0', light: '#8b9bb0' }
const FILL = { dark: '#1c3552', light: '#e7eef6' }
const FILL_OPACITY = { dark: 0.45, light: 0.55 }

/** 县名出现的最低缩放。
 *  2026-12-01：原先 8.5。直开整页时 fitBounds(全国) 大约 8.7，能看到县名；
 *  门户 GIS Map 栏高 860px、宽更窄，同一取景大约 8.1，县名被门槛切掉。
 *  降到 7.5，门户默认全国视图就有县名；再缩小到看不清时仍收起。 */
const NAME_MIN_ZOOM = 7.5

/** 县名 pane 必须显式给 z-index（Leaflet 兜底 createPane 不带 z-index）。
 *  数值见 mapDock.ts：高于州界填充、低于覆盖 / 小区 / 站点。 */

/** 取最大外环的坐标平均值作为标签落点（与 OLIB 拓扑页同一近似算法，够用）。 */
function centroidOf(county: CountyBoundary): [number, number] | null {
  let best: [number, number][] | null = null
  for (const ring of county.polygons || []) {
    if (Array.isArray(ring) && ring.length > (best?.length ?? 0)) best = ring
  }
  if (!best?.length) return null
  let lat = 0
  let lng = 0
  for (const p of best) {
    lat += p[0]
    lng += p[1]
  }
  return [lat / best.length, lng / best.length]
}

export function CountyBoundaryLayer({ isDark }: { isDark: boolean }) {
  const map = useMap()
  const [counties, setCounties] = useState<CountyBoundary[]>([])
  const [zoom, setZoom] = useState(() => (map && isMapAlive(map) ? map.getZoom() : 0))

  /* 县界是装饰层：失败就静默跳过（地图主体仍可用），但控制台留下原因 ——
     静默到连日志都没有，会让人以为「这个县本来就没有边界」。 */
  useEffect(() => {
    let alive = true
    cachedGet('gis:county-boundaries', () => api.get('/gis/county-boundaries'))
      .then(res => { if (alive) setCounties(res.data?.counties || []) })
      .catch(err => {
        console.error('[location] county boundaries failed:',
          err?.response?.status, err?.response?.data || err)
        if (alive) setCounties([])
      })
    return () => { alive = false }
  }, [])

  /* 县名只在放大后出现：跟 zoomend 走，不随拖动重算。 */
  useEffect(() => {
    if (!isMapAlive(map)) return
    const sync = () => setZoom(map.getZoom())
    sync()
    map.on('zoomend', sync)
    return () => { map.off('zoomend', sync) }
  }, [map])

  const labels = useMemo(() => {
    if (zoom < NAME_MIN_ZOOM) return []
    return counties
      .map(c => ({ c, at: centroidOf(c) }))
      .filter((x): x is { c: CountyBoundary; at: [number, number] } => !!x.at)
  }, [counties, zoom])

  const stroke = isDark ? STROKE.dark : STROKE.light
  const fill = isDark ? FILL.dark : FILL.light
  const fillOpacity = isDark ? FILL_OPACITY.dark : FILL_OPACITY.light

  return (
    <>
      <Pane name={LOC_COUNTY_PANE} style={{ zIndex: LOC_COUNTY_PANE_Z, pointerEvents: 'none' }} />
      <Pane name={LOC_BIZ_PANE} style={{ zIndex: LOC_BIZ_PANE_Z }} />
      <Pane name={LOC_COUNTY_LABEL_PANE} style={{ zIndex: LOC_COUNTY_LABEL_Z }} />
      {counties.map(c => (
        <Polygon
          key={`loc-county-${c.name}`}
          positions={c.polygons as any}
          pathOptions={{
            pane: LOC_COUNTY_PANE,
            color: stroke,
            fillColor: fill,
            fillOpacity,
            weight: 1.3,
            opacity: 0.9,
            /* 细虚线：与「搜索半径」的粗虚线区分开，一眼能看出哪条是半径圈 */
            dashArray: '3 4',
            interactive: false,
          }}
        />
      ))}
      {labels.map(({ c, at }) => (
        <Marker key={`loc-county-lb-${c.name}`} position={at} interactive={false}>
          <Tooltip permanent direction="center" className="gis-county-label" pane={LOC_COUNTY_LABEL_PANE}>
            <span style={{ fontSize: 11, fontWeight: 600, letterSpacing: '0.04em' }}>
              {c.name.toUpperCase()}
            </span>
          </Tooltip>
        </Marker>
      ))}
    </>
  )
}
