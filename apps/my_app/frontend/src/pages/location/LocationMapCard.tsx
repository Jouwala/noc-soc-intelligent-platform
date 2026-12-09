/* ============================================================================
 * location/LocationMapCard —— 位置页的地图卡（只放地图画布）
 * ============================================================================
 * 从 pages/LocationMap.tsx 拆出（该页 537 行，超过 AGENTS 三.2 的 500 行上限）。
 * 卡片里只剩地图画布（LocationMapView，图例在画布左下角）。
 *   · 「查询订阅者」2026-12-01 起改到左侧栏最上方的 SubscriberSearchCard，
 *     不再浮在地图上。
 *   · （2026-11-25 起不再在地图上显示「按经纬度定位」搜索窗：用户要求去掉，
 *     右下角留给图层图例；按坐标定位用左侧栏控制条的「应用坐标」，窄屏时控制条在地图上方）
 *
 * ⚠️ 2026-11-30（用户要求「location 页签里面不要显示 Find subscriber 和 legend」）：
 *   `bare`（= 门户 iframe 的 `?maponly=1`，只留铺满的画布）隐去画布左下角的图例。
 *   搜索卡本来就不在这张地图卡里，门户页签也不渲染左侧栏，所以 Find subscriber
 *   不会出现在页签上。完整页 `/myapp/?page=location` 在左侧栏显示搜索卡。
 * ⚠️ 2026-12-03（用户要求「LAYERS 和 Legend 隐藏掉不显示」）：完整页
 *   （`?page=location`，`hideChrome`）连左上 LAYERS 与左下站点图例一起隐去；
 *   右上「工参」保留。Coverage&User / maponly（`bare` 且非 hideChrome）仍显示 LAYERS。
 * ⚠️ 2026-12-04：`?locmap=1`（CCH Location 页签）同时传 `bare` 与 `hideChrome`：
 *   铺满画布、无侧栏，但画布形态与完整页相同（无 LAYERS，RSRP 默认关）。
 * 取数、选中态、抽屉仍由页面持有；本组件只接收 props 并回调。
 * ========================================================================== */
import { Spin, Typography } from 'antd'

import { useI18n } from '../../i18n'
import { useIsMobile } from '../../theme'
import { CardBase } from '../../components/cards'
import type { Site, TopologyLink } from '../gismap/types'
import { fmtLatLon } from './geo'
import { LocationMapView, type RingSite, type TrackCell } from './LocationMapView'
import type { PhoneSearchOverlayProps } from './PhoneSearchOverlay'
import type { SearchSite } from './LocationSearchBox'
import type { FiberLink } from './useLocationData'

const { Text } = Typography

export default function LocationMapCard({
  center, radiusKm, ringSites, mwLinks, fiberLinks, nearestMw, nearestFiber,
  trackCells, fitToken, loadingSites, onSite, onMw, onFiber, onTrack,
  bare = false, hideChrome = false, initialZoomDelta = 0, phoneSearch, siteSearch,
}: {
  /** null = 默认不选位置（全国视图）；卡头不再显示经纬度与半径 */
  center: { lat: number; lon: number } | null
  radiusKm: number
  ringSites: RingSite[]
  mwLinks: TopologyLink[]
  fiberLinks: FiberLink[]
  nearestMw: TopologyLink | null
  nearestFiber: FiberLink | null
  trackCells: TrackCell[]
  fitToken: number
  /** 首次站点加载中（还没有任何站点）时先显示转圈，避免空地图闪一下 */
  loadingSites: boolean
  onSite: (site: Site) => void
  onMw: (link: TopologyLink) => void
  onFiber: (link: FiberLink) => void
  onTrack: () => void
  /** 地图上的坐标搜索窗已去掉（见文件头）；保留为可选参数，调用方不必改。
   *  组件 CoordinateSearchOverlay.tsx 仍在，需要时把它加回下方 canvas 即可。 */
  coord?: {
    latText: string
    lonText: string
    onLatText: (v: string) => void
    onLonText: (v: string) => void
    onApply: () => void
    error: string
  }
  /** 只留地图画布，不套卡片与标题（maponly / coverage / locmap）。
   *  2026-11-30 起 maponly 还用它隐去左下站点图例。查询订阅者不在这张卡上。 */
  bare?: boolean
  /** 不画左上 LAYERS 与左下站点图例（2026-12-03 用户要求）。
   *  完整页与 locmap=1 为 true；maponly / coverage 为 false（仍显示 LAYERS）。 */
  hideChrome?: boolean
  /** 全国取景后再放大几级；CCH 的 `?locmap=1` 传 1（见 LocationMapView 的同名 props）。 */
  initialZoomDelta?: number
  /** CCH Location 页签的「搜索电话」浮层；只在该入口传，见 PhoneSearchOverlay 文件头。 */
  phoneSearch?: PhoneSearchOverlayProps
  /** 完整页地图左上角的站点搜索框（2026-12-09）；只在 `?page=location` 传，
   *  判定见 locationEmbed.ts::locationShowsSiteSearch。 */
  siteSearch?: { onPick: (site: SearchSite) => void }
}) {
  const { t } = useI18n()
  const isMobile = useIsMobile()

  const canvas = (
    <div style={{ position: 'relative', flex: '1 1 auto', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
      {loadingSites ? (
        <div style={{ height: '100%', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <Spin />
        </div>
      ) : (
        <LocationMapView
          center={center}
          radiusKm={radiusKm}
          ringSites={ringSites}
          mwLinks={mwLinks}
          fiberLinks={fiberLinks}
          nearestMw={nearestMw}
          nearestFiber={nearestFiber}
          trackCells={trackCells}
          fitToken={fitToken}
          onSite={onSite}
          onMw={onMw}
          onFiber={onFiber}
          onTrack={onTrack}
          bare={bare}
          hideChrome={hideChrome}
          initialZoomDelta={initialZoomDelta}
          phoneSearch={phoneSearch}
          siteSearch={siteSearch}
        />
      )}
    </div>
  )

  if (bare) {
    return (
      <div style={{
        /* 父级（LocationMap 的 mapOnly 分支）已给确定高度：直开用 --wh-page-min-height，
           嵌入用 100vh。这里再写 100vh 会让直开页多出 Header 高度，右下角停靠区掉到
           视口下方（2026-12-03 默认折叠的「按州统计」标题条因此看不见）。 */
        width: '100%', height: '100%', margin: 0, padding: 0,
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}>
        {canvas}
      </div>
    )
  }

  return (
    <CardBase
      title={<span>{t('loc.map.title')}</span>}
      extra={
        <Text type="secondary" style={{ fontSize: 12 }}>
          {isMobile
            ? t('loc.map.offlineShort')
            : (
              <>
                {center
                  ? <>{fmtLatLon(center)} · {t('loc.map.radiusPlain', { r: radiusKm })}</>
                  : <>{t('loc.map.noLocation')}</>}
                {' · '}{t('loc.map.offline')}
                {trackCells.length > 0 ? ` · ${t('loc.map.trackShown', { n: trackCells.length })}` : ''}
              </>
            )}
        </Text>
      }
      className="loc-map-card"
      style={{ height: '100%', flex: '1 1 auto', minHeight: 0, display: 'flex', flexDirection: 'column' }}
      bodyStyle={{ padding: 0, flex: '1 1 auto', minHeight: 0, display: 'flex', overflow: 'hidden' }}
    >
      {canvas}
    </CardBase>
  )
}
