/* ============================================================================
 * siteKpiRt/chart —— 站点 KPI 实时查询的图表公共构造
 * ============================================================================
 * 三处共用：
 *   1. `?page=site_kpi_rt`（SiteKpiRt.tsx）—— 按站点查，扇区分组铺卡片；
 *   2. `?page=site5g`（site5g/SiteKpiModal.tsx）—— 地图点 5G 站点后弹窗，
 *      同样按扇区铺「全部指标」；
 *   3. 位置页点扇面后的 PRB 抽屉（location/SectorKpiDrawer.tsx）—— 图表尺寸
 *      自己排，但配色与指标文案复用本模块。
 *
 * 放在独立模块而不是各写一份：这几条链路取的是同一个 `/api/site-kpi-rt`
 * 结果结构（grid / cells / metrics / series），曲线名、频点配色、tooltip
 * 单位必须完全一致，否则同一站在不同入口会看到不一样的图例。
 * 本模块只做**排版**，不重算口径（AGENTS 三.3c）。
 * ========================================================================== */
import { axisLabel, axisLine, darkTooltip } from '../../theme'

export interface CellMeta {
  cell_name: string
  cell_id?: string | null
  sector: number
  carrier_mhz?: number | null
  carrier_label: string
  source: string
}

export interface MetricMeta {
  key: string
  label: string
  unit: string
}

/** 图表只需要结果里的这四块；完整结果（range / warnings 等）留在页面层。 */
export interface SiteKpiChartData {
  grid: string[]
  cells: CellMeta[]
  metrics: MetricMeta[]
  series: Record<string, Record<string, [string, number | null][]>>
}

/** 指标文案键：显式列举，避免动态拼键被 check:i18n 判为缺失。 */
export function metricLabelKey(key: string) {
  switch (key) {
    case 'dl_prb': return 'siteKpiRt.m.dlPrb'
    case 'ul_prb': return 'siteKpiRt.m.ulPrb'
    case 'active_users': return 'siteKpiRt.m.users'
    case 'active_ues': return 'siteKpiRt.m.activeUes'
    case 'dl_traffic_gb': return 'siteKpiRt.m.dlTraffic'
    case 'ul_traffic_gb': return 'siteKpiRt.m.ulTraffic'
    case 'dl_thr_mbps': return 'siteKpiRt.m.dlThr'
    case 'ul_thr_mbps': return 'siteKpiRt.m.ulThr'
    case 'dl_user_thr_mbps': return 'siteKpiRt.m.dlUserThr'
    case 'ul_user_thr_mbps': return 'siteKpiRt.m.ulUserThr'
    default: return ''
  }
}

/**
 * 一条曲线一个小区，颜色按**小区**唯一分配（同一站点内稳定，切换指标不变）。
 *
 * 不能按载波分配：同一站点的多个扇区经常共用同一频点（例如 Goodridge 的
 * S0/S1/S2 都是 3450 MHz），按载波取色会让三条曲线拿到同一个颜色，图例
 * 只剩文字不同、图形完全分不开（2026-12-08 位置页下钻实测）。
 * 按 cell_name 排序后固定取色，保证同一小区在任何指标/扇区卡片里颜色一致。
 */
export function cellColorMap(cells: Array<Pick<CellMeta, 'cell_name'>>, colors: string[]) {
  const uniq = Array.from(new Set(cells.map(c => c.cell_name))).sort()
  const map = new Map<string, string>()
  uniq.forEach((name, i) => map.set(name, colors[i % colors.length]))
  return map
}

/** 单个指标的一张折线图（一条曲线 = 一个小区/载波）。 */
export function buildMetricOption(
  metric: MetricMeta,
  cells: CellMeta[],
  result: SiteKpiChartData,
  isDark: boolean,
  colorOf: (cellName: string) => string,
) {
  const cats = result.grid.map(g => g.slice(5, 16))
  const dense = cats.length > 240
  const series = cells.map(c => {
    const raw = result.series[c.cell_name]?.[metric.key] || []
    const lookup = new Map(raw.map(p => [p[0], p[1]]))
    return {
      name: `${c.cell_name}${c.carrier_mhz != null ? ` · ${c.carrier_label}` : ''}`,
      type: 'line' as const,
      smooth: false,
      showSymbol: false,
      connectNulls: true,
      sampling: dense ? ('lttb' as const) : undefined,
      lineStyle: { width: 1.6, color: colorOf(c.cell_name) },
      itemStyle: { color: colorOf(c.cell_name) },
      emphasis: { focus: 'series' as const },
      data: result.grid.map(g => {
        const v = lookup.get(g)
        return v === undefined ? null : v
      }),
    }
  })
  const unit = metric.unit
  return {
    backgroundColor: 'transparent',
    tooltip: {
      ...darkTooltip(isDark),
      trigger: 'axis' as const,
      valueFormatter: (v: unknown) =>
        v === null || v === undefined || v === '' ? '—' : `${Number(v).toFixed(2)}${unit ? ` ${unit}` : ''}`,
    },
    legend: {
      top: 0,
      type: 'scroll' as const,
      icon: 'roundRect',
      itemWidth: 14,
      itemHeight: 8,
      textStyle: { ...axisLabel(isDark), fontSize: 10 },
    },
    grid: { left: 10, right: 14, top: 30, bottom: 8, containLabel: true },
    xAxis: {
      type: 'category' as const,
      data: cats,
      boundaryGap: false,
      axisLabel: { ...axisLabel(isDark), hideOverlap: true, fontSize: 10 },
      axisLine: axisLine(isDark),
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value' as const,
      scale: true,
      splitLine: { show: false },
      axisLabel: { ...axisLabel(isDark), fontSize: 10 },
    },
    series,
  }
}

/** 按扇区归组（与 SiteKpiRt 页面的 `sectors` useMemo 同一口径）。 */
export function groupBySector(cells: CellMeta[]): { sector: number; cells: CellMeta[] }[] {
  const map = new Map<number, CellMeta[]>()
  for (const c of cells) {
    const k = Number(c.sector) || 0
    if (!map.has(k)) map.set(k, [])
    map.get(k)!.push(c)
  }
  return Array.from(map.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([sector, list]) => ({ sector, cells: list }))
}
