/* ============================================================================
 * location/LocationCenterController —— 位置地图的视野控制（不渲染任何 DOM）
 * ============================================================================
 * 2026-12-06 从 LocationMapView.tsx 抽出：该文件在加「CCH Location 页签初始
 * 放大一级」时已到 530 行，超过 AGENTS 三.2 的 500 行上限。本组件与画布上
 * 的站点 / 链路 / 图例无关，只负责「什么时候把地图移到哪、缩放到哪」，
 * 是天然可独立的一块视图控制逻辑。
 *
 * 四条职责（与抽取前逐行一致）：
 *   1. 位置点变化 → 以该点为中心，zoom 夹在 9~14；
 *   2. 没有位置点 → 等一拍后 fitBounds 全国；
 *   3. 「全览」fitToken 变化 → 有位置点时 fit 到全部业务点；
 *   4. 订阅者轨迹到手 → 自动 fit 到轨迹小区。
 * 另有容器尺寸变化时 invalidateSize（flex 布局里画布尺寸会晚到）。
 *
 * CCH 的 `?locmap=1` 用 `initialZoomDelta=1`：全国 fitBounds 之后再放大一级，
 * 等价于点一次 Leaflet 的 +（zoomDelta 默认 1）。只在初始取景生效；之后用户
 * 拖动 / 缩放、查号码后的轨迹取景都不受影响。
 * ========================================================================== */
import { useEffect, useRef } from 'react'

import { isMapAlive, useMap } from '../../components/LeafletMap'
import { LIBERIA_BOUNDS, type LatLon } from './geo'

/** 轨迹点的最小形状：控制器只用到 key / 经纬度，不依赖 TrackCell 的其余字段。
 *  这样本文件不需要 import LocationMapView 的类型（否则会形成循环依赖）。 */
type TrackPoint = { key: string; lat: number; lon: number }

export default function LocationCenterController({
  center, fitToken, bounds, trackCells, initialZoomDelta,
}: {
  /** null = 还没有位置点（默认 / 清空后）：只做全国取景，不画半径圈与位置点 */
  center: LatLon | null
  fitToken: number
  bounds: [number, number][]
  trackCells: readonly TrackPoint[]
  /** 首次「无位置点」取景后再放大几级（默认 0）。CCH Location 页签
   *  （`?locmap=1`）用 1 —— 用户要求「地图比现在大一号，像点一次 +」。 */
  initialZoomDelta: number
}) {
  const map = useMap()
  const lat = center?.lat ?? null
  const lon = center?.lon ?? null
  useEffect(() => {
    if (lat == null || lon == null) return
    map.setView([lat, lon], Math.max(9, Math.min(14, map.getZoom())), { animate: false })
    // 只在位置点变化时重置视野；zoom 变化交给用户
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lat, lon, map])

  /* 没有位置点时把视野放到全国（打开页面默认就是这种状态，见 pages/LocationMap.tsx
     的 DEFAULT 注释）。等一拍再 fit：MapContainer 的容器尺寸在 flex 布局里可能还没定，
     此时 fitBounds 会按 0 宽高算出一个错误缩放（与下面 invalidateSize 同一原因）。
     `initialZoomDelta` 在 fit 之后追加一次整数级放大：等价于用户点一次 Leaflet 的
     + 控件（zoomDelta 默认 1），用于 CCH Location 页签那块很小的画布。 */
  useEffect(() => {
    if (center) return
    const t = window.setTimeout(() => {
      if (!isMapAlive(map)) return
      map.fitBounds(LIBERIA_BOUNDS as any, { padding: [20, 20], animate: false })
      if (initialZoomDelta) {
        map.setZoom(map.getZoom() + initialZoomDelta, { animate: false })
      }
    }, 120)
    return () => window.clearTimeout(t)
  }, [center, map, initialZoomDelta])

  useEffect(() => {
    if (fitToken <= 0) return
    if (center && bounds.length) {
      map.fitBounds(bounds as any, { padding: [36, 36], maxZoom: 13 })
    } else if (!center) {
      map.fitBounds(LIBERIA_BOUNDS as any, { padding: [20, 20] })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitToken, map])

  useEffect(() => {
    // 容器尺寸在 flex 里会晚到，侧栏变宽也会改画布；不 invalidate 会半屏灰
    const el = map.getContainer()
    let frame = 0
    const bump = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => { if (isMapAlive(map)) map.invalidateSize() })
    }
    const t = window.setTimeout(bump, 80)
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(bump) : null
    ro?.observe(el)
    return () => { window.clearTimeout(t); cancelAnimationFrame(frame); ro?.disconnect() }
  }, [map])

  /* 订阅者轨迹到手后**自动把视野放到轨迹上**（2026-11-23 用户要求：
     「Subscriber track 应该放到地图上」）。此前只把点画出来、地图仍停在
     位置点那圈；用户输了号码却看不到点，尤其号码在别的城市时。
     · 用「小区 key 串」判断是否换了一批结果：同一批不重复 fit（否则用户
       每次开抽屉/重渲染都会被拽回原位）；
     · 只 fit 轨迹本身（不是全图层），单个小区时 setView 到 14 级；
     · 用户之后手动拖动/缩放不受影响，直到下一次查询返回不同的小区集合。 */
  const trackSig = trackCells.map((c) => c.key).join('|')
  const fittedRef = useRef('')
  useEffect(() => {
    if (!trackSig) { fittedRef.current = ''; return }
    if (fittedRef.current === trackSig) return
    fittedRef.current = trackSig
    const pts: [number, number][] = trackCells.map((c) => [c.lat, c.lon])
    if (!pts.length) return
    if (pts.length === 1) map.setView(pts[0], Math.max(14, map.getZoom()), { animate: false })
    else map.fitBounds(pts as any, { padding: [60, 60], maxZoom: 14 })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [trackSig, map])
  return null
}
