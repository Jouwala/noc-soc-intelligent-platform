/* ============================================================================
 * location/LocationMapCard —— 位置页的地图卡（地图 + 查询订阅者搜索窗）
 * ============================================================================
 * 从 pages/LocationMap.tsx 拆出（该页 537 行，超过 AGENTS 三.2 的 500 行上限）。
 * 卡片里只有两件事：
 *   · 地图画布（LocationMapView，图例在画布左下角）
 *   · 右上角「查询订阅者」手机号搜索窗
 *   · （2026-11-25 起不再在地图上显示「按经纬度定位」搜索窗：用户要求去掉，
 *     右下角留给图层图例；按坐标定位用右侧控制条的「应用坐标」，窄屏时控制条在地图下方）
 *
 * ⚠️ 2026-11-30（用户要求「location 页签里面不要显示 Find subscriber 和 legend」）：
 *   `bare`（= 门户 iframe 的 `?maponly=1`，只留铺满的画布）**同时隐去**上面两件浮层 ——
 *   搜索窗（Find subscriber）与画布左下角的图例。门户的地图栏 Location 页签与
 *   CCH 面板的 User Location 页签都嵌这一形态，面板本身很窄，两件浮层会盖住地图；
 *   完整页 `/myapp/?page=location` 不受影响，照常显示。
 * 取数、选中态、抽屉仍由页面持有；本组件只接收 props 并回调。
 *
 * 浮层必须放在显式的 position:relative 容器里（不能用 Card body 自身）：
 * antd 版本差异下 body 的定位会被忽略，浮层会相对整张卡定位、盖住卡头标题。
 * ========================================================================== */
import { Spin, Typography } from 'antd'

import { useI18n } from '../../i18n'
import { useIsMobile } from '../../theme'
import { CardBase } from '../../components/cards'
import type { Site, TopologyLink } from '../gismap/types'
import { fmtLatLon } from './geo'
import { LocationMapView, type RingSite, type TrackCell } from './LocationMapView'
import SubscriberSearchOverlay from './SubscriberSearchOverlay'
import type { FiberLink } from './useLocationData'
import type { VmaxRange } from '../vmaxWindow'

const { Text } = Typography

export default function LocationMapCard({
  center, radiusKm, ringSites, mwLinks, fiberLinks, nearestMw, nearestFiber,
  trackCells, fitToken, loadingSites, onSite, onMw, onFiber, onTrack,
  sub, bare = false,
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
  sub: {
    msisdn: string
    onMsisdnChange: (v: string) => void
    onSearch: () => void
    loading: boolean
    diagLoading: boolean
    searched: boolean
    resultMsisdn?: string
    cellCount: number
    missing: number
    hasResult: boolean
    onOpen: () => void
    range: VmaxRange
    onRangeChange: (r: VmaxRange) => void
  }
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
  /** 门户 GIS Map 的 Location 页签（?maponly=1）：只留地图画布，不套卡片与标题，
   *  也不渲染「查询订阅者」搜索窗与画布图例（2026-11-30 用户要求） */
  bare?: boolean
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
        />
      )}

      {/* 手机号搜索窗：右上角。门户页签（bare）不渲染 —— 理由见文件头。 */}
      {!bare && (
        <SubscriberSearchOverlay
          msisdn={sub.msisdn}
          onMsisdnChange={sub.onMsisdnChange}
          onSearch={sub.onSearch}
          loading={sub.loading}
          diagLoading={sub.diagLoading}
          searched={sub.searched}
          resultMsisdn={sub.resultMsisdn}
          cellCount={sub.cellCount}
          missing={sub.missing}
          hasResult={sub.hasResult}
          onOpen={sub.onOpen}
          range={sub.range}
          onRangeChange={sub.onRangeChange}
        />
      )}
    </div>
  )

  if (bare) {
    return (
      <div style={{
        width: '100%', height: '100vh', margin: 0, padding: 0,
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
