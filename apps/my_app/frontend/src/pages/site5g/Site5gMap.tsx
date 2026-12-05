/* ============================================================================
 * site5g/Site5gMap —— 5G 站点与工参扇区地图（?page=site5g 左栏）
 * ============================================================================
 * 复用位置页（?page=location）那套地图与 5G 工参图层，不另画一套：
 *   · 底图 / 县界 / 画布底色：PmtilesLayer + CountyBoundaryLayer + MapCanvasBackground；
 *   · 工参 5G 小区：`location/LteCellLayer kind="nr"` —— 65° 扇面、频点决定颜色、
 *     虚线描边、按站间距自适应半径，和位置页右上「工参 → 5G 小区」逐像素同源；
 *   · 点击扇面：LteCellLayer 走 `claimSectorClick`，本页在 Site5gAlarmKpi 里
 *     注册 handler 后打开站点弹窗（与位置页打开 PRB 抽屉同一套机制）。
 *
 * 站点圆点叠加在扇面之上：红 = 当前有 Critical/Major 告警，黄 = 只有
 * Minor/Warning/Event，绿 = 无当前告警。点圆点同样打开站点弹窗。
 * ========================================================================== */
import { useEffect, useMemo, useRef } from 'react'
import { Alert, Spin } from 'antd'

import { CircleMarker, MapContainer, Tooltip, useMap } from '../../components/LeafletMap'
import { useI18n } from '../../i18n'
import { useTheme, WH } from '../../theme'
import { PmtilesLayer } from '../gismap/PmtilesLayer'
import { AUTO_BASEMAP_DETAIL } from '../gismap/pmtilesPaint'
import { BASEMAP_MAX_ZOOM, BASEMAP_PMTILES_URL } from '../gismap/basemap'
import { CountyBoundaryLayer } from '../location/CountyBoundaryLayer'
import { LteCellLayer } from '../location/LteCellLayer'
import { MapCanvasBackground } from '../location/MapCanvasBackground'
import type { LteCellState } from '../location/useLteCells'
import { severityKey, type AlarmIndex, type Site5gSite } from './model'

/** 全 5G 站点大致在蒙罗维亚；数据到手后 fitBounds，这里只是首帧兜底。 */
const INITIAL_CENTER: [number, number] = [6.3, -10.78]

const DOT_LEVELS = ['clean', 'warn', 'crit'] as const
type DotLevel = (typeof DOT_LEVELS)[number]

/** 站点告警等级：有 Critical/Major 红，其余黄，无告警绿。 */
function siteAlarmLevel(index: AlarmIndex, siteId: string): DotLevel {
  const list = index.bySite.get(siteId)
  if (!list?.length) return 'clean'
  return list.some(a => severityKey(a.severity) === 'critical' || severityKey(a.severity) === 'major') ? 'crit' : 'warn'
}

/** 首次拿到工参后把视野套到全部 5G 站点；之后不再抢用户的手动缩放。 */
function FitOnce({ points, token }: { points: [number, number][]; token: number }) {
  const map = useMap()
  const done = useRef(-1)
  useEffect(() => {
    if (!points.length || done.current === token) return
    done.current = token
    map.fitBounds(points, { padding: [40, 40], maxZoom: 13 })
  }, [map, points, token])
  return null
}

export default function Site5gMap({
  state, sites, alarms, onSelect,
}: {
  state: LteCellState
  sites: Site5gSite[]
  alarms: AlarmIndex
  onSelect: (site: Site5gSite) => void
}) {
  const { t } = useI18n()
  const { isDark, palette } = useTheme()

  /* 告警等级配色（浅/深主题各取自己的语义色，不在 DOM 层写死十六进制） */
  const dotColor: Record<DotLevel, string> = {
    clean: palette.teal,
    warn: palette.zteOrange,
    crit: palette.sev.Critical,
  }

  const points = useMemo<[number, number][]>(
    () => sites.map(s => [s.lat, s.lon]),
    [sites],
  )
  /* 工参快照日当 token：同一份数据不会重复 fit，换库/刷新后会重新套视野。 */
  const token = Number((state.data?.snapshotDate || '').replace(/\D/g, '')) || 0

  return (
    <div style={{ position: 'relative', width: '100%', height: '100%', minHeight: 0 }}>
      <MapContainer
        center={INITIAL_CENTER}
        zoom={11}
        style={{ position: 'absolute', inset: 0, width: 'auto', height: 'auto' }}
      >
        <MapCanvasBackground isDark={isDark} />
        <PmtilesLayer
          url={BASEMAP_PMTILES_URL}
          isDark={isDark}
          maxZoom={BASEMAP_MAX_ZOOM}
          showLabels
          showRoads
          detailFloors={AUTO_BASEMAP_DETAIL}
          /* 本页的站点就是圆点；底图城市点会被误读成站点（位置页 2026-11-30 同款处理）。 */
          showPlaces={false}
        />
        <CountyBoundaryLayer isDark={isDark} />
        {state.data && <LteCellLayer kind="nr" state={state} />}
        <FitOnce points={points} token={token} />

        {sites.map((site) => {
          const level = siteAlarmLevel(alarms, site.id)
          const count = alarms.bySite.get(site.id)?.length || 0
          return (
            <CircleMarker
              key={site.id}
              center={[site.lat, site.lon]}
              radius={5}
              fillColor={dotColor[level]}
              color="#ffffff"
              weight={1.2}
              opacity={0.95}
              fillOpacity={0.95}
              onClick={() => onSelect(site)}
            >
              <Tooltip>
                <span style={{ fontSize: 12 }}>
                  <b>{site.name}</b> ({site.id})
                  <br />
                  {t('site5g.map.cells', { n: site.cells.length })}
                  {count > 0 ? ` · ${t('site5g.map.alarms', { n: count })}` : ` · ${t('site5g.map.noAlarm')}`}
                  <br />
                  {t('site5g.map.clickHint')}
                </span>
              </Tooltip>
            </CircleMarker>
          )
        })}
      </MapContainer>

      {/* 告警圆点图例：放在地图左下，不挡 Leaflet 的缩放控件（左上） */}
      <div style={{
        position: 'absolute', left: 10, bottom: 22, zIndex: 900,
        display: 'flex', gap: 12, flexWrap: 'wrap',
        padding: '5px 9px', borderRadius: 'var(--wh-radius-sm)',
        background: WH.cardBg,
        border: WH.cardBorder,
        fontSize: 11, pointerEvents: 'none',
      }}>
        {([
          ['clean', 'site5g.legend.clean'],
          ['warn', 'site5g.legend.warn'],
          ['crit', 'site5g.legend.crit'],
        ] as const).map(([level, key]) => (
          <span key={level} style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <span style={{ width: 9, height: 9, borderRadius: '50%', background: dotColor[level], display: 'inline-block' }} />
            {t(key)}
          </span>
        ))}
      </div>

      {!state.data && state.loading && (
        <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(0,0,0,0.18)', zIndex: 950 }}>
          <Spin tip={t('site5g.map.loading')} />
        </div>
      )}
      {!state.data && !state.loading && (state.unavailable || state.error) && (
        <Alert
          type="warning"
          showIcon
          style={{ position: 'absolute', top: 10, left: '50%', transform: 'translateX(-50%)', zIndex: 950, maxWidth: '90%' }}
          message={t('site5g.map.unavailable')}
          description={state.unavailable || state.error}
        />
      )}
    </div>
  )
}
