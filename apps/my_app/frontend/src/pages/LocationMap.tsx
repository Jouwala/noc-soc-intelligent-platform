/* ============================================================================
 * LocationMap —— 位置页（?page=location）
 * ============================================================================
 * 以经纬度为中心：最近一圈站点、最近 MW/光纤链路、订阅者轨迹与 VMAX 诊断。
 * 站点配色/抽屉与 ?page=gis 同源，MW 明细与 ?page=mwRealTime 对齐。
 * 经纬度入口：URL、手动、浏览器定位、问答助手（/api/portal-qa/ask）。
 * 口径与交互细节见 docs/manual/11-feature-guide.md 的 11b 节。
 *
 * 「只留地图」有两种画布形态，侧栏（查询订阅者、站点/链路列表、控制条、轨迹表、标题卡）都不渲染：
 *   · `?maponly=1` 或 `?page=coverage`（App 传入 forceMapOnly）：画布上保留 LAYERS，
 *     覆盖 RSRP 默认开。这是 GIS Map Coverage&User 页签的形态，行为不得被 locmap 改变。
 *   · `?locmap=1`（2026-12-04，CCH Location 页签）：画布与完整位置页相同（hideChrome：
 *     无 LAYERS、RSRP 默认关，保留工参 / 县界 / 站点 / 链路 / 轨迹）。
 * 见下方 canvasOnly 分支。判定在 location/locationEmbed.ts，maponly 与 forceMapOnly 优先于 locmap。
 *
 * 完整页（`?page=location`，无 maponly / locmap）2026-12-03 起**画布上不显示左上 LAYERS
 * 与左下站点图例**（用户要求），只保留右上「工参」；侧栏仍在。LAYERS 只在 maponly / coverage
 * 入口出现。
 * ========================================================================== */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert } from 'antd'

import api from '../api'
import { isEmbedMode } from '../embedMode'
import { useI18n } from '../i18n'
import { pageWrap } from '../theme'
import { readParam, writeParams } from '../urlState'
import type { DrilldownAnalytics, DrilldownData, Site, TopologyLink } from './gismap/types'
import { SiteDrilldownDrawer } from './gismap/SiteDrilldownDrawer'
import { useVmaxDiagnosis, LEGACY_NS } from './useVmaxDiagnosis'
import { SitePanel, LinksPanel, SubscriberPanel } from './location/LocationPanels'
import LocationMapCard from './location/LocationMapCard'
import SubscriberSearchCard from './location/SubscriberSearchCard'
import LocationIntroCard from './location/LocationIntroCard'
import type { TrackCell } from './location/LocationMapView'
import { buildTrackTimes, timeOfCell } from './location/trackTime'
import LocationControls from './location/LocationControls'
import MwLinkDrawer from './location/MwLinkDrawer'
import SectorKpiDrawer from './location/SectorKpiDrawer'
import { setSectorClickHandler, type SectorTarget } from './siteKpiJump'
import FiberLinkDrawer from './location/FiberLinkDrawer'
import SubscriberDrawer from './location/SubscriberDrawer'
import { useLocationData, type FiberLink } from './location/useLocationData'
import { useNearestAround } from './location/useNearestAround'
import { siteFromAnswer } from './location/answerSite'
import { locationMapCardFlags, readLocationEmbedMode, locationInitialZoomDelta, locationShowsPhoneSearch, locationShowsSiteSearch } from './location/locationEmbed'
import {
  fmtKm, fmtLatLon, isValidLatLon, parseLatLon, type LatLon,
} from './location/geo'

/* 2026-11-30：打开页面**默认不选任何位置**（用户要求，此前默认 6.300000,
   -10.795000）。没有 URL 参数时 `location` 为 null —— 地图取景全国、只画县界，
   不画位置点 / 半径圈 / 最近一圈；用户通过 URL、手输、浏览器定位或问答助手
   给出坐标后才进入原来的「以点为中心」视图。 */

const cellKeyOf = (c: { cell?: unknown; cellkey?: unknown; cellname?: unknown }, i: number): string =>
  String(c.cell ?? c.cellkey ?? c.cellname ?? i)

export default function LocationMap({ forceMapOnly = false }: { forceMapOnly?: boolean } = {}) {
  const { t, locale } = useI18n()
  const data = useLocationData()
  const sub = useVmaxDiagnosis(LEGACY_NS)
  /* 完整页 / maponly·coverage / locmap：见 locationEmbed.ts。只在首次挂载读 URL。 */
  const [mode] = useState(() => readLocationEmbedMode(window.location.search, forceMapOnly))
  const flags = locationMapCardFlags(mode)
  /* CCH Location 页签（locmap）专属：全国取景 +1 级、地图左上补「搜索电话」。
     判定在 location/locationEmbed.ts，其余入口（完整页 / coverage / maponly）保持原样。 */
  const initialZoomDelta = locationInitialZoomDelta(mode)
  const showsPhoneSearch = locationShowsPhoneSearch(mode)
  /* 地图左上角的站点搜索框（2026-12-09）：只挂完整页，判定见 locationEmbed.ts。 */
  const showsSiteSearch = locationShowsSiteSearch(mode)

  /* ---------------- 位置与半径 ---------------- */
  const initial = useMemo<LatLon | null>(() => {
    const lat = Number(readParam('lat'))
    const lon = Number(readParam('lon'))
    return isValidLatLon(lat, lon) ? { lat, lon } : null
  }, [])
  const [location, setLocation] = useState<LatLon | null>(initial)
  const [latText, setLatText] = useState(initial ? initial.lat.toFixed(6) : '')
  const [lonText, setLonText] = useState(initial ? initial.lon.toFixed(6) : '')
  const [locError, setLocError] = useState('')
  const [geoBusy, setGeoBusy] = useState(false)
  const [radiusKm, setRadiusKm] = useState(15)
  const [siteLimit, setSiteLimit] = useState(12)
  const [fitToken, setFitToken] = useState(0)

  /* ---------------- 问答助手取位置 ---------------- */
  const [qaQuestion, setQaQuestion] = useState('')
  const [qaBusy, setQaBusy] = useState(false)
  const [qaAnswer, setQaAnswer] = useState('')
  const [qaError, setQaError] = useState('')
  const [qaNote, setQaNote] = useState('')

  /* ---------------- 站点下钻抽屉（与 ?page=gis 同一组件/接口） ---------------- */
  const [siteDrawerOpen, setSiteDrawerOpen] = useState(false)
  const [selectedSite, setSelectedSite] = useState('')
  const [drilldown, setDrilldown] = useState<DrilldownData | null>(null)
  const [drillLoading, setDrillLoading] = useState(false)
  const [drillError, setDrillError] = useState('')
  const [analytics, setAnalytics] = useState<DrilldownAnalytics | null>(null)
  const [analyticsLoading, setAnalyticsLoading] = useState(false)
  const [drillRangeDays, setDrillRangeDays] = useState(7)
  const drillReqRef = useRef(0)

  /* ---------------- 链路 / 订阅者抽屉 ---------------- */
  const [mwLink, setMwLink] = useState<TopologyLink | null>(null)
  const [sectorKpi, setSectorKpi] = useState<SectorTarget | null>(null)
  /* 点扇面不离开地图：打开右侧 PRB 抽屉。覆盖页（maponly）同样要能点开。 */
  useEffect(() => {
    setSectorClickHandler(setSectorKpi)
    return () => setSectorClickHandler(null)
  }, [])
  const [fiberLink, setFiberLink] = useState<FiberLink | null>(null)
  const [subOpen, setSubOpen] = useState(false)

  /* ---------------- 计算：最近一圈 / 最近链路 / 轨迹小区 ---------------- */
  /* 诊断源（1100/1300/1301）里的 start_time → 小区最后出现时间。
     CCA 的 usertrack 本身没有时间戳，这一层只作补充，匹配不到就是空。 */
  const trackTimes = useMemo(() => buildTrackTimes(sub.sources), [sub.sources])

  /** 订阅者驻留小区 → 地图轨迹点（同一小区只留一个；缺坐标的丢弃并计数）。 */
  const track = useMemo(() => {
    const cells = sub.result?.cells?.cells || []
    const seen = new Set<string>()
    const out: TrackCell[] = []
    let missing = 0
    cells.forEach((c, i) => {
      const lat = Number(c.celllat)
      const lon = Number(c.celllon)
      if (!isValidLatLon(lat, lon)) { missing += 1; return }
      const key = cellKeyOf(c, i)
      if (seen.has(key)) return
      seen.add(key)
      const t = timeOfCell(trackTimes, c)
      out.push({
        key, name: c.cellname || c.cellkey || key, lat, lon,
        vendor: c.vendor, rat: c.rat,
        lastSeen: t?.lastSeen, hits: t?.hits,
      })
    })
    return { cells: out, missing }
  }, [sub.result, trackTimes])

  /** 查询时间窗（诊断窗口优先，回退 CCA 窗口）——展示在轨迹卡上，回答「时间信息」。 */
  const subWindowText = useMemo(() => {
    const w = sub.diag?.window
    if (w?.start && w?.end) return `${w.start} ~ ${w.end}`
    const cw = sub.result?.window
    if (cw?.starttime && cw?.endtime) return `${cw.starttime} ~ ${cw.endtime}`
    return ''
  }, [sub.diag, sub.result])

  /* 最近一圈 / 最近链路 / 轨迹距离：全在 useNearestAround 里，location 为 null
     时统一给空结果（理由见该文件头）。 */
  const { ring, mwNear, fiberNear, nearestMw, nearestFiber, trackWithKm } = useNearestAround({
    location,
    sites: data.sites,
    mwLinks: data.mwLinks,
    fiberLinks: data.fiberLinks,
    trackCells: track.cells,
    radiusKm,
    siteLimit,
  })

  /* ---------------- 动作 ---------------- */
  const applyLocation = useCallback((p: LatLon) => {
    if (!isValidLatLon(p.lat, p.lon)) {
      setLocError(t('loc.error.invalid'))
      return
    }
    setLocation(p)
    setLatText(p.lat.toFixed(6))
    setLonText(p.lon.toFixed(6))
    setLocError('')
    writeParams({ lat: p.lat.toFixed(6), lon: p.lon.toFixed(6) })
  }, [t])

  const applyManual = useCallback(() => {
    const lat = Number(latText)
    const lon = Number(lonText)
    if (!isValidLatLon(lat, lon)) {
      setLocError(t('loc.error.invalid'))
      return
    }
    applyLocation({ lat, lon })
  }, [applyLocation, latText, lonText, t])

  const useMyLocation = useCallback(() => {
    if (!navigator.geolocation) {
      setLocError(t('loc.geo.unsupported'))
      return
    }
    setGeoBusy(true)
    setLocError('')
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGeoBusy(false)
        applyLocation({ lat: pos.coords.latitude, lon: pos.coords.longitude })
      },
      (err) => {
        setGeoBusy(false)
        setLocError(err.code === err.PERMISSION_DENIED ? t('loc.geo.denied') : t('loc.geo.failed'))
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 30000 },
    )
  }, [applyLocation, t])

  const askQaForLocation = useCallback(async () => {
    const q = qaQuestion.trim()
    if (!q) {
      setQaError(t('loc.qa.needQuestion'))
      return
    }
    setQaBusy(true)
    setQaError('')
    setQaNote('')
    setQaAnswer('')
    try {
      const { data: resp } = await api.post<{ answer?: string }>(
        '/portal-qa/ask',
        { question: q, lang: locale, clientId: 'location-page' },
        { timeout: 300_000 },
      )
      const answer = String(resp?.answer || '')
      setQaAnswer(answer)
      const p = parseLatLon(answer)
      if (p) {
        applyLocation(p)
        return
      }
      /* 兜底：站点属性答案里本来就带「站号」（如 `站号：4067`）。
         问答助手版本还没更新到输出坐标时，用站号去站点主数据里换坐标 ——
         问的还是同一个站、答案仍来自 /api/portal-qa/ask，只是坐标由主数据补全。
         找不到就如实报「没有坐标」，不猜。 */
      const siteHit = siteFromAnswer(answer, data.sites)
      if (siteHit && isValidLatLon(Number(siteHit.lat), Number(siteHit.lng))) {
        applyLocation({ lat: Number(siteHit.lat), lon: Number(siteHit.lng) })
        setQaNote(t('loc.qa.resolvedBySite', { site: siteHit.site_name, id: siteHit.site_id }))
        return
      }
      setQaError(t('loc.qa.noCoords'))
    } catch (err: unknown) {
      /* 后端的 detail 是给用户看的中文（如「问答服务暂时不可用…」），优先用它；
         拿不到才退回 axios 的技术文本（Request failed with status code 503）。 */
      const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
      const msg = typeof detail === 'string' && detail
        ? detail
        : err instanceof Error ? err.message : String(err)
      setQaError(t('loc.qa.failed', { msg }))
    } finally {
      setQaBusy(false)
    }
  }, [applyLocation, data.sites, locale, qaQuestion, t])

  /* URL 带 msisdn 进来时自动跑一次订阅者查询（刷新/分享链接后不用再点） */
  const subBootRef = useRef(false)
  useEffect(() => {
    if (subBootRef.current) return
    if (!sub.msisdn || sub.searched || sub.diagLoading) return
    subBootRef.current = true
    void sub.run(sub.msisdn)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sub.msisdn, sub.searched, sub.diagLoading])

  /* 顶栏「按页刷新」：本页登记在 AR_INPLACE_REFRESH_PAGES（地图重挂载会闪），
     收到外壳的 myapp-refresh 事件后静默重取三层数据；订阅者若查过也跟着刷新。 */
  useEffect(() => {
    const onRefresh = () => {
      data.reload()
      if (sub.searched) sub.refresh()
    }
    document.addEventListener('myapp-refresh', onRefresh)
    return () => document.removeEventListener('myapp-refresh', onRefresh)
  }, [data.reload, sub.searched, sub.refresh])

  const openSite = useCallback(async (site: Site) => {
    const req = drillReqRef.current + 1
    drillReqRef.current = req
    setSelectedSite(site.site_id)
    setSiteDrawerOpen(true)
    setDrilldown(null)
    setAnalytics(null)
    setDrillError('')
    setDrillLoading(true)
    setAnalyticsLoading(true)
    try {
      const { data: dd } = await api.get<DrilldownData>(`/gis/drilldown/${site.site_id}`)
      if (drillReqRef.current === req) setDrilldown(dd)
    } catch (err: unknown) {
      if (drillReqRef.current === req) {
        setDrillError(err instanceof Error ? err.message : String(err))
      }
    } finally {
      if (drillReqRef.current === req) setDrillLoading(false)
    }
    try {
      const { data: an } = await api.get<DrilldownAnalytics>(
        `/gis/drilldown/${site.site_id}/analytics`, { params: { days: drillRangeDays } },
      )
      if (drillReqRef.current === req) setAnalytics(an)
    } catch {
      // 图表口径失败只让图表空着，不让整个抽屉失败（与 GIS 同口径）
    } finally {
      if (drillReqRef.current === req) setAnalyticsLoading(false)
    }
  }, [drillRangeDays])

  const submitSubscriber = useCallback(() => {
    const q = sub.msisdn.trim()
    if (!q) return
    void sub.run(q)
  }, [sub])

  /* 站点搜索框选中一个站点 → 当作位置点（与手输坐标 / 问答助手同一条路径）：
     写回 URL、右侧「最近一圈」与 MW / 光纤链路按新中心重算，地图由
     LocationCenterController 取景。只做定位，不打开站点抽屉 —— 用户要的是
     「在地图上找到这个站」，抽屉仍由点击站点 / 列表行触发。 */
  const pickSearchSite = useCallback((site: { lat: number; lng: number }) => {
    applyLocation({ lat: Number(site.lat), lon: Number(site.lng) })
  }, [applyLocation])

  const layerErrors = [data.sitesError, data.mwError, data.fiberError].filter(Boolean)
  /* 直开（带 Header 与内容区 margin/padding）时画布高度用 --wh-page-min-height，
     不能再写 100vh —— 那样地图会从 Header 下方多出 60 多 px，右下角图例停靠区
     （尤其是默认折叠的「按州统计」标题条）会掉到视口下方。iframe 嵌入模式没有
     Header、根节点就是 100vh，仍按 100vh 铺满。 */
  const embedLayout = isEmbedMode()


  /* canvasOnly（maponly / coverage / locmap）：只渲染地图卡，不渲染侧栏。
     bare / hideChrome 按 mode 分开传：maponly 是 bare+显示 LAYERS；locmap 与完整页一样 hideChrome，
     但 bare 铺满、无侧栏。完整页 bare=false、hideChrome=true。
     `?locmap=1`（CCH Location 页签）额外两件事（2026-12-06 用户要求）：
       · 全国取景再放大一级（initialZoomDelta=1，等价于点一次 +），这块画布只有约 730×410；
       · 地图左上角补「搜索电话」浮层 —— 该形态不渲染左侧栏，完整页的
         SubscriberSearchCard 不在，没有它就无法按号码查驻留小区。
     两个行为只给 locmap，完整页 / Coverage&User / maponly 的取景与入口不变。 */
  const renderMapCard = () => (
    <LocationMapCard
      bare={flags.bare}
      hideChrome={flags.hideChrome}
      initialZoomDelta={initialZoomDelta}
      phoneSearch={showsPhoneSearch ? {
        msisdn: sub.msisdn,
        onMsisdnChange: sub.setMsisdn,
        onSearch: submitSubscriber,
        loading: sub.loading,
        searched: sub.searched,
        hasResult: !!sub.result,
        cellCount: track.cells.length,
        missing: track.missing,
        error: sub.error,
      } : undefined}
      siteSearch={showsSiteSearch ? { onPick: pickSearchSite } : undefined}
            center={location}
            radiusKm={ring.radiusKm}
            ringSites={ring.items}
            mwLinks={mwNear.map((x) => x.link)}
            fiberLinks={fiberNear.map((x) => x.link)}
            nearestMw={nearestMw}
            nearestFiber={nearestFiber}
            trackCells={track.cells}
            fitToken={fitToken}
            loadingSites={data.loadingSites && !data.sites.length}
            onSite={(x) => void openSite(x)}
            onMw={setMwLink}
            onFiber={setFiberLink}
            onTrack={() => setSubOpen(true)}
            coord={{
              latText,
              lonText,
              onLatText: setLatText,
              onLonText: setLonText,
              onApply: applyManual,
              error: locError,
            }}
          />
  )

  if (flags.canvasOnly) {
    return (
      <div style={{ width: '100%', height: embedLayout ? '100vh' : 'var(--wh-page-min-height)', margin: 0, padding: 0, overflow: 'hidden' }}>
        {renderMapCard()}
        <SectorKpiDrawer target={sectorKpi} onClose={() => setSectorKpi(null)} />
      </div>
    )
  }

  /* 宽屏：地图在左、侧栏在右（DOM 顺序即从左到右，不用 order）。
     窄屏地图在上、侧栏在下。侧栏第一张是查询订阅者，紧接着是经纬度搜索。 */
  return (
    <div
      className="loc-page"
      style={{ ...pageWrap, flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', overflow: 'hidden' }}
    >
      <div className="loc-split">
        <div className="loc-map">
          {renderMapCard()}
        </div>
        <aside className="loc-side" aria-label={t('nav.location')}>
          <SubscriberSearchCard
            msisdn={sub.msisdn}
            onMsisdnChange={sub.setMsisdn}
            onSearch={submitSubscriber}
            loading={sub.loading}
            diagLoading={sub.diagLoading}
            searched={sub.searched}
            resultMsisdn={sub.result?.msisdn}
            cellCount={track.cells.length}
            missing={track.missing}
            hasResult={!!sub.result}
            onOpen={() => setSubOpen(true)}
            range={sub.range}
            onRangeChange={sub.setRange}
          />
          <LocationControls
            latText={latText}
            lonText={lonText}
            onLatText={setLatText}
            onLonText={setLonText}
            onApply={applyManual}
            geoBusy={geoBusy}
            onUseMyLocation={useMyLocation}
            radiusKm={radiusKm}
            onRadiusKm={setRadiusKm}
            siteLimit={siteLimit}
            onSiteLimit={setSiteLimit}
            onFit={() => setFitToken((n) => n + 1)}
            onRefresh={data.reload}
            qaQuestion={qaQuestion}
            onQaQuestion={setQaQuestion}
            qaBusy={qaBusy}
            onAskQa={() => void askQaForLocation()}
            qaError={qaError}
            qaNote={qaNote}
            qaAnswer={qaAnswer}
            locError={locError}
            widened={ring.widened ? {
              radiusKm,
              withinOriginal: ring.withinOriginal,
              effectiveKm: ring.radiusKm,
            } : null}
          />
          <SitePanel items={ring.items} radiusKm={ring.radiusKm} onOpen={(s) => void openSite(s)} noLocation={!location} />
          <LinksPanel
            mw={mwNear}
            fiber={fiberNear}
            loadingMw={data.loadingMw}
            loadingFiber={data.loadingFiber}
            onOpenMw={setMwLink}
            onOpenFiber={setFiberLink}
            noLocation={!location}
          />
          {/* 订阅者轨迹结果表：输入在本栏最上方的查询卡，这里只展示本次查询结果；
              表格行仍可点开 VMAX 诊断抽屉。 */}
          <SubscriberPanel
            msisdn={sub.msisdn}
            searched={sub.searched}
            loading={sub.loading}
            diagLoading={sub.diagLoading}
            trackKm={trackWithKm}
            missing={track.missing}
            resultMsisdn={sub.result?.msisdn}
            hasResult={!!sub.result}
            windowText={subWindowText}
            onOpen={() => setSubOpen(true)}
          />
          <LocationIntroCard layerErrors={layerErrors} />
        </aside>
      </div>

      {/* ---------------- 抽屉 ---------------- */}
      <SiteDrilldownDrawer
        open={siteDrawerOpen}
        onClose={() => setSiteDrawerOpen(false)}
        loading={drillLoading}
        drilldown={drilldown}
        selectedSite={selectedSite}
        mode="all"
        analytics={analytics}
        analyticsLoading={analyticsLoading}
        rangeDays={drillRangeDays}
        onRangeDaysChange={setDrillRangeDays}
      />
      {!!drillError && (
        <Alert
          type="error" showIcon message={t('loc.error.drilldown')} description={drillError}
          style={{ position: 'fixed', right: 24, bottom: 24, zIndex: 1200, maxWidth: 420 }}
        />
      )}

      <MwLinkDrawer link={mwLink} center={location} onClose={() => setMwLink(null)} />
      <SectorKpiDrawer target={sectorKpi} onClose={() => setSectorKpi(null)} />
      <FiberLinkDrawer link={fiberLink} center={location} onClose={() => setFiberLink(null)} />
      <SubscriberDrawer
        open={subOpen}
        msisdn={sub.result?.msisdn || sub.msisdn}
        diag={sub}
        onClose={() => setSubOpen(false)}
      />
    </div>
  )
}
