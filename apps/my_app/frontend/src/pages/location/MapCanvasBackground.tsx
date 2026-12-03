/* ============================================================================
 * location/MapCanvasBackground —— 把地图容器底色对齐当前主题的底图底色
 * ============================================================================
 * 为什么需要这一层（2026-11-30 用户反馈「深色主题下地图没有适配好」）：
 *
 *  Leaflet 自带 `.leaflet-container { background: #ddd }`（leaflet.css）。
 *  PMTiles 瓦片是**矢量 Canvas**，只覆盖已经载入的那几块；首屏那几百毫秒、
 *  以及本机 PMTiles 还没返回的瓦片上，露出来的就是这块 `#ddd` 浅灰。
 *  浅色主题下灰底尚可接受，深色主题下整张地图是「深色页面里一块浅灰板」，
 *  看起来像地图没渲染出来。
 *
 *  这里把 Leaflet 容器的内联背景改成与 `PmtilesLayer` 的 `backgroundColor`
 *  **同一个值**（`gismap/basemap.ts` 的 `basemapTheme(isDark).background`），
 *  瓦片未到时的底色就与已渲染瓦片的底色一致，不再闪灰。
 *
 *  为什么不用 CSS：`index.css` 里已有的 `.leaflet-container` 规则是全局的，
 *  改它会影响所有地图页；本页主题切换走 `isDark`（运行时值），内联样式能
 *  随主题即时更新，也不会和共享样式表里的其它地图规则互相覆盖。
 *
 *  2026-12-03 起也被 `?page=olibTopo_v2` 的地理视图复用（用户要求两页地图
 *  配置一致）：那一页同样要「深色主题下画布底色 = 底图底色」，共用这一份
 *  实现，不再各写一遍 effect。
 * ========================================================================== */
import { useEffect } from 'react'

import { isMapAlive, useMap } from '../../components/LeafletMap'
import { basemapTheme } from '../gismap/basemap'

export function MapCanvasBackground({ isDark }: { isDark: boolean }) {
  const map = useMap()

  useEffect(() => {
    if (!isMapAlive(map)) return
    const el = map.getContainer()
    const prev = el.style.background
    el.style.background = basemapTheme(isDark).background
    return () => {
      el.style.background = prev
    }
  }, [map, isDark])

  return null
}
