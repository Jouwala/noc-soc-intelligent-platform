/* ============================================================================
 * OLIB GIS 拓扑 —— 地图容器
 * ============================================================================
 * 复用项目既有 Leaflet 封装 + 自托管 PMTiles 底图（与 ?page=gis 同一套技术），
 * 不引入任何新的地图依赖、不访问公网瓦片。
 *
 * 图层自下而上：PMTiles 底图（自托管）→ 县界 → 骨干链路示意线 → 站点/聚合。
 *
 * 2026-12-03（用户要求「olibTopo_v2 的地图配置弄成跟 coverage 一样」）：
 * 底图与县界配置**逐项对齐** `?page=coverage`（location/LocationMapView）：
 *   · 注记不再整层关闭 —— 改由 AUTO_BASEMAP_DETAIL 按缩放放行：道路与村镇名
 *     z10 起、小地名 z12 起，缩回全国自动消失（此前 showLabels=false，
 *     全国视图一个地名都没有，只有瓦片里的城市灰点）；
 *   · 关掉 z0~z7 的城市点（showPlaces=false）—— 此前默认开着，全国视图里那批
 *     灰点会被读成「这里有站点」，而本站点本来另有一套形状编码
 *     （紫环/蓝菱形/红点/灰点，见 GeoTopologyLayer）；
 *   · 画布底色跟底图配色走（MapCanvasBackground，与位置页同一组件）——
 *     此前写 `var(--wh-page-bg)`，深色主题下瓦片未到时是一块与底图不一致的底色；
 *   · 县界的描边/填充/透明度与县名出现的缩放门槛见 CountyLayer（与
 *     location/CountyBoundaryLayer 同值，NAME_MIN_ZOOM=7.5）。
 * 初始视野**没有**跟着改：coverage 是全国 fitBounds，本页仍居中 z8 —— 2026-12-03
 * 用户只要求对齐底图与县界配置，没要求改取景。
 * ========================================================================== */
import { useEffect, useState } from 'react'
import { MapContainer, useMap } from '../../components/LeafletMap'
import api from '../../api'
import { cachedGet } from '../../cache'
import {
  BASEMAP_MAX_ZOOM, BASEMAP_PMTILES_URL,
} from '../gismap/basemap'
import { PmtilesLayer } from '../gismap/PmtilesLayer'
import { AUTO_BASEMAP_DETAIL } from '../gismap/pmtilesPaint'
import { MapCanvasBackground } from '../location/MapCanvasBackground'
import CountyLayer, { type CountyPolygon } from './CountyLayer'
import GeoTopologyLayer from './GeoTopologyLayer'
import type { CoreLinkType } from '../networkTopology/topologyData'
import type { FiberLink, GeoLink, GeoSite, LinkSelection } from './types'

export const LB_CENTER: [number, number] = [6.35, -9.5]
export const LB_ZOOM = 8

function MapLimits() {
  const map = useMap()
  useEffect(() => {
    map.setMinZoom(6)
    map.setMaxZoom(BASEMAP_MAX_ZOOM)
  }, [map])
  return null
}

function MapReset({ token }: { token: number }) {
  const map = useMap()
  useEffect(() => {
    if (!token) return
    map.setView(LB_CENTER, LB_ZOOM)
  }, [token, map])
  return null
}

export interface GeoTopologyMapProps {
  sites: GeoSite[]
  links: GeoLink[]
  fiberLinks: FiberLink[]
  selected: GeoSite | null
  focus: { index: number; token: number; zoom?: number } | null
  resetToken: number
  isDark: boolean
  onSelect: (index: number) => void
  typeLabel: (site: GeoSite) => string
  clusterLabel: (count: number) => string
  linkTypeLabel: (type: CoreLinkType) => string
  selectedLink: LinkSelection | null
  onSelectLink: (sel: LinkSelection | null) => void
}

export default function GeoTopologyMap({
  sites, links, fiberLinks, selected, focus, resetToken, isDark, onSelect,
  typeLabel, clusterLabel, linkTypeLabel, selectedLink, onSelectLink,
}: GeoTopologyMapProps) {
  const [counties, setCounties] = useState<CountyPolygon[]>([])

  useEffect(() => {
    let alive = true
    cachedGet<{ counties?: CountyPolygon[] }>(
      'gis:county-boundaries',
      () => api.get('/gis/county-boundaries'),
      30 * 60 * 1000,
    )
      .then((res) => {
        if (alive) setCounties(Array.isArray(res.data?.counties) ? res.data.counties : [])
      })
      .catch((err: unknown) => {
        /* 县界只是底衬：失败不影响站点/链路，不弹错；留一条 warn 便于排查。 */
        console.warn('[olibV2] 县界加载失败，地图主体继续渲染', err)
      })
    return () => { alive = false }
  }, [])

  return (
    <MapContainer
      center={LB_CENTER}
      zoom={LB_ZOOM}
      className={`olibv2-map${isDark ? ' is-dark' : ''}`}
      style={{ position: 'absolute', inset: 0 }}
    >
      {/* 画布底色与底图配色同源（位置页 coverage 同一组件），避免深色主题下
          瓦片未到时露出 Leaflet 默认的浅灰底。 */}
      <MapCanvasBackground isDark={isDark} />
      <PmtilesLayer
        url={BASEMAP_PMTILES_URL}
        isDark={isDark}
        maxZoom={BASEMAP_MAX_ZOOM}
        /* 注记与道路由 AUTO_BASEMAP_DETAIL 的门槛按缩放放行，不再整层关闭 ——
           与 ?page=coverage 同一套配置（2026-12-03）。 */
        showLabels
        showRoads
        detailFloors={AUTO_BASEMAP_DETAIL}
        /* 站点自己有形状编码，瓦片里的城市点会被读成站点，故不画。 */
        showPlaces={false}
      />
      <MapLimits />
      <MapReset token={resetToken} />
      <CountyLayer counties={counties} isDark={isDark} />
      <GeoTopologyLayer
        sites={sites}
        links={links}
        fiberLinks={fiberLinks}
        selected={selected}
        focus={focus}
        onSelect={onSelect}
        typeLabel={typeLabel}
        clusterLabel={clusterLabel}
        linkTypeLabel={linkTypeLabel}
        selectedLink={selectedLink}
        onSelectLink={onSelectLink}
        isDark={isDark}
      />
    </MapContainer>
  )
}
