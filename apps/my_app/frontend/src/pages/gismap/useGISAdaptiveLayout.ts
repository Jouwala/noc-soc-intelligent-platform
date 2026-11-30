/* GIS 地图按实测画布高度自适应（2026-11-30，用户报障 1080p 下图例遮挡地图）
 *
 * 唯一真相源是 Leaflet 画布的**实测高度 H**（MapMetrics 回报的 clientHeight），
 * 不是视口尺寸、不是分辨率、不是系统缩放 —— 同一台 1920×1080 在门户内嵌
 * （画布约 800px）与直开 /myapp/?page=gis（约 574px）下档位不同，写死视口
 * 档位必然错一半。
 *
 * 档位表（H = 实测画布高，综合 ChatGPT + Gemini 两家建议 + 本地代码核实后定）：
 *
 *   档  H          zoom   排名行数  图例            宽度（图例/排名）
 *   A   ≥840       8      8         展开            240 / 240
 *   B   700–839    7.5    5         折叠为标题栏    210 / 190
 *   C   620–699    7.5    3         折叠 + 紧凑     180 / 164
 *   D   <620       7      0（仅总数+入口） 折叠 + 紧凑 + 抽屉式  180 / 0
 *
 * 两点纠正（写在这里免得后人又按两家原稿改回去）：
 *   · ChatGPT 的 A 档 ≥920px 是错的：好屏（1560×1440）上门户画布就是 860px，
 *     按 920 会把好屏误判进 B 档、凭空降 zoom。A 档取 Gemini 的 ≥840px。
 *   · Gemini 担心 zoomSnap 会把 7.5 吸附成 8 —— 已核实不成立：
 *     LeafletMap.tsx:560 已有 zoomSnap: 0.5，7.5 档可直接用。
 *
 * zoom 档位的算术依据（olbr.css 的 --maprow-h 注释同款算式）：
 *   Web Mercator 每像素米数 = 156543.03392 × cos(6.45°) / 2^zoom；
 *   利比里亚南北 467.5km：zoom 8 需 769px、7.5 需 544px、7 需 385px。
 *   档位表的 zoom 值按此算过：A 档 8 需 789px（含 20px 余量）≤ 840；
 *   B/C 档 7.5 需 564px ≤ 620；D 档 7 需 405px < 620。见 gisSafeZoom。
 *
 * 迟滞：档位边界（840/700/620）各带 20px 死区 —— 跌出要低于边界 20px，
 *   回升要达到边界本身。窗口在边界附近抖动（滚动条出现/消失、字体落定）
 *   时不会来回跳档、反复重算避让与重绘。
 *
 * 手动优先：用户手动点的 zoom 下拉、手动展开的图例，自动逻辑不重置；
 *   只有档位向更矮的一档跃迁时，图例的手动展开才会被收回（安全降级，
 *   见 MapLegendOverlay 的 tier 监听；zoom 手动值永不被自动改写）。
 *
 * 总开关：GIS_ADAPTIVE_ENABLED = false 时回到改动前行为（zoom 8、排名 8 行、
 *   图例展开、旧宽度），用于线上出问题时一键回退，不用回滚代码。
 */
import { useEffect, useState } from 'react'

/** 自适应总开关（2026-11-30）：false = 回到改动前行为，不用回滚代码。 */
export const GIS_ADAPTIVE_ENABLED = true

export type GISLayoutTier = 'A' | 'B' | 'C' | 'D'

export interface GISLayoutProfile {
  tier: GISLayoutTier
  /** 该档自动取景的 zoom（只在用户没手动选过 zoom 时应用，见 GISMap 的 auto-zoom） */
  zoom: number
  /** 区域排名条显示行数；0 = 只显示总数 + 展开入口 */
  rankRows: number
  /** 图例默认是否折叠为标题栏 */
  legendCollapsed: boolean
  /** 图例是否紧凑（行距/内边距收一档） */
  legendCompact: boolean
  /** 图例面板宽（px） */
  legendWidthPx: number
  /** 排名条面板宽（px）；0 = 该档不显示排名条 */
  rankWidthPx: number
}

/** 档位边界：B|A、 C|B、 D|C 三条分界（下标 2/1/0 对应 A/B/C 的下沿）。 */
const TIER_BOUNDS = [620, 700, 840]
const TIER_ORDER: Record<GISLayoutTier, number> = { D: 0, C: 1, B: 2, A: 3 }

/** 不带迟滞的原始档位：H ≤ 0（测量值未到）时回 A 档 = 改动前行为。 */
export function gisLayoutTierForHeight(h: number): GISLayoutTier {
  if (h <= 0) return 'A'
  if (h >= 840) return 'A'
  if (h >= 700) return 'B'
  if (h >= 620) return 'C'
  return 'D'
}

/** 带 20px 迟滞的档位判定：current 是上一档，h 是最新实测高度。
 *  上升要达到边界本身，下跌要低于边界 20px —— 边界附近抖动不跳档。 */
export function resolveGISLayoutTier(h: number, current: GISLayoutTier): GISLayoutTier {
  if (h <= 0) return current
  const target = gisLayoutTierForHeight(h)
  if (target === current) return current
  const cur = TIER_ORDER[current]
  if (TIER_ORDER[target] > cur) {
    /* 上升：越过当前档的上沿边界才升档（D→C 看 620，C→B 看 700，B→A 看 840）。 */
    return h >= TIER_BOUNDS[cur] ? target : current
  }
  /* 下跌：低于当前档的下沿边界 20px 才降档（A→B 看 840-20，B→C 看 700-20，C→D 看 620-20）。 */
  return h < TIER_BOUNDS[cur - 1] - 20 ? target : current
}

const TIER_PROFILES: Record<GISLayoutTier, Omit<GISLayoutProfile, 'tier'>> = {
  A: { zoom: 8, rankRows: 8, legendCollapsed: false, legendCompact: false, legendWidthPx: 240, rankWidthPx: 240 },
  B: { zoom: 7.5, rankRows: 5, legendCollapsed: true, legendCompact: false, legendWidthPx: 210, rankWidthPx: 190 },
  C: { zoom: 7.5, rankRows: 3, legendCollapsed: true, legendCompact: true, legendWidthPx: 180, rankWidthPx: 164 },
  D: { zoom: 7, rankRows: 0, legendCollapsed: true, legendCompact: true, legendWidthPx: 180, rankWidthPx: 0 },
}

export function gisLayoutProfileForTier(tier: GISLayoutTier): GISLayoutProfile {
  return { tier, ...TIER_PROFILES[tier] }
}

/** 安全 zoom：给定画布高 h 与期望 zoom，返回「能装下利比里亚全境」的最大 zoom。
 *  只降不升（期望值已合要求时原样返回）。算式与 olbr.css 的 --maprow-h 注释同源：
 *  zoom 8 → 607.6 m/px → 全境需 769px（+20px 余量 = 789）；7.5 → 564px；7 → 405px。
 *  档位表的 zoom 已按此算过，本函数是兜底 + 单测锚点（GISMap 不拿它改写手动 zoom）。 */
export function gisSafeZoom(h: number, requestedZoom: number): number {
  if (h <= 0) return requestedZoom
  const metresPerPx = (zoom: number) => (156543.03392 * Math.cos((6.45 * Math.PI) / 180)) / 2 ** zoom
  let zoom = requestedZoom
  while (zoom > 7 && 467500 / metresPerPx(zoom) + 20 > h) zoom -= 0.5
  return zoom
}

/** 自适应布局 hook：输入实测画布高（null = 未测到），输出当前档位档案。
 *  开关关闭或未测到时回 A 档（= 改动前行为）。档位变化走迟滞判定。 */
export function useGISAdaptiveLayout(height: number | null): GISLayoutProfile {
  const [tier, setTier] = useState<GISLayoutTier>('A')
  useEffect(() => {
    if (!GIS_ADAPTIVE_ENABLED || height == null) {
      setTier('A')
      return
    }
    setTier(prev => resolveGISLayoutTier(height, prev))
  }, [height])
  return gisLayoutProfileForTier(tier)
}
