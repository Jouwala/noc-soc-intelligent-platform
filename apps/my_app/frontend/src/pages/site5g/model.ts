/* ============================================================================
 * site5g/model —— 5G 站点告警与指标页的纯数据工具（?page=site5g）
 * ============================================================================
 * 四个数据源（全部是项目里既有的接口，本页不新增后端路由）：
 *
 *   1. 5G 工参小区：GET /api/ngi-coverage/nr-cells
 *      `app.ngi_nr_cell_param` 全量（约 101 小区 / 34 站），前端走
 *      `location/useLteCells.ts` 的 `useNrCells`，与位置页右上「工参 → 5G 小区」
 *      完全同一份数据、同一套 65° 扇面画法。
 *   2. 全网 5G 指标：GET /api/ran-kpi-15mins/overview?tech=5G
 *      RAN KPI 15 分钟看板的 5G 页签（Object Group = all，即全网汇总）。
 *      指标 id 与「站点 KPI 实时查询」的 5G 指标一一对应（见 METRICS）。
 *   3. 站点/扇区指标：POST /api/site-kpi-rt/query（tech=5G）
 *      和 ?page=site_kpi_rt 同一个按站点查询接口；本页点地图后用它出
 *      扇区级曲线。图表的构造在 pages/siteKpiRt/chart.ts，两处共用。
 *   4. 5G 站点实时告警：GET /api/alarm-dashboard/realtime-drilldown
 *      取 `realtime_alarm` 全量当前告警，再按「站点 ID / 站点名命中 5G 工参」
 *      筛出 5G 站点上的告警。**不按 alarm_dashboard 的 tech 字段筛**：
 *      该字段由 `type`/`restypename` 推断（backend/routers/alarm_dashboard.py
 *      `_tech_from_record`），5G 消息常常没有 type，会落到 OTHER / 4G，
 *      按它筛会把 5G 站点的告警漏掉。站点命中是更可靠的判定。
 * ========================================================================== */
import type { LteCell } from '../location/lteCells'
import type { Overview15, Widget15 } from '../ranKpi15m/helpers'

export type Alarm5gRow = {
  site_id?: string | null
  site_name?: string | null
  severity?: string | null
  alarm_title?: string | null
  alarm_raised_time?: string | null
  duration?: string | null
  tt_id?: string | null
}

export type Site5gSite = {
  /** gNB ID（工参 gNodeBID / enodeb_id） */
  id: string
  name: string
  lat: number
  lon: number
  cells: LteCell[]
}

export type Site5gMetric = {
  /** 与 /api/site-kpi-rt 结果的 metrics[].key 一致 */
  key: string
  labelKey: string
  /** UME PM 指标 id（与 ran_kpi_15mins 的 widgets[].id 一致） */
  widgetId: string
  unit: string
  /** UME 的比例值（0~1）→ 图上 ×100 */
  pct: boolean
  /** 原始值换算系数：5G 流量模板是 MByte，展示统一 GB */
  scale: number
}

/**
 * 9 个指标 = 「站点 KPI 实时查询」5G 结果里的全部指标（顺序同后端
 * `METRICS_5G`）。用户要求「指标是 ALL 的指标」，所以本页不做勾选，
 * 默认全部铺开；全网视图与站点弹窗用同一份清单。
 */
export const METRICS: Site5gMetric[] = [
  { key: 'dl_prb', labelKey: 'siteKpiRt.m.dlPrb', widgetId: '1656651157492', unit: '%', pct: true, scale: 1 },
  { key: 'ul_prb', labelKey: 'siteKpiRt.m.ulPrb', widgetId: '1656651157491', unit: '%', pct: true, scale: 1 },
  { key: 'dl_traffic_gb', labelKey: 'siteKpiRt.m.dlTraffic', widgetId: '1656651157490', unit: 'GB', pct: false, scale: 1 / 1024 },
  { key: 'ul_traffic_gb', labelKey: 'siteKpiRt.m.ulTraffic', widgetId: '1702277044952', unit: 'GB', pct: false, scale: 1 / 1024 },
  { key: 'dl_thr_mbps', labelKey: 'siteKpiRt.m.dlThr', widgetId: '1656651157488', unit: 'Mbps', pct: false, scale: 1 },
  { key: 'ul_thr_mbps', labelKey: 'siteKpiRt.m.ulThr', widgetId: '1656651157487', unit: 'Mbps', pct: false, scale: 1 },
  { key: 'active_ues', labelKey: 'siteKpiRt.m.activeUes', widgetId: '1702277044516', unit: '', pct: false, scale: 1 },
  { key: 'dl_user_thr_mbps', labelKey: 'siteKpiRt.m.dlUserThr', widgetId: '1656651157484', unit: 'Mbps', pct: false, scale: 1 },
  { key: 'ul_user_thr_mbps', labelKey: 'siteKpiRt.m.ulUserThr', widgetId: '1656651157485', unit: 'Mbps', pct: false, scale: 1 },
]

/** 工参小区 → 站点（按 gNodeBID 归组；坐标优先取站点坐标）。 */
export function groupSites(cells: LteCell[]): Site5gSite[] {
  const map = new Map<string, Site5gSite>()
  for (const c of cells) {
    const id = (c.enbId || '').trim()
    const key = id || `${c.lat.toFixed(4)},${c.lon.toFixed(4)}`
    let site = map.get(key)
    if (!site) {
      site = { id: key, name: c.enbName || key, lat: c.lat, lon: c.lon, cells: [] }
      map.set(key, site)
    }
    if (!site.name && c.enbName) site.name = c.enbName
    site.cells.push(c)
  }
  return Array.from(map.values())
    .map(s => ({ ...s, cells: s.cells.slice().sort((a, b) => (a.sector ?? 0) - (b.sector ?? 0) || a.name.localeCompare(b.name)) }))
    .sort((a, b) => a.name.localeCompare(b.name))
}

/** 站点名/ID 归一化：去空白、标点、大小写，兼容 'LISCR' vs 'Liscr'、'R.I.A' vs 'RIA'。 */
export function normKey(v: unknown): string {
  return String(v ?? '').toLowerCase().replace(/[^a-z0-9\u4e00-\u9fa5]/g, '')
}

export type AlarmIndex = {
  /** siteId → 该站当前告警（顺序按 API 返回） */
  bySite: Map<string, Alarm5gRow[]>
  /** 能落到 5G 工参站点上的告警总数 */
  matched: number
}

/**
 * 把实时告警落到 5G 工参站点。
 *
 * 匹配顺序：`site_id` 精确等于 gNB ID → `site_name` 归一化等于站名 →
 * `site_id` 归一化等于站名（GIS 曾经处理过「site_id 填成站名」的脏数据）。
 * 只保留前 5000 条由调用方负责；命中不了的告警不猜测、不硬塞。
 */
export function indexAlarms(alarms: Alarm5gRow[], sites: Site5gSite[]): AlarmIndex {
  const byId = new Map<string, Site5gSite>()
  const byName = new Map<string, Site5gSite>()
  for (const s of sites) {
    if (s.id) byId.set(normKey(s.id), s)
    if (s.name) byName.set(normKey(s.name), s)
  }
  const bySite = new Map<string, Alarm5gRow[]>()
  let matched = 0
  for (const a of alarms) {
    const sid = normKey(a.site_id)
    const sname = normKey(a.site_name)
    const site = (sid && byId.get(sid)) || (sname && byName.get(sname)) || (sid && byName.get(sid)) || undefined
    if (!site) continue
    matched += 1
    const list = bySite.get(site.id)
    if (list) list.push(a)
    else bySite.set(site.id, [a])
  }
  return { bySite, matched }
}

export type AlarmStats = {
  total: number
  affected: number
  critical: number
  major: number
  minor: number
  warning: number
  event: number
}

const SEV_INT = { critical: 1, major: 2, minor: 3, warning: 4, event: 5 } as const

export function severityKey(v: unknown): keyof typeof SEV_INT | '' {
  const s = String(v ?? '').trim().toLowerCase()
  return (s in SEV_INT ? s : '') as keyof typeof SEV_INT | ''
}

export function alarmStats(index: AlarmIndex): AlarmStats {
  const out: AlarmStats = { total: 0, affected: index.bySite.size, critical: 0, major: 0, minor: 0, warning: 0, event: 0 }
  for (const list of index.bySite.values()) {
    for (const a of list) {
      out.total += 1
      const k = severityKey(a.severity)
      if (k) out[k] += 1
    }
  }
  return out
}

export type AlarmDrillKind = 'total' | 'affected' | 'severe' | 'inventory'

/** 下钻里的一条告警，带上它落到的工参站点，避免弹窗里再匹配一次。 */
export type AlarmDrillRow = Alarm5gRow & { siteKey: string }

export type SiteDrillRow = {
  site: Site5gSite
  alarms: number
  severe: number
}

function isSevere(a: Alarm5gRow): boolean {
  const k = severityKey(a.severity)
  return k === 'critical' || k === 'major'
}

/**
 * 告警卡下钻的行。行数必须等于卡片上的数字：
 *   total = 命中 5G 站点的全部告警；severe = 其中 Critical + Major。
 */
export function drillAlarms(index: AlarmIndex, kind: 'total' | 'severe'): AlarmDrillRow[] {
  const rows: AlarmDrillRow[] = []
  for (const [siteKey, list] of index.bySite) {
    for (const a of list) {
      if (kind === 'severe' && !isSevere(a)) continue
      rows.push({ ...a, siteKey })
    }
  }
  const rank = (a: AlarmDrillRow) => SEV_INT[severityKey(a.severity) || 'event'] || 9
  return rows.sort((a, b) => rank(a) - rank(b) || String(a.site_name || '').localeCompare(String(b.site_name || '')))
}

/**
 * 站点卡下钻的行。affected 一行一站，行数 = alarmStats().affected；
 * inventory 是工参里的全部 5G 站点，行数 = sites.length。
 */
export function drillSites(index: AlarmIndex, sites: Site5gSite[], kind: 'affected' | 'inventory'): SiteDrillRow[] {
  const rows = sites.map((site) => {
    const list = index.bySite.get(site.id) || []
    return { site, alarms: list.length, severe: list.filter(isSevere).length }
  })
  const picked = kind === 'affected' ? rows.filter(r => r.alarms > 0) : rows
  if (kind === 'inventory') {
    picked.sort((a, b) => a.site.name.localeCompare(b.site.name))
  } else {
    picked.sort((a, b) => b.alarms - a.alarms || a.site.name.localeCompare(b.site.name))
  }
  return picked
}

/** 站点的告警按严重度排序（Critical 在前）。 */
export function sortAlarms(list: Alarm5gRow[]): Alarm5gRow[] {
  const rank = (a: Alarm5gRow) => SEV_INT[severityKey(a.severity) || 'event'] || 9
  return list.slice().sort((a, b) => rank(a) - rank(b))
}

/**
 * 从 RAN KPI 15 分钟结果里取出本页指标，并按展示单位换算。
 * 找不到对应 widget（上游模板改了指标 id）时返回 null，页面显示「无数据」，
 * 不拿相邻指标顶替。
 */
export function networkMetricWidget(overview: Overview15 | null, def: Site5gMetric): Widget15 | null {
  if (!overview) return null
  const w = (overview.widgets || []).find(x => x.id === def.widgetId)
  if (!w) return null
  if (def.scale === 1) return w
  const rows = (w.rows || []).map((r) => {
    const raw = r[2]
    const v = raw === null || raw === undefined || raw === '' ? null : Number(raw) * def.scale
    return [r[0], r[1], Number.isFinite(v as number) ? (v as number) : null] as [string, string, number | null]
  })
  return { ...w, rows, unit: def.unit, pct: def.pct }
}

/** 图表卡片标题：i18n 文案 + 单位。 */
export function metricTitle(t: (k: string) => string, def: Site5gMetric): string {
  const label = t(def.labelKey)
  return def.unit ? `${label} (${def.unit})` : label
}
