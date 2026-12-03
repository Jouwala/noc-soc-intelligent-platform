/* ============================================================================
 * OLIB GIS 拓扑 —— 县界底衬
 * ============================================================================
 * 数据来自 GET /api/gis/county-boundaries（后端 1 小时缓存，15 个县的多边形）。
 * 做三件事：
 *   1. 画淡色虚线县界 + 极淡填充，让用户知道站点落在哪个县；
 *   2. 填充同时托出国土轮廓（底图没有 earth 图层，海洋与陆地同底色时国家形状
 *      只能靠道路辨认，全国视图把道路关掉后就看不出来了）；
 *   3. zoom ≥ NAME_MIN_ZOOM 时在县多边形质心放县名标签（小字 + 描边，不接交互）。
 *
 * 2026-12-03（用户要求「olibTopo_v2 的地图配置弄成跟 coverage 一样」）：
 * 本层的描边 / 填充 / 透明度 / 虚线 / 线宽，以及县名出现门槛，**逐项对齐
 * `?page=coverage` 的 location/CountyBoundaryLayer.tsx**（那里的常量是同一组值）。
 * 两处都写死而不是共用一个模块，是因为两个页面的县界实现方式不同
 * （本页是命令式 layerGroup + divIcon，位置页是声明式 Polygon + Tooltip），
 * 抽公共层会把「层级 / 命中断言」这些各自的约束混在一起；数值对齐即可。
 *   · 县名门槛 8.5 → 7.5：全国视图（门户里约 7.5–8.5 级、直开整页约 8.7）
 *     默认就能看到县名，此前默认 z8 一个县名都没有；再缩小到看不清时仍收起。
 *   · 描边/填充透明度调亮一档：此前深色主题下县界几乎看不见。
 * ========================================================================== */
import { useEffect } from 'react'
import L from 'leaflet'
import { isMapAlive, useMap } from '../../components/LeafletMap'

export interface CountyPolygon {
  name: string
  db_name?: string
  polygons: [number, number][][]
}

/** 描边 / 填充色（深色主题亮一档的蓝灰，浅色主题中性灰蓝）—— 与
 *  location/CountyBoundaryLayer.tsx 的 STROKE / FILL 同值。 */
const STROKE = { dark: '#5b7fb0', light: '#8b9bb0' }
const FILL = { dark: '#1c3552', light: '#e7eef6' }
const FILL_OPACITY = { dark: 0.45, light: 0.55 }
const WEIGHT = 1.3
const BORDER_OPACITY = 0.9
const DASH = '3 4'

/** 县名出现的最低缩放：全国视图即可见（理由见文件头）。 */
const NAME_MIN_ZOOM = 7.5

/** 取最大外环的坐标平均值作为标签落点（够用且不依赖 GIS 库）。 */
function centroidOf(county: CountyPolygon): [number, number] | null {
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

export default function CountyLayer({
  counties, isDark,
}: {
  counties: CountyPolygon[]
  isDark: boolean
}) {
  const map = useMap()

  useEffect(() => {
    if (!isMapAlive(map) || !counties.length) return
    const border = L.layerGroup().addTo(map)
    const labels = L.layerGroup()

    const stroke = isDark ? STROKE.dark : STROKE.light
    const fill = isDark ? FILL.dark : FILL.light
    const fillOpacity = isDark ? FILL_OPACITY.dark : FILL_OPACITY.light
    const textColor = isDark ? '#9fb3cf' : '#4b6178'
    const halo = isDark ? '#0a1428' : '#ffffff'

    for (const county of counties) {
      const rings = (county.polygons || []).filter((r) => Array.isArray(r) && r.length > 2)
      if (!rings.length) continue
      L.polygon(rings, {
        color: stroke,
        weight: WEIGHT,
        opacity: BORDER_OPACITY,
        dashArray: DASH,
        /* 极淡填充只用来托出国土轮廓：底图没有 earth 图层，
           不铺这一层时海洋与陆地同色，国家形状只能靠道路辨认。 */
        fill: true,
        fillColor: fill,
        fillOpacity,
        interactive: false,
      }).addTo(border)

      const c = centroidOf(county)
      if (!c) continue
      const html = `<span class="olibv2-county" style="color:${textColor};text-shadow:0 0 3px ${halo},0 0 3px ${halo}">`
        + `${county.name.toUpperCase()}</span>`
      L.marker(c, {
        icon: L.divIcon({ className: 'olibv2-county-icon', html, iconSize: [0, 0], iconAnchor: [0, 0] }),
        interactive: false,
        keyboard: false,
      }).addTo(labels)
    }

    const syncLabels = () => {
      if (!isMapAlive(map)) return
      if (map.getZoom() >= NAME_MIN_ZOOM) {
        if (!map.hasLayer(labels)) labels.addTo(map)
      } else if (map.hasLayer(labels)) {
        map.removeLayer(labels)
      }
    }
    syncLabels()
    map.on('zoomend', syncLabels)

    return () => {
      map.off('zoomend', syncLabels)
      labels.remove()
      border.remove()
    }
  }, [map, counties, isDark])

  return null
}
