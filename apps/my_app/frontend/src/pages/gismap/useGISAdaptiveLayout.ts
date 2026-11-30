/* GIS 地图按实测画布高度自适应（2026-11-30，用户报障 1080p 下图例遮挡地图）
 *
 * 唯一真相源是 Leaflet 画布的**实测高度 H**（MapMetrics 回报的 clientHeight），
 * 不是视口尺寸、不是分辨率、不是系统缩放 —— 同一台 1920×1080 在门户内嵌
 * 与直开 /myapp/?page=gis 下画布高度不同，写死视口档位必然错一半。
 *
 * 档位标定点（2026-11-30，Muse 1 用 Playwright 在生产 my_app 上实测，见 PR #338
 * 审核意见第 1 条；不要再拿 860 当画布值）：
 *   · 门户 1560×1440：iframe 858 → 画布 **722**（1560 宽）；iframe 860 → 762（1920 宽）
 *   · 门户 iframe 620 → 画布 **482**（1560 宽）/ **522**（1920 宽）
 *   · 门户把 --maprow-h 钉在 [620, 860]，所以门户内画布上限只有 722 / 762。
 *   860 是 .maprow / iframe 的高，不是画布高 —— 第一版按 860 标 A 档 ≥840，
 *   A 在门户内永远不可达，好屏会被误判进 B 档（折叠图例 + zoom 7.5 + 5 行排名）。
 *   修正：A 档取 ≥700，好屏 722 落 A、行为与改动前一致；1080p 门户画布 522 落 C 档。
 *
 * 档位表（H = 实测画布高）：
 *
 *   档  H          zoom   排名行数  图例            宽度（图例/排名）
 *   A   ≥700       8      8         展开            208 / 240
 *   B   560–699    7.5    5         折叠为标题栏    210 / 190
 *   C   480–559    7.5    3         折叠 + 紧凑     180 / 164
 *   D   <480       7.5    0（仅总数+入口） 折叠 + 紧凑  180 / 180
 *
 * 宽度说明：A 档两值就是改动前旧值（图例 208 = 旧 13rem 上限、排名 240 = 旧默认），
 *   A 档 = 行为不变；D 档排名条给真宽度 180（入口按钮要可见，不能写 0 ——
 *   0 会让面板宽变成 min(58vw, 0px)，总数 + 入口一起被裁掉，见 PR #338 审核第 2 条）。
 *   zoom 不上整数 7：ZOOM_LEVELS = [7.5, 8, 8.5]，7 不在取景档位控件里，
 *   写 7 会让控件显示「无选中」，用户也无法用控件回到 7（2026-10-14 已定不上 7）。
 *
 * 迟滞：档位边界（700/560/480）各带 20px 死区 —— 跌出要低于边界 20px，
 *   回升要达到边界本身。窗口在边界附近抖动（滚动条出现/消失、字体落定）
 *   时不会来回跳档、反复重算避让与重绘。
 *
 * 手动优先：用户手动点的 zoom 下拉、手动展开的图例，自动逻辑不重置；
 *   只有档位向更矮的一档跃迁时，图例的手动展开才会被收回（安全降级，
 *   见 MapLegendOverlay 的 tier 监听；zoom 手动值永不被自动改写）。
 *
 * 门控与总开关：GIS_ADAPTIVE_ENABLED = false，或调用方传 enabled = false
 *   （GISMap 只在 mode === 'all' 时启用；实时页无取景控件、行为保持改动前），
 *   都回到改动前行为（zoom 8、排名 8 行、图例展开、旧宽度 208/240、
 *   图例 maxHeight 走旧 calc 兜底），用于线上出问题时一键回退，不用回滚代码。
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
  /** 图例是否紧凑（行距/内边距收一档，C/D 档用） */
  legendCompact: boolean
  /** 图例面板宽（px）；A 档 208 = 改动前旧值 */
  legendWidthPx: number
  /** 排名条面板宽（px）；D 档给真宽度，入口按钮才可见 */
  rankWidthPx: number
}

/** 档位边界：B|A、 C|B、 D|C 三条分界（下标 2/1/0 对应 A/B/C 的下沿）。 */
const TIER_BOUNDS = [480, 560, 700]
const TIER_ORDER: Record<GISLayoutTier, number> = { D: 0, C: 1, B: 2, A: 3 }

/** 不带迟滞的原始档位：H ≤ 0（测量值未到）时回 A 档 = 改动前行为。 */
export function gisLayoutTierForHeight(h: number): GISLayoutTier {
  if (h <= 0) return 'A'
  if (h >= 700) return 'A'
  if (h >= 560) return 'B'
  if (h >= 480) return 'C'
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
    /* 上升：越过当前档的上沿边界才升档（D→C 看 480，C→B 看 560，B→A 看 700）。 */
    return h >= TIER_BOUNDS[cur] ? target : current
  }
  /* 下跌：低于当前档的下沿边界 20px 才降档（A→B 看 700-20，B→C 看 560-20，C→D 看 480-20）。 */
  return h < TIER_BOUNDS[cur - 1] - 20 ? target : current
}

const TIER_PROFILES: Record<GISLayoutTier, Omit<GISLayoutProfile, 'tier'>> = {
  A: { zoom: 8, rankRows: 8, legendCollapsed: false, legendCompact: false, legendWidthPx: 208, rankWidthPx: 240 },
  B: { zoom: 7.5, rankRows: 5, legendCollapsed: true, legendCompact: false, legendWidthPx: 210, rankWidthPx: 190 },
  C: { zoom: 7.5, rankRows: 3, legendCollapsed: true, legendCompact: true, legendWidthPx: 180, rankWidthPx: 164 },
  D: { zoom: 7.5, rankRows: 0, legendCollapsed: true, legendCompact: true, legendWidthPx: 180, rankWidthPx: 180 },
}

export function gisLayoutProfileForTier(tier: GISLayoutTier): GISLayoutProfile {
  return { tier, ...TIER_PROFILES[tier] }
}

/** 自适应布局 hook：输入实测画布高（null = 未测到），输出当前档位档案。
 *  开关关闭、调用方禁用（如实时页）或未测到时回 A 档（= 改动前行为）。
 *  档位变化走迟滞判定。 */
export function useGISAdaptiveLayout(height: number | null, enabled = true): GISLayoutProfile {
  const [tier, setTier] = useState<GISLayoutTier>('A')
  useEffect(() => {
    if (!enabled || !GIS_ADAPTIVE_ENABLED || height == null) {
      setTier('A')
      return
    }
    setTier(prev => resolveGISLayoutTier(height, prev))
  }, [height, enabled])
  return gisLayoutProfileForTier(tier)
}
