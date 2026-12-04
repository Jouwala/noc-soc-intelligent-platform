/* ============================================================================
 * location/LocationMapView —— 位置页地图画布（只画，不管取数与抽屉）
 * ============================================================================
 *
 * 图层（由下到上）：
 *   1. PMTiles 矢量底图（与 GIS 页同一份自托管瓦片；地名与道路按缩放自动出现）
 *   2. 半径虚线圈（用户选的搜索半径）
 *   3. 光纤链路（OLIB PDF 站点对；最近一条加粗）
 *   4. MW 链路（GIS 拓扑 + 15 分钟利用率；最近一条加粗，颜色与 GIS 同一色阶）
 *   5. 最近一圈站点（颜色走 gismap/types 的 siteLegendKey → 与 GIS 完全一致）
 *   6. 订阅者轨迹小区（编号圆点 + 虚线路径）
 *   7. 位置点（红十字圆心）
 *
 * 交互：点站点 / 链路 / 轨迹点都交给页面处理（打开对应抽屉），本组件不持有
 * 业务状态；「全览」由页面把 fitToken 加一触发。
 * ========================================================================== */
import { useEffect, useRef, useState } from 'react'
import {
  CircleMarker, MapContainer, Marker, Polygon, Polyline, Tooltip, isMapAlive, useMap,
} from '../../components/LeafletMap'
import { useI18n } from '../../i18n'
import { useIsMobile, useTheme } from '../../theme'
import { PmtilesLayer } from '../gismap/PmtilesLayer'
import { LocationMapLayers } from './LocationMapLayers'
import { BASEMAP_MAX_ZOOM, BASEMAP_PMTILES_URL } from '../gismap/basemap'
import { AUTO_BASEMAP_DETAIL } from '../gismap/pmtilesPaint'
import type { Site, TopologyLink } from '../gismap/types'
import { UTIL_LEVEL_COLORS, colorFor, utilLevelOf } from '../gismap/types'
import { LIBERIA_BOUNDS, LIBERIA_CENTER, circlePolygon, fmtKm, type LatLon } from './geo'
import { fmtSeen, latestByTime } from './trackTime'
import type { FiberLink } from './useLocationData'
import { siteColor } from './siteColors'
import { CoverageGridLayer } from './CoverageGridLayer'
import { useCoverageGrid } from './useCoverageGrid'
import { DensityGridLayer } from './DensityGridLayer'
import { CompositeAssessLayer } from './CompositeAssessLayer'
import { CountyStatsPanel } from './CountyStatsPanel'
import { LiberiaPopDensityLayer } from './LiberiaPopDensityLayer'
import { useDensityGrid } from './useDensityGrid'
import { LteCellLayer } from './LteCellLayer'
import { useG2Cells, useG3Cells, useLteCells, useNrCells } from './useLteCells'
import { CountyBoundaryLayer } from './CountyBoundaryLayer'
import { MapCanvasBackground } from './MapCanvasBackground'

export type RingSite = { site: Site; km: number }
export type TrackCell = {
  key: string
  name: string
  lat: number
  lon: number
  vendor?: string
  rat?: number | string
  /** 该小区在 VMAX 诊断记录里最后一次出现的时间（可能为空） */
  lastSeen?: string
  /** 命中记录条数（悬浮说明用） */
  hits?: number
}

const FIBER_COLOR = '#b197fc'

function CenterController({
  center, fitToken, bounds, trackCells,
}: {
  /** null = 还没有位置点（默认 / 清空后）：只做全国取景，不画半径圈与位置点 */
  center: LatLon | null
  fitToken: number
  bounds: [number, number][]
  trackCells: TrackCell[]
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
     此时 fitBounds 会按 0 宽高算出一个错误缩放（与下面 invalidateSize 同一原因）。 */
  useEffect(() => {
    if (center) return
    const t = window.setTimeout(() => {
      if (!isMapAlive(map)) return
      map.fitBounds(LIBERIA_BOUNDS as any, { padding: [20, 20] })
    }, 120)
    return () => window.clearTimeout(t)
  }, [center, map])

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

/** 人形符号（最后一个驻留小区）。内联样式/SVG：不依赖额外图片与全局 CSS。 */
function personIconHtml(isDark: boolean): string {
  const bg = isDark ? '#ffd43b' : '#f59e0b'
  return `<div style="width:32px;height:32px;border-radius:50%;background:${bg};border:2px solid #fff;`
    + 'box-shadow:0 0 0 3px rgba(255,59,48,.55),0 2px 8px rgba(0,0,0,.35);'
    + 'display:flex;align-items:center;justify-content:center">'
    + '<svg width="18" height="18" viewBox="0 0 24 24" fill="#111827">'
    + '<circle cx="12" cy="7" r="3.4"/><path d="M4.8 21c0-4.3 3.2-7.2 7.2-7.2s7.2 2.9 7.2 7.2H4.8z"/>'
    + '</svg></div>'
}

export function LocationMapView({
  center, radiusKm, ringSites, mwLinks, fiberLinks, nearestMw, nearestFiber,
  trackCells, fitToken, onSite, onMw, onFiber, onTrack, bare = false, hideChrome = false,
}: {
  /** null = 还没有位置点：地图只取景全国，不画半径圈 / 位置点 / 最近一圈强调 */
  center: LatLon | null
  radiusKm: number
  ringSites: RingSite[]
  mwLinks: TopologyLink[]
  fiberLinks: FiberLink[]
  nearestMw: TopologyLink | null
  nearestFiber: FiberLink | null
  trackCells: TrackCell[]
  fitToken: number
  onSite: (site: Site) => void
  onMw: (link: TopologyLink) => void
  onFiber: (link: FiberLink) => void
  onTrack: (cell: TrackCell) => void
  /** 门户页签（`?maponly=1`）：只留画布 —— 不画图例（2026-11-30 用户要求） */
  bare?: boolean
  /** 完整位置页（`?page=location`）：不画左上 LAYERS 与左下站点图例（2026-12-03 用户要求
   *  「LAYERS 和 Legend 隐藏掉」）。右上「工参」（2G / 3G / LTE / 5G NR）不受影响；
   *  Coverage&User（`?page=coverage` / `?maponly=1`）仍保留 LAYERS —— 四类数据图层
   *  （覆盖 / 用户分布 / 人口 / 综合评估）的开关只在那边；`?locmap=1` 与完整页一样走 hideChrome。 */
  hideChrome?: boolean
}) {
  const { t } = useI18n()
  const { isDark } = useTheme()
  const isMobile = useIsMobile()
  /* 覆盖 RSRP（NGI 50 m 网格，2026-11-24）：默认显示（2026-12-03 用户要求
     「页面默认显示 RSRP」）；完整位置页（hideChrome）不渲染 LAYERS 开关，故那边仍默认关闭，
     否则图层打开后用户无法关闭。
     17.8 万格点走 NGC1 紧凑二进制 + Canvas 瓦片绘制，不建 Leaflet 对象；
     评估与方案见 location/coverageGrid.ts 文件头。 */
  const [showCoverage, setShowCoverage] = useState(!hideChrome)
  const coverage = useCoverageGrid(showCoverage)
  /* 用户分布栅格（2026-11-30；2026-12-02 改为 200 m 填色方块）：把同一张表里的
     total_sample_points 按 200 m 见方聚合（源格点是 50 m → 4×4 合并），
     画成 200×200 的栅格图（只填色、不描边）。与覆盖 RSRP 一样打开才取数，
     但**默认关闭**（覆盖 RSRP 自 2026-12-03 起默认打开）；
     画法与配色见 location/densityGrid.ts 文件头。 */
  const [showDensity, setShowDensity] = useState(false)
  const density = useDensityGrid(showDensity)
  /* 利比里亚人口密度（Meta HRSL 2020，~185 m，CC BY 4.0）：静态 PNG 叠加层，默认关闭、打开才加载。
     2026-12-03 用户要求 LAYERS 里只保留这一张人口图：1 km WorldPop 版的开关与渲染已去掉
     （LiberiaPopDensityLayer 的 km1 variant 与 PNG 文件保留，只是不再被引用）。 */
  const [showLbrPdHi, setShowLbrPdHi] = useState(false)
  /* 综合评估（200 米）：覆盖 × 用户样本 × 站点 × 人口 的离线栅格（静态 PNG + 逐格指标 bin），默认关闭、打开才加载。 */
  const [showComposite, setShowComposite] = useState(false)
  /* 2G GSM 小区（app.ngi_2g_cells，2026-12-02 导入）：默认关闭、打开才取数；
     与 LTE 同一套 65° 扇面画法，颜色另用一组，画在 LTE 之下。 */
  const [showG2, setShowG2] = useState(false)
  const g2Cells = useG2Cells(showG2)
  /* 3G WCDMA 小区（app.ngi_3g_cells，2026-12-02 导入）：同上，画在 2G 之上、LTE 之下。 */
  const [showG3, setShowG3] = useState(false)
  const g3Cells = useG3Cells(showG3)
  /* LTE 小区扇区（NGI 工参 app.ngi_lte_cell_param，2026-11-25）：默认关闭、打开才取数；
     65° 扇面，频点决定颜色与半径，画法见 location/lteCells.ts 文件头。 */
  const [showCells, setShowCells] = useState(false)
  const lteCells = useLteCells(showCells)
  /* 5G NR 小区（app.ngi_nr_cell_param，2026-11-25）：与 LTE 同一套画法；另一组颜色 + 虚线描边，
     半径按「NR + LTE」站间距算并整体缩小一圈（NR_SCALE），画在 LTE 之上。 */
  const [showNr, setShowNr] = useState(false)
  const nrCells = useNrCells(showNr)

  /* 人形落在诊断记录时间最晚的那一格，每帧只算一次 */
  const latestIdx = latestByTime(trackCells)
  const bounds: [number, number][] = [
    ...(center ? [[center.lat, center.lon] as [number, number]] : []),
    ...ringSites.map((r) => [r.site.lat, r.site.lng] as [number, number]),
    ...fiberLinks.flatMap((f) => [
      [f.aLat, f.aLon] as [number, number],
      [f.bLat, f.bLon] as [number, number],
    ]),
    ...trackCells.map((c) => [c.lat, c.lon] as [number, number]),
  ]

  return (
    <div style={{ position: 'relative', flex: '1 1 auto', height: '100%', minHeight: 0 }}>
      <MapContainer
        center={center ? [center.lat, center.lon] : [LIBERIA_CENTER.lat, LIBERIA_CENTER.lon]}
        zoom={center ? 11 : 7}
        style={{ position: 'absolute', inset: 0, width: 'auto', height: 'auto' }}
      >
        <MapCanvasBackground isDark={isDark} />
        <PmtilesLayer
          url={BASEMAP_PMTILES_URL}
          isDark={isDark}
          maxZoom={BASEMAP_MAX_ZOOM}
          showLabels
          showRoads
          /* 地名 / 道路不进开关：规则自带缩放下限，放大才画，不必在 zoomend 拆建图层。 */
          detailFloors={AUTO_BASEMAP_DETAIL}
          /* 本页的站点本身就是圆点；底图 z0~z7 的城市点默认不画，否则全国视图里
             那几十个灰点会被读成「这里有站点」，而列表其实还是 0 个（2026-11-30）。 */
          showPlaces={false}
        />
        {/* 县（州）界底衬：只托国土轮廓，pane 在业务图层之下（见 CountyBoundaryLayer）。 */}
        <CountyBoundaryLayer isDark={isDark} />
        {/* 左上 LAYERS（RSRP / 用户）与右上工参（LTE / NR）。必须放在 MapContainer
            内：内部 useMap() 把浮层 portal 到地图容器上。完整位置页只要工参，
            LAYERS 由 `hideChrome` 关掉（2026-12-03 用户要求，见 Props 注释）。 */}
        <LocationMapLayers
          showLayers={!hideChrome}
          showCoverage={showCoverage}
          onCoverage={setShowCoverage}
          showDensity={showDensity}
          onDensity={setShowDensity}
          showLbrPdHi={showLbrPdHi}
          onLbrPdHi={setShowLbrPdHi}
          showComposite={showComposite}
          onComposite={setShowComposite}
          showG2={showG2}
          onG2={setShowG2}
          showG3={showG3}
          onG3={setShowG3}
          showCells={showCells}
          onCells={setShowCells}
          showNr={showNr}
          onNr={setShowNr}
        />
        <CenterController center={center} fitToken={fitToken} bounds={bounds} trackCells={trackCells} />
        {showLbrPdHi && <LiberiaPopDensityLayer variant="hrsl" />}
        {showComposite && <CompositeAssessLayer />}
        {showDensity && <DensityGridLayer state={density} />}
        {showCoverage && <CoverageGridLayer state={coverage} />}
        {showG2 && <LteCellLayer kind="2g" state={g2Cells} />}
        {showG3 && <LteCellLayer kind="3g" state={g3Cells} />}
        {showCells && <LteCellLayer state={lteCells} />}
        {showNr && <LteCellLayer kind="nr" state={nrCells} />}
        {/* 右下角「按州统计」表格：随已打开的图层出现对应页签，无相关图层时不渲染；portal 进右下停靠区，排在图例下方。 */}
        <CountyStatsPanel
          coverage={showCoverage} users={showDensity} pop={showLbrPdHi} composite={showComposite}
          g2={showG2} g3={showG3} g4={showCells} g5={showNr}
        />

        {/* 搜索半径：没有位置点时不画（默认全国视图下画一个以备用点为中心的圈
            等于又在地图上「显示」了一个位置，正是 2026-11-30 用户要求去掉的） */}
        {center && (
          <Polygon
            positions={circlePolygon(center, radiusKm)}
            pathOptions={{
              color: isDark ? '#00d9ff' : '#0e7490',
              weight: 1.4,
              opacity: 0.85,
              fill: false,
              dashArray: '6 6',
            }}
          />
        )}

        {/* 光纤链路（OLIB 站点对，示意图） */}
        {fiberLinks.map((f) => {
          const isNearest = nearestFiber?.id === f.id
          return (
            <Polyline
              key={f.id}
              positions={[[f.aLat, f.aLon], [f.bLat, f.bLon]]}
              pathOptions={{
                color: FIBER_COLOR,
                weight: isNearest ? 3.4 : 1.2,
                opacity: isNearest ? 0.95 : 0.45,
                dashArray: isNearest ? undefined : '5 6',
              }}
              onClick={() => onFiber(f)}
            >
              <Tooltip>
                <span style={{ fontSize: 12 }}>
                  {t('loc.fo.title')} · {f.aName} ↔ {f.bName}
                  {f.type ? ` · ${f.type}` : ''}
                </span>
              </Tooltip>
            </Polyline>
          )
        })}

        {/* MW 链路（GIS 拓扑 + 利用率色阶） */}
        {mwLinks.map((l) => {
          const isNearest = nearestMw?.name === l.name
          const level = l.level ?? utilLevelOf(l.util)
          const color = UTIL_LEVEL_COLORS[level] || '#6f8cb4'
          return (
            <Polyline
              key={`${l.name}-${l.site_a_name}-${l.site_b_name}`}
              positions={[[l.lat_a, l.lng_a], [l.lat_b, l.lng_b]]}
              pathOptions={{
                color,
                weight: isNearest ? 4 : 1.5,
                opacity: isNearest ? 1 : 0.4,
              }}
              onClick={() => onMw(l)}
            >
              <Tooltip>
                <span style={{ fontSize: 12 }}>
                  {t('loc.mw.title')} · {l.name || `${l.site_a_name}-${l.site_b_name}`}
                  {l.util == null ? ` · ${t('loc.list.noKpi')}` : ` · ${Number(l.util).toFixed(2)}%`}
                </span>
              </Tooltip>
            </Polyline>
          )
        })}

        {/* 最近一圈站点：颜色规则与 GIS 完全同源 */}
        {ringSites.map(({ site, km }) => (
          <CircleMarker
            key={site.site_id}
            center={[site.lat, site.lng]}
            radius={site.site_id === ringSites[0]?.site.site_id ? 8 : 6.5}
            fillColor={siteColor(site)}
            color="#ffffff"
            weight={1.6}
            opacity={0.95}
            fillOpacity={1}
            onClick={() => onSite(site)}
          >
            <Tooltip>
              <span style={{ fontSize: 12 }}>
                <b>{site.site_name}</b> · {fmtKm(km)}
                <br />
                {[site.province_county, site.region].filter(Boolean).join(' / ')}
                <br />
                {t('loc.site.alarms')}: {site.rt_alarm_count} RT / {site.his_alarm_count} His
              </span>
            </Tooltip>
          </CircleMarker>
        ))}

        {/* 驻留小区只画点、不画连线（usertrack 无时间，连线会被读成走过的路径）。
            人形符号落在 lastSeen 最大的那一格，不跟列表第 1 条。 */}
        {trackCells.map((c, i) => {
          const isLatest = i === latestIdx
          if (!isLatest) {
            return (
              <CircleMarker
                key={c.key}
                center={[c.lat, c.lon]}
                radius={6.5}
                fillColor={isDark ? '#ffd43b' : '#b45309'}
                color="#ffffff"
                weight={1.6}
                opacity={0.95}
                fillOpacity={0.95}
                onClick={() => onTrack(c)}
              >
                <Tooltip>
                  <span style={{ fontSize: 12 }}>
                    #{i + 1} {c.name}{c.vendor ? ` · ${c.vendor}` : ''}
                    {c.lastSeen ? ` · ${fmtSeen(c.lastSeen)}` : ''}
                  </span>
                </Tooltip>
              </CircleMarker>
            )
          }
          return (
            <Marker
              key={c.key}
              position={[c.lat, c.lon]}
              html={personIconHtml(isDark)}
              iconSize={[32, 32]}
              iconAnchor={[16, 16]}
              iconKey="track-last"
              className="loc-track-person"
              zIndexOffset={900}
              onClick={() => onTrack(c)}
            >
              <Tooltip direction="top">
                <span style={{ fontSize: 12 }}>
                  <b>{t('loc.map.trackLast')}</b> #{i + 1} · {c.name}{c.vendor ? ` · ${c.vendor}` : ''}
                  {c.lastSeen ? ` · ${fmtSeen(c.lastSeen)}` : ''}
                </span>
              </Tooltip>
            </Marker>
          )
        })}

        {/* 位置点：默认不显示（2026-11-30 用户要求） */}
        {center && (
          <CircleMarker
            center={[center.lat, center.lon]}
            radius={9}
            fillColor="#ff3b30"
            color="#ffffff"
            weight={2.4}
            opacity={1}
            fillOpacity={1}
          >
            <Tooltip permanent direction="top">
              <span style={{ fontSize: 12 }}>{t('loc.map.here')}</span>
            </Tooltip>
          </CircleMarker>
        )}
      </MapContainer>

      {/* 图例：窄屏隐藏 —— 390px 下它会与「按经纬度定位」搜索窗互相遮挡，
          且地图本身只剩很窄一条；图例信息在桌面端保留。
          ⚠️ 2026-11-30（用户要求「location 页签不要显示 legend」）：门户页签
          （bare，即 `?maponly=1`）里也不画 —— 那是一个嵌在门户右栏/地图栏里的
          小画布，图例占掉左下角后地图更窄。
          ⚠️ 2026-12-03（用户要求「?page=location 地图上把 LAYERS 和 Legend 隐藏掉」）：
          完整位置页同样不画（`hideChrome`）—— 地图只留底图、县界、站点、链路与轨迹；
          Coverage&User / maponly 保持原样（bare 已隐图例，LAYERS 仍保留）；`?locmap=1` 走 hideChrome，与完整页画布相同。 */}
      {!isMobile && !bare && !hideChrome && (
        <div
          style={{
            position: 'absolute', left: 10, bottom: 10, zIndex: 500,
            background: isDark ? 'rgba(5,13,34,0.82)' : 'rgba(255,255,255,0.9)',
            border: `1px solid ${isDark ? 'rgba(0,217,255,0.28)' : 'rgba(13,148,136,0.28)'}`,
            borderRadius: 8, padding: '7px 9px', fontSize: 11, lineHeight: 1.7,
            pointerEvents: 'none', maxWidth: 220,
          }}
        >
          <div style={{ fontWeight: 600 }}>{t('loc.map.legend')}</div>
          {([
            ['rt_alarm', t('loc.map.legend.rt')],
            ['his_alarm', t('loc.map.legend.his')],
            ['vip', t('loc.map.legend.vip')],
            ['normal', t('loc.map.legend.normal')],
          ] as const).map(([key, label]) => (
            <div key={key} style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span style={{ width: 9, height: 9, borderRadius: '50%', background: colorFor(key), display: 'inline-block' }} />
              {label}
            </div>
          ))}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ width: 14, height: 2, background: UTIL_LEVEL_COLORS.critical, display: 'inline-block' }} />
            {t('loc.map.legend.mw')}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ width: 14, height: 0, borderTop: `2px dashed ${FIBER_COLOR}`, display: 'inline-block' }} />
            {t('loc.map.legend.fiber')}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ width: 9, height: 9, borderRadius: '50%', background: isDark ? '#ffd43b' : '#b45309', display: 'inline-block' }} />
            {t('loc.map.legend.track')}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{
              width: 13, height: 13, borderRadius: '50%', background: isDark ? '#ffd43b' : '#f59e0b',
              border: '1.5px solid #fff', display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
            }}>
              <svg width="7" height="7" viewBox="0 0 24 24" fill="#111827">
                <circle cx="12" cy="7" r="3.4" /><path d="M4.8 21c0-4.3 3.2-7.2 7.2-7.2s7.2 2.9 7.2 7.2H4.8z" />
              </svg>
            </span>
            {t('loc.map.legend.trackLast')}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ width: 9, height: 9, borderRadius: '50%', background: '#ff3b30', display: 'inline-block' }} />
            {t('loc.map.legend.here')}
          </div>
        </div>
      )}
    </div>
  )
}
