/* ============================================================================
 * OLIB GIS 拓扑 —— Leaflet 站点/链路图层
 * ============================================================================
 * 只负责「把已定位的站点与骨干链路画到地图上」，不持有页面状态。
 *
 * 关键行为
 *   · 站点一律**单独画点**（2026-12-09 用户要求去掉蓝色聚合圈，不再做像素聚合；
 *     缩放/平移结束后重算标签层级）。
 *   · 站点图标按类型区分：核心=紫色圆环、ISP=蓝色菱形、5G=红色圆点、普通=灰点。
 *     只有选中站点有脉冲光环（不给 667 个点同时跑动画）。
 *   · 站名分级显示：核心站名始终显示；zoom≥11 再显 ISP/5G；zoom≥13 显示全部；
 *     选中站点始终显示。同一屏内互相遮挡的站名只留一个（见 LABEL_* 常量说明）。
 *     更低倍率用悬浮 tooltip 看名字。
 *   · 链路是**连接关系示意直线**（见 geoData.ts 顶部说明），同端点多条链路
 *     做垂直偏移；点线可看两端站点与链路类型。
 *   · 所有 addTo 之前过 isMapAlive()：地图销毁后 appendChild(undefined) 会打崩整页。
 * ========================================================================== */
import { useEffect } from 'react'
import L from 'leaflet'
import { isMapAlive, useMap } from '../../components/LeafletMap'
import type { CoreLinkType } from '../networkTopology/topologyData'
import { siteKind } from './geoData'
import { FIBER_STYLES, type FiberStyle } from './fiberMeta'
import { UTIL_LEVEL_COLORS, utilLevelOf, type UtilLevel } from '../gismap/types'
import type { FiberLink, GeoLink, GeoSite, LinkSelection } from './types'

const esc = (s: string) => s
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  .replace(/"/g, '&quot;').replace(/'/g, '&#39;')

const DASH: Record<CoreLinkType, string | undefined> = {
  exist: undefined,
  dwdm: '7 5',
  rail: '3 5',
  p25a: '10 4 3 4',
}

/** 线宽随地图缩放**连续**自适应（不是分档跳变）。
 *  Leaflet 的 weight 是屏幕像素、本身不随缩放变化，所以这里按 zoom 换算一个系数：
 *  以全国视图 LB_ZOOM=8 为基准 1.0（此时的线宽已按「全国视图看得清」定好），
 *  每放大一级 ×1.15、每缩小一级 ÷1.15，夹在 [0.7, 2.0]：
 *    z6 ≈ 0.76 · z7 ≈ 0.87 · z8 = 1 · z9 ≈ 1.15 · z10 ≈ 1.32 · z11 ≈ 1.52 · z12 ≈ 1.75 · z13+ = 2
 *  放大后线跟着变粗、缩小后变细，但不会细到看不见，也不会粗到糊成一片。 */
const LINE_BASE_ZOOM = 8
function zoomScale(zoom: number): number {
  return Math.min(2, Math.max(0.7, Math.pow(1.15, zoom - LINE_BASE_ZOOM)))
}

/** 全国视图（系数 1.0）下各图层的基准线宽倍数：fiberMeta 里的 weight 是按「放大后」
 *  定的细线值（图例也用它），全国视图需要再放大才看得清。 */
const FIBER_NATIONAL = 1.5
const FIBER_BASE_NATIONAL = 1.3
const BACKBONE_NATIONAL_WEIGHT = 3.2

/* ---------- 站名分级与互相避让（2026-12-09 用户要求） ----------
 * 背景：此前 ISP/5G 从 z8（默认全国视图）就显示、全部站名 z10 起显示；
 * 蒙罗维亚一带 541 个站名会同时铺开，把站点圆点整个盖住（用户那张截图就是
 * 放大到 z10~z12 后的样子：「都看不到站点了」）。
 * 现在：核心站名始终显示（只有 9 个，国家尺度也要认得出来）；ISP/5G 从 z11；
 * 全部站名从 z13。更低的倍率只画点、悬停看 tooltip。
 *
 * 仅靠门槛还不够 —— 蒙罗维亚市区站点极密，同一屏里几十个站名仍会叠成一片。
 * 因此再按**像素外框**做一次贪心避让：核心 → ISP → 5G → 普通，选中的站最先
 * 落位；与已落位的站名重叠就不显示（宁可少显示，也不能糊住别的点）。 */
const LABEL_ZOOM_MAJOR = 11
const LABEL_ZOOM_ALL = 13

/** 站名外框（像素）的估算参数，须与 NetworkTopologyV2.tsx 的 `.olibv2-name` 样式一致
 *  （left:10px / top:-9px / max-width:190px / font-size:11px / line-height:1.25 / padding:1px 5px）。
 *  故意**不**逐个读 offsetWidth：一次 rebuild 要判 500+ 个标签，读写布局交替会卡顿；
 *  估算只用于重叠判定，偏大一点只会让显示更保守。宽度取 6.1px/字符（略大于
 *  Arial 11px 的均值，宽字母如 W/M 也不会低估）、上限 200 = max-width 190 + padding 10。 */
const LABEL_LEFT = 10
const LABEL_TOP = -9
const LABEL_MAX_W = 200
const LABEL_CHAR_W = 6.1
const LABEL_PAD_W = 10
const LABEL_HEIGHT = 16

interface LabelBox { x1: number; y1: number; x2: number; y2: number }
const boxHit = (a: LabelBox, b: LabelBox): boolean =>
  a.x1 < b.x2 && a.x2 > b.x1 && a.y1 < b.y2 && a.y2 > b.y1

/** 站名避让优先级：核心 < ISP < 5G < 普通（数字小的先占位）。 */
const LABEL_RANK: Record<'core' | 'isp' | '5g' | 'normal', number> = {
  core: 0, isp: 1, '5g': 2, normal: 3,
}

/** 利用率分级 → 线宽增量（px）。分级口径与 GIS 页 `utilLevelOf` 完全一致：
 *  >80 critical / >=70 major / >=60 minor / <60 healthy。 */
const LEVEL_EXTRA: Record<UtilLevel, number> = {
  critical: 1.3, major: 1.0, minor: 0.7, healthy: 0.45, no_kpi: 0,
}

/** 链路命中区宽度（屏幕像素）。
 *  线本身只有 1–3px，鼠标很难点中；项目里 ?page=nocTopology 的 DirectionalLink、
 *  ?page=ipranTopo 的 TopoCanvas / WeathermapCanvas 都是**再画一条透明加粗线**当命中区
 *  （见 DirectionalLink.tsx 的「透明加粗命中区：细线也能点中」）。Leaflet 同理：
 *  多挂一条 opacity=0、weight=命中区的 polyline，事件与 tooltip 都绑在它上面。 */
const FIBER_HIT_WEIGHT = 14
const BACKBONE_HIT_WEIGHT = 18

/** 缩放过程中每帧最多重算一次（滚轮/触控板/捏合会连续触发 zoom 事件），
 *  zoomend 再兜底算一次，保证停下来时一定是最终线宽。 */
function onZoomChange(map: L.Map, fn: () => void): () => void {
  let raf = 0
  const tick = () => {
    if (raf) return
    raf = requestAnimationFrame(() => { raf = 0; fn() })
  }
  map.on('zoom', tick)
  map.on('zoomend', fn)
  return () => {
    if (raf) cancelAnimationFrame(raf)
    map.off('zoom', tick)
    map.off('zoomend', fn)
  }
}

/** 同端点多条骨干的平行偏移按**屏幕像素**算（原来按 0.004° 算，全国视图下不到 1px，几条线完全叠在一起）。 */
function offsetEnds(map: L.Map, link: GeoLink, zoom: number, weight: number): L.LatLng[] {
  const a = L.latLng(link.a.lat as number, link.a.lng as number)
  const b = L.latLng(link.b.lat as number, link.b.lng as number)
  if (!link.offset) return [a, b]
  const pa = map.project(a, zoom)
  const pb = map.project(b, zoom)
  const dx = pb.x - pa.x
  const dy = pb.y - pa.y
  const len = Math.hypot(dx, dy) || 1
  const step = (weight + 1.5) * link.offset
  const o = L.point((-dy / len) * step, (dx / len) * step)
  return [map.unproject(pa.add(o), zoom), map.unproject(pb.add(o), zoom)]
}

export interface GeoTopologyLayerProps {
  sites: GeoSite[]
  links: GeoLink[]
  /** PDF 第 1 页数字化出来的链路（背景网，细线） */
  fiberLinks: FiberLink[]
  selected: GeoSite | null
  focus: { index: number; token: number; zoom?: number } | null
  onSelect: (index: number) => void
  typeLabel: (site: GeoSite) => string
  /** 当前选中的链路（图层 + 下标）；null = 未选中 */
  selectedLink: LinkSelection | null
  /** 选中 / 取消选中链路；anchor = 点击处的视口坐标，供弹窗落在点击点附近 */
  onSelectLink: (sel: LinkSelection | null, anchor?: { x: number; y: number }) => void
  /** 该站点对的 IPRAN 利用率（max(rx,tx)；null = 无匹配 / 无 KPI）。
   *  2026-12-09 用户要求：有数据的线按利用率深浅着色（>80 红 / 70–80 橙 /
   *  60–70 黄 / <60 绿，与 GIS 页 MW 链路同一套色阶），没匹配到的淡显。 */
  trafficUtil: ((a: number, b: number) => number | null) | null
  /** 深色主题：决定线条描边（halo）颜色 */
  isDark?: boolean
}

export default function GeoTopologyLayer({
  sites, links, fiberLinks, selected, focus, onSelect, typeLabel,
  selectedLink, onSelectLink, trafficUtil, isDark = false,
}: GeoTopologyLayerProps) {
  const map = useMap()

  /* ---------- PDF 链路（第 1 页数字化，细线背景网） ----------
     单独一个 pane（zIndex 390）压在 overlayPane(400) 之下：这一层是底衬，
     既不能盖住站点圆点，也不能因为开关重建而跑到粗骨干线上面去。
     命中区单独放 395 的 pane：压在细线之上、粗骨干线之下（交叉处让骨干优先）。 */
  useEffect(() => {
    if (!isMapAlive(map)) return
    if (!map.getPane('olibFiberPane')) {
      const pane = map.createPane('olibFiberPane')
      pane.style.zIndex = '390'
    }
    if (!map.getPane('olibFiberHitPane')) {
      const pane = map.createPane('olibFiberHitPane')
      pane.style.zIndex = '395'
    }
    /* 两个 group：所有描边先画、所有彩线后画，避免后画的描边在交叉处把先画的彩线"切断" */
    const casingGroup = L.layerGroup().addTo(map)
    const lineGroup = L.layerGroup().addTo(map)
    const hitGroup = L.layerGroup().addTo(map)
    const halo = isDark ? '#0a1428' : '#ffffff'
    const selectedIndex = selectedLink?.kind === 'fiber'
      ? fiberLinks.findIndex((l) => l === selectedLink.link)
      : -1
    const items: {
      line: L.Polyline; casing: L.Polyline | null; style: FiberStyle; isBase: boolean
      index: number; a: number; b: number
    }[] = []
    fiberLinks.forEach((link, index) => {
      const isBase = !FIBER_STYLES[link.group] || link.group === 'base'
      const style = FIBER_STYLES[link.group] ?? FIBER_STYLES.base
      const latlngs: L.LatLngExpression[] = [
        [link.a.lat as number, link.a.lng as number],
        [link.b.lat as number, link.b.lng as number],
      ]
      /* 基础链路数量多且密，不加描边，否则蒙罗维亚一带会糊成一片白 */
      const casing = isBase ? null : L.polyline(latlngs, {
        pane: 'olibFiberPane', color: halo, weight: style.weight + 2, opacity: 0,
        lineCap: 'round', interactive: false,
      })
      casing?.addTo(casingGroup)
      /* 可见线不接事件：鼠标命中交给下面那条更宽的透明线，避免同一条线两份 tooltip */
      const line = L.polyline(latlngs, {
        pane: 'olibFiberPane',
        color: style.color,
        weight: style.weight,
        opacity: style.opacity,
        dashArray: link.dash ? (style.dash ?? '6 5') : undefined,
        lineCap: 'round',
        interactive: false,
      })
      const hit = L.polyline(latlngs, {
        pane: 'olibFiberHitPane',
        color: '#000',
        weight: FIBER_HIT_WEIGHT,
        opacity: 0,
        lineCap: 'round',
        /* 不把 click 冒泡给地图：地图的 click 是「点空白取消选中」，
           冒泡会让刚选中的链路被同一次点击立刻清掉。 */
        bubblingMouseEvents: false,
      })
      hit.on('click', (ev: L.LeafletMouseEvent) => {
        L.DomEvent.stopPropagation(ev.originalEvent)
        onSelectLink({ kind: 'fiber', link }, { x: ev.originalEvent.clientX, y: ev.originalEvent.clientY })
      })
      line.addTo(lineGroup)
      hit.addTo(hitGroup)
      items.push({ line, casing, style, isBase, index, a: link.a.index, b: link.b.index })
    })

    /* 线宽 = 全国基准 × zoomScale(zoom)，随缩放连续变化。
       基础链路颜色加深（#64748b → #475569），否则灰线压在灰色道路底图上分不出来。
       选中的那条加粗、去掉透明降级，作为「点到了哪条」的唯一反馈。 */
    const restyle = () => {
      if (!isMapAlive(map)) return
      const k = zoomScale(map.getZoom())
      for (const it of items) {
        const { style } = it
        const sel = it.index === selectedIndex
        const util = trafficUtil ? trafficUtil(it.a, it.b) : null
        const lv: UtilLevel | null = util == null ? null : utilLevelOf(util)
        const baseW = style.weight * (it.isBase ? FIBER_BASE_NATIONAL : FIBER_NATIONAL) * k
        const weight = baseW + (sel ? 1.4 : 0) + (lv ? LEVEL_EXTRA[lv] : 0)
        const baseOpacity = it.isBase
          ? Math.max(style.opacity, 0.65)
          : Math.max(style.opacity, 0.92)
        /* 有 IPRAN 利用率的分级着色；没匹配到的淡显（图例有说明） */
        const opacity = sel
          ? 1
          : trafficUtil == null
            ? baseOpacity
            : util == null ? baseOpacity * 0.55 : Math.min(1, baseOpacity + 0.2)
        const color = sel
          ? '#334155'
          : lv ? UTIL_LEVEL_COLORS[lv] : (it.isBase ? '#475569' : style.color)
        it.line.setStyle({ weight, opacity, color })
        it.casing?.setStyle({ weight: weight + 2 * Math.max(1, k), opacity: sel ? 0.95 : 0.75 })
      }
    }
    restyle()
    const offZoom = onZoomChange(map, restyle)
    return () => {
      offZoom()
      lineGroup.remove()
      hitGroup.remove()
      casingGroup.remove()
    }
  }, [map, fiberLinks, isDark, selectedLink, onSelectLink, trafficUtil])

  /* ---------- 站点（每个已定位站点单独画点） ---------- */
  useEffect(() => {
    if (!isMapAlive(map)) return
    const group = L.layerGroup().addTo(map)
    const selectedIndex = selected?.index ?? -1

    const drawSite = (site: GeoSite) => {
      const kind = siteKind(site)
      const isSel = site.index === selectedIndex
      const html = `<div class="olibv2-site olibv2-site--${kind}${isSel ? ' is-selected' : ''}">`
        + '<span class="olibv2-dot"></span>'
        + `<span class="olibv2-name">${esc(site.name)}</span></div>`
      const icon = L.divIcon({ className: 'olibv2-site-icon', html, iconSize: [0, 0], iconAnchor: [0, 0] })
      const marker = L.marker([site.lat as number, site.lng as number], {
        icon, keyboard: false, riseOnHover: true, zIndexOffset: isSel ? 500 : 0,
      })
      marker.bindTooltip(
        `<strong>${esc(site.name)}</strong><br/>${esc(typeLabel(site))}`
        + (site.county ? ` · ${esc(site.county)}` : ''),
        { direction: 'top', offset: [0, -8], opacity: 0.96, className: 'olibv2-tip' },
      )
      marker.on('click', (ev: L.LeafletMouseEvent) => {
        L.DomEvent.stopPropagation(ev.originalEvent)
        onSelect(site.index)
      })
      marker.addTo(group)
      return { site, kind, marker }
    }

    /* 站名显示：先按缩放定「这一档该显示哪几类」，再按像素外框做一次避让。
       外层容器不再挂 labels-* 类（那套 CSS 分级已由这里接管），
       逐个标签用 .is-labeled 控制显隐，见 NetworkTopologyV2.tsx 的样式。 */
    const applyLabels = (
      drawn: { site: GeoSite; kind: 'core' | 'isp' | '5g' | 'normal'; marker: L.Marker }[],
    ) => {
      const zoom = map.getZoom()
      const all = zoom >= LABEL_ZOOM_ALL
      const major = zoom >= LABEL_ZOOM_MAJOR
      const size = map.getSize()
      const placed: LabelBox[] = []
      const ordered = [...drawn].sort((a, b) => {
        if (a.site.index === selectedIndex) return -1
        if (b.site.index === selectedIndex) return 1
        return LABEL_RANK[a.kind] - LABEL_RANK[b.kind] || a.site.index - b.site.index
      })
      for (const d of ordered) {
        const siteEl = d.marker.getElement()?.firstElementChild as HTMLElement | null | undefined
        if (!siteEl) continue
        let show = all || d.kind === 'core' || (major && (d.kind === 'isp' || d.kind === '5g'))
        if (show) {
          const p = map.latLngToContainerPoint([d.site.lat as number, d.site.lng as number])
          const box: LabelBox = {
            x1: p.x + LABEL_LEFT,
            y1: p.y + LABEL_TOP,
            x2: p.x + LABEL_LEFT + Math.min(LABEL_MAX_W, LABEL_PAD_W + d.site.name.length * LABEL_CHAR_W),
            y2: p.y + LABEL_TOP + LABEL_HEIGHT,
          }
          /* 画面外的标签不参与占位（也省掉大部分比较） */
          if (box.x2 < 0 || box.x1 > size.x || box.y2 < 0 || box.y1 > size.y) show = false
          else if (placed.some((o) => boxHit(box, o))) show = false
          else placed.push(box)
        }
        siteEl.classList.toggle('is-labeled', show)
      }
    }

    const rebuild = () => {
      if (!isMapAlive(map)) return
      group.clearLayers()
      /* 2026-12-09（用户要求）：去掉蓝色聚合圈，已定位站点一律单独画点。
         点位密集处会互相叠压 —— 这是显式取舍：宁可见点，不要遮住连线的圆圈。 */
      const drawn: { site: GeoSite; kind: 'core' | 'isp' | '5g' | 'normal'; marker: L.Marker }[] = []
      for (const site of sites) if (site.located) drawn.push(drawSite(site))
      applyLabels(drawn)
    }

    rebuild()
    map.on('moveend', rebuild)
    map.on('zoomend', rebuild)
    return () => {
      map.off('moveend', rebuild)
      map.off('zoomend', rebuild)
      group.remove()
    }
  }, [map, sites, selected?.index, onSelect, typeLabel, selected])

  /* ---------- 骨干链路（示意直线） ---------- */
  useEffect(() => {
    if (!isMapAlive(map)) return
    if (!map.getPane('olibBackboneHitPane')) {
      const pane = map.createPane('olibBackboneHitPane')
      pane.style.zIndex = '405'
    }
    const casingGroup = L.layerGroup().addTo(map)
    const lineGroup = L.layerGroup().addTo(map)
    const hitGroup = L.layerGroup().addTo(map)
    const halo = isDark ? '#0a1428' : '#ffffff'
    const selectedIndex = selectedLink?.kind === 'backbone'
      ? links.findIndex((l) => l === selectedLink.link)
      : -1
    const items: { link: GeoLink; line: L.Polyline; casing: L.Polyline; index: number }[] = []

    links.forEach((link, index) => {
      const ends = offsetEnds(map, link, map.getZoom(), BACKBONE_NATIONAL_WEIGHT * zoomScale(map.getZoom()))
      const casing = L.polyline(ends, {
        color: halo, weight: BACKBONE_NATIONAL_WEIGHT + 2.6, opacity: 0.8, lineCap: 'round', interactive: false,
      })
      /* 可见线不接事件（命中交给下面的透明线）。不再 bindPopup / bindTooltip：
         默认气泡是白底方框、悬浮 tooltip 也是个深色方块；链接信息统一在点击后的
         弹窗里看（V2LinkDetail）。 */
      const line = L.polyline(ends, {
        color: link.color,
        weight: BACKBONE_NATIONAL_WEIGHT,
        opacity: 0.95,
        dashArray: DASH[link.type],
        lineCap: 'round',
        interactive: false,
      })
      const hit = L.polyline(ends, {
        pane: 'olibBackboneHitPane',
        color: '#000',
        weight: BACKBONE_HIT_WEIGHT,
        opacity: 0,
        lineCap: 'round',
        bubblingMouseEvents: false,
      })
      hit.on('click', (ev: L.LeafletMouseEvent) => {
        L.DomEvent.stopPropagation(ev.originalEvent)
        onSelectLink({ kind: 'backbone', link }, { x: ev.originalEvent.clientX, y: ev.originalEvent.clientY })
      })
      casing.addTo(casingGroup)
      line.addTo(lineGroup)
      hit.addTo(hitGroup)
      items.push({ link, line, casing, index })
    })

    /* 线宽 = 3.2px × zoomScale(zoom)，随缩放连续变化（z6≈2.4px · z8=3.2px · z10≈4.2px · z12≈5.6px）；
       同端点多条骨干的像素偏移跟着线宽一起重算，任何缩放级别都不叠线。
       偏移量用缩放后的线宽算（不含选中加粗与利用率分级增量），选中时线只变粗、不位移。 */
    const restyle = () => {
      if (!isMapAlive(map)) return
      const zoom = map.getZoom()
      const weight = BACKBONE_NATIONAL_WEIGHT * zoomScale(zoom)
      for (const it of items) {
        const sel = it.index === selectedIndex
        const util = trafficUtil ? trafficUtil(it.link.a.index, it.link.b.index) : null
        const lv: UtilLevel | null = util == null ? null : utilLevelOf(util)
        const ends = offsetEnds(map, it.link, zoom, weight)
        /* 有 IPRAN 利用率的分级着色；没匹配到的压到 55%（图例有说明） */
        const w = weight + (sel ? 2 : 0) + (lv ? LEVEL_EXTRA[lv] : 0)
        const op = sel ? 1 : trafficUtil == null ? 0.95 : util == null ? 0.55 : 1
        it.casing.setLatLngs(ends)
        it.casing.setStyle({ weight: w + 2.6, opacity: sel ? 1 : (util == null && trafficUtil ? 0.45 : 0.8) })
        it.line.setLatLngs(ends)
        it.line.setStyle({
          weight: w,
          opacity: op,
          color: lv ? UTIL_LEVEL_COLORS[lv] : it.link.color,
        })
      }
    }
    restyle()
    const offZoom = onZoomChange(map, restyle)
    return () => {
      offZoom()
      lineGroup.remove()
      hitGroup.remove()
      casingGroup.remove()
    }
  }, [map, links, isDark, selectedLink, onSelectLink, trafficUtil])

  /* ---------- 点地图空白处取消链路选中 ----------
     打开链路弹窗后，点空白（底图 / 县界）即收起；点站点与链路本身都已经
     stopPropagation，不会误触这里。 */
  useEffect(() => {
    if (!isMapAlive(map)) return
    const clear = () => onSelectLink(null)
    map.on('click', clear)
    return () => { map.off('click', clear) }
  }, [map, onSelectLink])

  /* ---------- 外部定位（搜索结果 / 详情按钮） ---------- */
  useEffect(() => {
    if (!focus || !isMapAlive(map)) return
    const site = sites.find((s) => s.index === focus.index && s.located)
    if (!site) return
    const zoom = focus.zoom ?? Math.max(map.getZoom(), 11)
    map.flyTo([site.lat as number, site.lng as number], Math.min(zoom, 13), { duration: 0.7 })
    // 只在 token 变化时飞一次；selected 同步更新不重复触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.token])

  return null
}
