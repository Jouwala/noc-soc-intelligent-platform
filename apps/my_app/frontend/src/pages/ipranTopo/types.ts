/** UME 拓扑页的数据与布局类型（与 /api/ipran-topo/graph 的返回结构对齐）。 */

/** 四张 UME 逻辑拓扑层；与后端 layers.LAYERS 的 key 一一对应，非法值后端会 400。 */
export type LayerKey = 'ipran' | 'ipcore' | 'metro' | 'dwdm'

/** 0 层外上游 / 1 核心 / 2 汇聚 / 3 接入（层级名称按层翻译，见 layerDefs.ts） */
export type Tier = 0 | 1 | 2 | 3

export type Sev = 'crit' | 'major' | 'minor' | 'warn' | 'ok'

/** 站点坐标匹配结果：exact 精确 / fuzzy 近似（需人工确认）/ miss 库内无坐标 / ext 层外设备 */
export type GeoHow = 'exact' | 'fuzzy' | 'miss' | 'ext'

export interface TopoNode {
  id: string
  name: string
  site: string
  tier: Tier
  model: string
  ip: string
  /** 1 = connectionState 正常 */
  up: number
  crit: number
  major: number
  minor: number
  warn: number
  sev: Sev
  lat: number | null
  lon: number | null
  geo: GeoHow
  geoName: string
  /** 网管人工布局坐标（后端按 UME global-topo-layout 换算）；无布局的层为 null */
  nms?: [number, number] | null
  /** true = 层外设备没有布局条目，坐标由邻居质心兜底 */
  nmsFallback?: boolean
  /** 端口级度数（折叠前） */
  deg: number
}

export interface TopoEdge {
  /** 端点 node id */
  s: string
  t: string
  /** 这对机框折叠了几条物理链路 */
  n: number
  /** 组内最小端口速率（GB）；解析不出为 null */
  gb: number | null
  /** 组内 down 的链路条数 */
  down: number
  crit: number
  major: number
  /** 最多 12 条链路名，供悬停明细 */
  ports: string[]
  /**
   * 接收/发送利用率（%）。只有 `?traffic=1` 的响应才有这两项；缺省即界面显示 N/A。
   * 禁止用端口速率 gb 去填。方向口径见 types 顶部与后端 topo_traffic.py：
   * tx = 源设备该端口的发送（源→宿），rx = 同一端口的接收（宿→源）。
   */
  rxUtil?: number | null
  txUtil?: number | null
  /** 命中的物理链路明细（折叠边里每条各自的方向利用率），最多 12 条 */
  utilPorts?: UtilPort[]
  /**
   * 收光功率 dBm：该边所有物理链路、两端 `Input Optical Power` 的**最小值**
   * （最差那一端）。只有 `?optical=1` 的响应才有；缺省即界面显示 N/A。
   * 禁止用发光功率去填 —— 两者含义不同，见后端 topo_optical.py 口径。
   */
  rxDbm?: number | null
  /** 链路衰耗 dB：各物理链路「本端发光 − 对端收光」的最大值；负值=端口配对/计数器异常 */
  lossDb?: number | null
  /**
   * 命中的端口明细（每条物理链路两端各一行，按收光从差到好排），最多 24 行。
   * DWDM 会额外带反向方向的行（`inferred: true`），所以一个单向 span 可能出现 4 行。
   */
  opticalPorts?: OpticalPort[]
}

/** 一条物理链路某一端的光功率明细（由后端匹配与换算，前端不重算） */
export interface OpticalPort {
  /** 本行所属的 UME 物理链路名（`topo_optical.annotate` 写入；推断行沿用原链路） */
  linkName?: string
  /** 本端端口名 */
  port: string
  /** 本端网元名 */
  me: string
  /** src = 本端是该边源设备；dst = 本端是宿设备 */
  side: 'src' | 'dst'
  peerPort: string
  peerMe: string
  /** 本端发光（日均值） */
  outDbm: number | null
  /** 本端收光（日均值） */
  inDbm: number | null
  /** 本端当日最差收光（Min 计数器），不参与上色 */
  minInDbm: number | null
  /**
   * 是否由后端按「同一站点对、同 shelf 伙伴板卡」推断出的反向方向。
   * DWDM 拓扑层每个跨站 span 只登记一个方向，反向行是配对出来的，界面要标「推断」。
   */
  inferred?: boolean
  /** 对端收光（日均值）：即本端发光到达对端后的功率 */
  peerInDbm: number | null
  /** 本端→对端衰耗 = 本端发光 − 对端收光；两端有数据才算 */
  lossDb: number | null
  /**
   * 本行所属链路的设计值（dB，后端按 UME 链路名匹配 dwdm_design 配置后贴上来）。
   * 只有 DWDM 有设计值的跨站链路才有；站内 self-loop 等没有设计值的行缺省，界面显示 N/A。
   * 前端在旧响应缺该字段时按后端已判定的方向板卡对回查（见 designValue.ts）。
   */
  designDb?: number | null
}

/** 一条物理链路的流量利用率明细（由后端匹配，前端不重算） */
export interface UtilPort {
  /** 参与测量的端口名（`side` 说明取的是链路哪一端） */
  port: string
  me: string
  /** src = 本条边的源设备端口；dst = 源侧没采到，退到宿侧 */
  side: 'src' | 'dst'
  gb: number | null
  rx: number | null
  tx: number | null
}

export interface TopoMeta {
  /** 后端回填的层 key / 层名，用于核对响应与当前页签是否一致 */
  layer?: string
  layerName?: string
  fetchedAt?: string
  elapsedSec?: number
  cached?: boolean
  /** 上游取数失败、当前为上次成功数据 */
  stale?: boolean
  ne: number
  ext: number
  rawLinks: number
  foldedLinks: number
  tierCounts: Record<string, number>
  geo: Record<string, number>
  geoMissSites: string[]
  geoFuzzyPairs: { site: string; matched: string }[]
  critNe: number
  warnings: string[]
  /** 网管人工布局：available=false 表示该层 UME 没存布局，界面应禁用「网管」布局 */
  nms?: { available: boolean; count: number; fallback: number }
  /** 流量负载模式的取数情况（仅 `?traffic=1`）；无此字段表示本次响应没带流量数据 */
  traffic?: TrafficMeta
  /** 光功率叠加的取数情况（仅 `?optical=1`）；无此字段表示本次响应没带光功率数据 */
  optical?: OpticalMeta
}

/** 端口光功率贴图结果（后端 topo_optical.annotate_edges 的 meta.optical） */
export interface OpticalMeta {
  /** 实际读取的数据表（自动采集表或导入表） */
  table: string
  /** 数据来源：ume = ipran_kpi_sync 自动采集；import = 人工导入的报表兜底 */
  source?: 'ume' | 'import' | null
  /** 采样时刻（每个网元各自最新那天的 Begin Time，**不是实时值**，界面必须标出来） */
  sampledAt: string | null
  /** 本次读到的原始行数（6 个计数器都在） */
  rows: number
  /** 报表里的网元数 */
  meCount: number
  totalEdges: number
  matchedEdges: number
  totalLinks: number
  matchedLinks: number
  totalPorts: number
  matchedPorts: number
  /** DWDM 设计值校验（只有 dwdm 层有；见后端 dwdm_design.py） */
  design?: OpticalDesignMeta
}

/** 设计值判定结果（后端 dwdm_design.assess 的返回；门户 DWDM 卡同一份） */
export interface OpticalDesignMeta {
  /** 有设计值的跨站链路数（14） */
  total: number
  normal: number
  /** 实测衰耗 > 设计值 */
  high: number
  /** 没有任何可用实测（判定不了，不是 0 dB） */
  noData: number
  /** high + noData */
  abnormal: number
  /** 判定容差 dB（当前 0：实测 > 设计值即超设计） */
  toleranceDb: number
  /** 设计值来源报表名 / 报表日期 */
  source?: string | null
  reportDate?: string | null
  links: OpticalDesignLink[]
  /** 设计值配置不可用时的原因；此时 links 为空，界面显示「无法判定」 */
  error?: string
}

export interface OpticalDesignLink {
  /** UME 链路名（与 edges[].ports[] 逐字相同，也是设计值配置的主键） */
  link: string
  a: string
  b: string
  designDb: number
  /** 各方向里最差的实测衰耗 */
  lossDb: number | null
  /** 最差方向的偏差 = 实测 − 设计 */
  deltaDb: number | null
  status: 'normal' | 'high' | 'noData'
  directions: OpticalDesignDirection[]
}

export interface OpticalDesignDirection {
  /** 源/宿板卡串（含站点名，如 `Kakata-EONA2520[0-2-28]`） */
  src: string
  dst: string
  lossDb: number
  deltaDb: number
  status: 'normal' | 'high' | 'noData'
  /** 反向方向是拓扑推断配对的（不是 UME 登记的那一条） */
  inferred: boolean
  /** exact = 板卡对与报表一致；span = 同一站点对之间的实测（推断/兜底） */
  match: 'exact' | 'span'
}

/** 端口流量贴图结果（后端 topo_traffic.annotate_edges 的 meta.traffic） */
export interface TrafficMeta {
  /** KPI 采样时刻（各表最新一个 Begin Time） */
  sampledAt?: string | null
  /** 参与匹配的 15 分钟表 */
  tables: string[]
  /** 本次读到的原始行数（含 Repeat 的两个方向与 SubPort） */
  rows: number
  totalEdges: number
  matchedEdges: number
  totalPorts: number
  matchedPorts: number
  /** 采到了流量但端口速率解析不出（如 ETH 口）的数量 */
  noBandwidthPorts: number
}

export interface TopoResp {
  nodes: TopoNode[]
  edges: TopoEdge[]
  meta: TopoMeta
}

export interface Pt { x: number; y: number }

/** 分层视图的分带标注；labelKey 由页面翻成文案，count 用于「接入 78 个 · 3 行」这类补充 */
export interface TopoBand {
  y: number
  labelKey: string
  count?: number
  rows?: number
}

export interface LayoutResult {
  pos: Pt[]
  bands: TopoBand[]
  /** 地理视图：有坐标的节点数 / 画布上方的地图区高度 */
  geoMatched?: number
  geoBoxH?: number
}

/** 布局：力导向 / 地理 / 分层 / 网管（UME 人工布局，2026-12-05 新增） */
export type LayoutKey = 'force' | 'geo' | 'tier' | 'nms'
/** 着色：层级 / 在线状态 / 告警级 / 流量负载（Weathermap）/ 光功率（2026-12-07 新增） */
export type ColorMode = 'tier' | 'up' | 'sev' | 'traffic' | 'optical'

/** 邻接索引：adj[i] = [{ n: 邻居下标, e: 边下标 }] */
export interface TopoIndex {
  adj: { n: number; e: number }[][]
  /** 接入点的主归属汇聚下标（-1 表示无）。仅用于布局排序，不代表唯一上游 */
  parent: number[]
  /** 每个节点的全部上游邻居（去重）：双归属设备会同时保留两个上游 */
  upstream: number[][]
  /** 核心+汇聚节点，按「层级 → 度数」排序 */
  hubs: number[]
  hubOrder: Record<number, number>
  byId: Record<string, number>
}

/** 趋势里的一个采样点（利用率 %；缺一个方向就是 null，不是 0） */
export interface TrendPoint {
  /** `YYYY-MM-DD HH:MM:SS`（后端已统一，前端只管格式化显示） */
  t: string
  /** 宿→源（源端接收） */
  rx: number | null
  /** 源→宿（源端发送） */
  tx: number | null
}

/** `GET /api/ipran-topo/link-trend` 的返回（口径见后端 topo_trend.py） */
export interface LinkTrendResp {
  hours: number
  points: TrendPoint[]
  /** 参与计算的端口（两端都可能在，见后端 resolve_links 的说明） */
  ports: { me: string; port: string; gb: number | null; side: 'src' | 'dst' }[]
  tables: string[]
  /** 空结果的原因（`trend_no_ports` / `trend_no_data` / `trend_failed`） */
  warnings: string[]
}
