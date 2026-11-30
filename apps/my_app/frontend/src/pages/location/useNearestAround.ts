/* ============================================================================
 * location/useNearestAround —— 「以某个位置点为中心」的派生数据
 * ============================================================================
 * 从 pages/LocationMap.tsx 抽出（该页 2026-11-30 加「默认不选位置」后到 512 行，
 * 超过 AGENTS 三.2 的 500 行上限）。这里只做**纯派生**，不发请求、不碰 DOM：
 *   · 最近一圈站点（ringOf：半径内取最近 N 个，不足 3 个自动扩圈）
 *   · 最近的 MW / 光纤链路（点到线段距离排序，取前 6 条）
 *   · 订阅者轨迹小区到位置点的距离（km）
 *
 * 2026-11-30 的关键约定：`location` 可以是 **null**（用户还没选位置，见
 * pages/LocationMap.tsx 顶部注释）。没有圆心就不该算距离、也不该显示
 * 「0 km」这种假数：ring / 链路列表一律给空，轨迹距离给 NaN（显示为 —）。
 * ========================================================================== */
import { useMemo } from 'react'

import type { Site, TopologyLink } from '../gismap/types'
import type { FiberLink } from './useLocationData'
import type { TrackCell } from './LocationMapView'
import {
  distanceToSegmentKm, haversineKm, isValidLatLon, ringOf, type LatLon,
} from './geo'

/** 地图上每类链路画几条（最近的那条恒在第一位） */
const LINK_DRAW_COUNT = 6

/** 「最近一圈站点」的输入点（站点对象用 lng，geo.ts 的通用算法用 lon）。 */
export type SitePoint = { site: Site; lat: number; lon: number }

/** 最近一圈的结果（`items` 已经拍平成 { site, km }，页面直接用）。 */
export type NearestRing = {
  items: { site: Site; km: number }[]
  radiusKm: number
  /** 是否因半径内站点不足 3 个而自动扩圈 */
  widened: boolean
  /** 用户原半径内实际有几个站点（扩圈提示用） */
  withinOriginal: number
}

/** 还没有位置点时的空结果（列表 / 地图都据它显示空态，而不是显示一个假位置）。 */
const EMPTY_RING: NearestRing = {
  items: [], radiusKm: 0, widened: false, withinOriginal: 0,
}

export function useNearestAround({
  location, sites, mwLinks, fiberLinks, trackCells, radiusKm, siteLimit,
}: {
  /** null = 用户还没选位置（默认全国视图） */
  location: LatLon | null
  sites: Site[]
  mwLinks: TopologyLink[]
  fiberLinks: FiberLink[]
  trackCells: TrackCell[]
  radiusKm: number
  siteLimit: number
}) {
  /* ringOf 需要 { lat, lon }；站点对象用的是 lng，这里显式转换一次，
     避免把「经度叫 lng 还是 lon」的差异扩散到 geo.ts 的通用算法里。 */
  const sitePoints = useMemo<SitePoint[]>(
    () => sites
      .filter((s) => isValidLatLon(Number(s.lat), Number(s.lng)))
      .map((s) => ({ site: s, lat: Number(s.lat), lon: Number(s.lng) })),
    [sites],
  )

  const ring = useMemo<NearestRing>(() => {
    if (!location) return EMPTY_RING
    const raw = ringOf(sitePoints, location, { radiusKm, limit: siteLimit })
    return { ...raw, items: raw.items.map((x) => ({ site: x.item.site, km: x.km })) }
  }, [sitePoints, location, radiusKm, siteLimit])

  /* 没有位置点时不取「最近的链路」：没有圆心就谈不上距离，
     空数组避免在列表里显示一批 0 km 的假结果。 */
  const mwNear = useMemo(() => {
    if (!location) return []
    return mwLinks
      .map((l) => ({
        link: l,
        km: distanceToSegmentKm(location, { lat: l.lat_a, lon: l.lng_a }, { lat: l.lat_b, lon: l.lng_b }),
      }))
      .sort((a, b) => a.km - b.km)
      .slice(0, LINK_DRAW_COUNT)
  }, [mwLinks, location])

  const fiberNear = useMemo(() => {
    if (!location) return []
    return fiberLinks
      .map((f) => ({
        link: f,
        km: distanceToSegmentKm(location, { lat: f.aLat, lon: f.aLon }, { lat: f.bLat, lon: f.bLon }),
      }))
      .sort((a, b) => a.km - b.km)
      .slice(0, LINK_DRAW_COUNT)
  }, [fiberLinks, location])

  const trackWithKm = useMemo(
    () => trackCells.map((c) => ({
      cell: c,
      /* 没有位置点就没有「距离」：NaN 交给 fmtKm 显示 —（不能写 0，0 会被读成
         「就在这个位置」，是假数据）。 */
      km: location ? haversineKm(location, { lat: c.lat, lon: c.lon }) : NaN,
    })),
    [trackCells, location],
  )

  return {
    ring,
    mwNear,
    fiberNear,
    nearestMw: mwNear[0]?.link ?? null,
    nearestFiber: fiberNear[0]?.link ?? null,
    trackWithKm,
  }
}
