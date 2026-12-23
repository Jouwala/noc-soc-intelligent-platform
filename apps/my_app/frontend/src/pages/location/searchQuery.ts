/* ============================================================================
 * location/searchQuery —— 位置地图统一搜索的纯函数
 * ============================================================================
 * 统一搜索框同时支持「电话 / 站点 ID / 站点名」：
 *   · 站点：无论输入什么形态，都防抖后调用 `/gis/sites/search`，由后端按
 *     site_name / site_id 匹配 —— 不用「是否纯数字」去猜站点 ID 还是号码。
 *   · 电话：VMAX 诊断/CCA 一次查询会打多个上游（四源诊断约 20 秒），不能
 *     每次击键都自动触发。这里只把「像电话号码」的关键字整理成一个可点击的
 *     「查询号码」候选项；用户明确选中后才走 useVmaxDiagnosis 的 run()。
 *
 * 数字形态既可能是站点 ID 也可能是号码，所以这两件事互不排斥：数字关键字
 * 仍会查站点，同时（满足号码形态时）额外给出号码候选项，由用户决定。
 * ========================================================================== */

/** 站点搜索防抖（毫秒）。与人员页 MapSearch 同值：太短会在每次击键都打后端。 */
export const SITE_SEARCH_DEBOUNCE_MS = 250

/** 号码候选项的形态：可选 + 开头，6–24 位数字（允许空格 / 连字符分隔）。
 *  下限 6 位避免把 4–5 位的常见站点 ID 也变成号码候选；上限沿用原电话搜索
 *  输入框的 24 字符限制。不满足时只是不显示号码动作，站点搜索照常进行。 */
const PHONE_SHAPE = /^\+?\d{6,24}$/

/** 把关键字整理成可查询的号码；不像号码时返回 null（不做任何猜测）。 */
export function phoneCandidateOf(raw: string): string | null {
  const compact = raw.trim().replace(/[\s-]/g, '')
  return PHONE_SHAPE.test(compact) ? compact : null
}

/**
 * 回车键决策（纯函数，便于单测）：
 *   · 'pass'  —— 不拦截，交给 AutoComplete / rc-select 的原生行为（普通站点关键字、
 *                或号码形态下用户用方向键把高亮移到了站点候选）。
 *   · 'phone' —— 直接走与点选号码候选完全相同的订户查询路径，并拦截原生事件，
 *                避免 rc-select 再选中一次造成重复查询。
 *   · 'block' —— 订户查询加载中 / 同一次回车已触发过：取消默认行为并拦截，
 *                不发起查询。
 *   · 'composing' —— 输入法组合输入中：只阻止 rc-select / Leaflet 收到 Enter，
 *                    **不能 preventDefault()**，否则会阻断输入法上屏 / 确认输入。
 *
 * 为什么不能只依赖 AutoComplete：antd 6.5 的 combobox 在未显式开启
 * defaultActiveFirstOption 时 activeIndex 为 -1，回车只会关闭下拉、不会调用
 * onSelect。组件里同时开启 defaultActiveFirstOption 并使用本决策兜底：即使
 * 高亮尚未建立（例如刚输入完、或 Esc 收起下拉后再按回车）也能触发号码查询。
 */
export type SearchEnterAction = 'pass' | 'phone' | 'block' | 'composing'

export function searchEnterAction(input: {
  key: string
  /** 已通过 phoneCandidateOf 整理出的号码；非号码形态为 null。 */
  phoneCandidate: string | null
  /** 输入法组合输入中（nativeEvent.isComposing / keyCode 229）。 */
  composing: boolean
  /** 订户查询加载中（CCA loading）。 */
  loading: boolean
  /** 本次按下 Enter 是否已经触发过（keyup 前 / 防按键重复）。 */
  locked: boolean
  /** 下拉是否展开。 */
  open: boolean
  /** rc-select 当前高亮的候选项 value。 */
  activeValue: string | null
}): SearchEnterAction {
  if (input.key !== 'Enter') return 'pass'
  /* 组合态优先于号码形态判断：任何关键字的 IME 确认都只停止向下传播，
     绝不取消默认行为，让输入法完成上屏。 */
  if (input.composing) return 'composing'
  if (!input.phoneCandidate) return 'pass'
  if (input.loading || input.locked) return 'block'
  /* 号码形态下默认高亮号码候选；用户用方向键移到站点候选项时，仍让原生
     AutoComplete 完成站点选中（否则会破坏站点候选的键盘选择）。 */
  if (input.open && input.activeValue?.startsWith('site:')) return 'pass'
  return 'phone'
}
