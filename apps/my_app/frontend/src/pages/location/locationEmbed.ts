/* ============================================================================
 * location/locationEmbed —— 位置页三种入口的纯函数（无 React、不读 window）
 * ============================================================================
 * 完整页、Coverage / maponly=1、以及 CCH 用的 locmap=1 必须互不影响。
 * 把判定集中在这里，单元测试可以直接覆盖，页面组件只消费返回值。
 *
 *   · full     ?page=location（无 maponly / locmap，也没有 forceMapOnly）
 *              完整分析页：侧栏 + 地图；hideChrome（无 LAYERS，RSRP 默认关，保留工参）
 *   · maponly  ?page=coverage（App 传入 forceMapOnly）或 ?maponly=1 / true
 *              只留地图；显示 LAYERS，覆盖 RSRP 默认开（GIS Map Coverage&User / 旧嵌入）
 *   · locmap   ?locmap=1 / true（且未被 maponly / forceMapOnly 抢先）
 *              只留地图，但画布与完整页相同：hideChrome，无侧栏、无 LAYERS、RSRP 默认关
 *
 * 同时带 maponly=1 与 locmap=1 时，maponly 优先，保证现有嵌入行为不变。
 * ========================================================================== */

export type LocationEmbedMode = 'full' | 'maponly' | 'locmap'

export type LocationMapCardFlags = {
  /** 只渲染铺满的地图卡 + 扇区抽屉，不渲染侧栏 / 标题卡 / 控制条 */
  canvasOnly: boolean
  /** 不套卡片壳，画布铺满（iframe 里 100vh） */
  bare: boolean
  /** 不画左上 LAYERS 与左下站点图例；覆盖 RSRP 默认关；右上工参仍在 */
  hideChrome: boolean
}

function flagOn(v: string | null): boolean {
  return v === '1' || v === 'true'
}

/** 从查询串（可带或不带前导 ?）和 coverage 页的 forceMapOnly 判定入口。 */
export function readLocationEmbedMode(search: string, forceMapOnly = false): LocationEmbedMode {
  if (forceMapOnly) return 'maponly'
  const q = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search)
  if (flagOn(q.get('maponly'))) return 'maponly'
  if (flagOn(q.get('locmap'))) return 'locmap'
  return 'full'
}

export function locationMapCardFlags(mode: LocationEmbedMode): LocationMapCardFlags {
  switch (mode) {
    case 'maponly':
      return { canvasOnly: true, bare: true, hideChrome: false }
    case 'locmap':
      return { canvasOnly: true, bare: true, hideChrome: true }
    default:
      return { canvasOnly: false, bare: false, hideChrome: true }
  }
}

/* ------------------------------------------------------------------ *
 * CCH Location 页签的初始取景专属行为（2026-12-06）
 * ------------------------------------------------------------------ *
 * 只对 locmap 生效：完整页与 Coverage&User 的手感不能被顺带改掉。
 * 单独做成纯函数，让「只有 locmap 才放大」这条不变量由单元测试守住，
 * 而不是散在页面 JSX 里的三元表达式。 */

/** 全国取景后再放大几级。0 = 不放大，1 = 等价于点一次 Leaflet 的 +。 */
export function locationInitialZoomDelta(mode: LocationEmbedMode): number {
  return mode === 'locmap' ? 1 : 0
}

/* ------------------------------------------------------------------ *
 * 地图左上角的统一搜索框（2026-12-23 起站点 / 电话合并为一个浮层）
 * ------------------------------------------------------------------ *
 * 完整页（`?page=location`）与 CCH 的 `?locmap=1` 都挂同一个
 * UnifiedLocationSearch，同时支持电话号码、站点 ID 与站名：
 *   · full 原本有站点搜索框，locmap 原本有电话搜索框 —— 两者曾是同一位置
 *     （left:56, top:12）的两个独立浮层，现在合并为一个，避免叠框；
 *   · `?maponly=1` / `?page=coverage` 是「只留地图」的看板画布，原本没有
 *     搜索框，保持原样（不往小画布上加搜索框）。
 * 做成纯函数，由单元测试守住「full + locmap 有、maponly 没有」这条不变量。 */
export function locationShowsMapSearch(mode: LocationEmbedMode): boolean {
  return mode === 'full' || mode === 'locmap'
}
