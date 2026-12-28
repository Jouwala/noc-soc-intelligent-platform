import { useCallback, useEffect, useMemo, useState } from 'react'
import { Alert, Button, Card, Col, Empty, Input, Row, Select, Space, Spin, Statistic, Table, Tabs, Tag, Tooltip, Typography } from 'antd'
import {
  DownloadOutlined, ReloadOutlined, SearchOutlined, TrophyOutlined,
} from '@ant-design/icons'
import dayjs from 'dayjs'
import { exportAoaReport, exportReport, type ReportSheetSpec } from '../utils/excelReport'
import { fmtWarning } from '../utils/warnCodes'
import ReactECharts from '../components/ECharts'
import {
  getFmeRankingFilters, getFmeRankingOverview,
  getFmeRankingWoDrilldown, getFmeRankingSiteDrilldown,
} from '../api'
import { useI18n, numLocale } from '../i18n'
import DraggableClickModal from '../components/DraggableClickModal'
import { ChartCard } from '../components/cards'
import { ExplainIcon, ExplainLabel, ExplainPopover } from '../components/MetricExplain'
import { useTheme, WH, darkTooltip, axisLabel, axisLine, splitLine, cardStyle, pageWrap } from '../theme'

const { Text } = Typography

type FmeRow = {
  fme_name: string
  supervisors: string[]
  site_count: number
  sites_with_availability: number
  availability: number | null
  sites_below_threshold: number
  wo_total: number
  wo_open: number
  wo_closed: number
  // SLA 达成率 = (Pass + Within SLA) / (Pass + Failed)；无计入口径记录时为 null
  sla_pass: number
  sla_fail: number
  sla_total: number
  sla_rate: number | null
  sla_ranked: boolean
  availability_rank: number
  wo_rank: number
  sla_rank: number | null
}
type Overview = {
  meta: { month: string; tech: string; threshold: number; generated_at?: string; elapsed_seconds?: number; warnings?: string[]; wo?: { source_rows: number; matched_rows: number; unmatched_rows: number; time_field: string }; sla?: { field: string; counted: number; rule: string } }
  summary: { fme_count: number; site_count: number; sites_with_availability: number; wo_total: number; wo_open: number; wo_closed: number; sla_pass: number; sla_fail: number; sla_total: number; sla_rate: number | null }
  rows: FmeRow[]
}
type Filters = { months?: string[]; supervisors?: string[]; fmes?: string[] }
type DrillColumn = { key: string; zh: string; en: string }

const TECHS = [{ value: 'G', label: '2G' }, { value: 'U', label: '3G' }, { value: 'L', label: '4G' }, { value: 'Tdd', label: 'TDD' }]

const fmt = (value: unknown) => value == null || value === '' ? '-' : String(value)
/** 接口取不到时显示 —，不显示 0（AGENTS.md 第六节第 6 条） */
const dash = (v: unknown): string | number => (v == null ? '—' : (v as number))

export default function FmeRanking() {
  const { t, locale } = useI18n()
  const { isDark, palette } = useTheme()
  const [filters, setFilters] = useState<Filters>({})
  const [month, setMonth] = useState(() => dayjs().format('YYYY-MM'))
  const [tech, setTech] = useState('L')
  const [supervisor, setSupervisor] = useState('')
  const [fme, setFme] = useState('')
  const [search, setSearch] = useState('')
  const [data, setData] = useState<Overview | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  // ========== 下钻状态 ==========
  const [drillOpen, setDrillOpen] = useState(false)
  const [drillLoading, setDrillLoading] = useState(false)
  const [drillTitle, setDrillTitle] = useState('')
  const [drillAnchor, setDrillAnchor] = useState<{ x: number; y: number } | null>(null)
  const [drillTab, setDrillTab] = useState<'sites' | 'wo'>('sites')
  const [drillFme, setDrillFme] = useState('')
  const [siteRows, setSiteRows] = useState<any[]>([])
  const [siteCols, setSiteCols] = useState<DrillColumn[]>([])
  const [siteMeta, setSiteMeta] = useState<{ total: number; truncated?: boolean }>({ total: 0 })
  const [woRows, setWoRows] = useState<any[]>([])
  const [woCols, setWoCols] = useState<DrillColumn[]>([])
  const [woMeta, setWoMeta] = useState<{ total: number; truncated?: boolean }>({ total: 0 })
  const [drillSearch, setDrillSearch] = useState('')
  // 二次下钻：从站点行进入该站点的 WO
  const [siteWoRows, setSiteWoRows] = useState<any[] | null>(null)
  const [siteWoSite, setSiteWoSite] = useState('')
  const [siteWoLoading, setSiteWoLoading] = useState(false)

  useEffect(() => {
    getFmeRankingFilters().then(res => {
      const next = res.data || {}
      setFilters(next)
      if (next.months?.length && !next.months.includes(month)) setMonth(next.months[next.months.length - 1])
    }).catch(() => undefined)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const load = useCallback(async () => {
    setLoading(true); setError('')
    try {
      const res = await getFmeRankingOverview({ month, tech, supervisor, fme })
      setData(res.data)
      if (res.data?.error) setError(res.data.error)
    } catch (err: any) {
      setData(null); setError(err?.message || String(err))
    } finally { setLoading(false) }
  }, [month, tech, supervisor, fme])
  useEffect(() => { load() }, [load])

  const rows = useMemo(() => {
    const keyword = search.trim().toLowerCase()
    if (!keyword) return data?.rows || []
    return (data?.rows || []).filter(row => row.fme_name.toLowerCase().includes(keyword) || row.supervisors.join(' ').toLowerCase().includes(keyword))
  }, [data, search])

  const fmtPct = (value: number | null) => value == null ? '-' : `${(value * 100).toFixed(3)}%`
  const valueColor = (value: number | null) => value != null && value < (data?.meta.threshold ?? 0.9965) ? WH.danger : WH.ok
  // SLA 达成率：百分比显示（1 位小数）；无样本时为 '-'
  // 用 useCallback 保持引用稳定，供下方 useCallback/useMemo 安全入依赖
  const fmtSla = useCallback((row: { sla_rate: number | null }) => row.sla_rate == null ? '-' : `${(row.sla_rate * 100).toFixed(1)}%`, [])
  // SLA 颜色：达成率 < 90% 视为需要关注（红），否则绿
  const slaColor = useCallback((row: { sla_rate: number | null }) => row.sla_rate == null ? WH.textDim : row.sla_rate < 0.9 ? WH.danger : WH.ok, [])

  // ========== 前/后三名（页面卡片已移除，仅供页面级 Excel 导出的榜单 sheet 使用） ==========
  // 三张榜的名次**一律用后端下发的 rank 字段**（availability_rank / wo_rank / sla_rank），
  // 前端不再按数值重排：后端可用率并列时还有「SLA 高者在前、再按名字」两级决胜
  // （`services/fme_data/fme_ranking_service.py:255-271`），前端只按数值排会与之对不上，
  // 结果是「卡片第 3 名」和「表里 rank=3」不是同一个人。2026-11-05 统一以 rank 为准。
  const availRanked = useMemo(
    () => (data?.rows || []).filter(r => r.availability != null)
      .slice().sort((a, b) => a.availability_rank - b.availability_rank),
    [data])
  // 工单榜：**名次一律用后端下发的 wo_rank**（#1 = 名下工单最少）。
  // 此前前端按 wo_total 降序自己排（`slice(0,3)` = 工单最多的人），与同页表列 `wo_rank` 方向相反，
  // 用户看到「卡片 #1」和「表里 rank=1」是两个人。2026-11-05 确认以表列/后端为准，前端不再重排。
  const woRanked = useMemo(
    () => (data?.rows || []).filter(r => r.wo_rank != null)
      .slice().sort((a, b) => (a.wo_rank as number) - (b.wo_rank as number) || a.fme_name.localeCompare(b.fme_name)),
    [data])
  // SLA 口径：后端已做小样本保护（sla_ranked=false 的不参与名次），这里只取有 sla_rank 的行
  const slaRanked = useMemo(
    () => (data?.rows || []).filter(r => r.sla_ranked && r.sla_rank != null)
      .slice().sort((a, b) => (a.sla_rank as number) - (b.sla_rank as number)),
    [data])
  const topAvail = useMemo(() => availRanked.slice(0, 3), [availRanked])
  const bottomAvail = useMemo(() => availRanked.slice(-3).reverse(), [availRanked])
  // 榜的「头/尾」两组都从升序的 rank 榜上切：**名次徽章一律用后端 rank 原值**，不是 1/2/3 的序号。
  // 所以 `topWo`（WO 最多前三名）取的是升序榜的末尾三名，徽章自然是 #41/#42/#43 这类靠后的名次。
  const topWo = useMemo(() => woRanked.slice(-3).reverse(), [woRanked])
  const bottomWo = useMemo(() => woRanked.slice(0, 3), [woRanked])
  const topSla = useMemo(() => slaRanked.slice(0, 3), [slaRanked])
  const bottomSla = useMemo(() => slaRanked.slice(-3).reverse(), [slaRanked])

  // ========== 下钻加载 ==========
  const openFmeDrilldown = useCallback((trigger: any, fmeName: string, tab: 'sites' | 'wo' = 'sites') => {
    let anchor: { x: number; y: number } | null = null
    if (trigger && typeof trigger.clientX === 'number') anchor = { x: trigger.clientX, y: trigger.clientY }
    else if (trigger?.event?.event && typeof trigger.event.event.clientX === 'number') anchor = { x: trigger.event.event.clientX, y: trigger.event.event.clientY }
    setDrillAnchor(anchor)
    setDrillOpen(true)
    setDrillLoading(true)
    setDrillSearch('')
    setSiteWoRows(null); setSiteWoSite('')
    setDrillTab(tab)
    setDrillFme(fmeName)
    setDrillTitle(t('fme.drillFme', { v: fmeName }))
    setSiteRows([]); setWoRows([])

    const common = { month, tech, supervisor, fme: fmeName }
    Promise.all([
      getFmeRankingSiteDrilldown(common),
      getFmeRankingWoDrilldown({ month, supervisor, fme: fmeName }),
    ]).then(([siteRes, woRes]) => {
      setSiteRows(siteRes.data?.rows || [])
      setSiteCols(siteRes.data?.columns || [])
      setSiteMeta({ total: siteRes.data?.total || 0, truncated: siteRes.data?.truncated })
      setWoRows(woRes.data?.rows || [])
      setWoCols(woRes.data?.columns || [])
      setWoMeta({ total: woRes.data?.total || 0, truncated: woRes.data?.truncated })
    }).catch(err => {
      console.error('FME drilldown API error:', err)
      setDrillTitle(t('fme.drillLoadFailed'))
    }).finally(() => setDrillLoading(false))
  }, [month, tech, supervisor, t])

  // 站点行 -> 该站点 WO（二次下钻）
  const openSiteWo = useCallback((siteId: unknown, siteName: unknown) => {
    const label = String(siteName ?? siteId ?? '')
    setSiteWoSite(label)
    setSiteWoLoading(true)
    setSiteWoRows([])
    getFmeRankingWoDrilldown({ month, fme: drillFme, limit: 500 })
      .then(res => {
        const all = res.data?.rows || []
        const sid = String(siteId ?? '').trim()
        const matched = all.filter((r: any) =>
          (sid && String(r.site_id ?? '').trim() === sid) ||
          (!sid && String(r.site_name ?? '').trim().toLowerCase() === label.trim().toLowerCase()))
        setSiteWoRows(matched)
      })
      .catch(err => { console.error('site WO drilldown error:', err); setSiteWoRows([]) })
      .finally(() => setSiteWoLoading(false))
  }, [month, drillFme])

  // 模糊搜索（当前 tab）
  const filterRows = useCallback((list: any[]) => {
    if (!drillSearch.trim()) return list
    const lower = drillSearch.toLowerCase()
    return list.filter(row => Object.values(row).some(v => v != null && String(v).toLowerCase().includes(lower)))
  }, [drillSearch])

  const visibleSiteRows = useMemo(() => filterRows(siteRows), [siteRows, filterRows])
  const visibleWoRows = useMemo(() => filterRows(siteWoRows ?? woRows), [siteWoRows, woRows, filterRows])

  // 动态列：用后端返回的 zh/en 标题
  const buildColumns = useCallback((cols: DrillColumn[], list: any[]) => cols.map(col => ({
    title: locale === 'en' ? col.en : col.zh,
    dataIndex: col.key,
    key: col.key,
    minWidth: /time|date/i.test(col.key) ? 150 : 120,
    ellipsis: true,
    sorter: (a: any, b: any) => String(a[col.key] ?? '').localeCompare(String(b[col.key] ?? '')),
    filters: Array.from(new Set(list.map(r => r[col.key]).filter(v => v != null && v !== '')))
      .slice(0, 60).map(v => ({ text: String(v), value: String(v) })),
    onFilter: (v: any, r: any) => String(r[col.key]) === v,
    render: col.key === 'availability'
      ? (v: number | null) => <span style={{ color: valueColor(v), fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>{fmtPct(v)}</span>
      : col.key === 'sla_rate'
        // 站点级 SLA 达成率：与卡片同一口径（<90% 红）
        ? (v: number | null) => <span style={{ color: v == null ? WH.textDim : v < 0.9 ? WH.danger : WH.ok, fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>{v == null ? '-' : `${(v * 100).toFixed(1)}%`}</span>
        : col.key === 'sla_status'
          // WO 明细里的 SLA 状态：Pass 绿 / Failed 红
          ? (v: string | null) => {
              const s = String(v ?? '').trim()
              if (!s) return '-'
              const ok = ['pass', 'within sla'].includes(s.toLowerCase())
              return <Tag color={ok ? 'green' : 'red'}>{s}</Tag>
            }
          : col.key === 'sla_fail'
            ? (v: number) => v ? <Tag color="red">{v}</Tag> : 0
            : col.key === 'wo_total' || col.key === 'wo_open'
              ? (v: number) => <Text strong style={{ color: col.key === 'wo_open' && v ? WH.danger : undefined }}>{fmt(v)}</Text>
              : col.key === 'days_below_threshold'
                ? (v: number) => v ? <Tag color="red">{v}</Tag> : 0
                : undefined,
  })), [locale, valueColor])

  const siteColumns = useMemo(() => {
    const cols = buildColumns(siteCols, visibleSiteRows)
    // 站点名列可点击 -> 继续下钻到该站点 WO
    return cols.map(c => c.key !== 'site_name' ? c : {
      ...c,
      render: (v: unknown, r: any) => (
        <a onClick={e => { e.stopPropagation(); openSiteWo(r.site_id, r.site_name) }} style={{ fontWeight: 600 }}>
          {fmt(v)}
        </a>
      ),
    })
  }, [siteCols, visibleSiteRows, buildColumns, openSiteWo])

  const woColumns = useMemo(() => buildColumns(woCols, visibleWoRows), [woCols, visibleWoRows, buildColumns])

  // 导出当前下钻表
  // 已迁统一格式 UNIFIED_EXCEL_V1：样式与邮件报表同源，见 docs/EXCEL_EXPORT_STANDARD.md
  const exportDrill = useCallback(() => {
    const list = drillTab === 'sites' ? visibleSiteRows : visibleWoRows
    const cols = drillTab === 'sites' ? siteCols : woCols
    if (!list.length) return
    const header = cols.map(c => locale === 'en' ? c.en : c.zh)
    const body = list.map(r => cols.map(c => r[c.key] == null ? '' : String(r[c.key])))
    void exportAoaReport({
      filename: `FME_${drillFme.replace(/[^\w]+/g, '_')}_${drillTab}_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`,
      sheetName: drillTab === 'sites' ? 'Sites' : 'WO',
      title: `FME ${drillFme} · ${drillTab === 'sites' ? 'Sites' : 'WO'}`,
      header,
      rows: body,
      columnWidths: header.map(() => 18),
    })
  }, [drillTab, visibleSiteRows, visibleWoRows, siteCols, woCols, drillFme, locale])

  const exportRows = useCallback(() => {
    if (!rows.length) return
    const header = [t('fme.col.rank'), t('fme.col.fme'), t('fme.col.supervisor'), t('fme.col.sites'), t('fme.col.availability'), t('fme.col.below'),
      t('fme.col.slaRate'), t('fme.col.slaPass'), t('fme.col.slaFail'), t('fme.col.slaRank'),
      t('fme.col.wo'), t('fme.col.open'), t('fme.col.closed'), t('fme.col.woRank')]
    const body = rows.map(row => [row.availability_rank, row.fme_name, row.supervisors.join(', '), row.site_count, fmtPct(row.availability), row.sites_below_threshold,
      fmtSla(row), `${row.sla_pass}/${row.sla_total}`, row.sla_fail, row.sla_rank ?? '',
      row.wo_total, row.wo_open, row.wo_closed, row.wo_rank])
    void exportAoaReport({
      filename: `FME_Ranking_${month}_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`,
      sheetName: 'FME Ranking',
      title: `FME Ranking ${month}`,
      header,
      rows: body,
      columnWidths: header.map((_, i) => (i === 1 ? 24 : 16)),
    })
  }, [rows, month, t, fmtSla])

  // ========== 页面级导出（导出页面上显示的全部汇总与排名明细） ==========
  // 与 exportRows / exportDrill 的区别：
  //   - exportRows 只导出「按当前搜索框过滤后」的排名表，且不带任何筛选条件文字；
  //   - exportDrill 导出的是下钻弹窗里的明细行。
  // 本次补的是**页面级**入口：把工具栏筛选条件（月份/制式/主管/FME）、
  // 概览统计卡、三组（可用率 / WO / SLA）前 3 与后 3 榜单、以及排名主表一次导出。
  // 只收录有值的统计项 —— 后端未返回的块不写空行（SLA 字段老响应里可能整体缺失）。
  const exportOverview = useCallback(() => {
    if (!data) return
    // 筛选条件文本：写进每个 sheet 的副标题，方便拿到文件后对账口径
    const conds = [
      `${t('fme.month')}: ${month}`,
      `${t('fme.tech')}: ${tech === 'ALL' ? t('fme.techAll') : t(`fme.tech.${tech}`)}`,
      supervisor ? `${t('fme.supervisor')}: ${supervisor}` : `${t('fme.supervisor')}: ${t('fme.filterAll')}`,
      fme ? `${t('fme.fme')}: ${fme}` : `${t('fme.fme')}: ${t('fme.filterAll')}`,
    ]
    if (search.trim()) conds.push(`${t('fme.search')}: ${search.trim()}`)
    const subtitle = conds.join('    |    ')
    const sheets: ReportSheetSpec[] = []

    // ---------- Sheet 1：概览统计（页面上那排 Statistic 卡） ----------
    // 每一项都带判空：后端没返回的指标直接跳过，不用 0 冒充「确实是 0」
    const s = data.summary
    const summaryRows: (string | number)[][] = []
    for (const [label, value] of [
      [t('fme.stat.fme'), s.fme_count],
      [t('fme.stat.sites'), s.site_count],
      [t('fme.stat.wo'), s.wo_total],
      [t('fme.stat.open'), s.wo_open],
    ] as [string, number | undefined][]) {
      if (value != null) summaryRows.push([label, value])
    }
    // SLA 达成率：页面卡片显示成百分比，这里同样写成数值 + %
    if (s.sla_rate != null) summaryRows.push([t('fme.stat.sla'), `${(s.sla_rate * 100).toFixed(1)}%`])
    if (s.sla_total) summaryRows.push([t('fme.col.slaPass'), `${s.sla_pass}/${s.sla_total}`])
    if (s.sla_fail != null) summaryRows.push([t('fme.stat.slaFail'), s.sla_fail])
    // 统计口径元信息：阈值 / 站点有可用率数据的两项（页面顶部告警与卡片解释里用到）
    summaryRows.push([t('fme.threshold'), `${((data.meta.threshold ?? 0) * 100).toFixed(2)}%`])
    if (s.sites_with_availability != null) {
      summaryRows.push([`${t('fme.stat.sites')} · ${t('fme.withData')}`, s.sites_with_availability])
    }
    if (data.meta.generated_at) summaryRows.push([t('fme.generated', { v: '' }).trim(), data.meta.generated_at])
    if (data.meta.wo) {
      summaryRows.push([t('fme.export.woSource'), data.meta.wo.source_rows])
      summaryRows.push([t('fme.export.woMatched'), data.meta.wo.matched_rows])
      summaryRows.push([t('fme.export.woUnmatched'), data.meta.wo.unmatched_rows])
      if (data.meta.wo.time_field) summaryRows.push([t('fme.export.woTimeField'), data.meta.wo.time_field])
    }
    sheets.push({
      name: 'Summary',
      title: t('fme.exportOverviewTitle'),
      subtitle,
      tabColor: 'FF2F5496',
      header: [t('fme.export.metric'), t('fme.export.value')],
      rows: summaryRows,
      columnWidths: [34, 26],
    })

    // ---------- Sheet 2：榜单（原页面三组 Top3 / Bottom3 卡片的数据；卡片已移除，导出仍保留） ----------
    const boardRows: (string | number)[][] = []
    // 每组保留 5 个指标，与原卡片口径和顺序一致
    const pushBoard = (
      group: string, row: FmeRow, rank: number,
      hint: string, kpi: (string | number)[][],
    ) => {
      for (const [k, v] of kpi) boardRows.push([group, rank, row.fme_name, row.supervisors.join(', '), k, v, hint])
    }
    topAvail.forEach((row) => pushBoard(t('fme.topAvail'), row, row.availability_rank, t('fme.topAvailSub'), [
      [t('fme.col.availability'), fmtPct(row.availability)],
      [t('fme.col.slaRate'), fmtSla(row)],
      [t('fme.stat.sites'), row.site_count],
      [t('fme.col.below'), row.sites_below_threshold],
      [t('fme.col.wo'), row.wo_total],
    ]))
    bottomAvail.forEach((row) => pushBoard(t('fme.bottomAvail'), row, row.availability_rank, t('fme.bottomAvailSub'), [
      [t('fme.col.availability'), fmtPct(row.availability)],
      [t('fme.col.slaRate'), fmtSla(row)],
      [t('fme.stat.sites'), row.site_count],
      [t('fme.col.below'), row.sites_below_threshold],
      [t('fme.col.wo'), row.wo_total],
    ]))
    topWo.forEach((row) => pushBoard(t('fme.topWo'), row, row.wo_rank, t('fme.topWoSub'), [
      [t('fme.col.wo'), row.wo_total],
      [t('fme.col.open'), row.wo_open],
      [t('fme.col.slaRate'), fmtSla(row)],
      [t('fme.col.availability'), fmtPct(row.availability)],
      [t('fme.stat.sites'), row.site_count],
    ]))
    bottomWo.forEach((row) => pushBoard(t('fme.bottomWo'), row, row.wo_rank, t('fme.bottomWoSub'), [
      [t('fme.col.wo'), row.wo_total],
      [t('fme.col.open'), row.wo_open],
      [t('fme.col.slaRate'), fmtSla(row)],
      [t('fme.col.availability'), fmtPct(row.availability)],
      [t('fme.stat.sites'), row.site_count],
    ]))
    // SLA 榜单：样本量不足的 FME 后端已排除（slaRanked），与页面卡片同一批数据
    topSla.forEach((row) => pushBoard(t('fme.topSla'), row, row.sla_rank ?? 0, t('fme.topSlaSub'), [
      [t('fme.col.slaRate'), fmtSla(row)],
      [t('fme.col.slaPass'), `${row.sla_pass}/${row.sla_total}`],
      [t('fme.col.availability'), fmtPct(row.availability)],
      [t('fme.col.wo'), row.wo_total],
      [t('fme.stat.sites'), row.site_count],
    ]))
    bottomSla.forEach((row) => pushBoard(t('fme.bottomSla'), row, row.sla_rank ?? 0, t('fme.bottomSlaSub'), [
      [t('fme.col.slaRate'), fmtSla(row)],
      [t('fme.col.slaPass'), `${row.sla_pass}/${row.sla_total}`],
      [t('fme.col.availability'), fmtPct(row.availability)],
      [t('fme.col.wo'), row.wo_total],
      [t('fme.stat.sites'), row.site_count],
    ]))
    if (boardRows.length) {
      sheets.push({
        name: t('fme.export.sheetBoard'),
        title: `${t('fme.export.sheetBoard')} · ${month}`,
        subtitle,
        tabColor: 'FFBF8F00',
        header: [
          t('fme.export.group'), t('fme.export.rank'), t('fme.col.fme'), t('fme.col.supervisor'),
          t('fme.export.metric'), t('fme.export.value'), t('fme.export.note'),
        ],
        rows: boardRows,
        columnWidths: [22, 8, 24, 22, 22, 16, 34],
      })
    }

    // ---------- Sheet 3：排名主表（页面上「FME 排名明细」表格） ----------
    // 表格只有搜索框一个客户端过滤，rows 就是所见数据；但导出取 data.rows 全量（未截断），
    // 并用 subtitle 里已写明的搜索词标出口径。
    const tableHeader = [t('fme.col.rank'), t('fme.col.fme'), t('fme.col.supervisor'), t('fme.col.sites'),
      t('fme.col.availability'), t('fme.col.below'), t('fme.col.slaRate'), t('fme.col.slaPass'),
      t('fme.col.slaFail'), t('fme.col.slaRank'), t('fme.col.wo'), t('fme.col.open'),
      t('fme.col.closed'), t('fme.col.woRank')]
    sheets.push({
      name: t('fme.export.sheetRanking'),
      title: `${t('fme.export.sheetRanking')} · ${month} · ${tech === 'ALL' ? t('fme.techAll') : t(`fme.tech.${tech}`)}`,
      subtitle,
      tabColor: 'FF548235',
      header: tableHeader,
      rows: (data.rows || []).map(row => [
        row.availability_rank, row.fme_name, row.supervisors.join(', '), row.site_count,
        fmtPct(row.availability), row.sites_below_threshold, fmtSla(row),
        `${row.sla_pass}/${row.sla_total}`, row.sla_fail, row.sla_rank ?? '',
        row.wo_total, row.wo_open, row.wo_closed, row.wo_rank,
      ]),
      columnWidths: tableHeader.map((_, i) => (i === 1 ? 24 : 16)),
    })

    void exportReport(sheets, `FME_Ranking_${month}_${dayjs().format('YYYYMMDD_HHmmss')}.xlsx`)
  }, [data, month, tech, supervisor, fme, search, availRanked, woRanked, slaRanked,
    topAvail, bottomAvail, topWo, bottomWo, topSla, bottomSla, t, fmtSla])

  // ========== 条形图（两组共用同一套构造逻辑） ==========
  // 横向条形图（yAxis=category, xAxis=value）：FME 姓名长度差异很大（实测最长 39 字符），
  // 竖向柱状图的类目轴标签必须旋转 35° 才放得下，名字依旧会被截断；横条把姓名放到左侧
  // 全宽排布，一格一名，可读性显著更好。
  //
  // 每张图各自独立坐标系：可用率用真实值域（而非写死的 95~100），否则当该组所有 FME
  // 都落在 99% 以上时，柱子会长得一样长 —— 组内差异被压平，图就没有信息量了。
  // 同理，WO / SLA 只在组内确实有差异时才画对应系列，避免一条贴地直线占满图例。
  const buildBarOption = useCallback((chartRows: FmeRow[], tone: 'top' | 'bottom') => {
    if (!chartRows.length) return {}
    const cTextMuted = isDark ? '#aebbd4' : '#3f5468'
    const availVals = chartRows.map(r => r.availability == null ? null : r.availability * 100)
    const known = availVals.filter((v): v is number => v != null)
    // 纵向条形图从上往下绘制，倒序后第 1 名落在顶部
    const ordered = tone === 'top' ? [...chartRows].reverse() : chartRows
    const availOrdered = ordered.map(r => r.availability == null ? null : +(r.availability * 100).toFixed(3))
    const woOrdered = ordered.map(r => r.wo_total)
    const slaOrdered = ordered.map(r => r.sla_rate == null ? null : +(r.sla_rate * 100).toFixed(2))
    // 组内真实差异判定：WO 全相同或 SLA 全为 null/全相同就不画线
    const woVaries = new Set(woOrdered).size > 1
    const slaKnown = slaOrdered.filter((v): v is number => v != null)
    const slaVaries = slaKnown.length > 0 && new Set(slaKnown).size > 1

    // 可用率轴域：两端各留 0.5 个百分点的余量，且不小于 0.5 个百分点的跨度，
    // 避免全组同值时 ECharts 出现 min==max 的退化刻度。
    const lo = known.length ? Math.min(...known) : 0
    const hi = known.length ? Math.max(...known) : 100
    const span = Math.max(hi - lo, 0.5)
    const pad = span * 0.35
    const availMin = Math.max(0, Math.floor((lo - pad) * 100) / 100)
    const availMax = Math.min(100, Math.ceil((hi + pad) * 100) / 100)

    const accent = tone === 'top' ? palette.teal : palette.sev.Critical
    // ⚠️ 横向条形图（y=category, x=value）里的「多轴」是**多个 xAxis**，
    // 且 ECharts 要求 xAxis/yAxis 要么都是对象、要么都是数组；系列靠 `xAxisIndex`
    // 指向所用的值轴（不是 yAxisIndex —— 那会指到唯一的 category 轴上，
    // 触发 cartesian2d 内部 "reading 'get'" 报错、整图不渲染）。
    // 值轴顺序固定为 [可用率, WO, SLA]，隐藏的轴用 show:false 占位，
    // 这样某张图少了 WO/SLA 时索引不会错位。
    const xAxes: any[] = [
      {
        type: 'value', name: t('fme.axis.availability'),
        min: availMin, max: availMax,
        axisLabel: { ...axisLabel(isDark), formatter: '{value}%' },
        splitLine: splitLine(isDark),
      },
      {
        type: 'value', name: t('fme.axis.wo'), show: woVaries,
        splitLine: { show: false }, axisLabel: axisLabel(isDark),
      },
      {
        type: 'value', name: t('fme.axis.sla'), min: 0, max: 100, show: slaVaries,
        splitLine: { show: false },
        axisLabel: { ...axisLabel(isDark), formatter: '{value}%' },
      },
    ]
    const series: any[] = [
      {
        name: t('fme.availability'), type: 'bar', xAxisIndex: 0,
        data: availOrdered,
        barMaxWidth: 22,
        itemStyle: { color: accent, borderRadius: [0, 4, 4, 0] },
        cursor: 'pointer',
        // 条端直接标数值，省去逐条 tooltip 才能读到数字的操作
        label: {
          show: true, position: 'right', fontSize: 11,
          color: cTextMuted, formatter: (p: any) => p.value == null ? '-' : `${Number(p.value).toFixed(3)}%`,
        },
      },
    ]
    if (woVaries) {
      series.push({
        name: t('fme.wo'), type: 'line', xAxisIndex: 1, data: woOrdered,
        smooth: true, symbol: 'circle', itemStyle: { color: palette.blue },
        lineStyle: { width: 2 }, cursor: 'pointer',
      })
    }
    if (slaVaries) {
      series.push({
        name: t('fme.slaRate'), type: 'line', xAxisIndex: 2, data: slaOrdered,
        smooth: true, symbol: 'circle', symbolSize: 7, connectNulls: false,
        itemStyle: { color: palette.sev.Major },
        lineStyle: { width: 2, type: 'dashed' },
        cursor: 'pointer',
      })
    }

    return {
      tooltip: {
        ...darkTooltip(isDark), trigger: 'axis', axisPointer: { type: 'shadow' },
        formatter: (ps: any[]) => {
          const idx = ps[0]?.dataIndex ?? 0
          const row = ordered[idx]
          if (!row) return ''
          const head = `<div style="font-weight:600;margin-bottom:4px">${row.fme_name}</div>`
          const lines = ps.map((p: any) => {
            const v = p.value
            if (v == null) return `${p.marker} ${p.seriesName}: <strong>-</strong>`
            const isPct = p.seriesName !== t('fme.wo')
            return `${p.marker} ${p.seriesName}: <strong>${isPct ? Number(v).toFixed(3) + '%' : v}</strong>`
          })
          // 名次 / 站点数 / SLA 明细作为补充信息
          const meta = `<div style="margin-top:3px;opacity:.8">${t('fme.col.rank')}: ${row.availability_rank} · ${t('fme.stat.sites')}: ${row.site_count}</div>`
          const slaLine = row.sla_total
            ? `<div style="margin-top:2px;opacity:.8">${t('fme.col.slaPass')}: ${row.sla_pass} / ${row.sla_total}</div>`
            : ''
          return head + lines.join('<br/>') + meta + slaLine
        },
      },
      legend: { bottom: 0, textStyle: { color: cTextMuted } },
      grid: { left: 8, right: 72, top: 16, bottom: series.length > 1 ? 46 : 22, containLabel: true },
      xAxis: xAxes,
      yAxis: [
        {
          type: 'category', data: ordered.map(r => r.fme_name),
          axisLabel: {
            ...axisLabel(isDark),
            width: 130, overflow: 'truncate',
            // 姓名过长时截断，完整名走 tooltip
          },
          axisLine: axisLine(isDark),
        },
      ],
      series,
    }
  }, [isDark, palette, t])

  // 图 1：可用率 Top10
  const topChartRows = useMemo(() => availRanked.slice(0, 10), [availRanked])
  // 图 2：可用率尾部 10 个（不排除与 Top10 重叠：站点总量少于 20 个时重叠是事实，
  // 与其擅自隐藏不如如实呈现）
  const bottomChartRows = useMemo(() => availRanked.slice(-10).reverse(), [availRanked])
  const topChart = useMemo(() => buildBarOption(topChartRows, 'top'), [buildBarOption, topChartRows])
  const bottomChart = useMemo(() => buildBarOption(bottomChartRows, 'bottom'), [buildBarOption, bottomChartRows])

  const columns = [
    { title: <ExplainLabel label={t('fme.col.rank')} text={t('fme.tip.rank.avail')} />, dataIndex: 'availability_rank', width: 72, sorter: (a: FmeRow, b: FmeRow) => a.availability_rank - b.availability_rank, render: (v: number) => v <= 3 ? <Tag color={v === 1 ? 'gold' : v === 2 ? 'blue' : 'purple'} icon={<TrophyOutlined />}>{v}</Tag> : v },
    { title: t('fme.col.fme'), dataIndex: 'fme_name', fixed: 'left' as const, width: 190, sorter: (a: FmeRow, b: FmeRow) => a.fme_name.localeCompare(b.fme_name), render: (v: string, row: FmeRow) => <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'sites')} style={{ fontWeight: 600 }}>{fmt(v)}</a></Tooltip> },
    { title: t('fme.col.supervisor'), dataIndex: 'supervisors', width: 150, render: (v: string[]) => fmt(v?.join(', ')) },
    { title: t('fme.col.sites'), dataIndex: 'site_count', width: 95, sorter: (a: FmeRow, b: FmeRow) => a.site_count - b.site_count, render: (v: number, row: FmeRow) => <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'sites')}>{v}</a></Tooltip> },
    { title: t('fme.col.availability'), dataIndex: 'availability', width: 130, sorter: (a: FmeRow, b: FmeRow) => (a.availability ?? -1) - (b.availability ?? -1), render: (v: number | null, row: FmeRow) => <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'sites')}><span style={{ color: valueColor(v), fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>{fmtPct(v)}</span></a></Tooltip> },
    { title: t('fme.col.below'), dataIndex: 'sites_below_threshold', width: 110, sorter: (a: FmeRow, b: FmeRow) => a.sites_below_threshold - b.sites_below_threshold, render: (v: number, row: FmeRow) => v ? <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'sites')}><Tag color="red">{v}</Tag></a></Tooltip> : 0 },
    // SLA 达成率：可下钻到该 FME 的 WO 明细（SLA 状态在 WO 行上）
    { title: t('fme.col.slaRate'), dataIndex: 'sla_rate', width: 125, sorter: (a: FmeRow, b: FmeRow) => (a.sla_rate ?? -1) - (b.sla_rate ?? -1), render: (v: number | null, row: FmeRow) => <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'wo')}><span style={{ color: slaColor(row), fontWeight: 700, fontVariantNumeric: 'tabular-nums' }}>{fmtSla(row)}</span></a></Tooltip> },
    { title: t('fme.col.slaPass'), dataIndex: 'sla_pass', width: 110, sorter: (a: FmeRow, b: FmeRow) => a.sla_pass - b.sla_pass, render: (v: number, row: FmeRow) => <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'wo')}><span style={{ fontVariantNumeric: 'tabular-nums' }}>{v}/{row.sla_total}</span></a></Tooltip> },
    { title: t('fme.col.slaFail'), dataIndex: 'sla_fail', width: 105, sorter: (a: FmeRow, b: FmeRow) => a.sla_fail - b.sla_fail, render: (v: number, row: FmeRow) => v ? <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'wo')}><Tag color="red">{v}</Tag></a></Tooltip> : 0 },
    { title: <ExplainLabel label={t('fme.col.slaRank')} text={t('fme.tip.rank.sla')} />, dataIndex: 'sla_rank', width: 110, sorter: (a: FmeRow, b: FmeRow) => (a.sla_rank ?? 0) - (b.sla_rank ?? 0), render: (v: number | null) => v == null ? <Tooltip title={t('fme.slaRankSmallSample')}><Text type="secondary">-</Text></Tooltip> : <Tag color="orange">{v}</Tag> },
    { title: t('fme.col.wo'), dataIndex: 'wo_total', width: 100, sorter: (a: FmeRow, b: FmeRow) => a.wo_total - b.wo_total, render: (v: number, row: FmeRow) => <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'wo')}><Text strong>{v.toLocaleString(numLocale(locale))}</Text></a></Tooltip> },
    { title: t('fme.col.open'), dataIndex: 'wo_open', width: 95, render: (v: number, row: FmeRow) => v ? <Tooltip title={t('fme.drillCellHint')}><a onClick={e => openFmeDrilldown(e, row.fme_name, 'wo')}><Tag color="red">{v}</Tag></a></Tooltip> : 0 },
    { title: t('fme.col.closed'), dataIndex: 'wo_closed', width: 95 },
    { title: <ExplainLabel label={t('fme.col.woRank')} text={t('fme.tip.rank.wo')} />, dataIndex: 'wo_rank', width: 100, sorter: (a: FmeRow, b: FmeRow) => a.wo_rank - b.wo_rank, render: (v: number) => <Tag color="cyan">{v}</Tag> },
  ]

  return <div style={pageWrap}>
    <Space direction="vertical" size="middle" style={{ width: '100%' }}>
      <Card size="small" style={cardStyle}>
        <Space wrap>
          <Select value={month} onChange={setMonth} options={(filters.months || [month]).map(v => ({ value: v, label: v }))} style={{ width: 130 }} aria-label={t('fme.month')} />
          <Select value={tech} onChange={setTech} options={TECHS.map(item => ({ ...item, label: t(`fme.tech.${item.value}`) }))} style={{ width: 120 }} aria-label={t('fme.tech')} />
          <Select allowClear showSearch value={supervisor || undefined} onChange={v => setSupervisor(v || '')} options={(filters.supervisors || []).map(v => ({ value: v, label: v }))} placeholder={t('fme.supervisor')} style={{ width: 170 }} />
          <Select allowClear showSearch value={fme || undefined} onChange={v => setFme(v || '')} options={(filters.fmes || []).map(v => ({ value: v, label: v }))} placeholder={t('fme.fme')} style={{ width: 170 }} />
          <Input allowClear prefix={<SearchOutlined />} value={search} onChange={e => setSearch(e.target.value)} placeholder={t('fme.search')} style={{ width: 190 }} />
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>{t('fme.refresh')}</Button>
          {/* 页面级导出：概览统计 + 榜单 + 排名主表，详见 exportOverview */}
          <Button icon={<DownloadOutlined />} onClick={exportOverview} disabled={!data}>
            {t('common.exportExcel')}
          </Button>
        </Space>
      </Card>
      {error && <Alert type="error" showIcon message={error} />}
      {data?.meta.warnings?.map(w => <Alert key={w} type="warning" showIcon message={fmtWarning(w, t)} />)}

      {/* 同排 KPI 卡等高：SLA 达成率多一行“pass / total”，不填满 Col 时会把整排拉成高低错落。 */}
      <Row gutter={[12, 12]}>
        <Col xs={12} sm={8} lg={4}><Card style={{ ...cardStyle, height: '100%' }}><ExplainPopover placement="top" text={t('fme.tip.fmeCount')}><Statistic title={<ExplainLabel label={t('fme.stat.fme')} text={t('fme.tip.fmeCount')} />} value={dash(data?.summary.fme_count)} /></ExplainPopover></Card></Col>
        <Col xs={12} sm={8} lg={4}><Card style={{ ...cardStyle, height: '100%' }}><ExplainPopover placement="top" text={t('fme.tip.siteCount')}><Statistic title={<ExplainLabel label={t('fme.stat.sites')} text={t('fme.tip.siteCount')} />} value={dash(data?.summary.site_count)} /></ExplainPopover></Card></Col>
        <Col xs={12} sm={8} lg={4}><Card style={{ ...cardStyle, height: '100%' }}><ExplainPopover placement="top" text={t('fme.tip.woTotal')}><Statistic title={<ExplainLabel label={t('fme.stat.wo')} text={t('fme.tip.woTotal')} />} value={dash(data?.summary.wo_total)} valueStyle={{ color: palette.blue }} /></ExplainPopover></Card></Col>
        <Col xs={12} sm={8} lg={4}><Card style={{ ...cardStyle, height: '100%' }}><ExplainPopover placement="top" text={t('fme.tip.woOpen')}><Statistic title={<ExplainLabel label={t('fme.stat.open')} text={t('fme.tip.woOpen')} />} value={dash(data?.summary.wo_open)} valueStyle={{ color: data?.summary.wo_open ? WH.danger : WH.ok }} /></ExplainPopover></Card></Col>
        {/* SLA 达成率总览：分子/分母放在 suffix 里说明口径 */}
        <Col xs={12} sm={8} lg={4}>
          <Card style={{ ...cardStyle, height: '100%' }}>
            <ExplainPopover placement="top" text={t('fme.tip.slaRate')}>
              <Statistic
                title={<ExplainLabel label={t('fme.stat.sla')} text={t('fme.tip.slaRate')} />}
                value={data?.summary.sla_rate == null ? '—' : +(data.summary.sla_rate * 100).toFixed(1)}
                suffix={data?.summary.sla_rate == null ? '' : '%'}
                valueStyle={{ color: (data?.summary.sla_rate ?? 1) < 0.9 ? WH.danger : WH.ok }}
              />
            </ExplainPopover>
            {!!data?.summary.sla_total && (
              <Text type="secondary" style={{ fontSize: '0.6875rem' }}>
                {t('fme.stat.slaDetail', { pass: data.summary.sla_pass, total: data.summary.sla_total })}
              </Text>
            )}
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={4}><Card style={{ ...cardStyle, height: '100%' }}><ExplainPopover placement="top" text={t('fme.tip.slaFail')}><Statistic title={<ExplainLabel label={t('fme.stat.slaFail')} text={t('fme.tip.slaFail')} />} value={dash(data?.summary.sla_fail)} valueStyle={{ color: data?.summary.sla_fail ? WH.danger : WH.ok }} /></ExplainPopover></Card></Col>
      </Row>

      {/* ====== 可用率条形图：Top10 与尾部 10 个 ======
          2026-09-26 改版：原为单张「前 15 名」混合图（柱=可用率 + 两条折线=WO/SLA）。
          折线在类目轴上跨越无关的 FME，容易被读成趋势；改成两张条形图各看一端，
          可用率用组内真实值域放大差异，WO/SLA 仅在组内确有差异时才叠加。
          2026-12-28：按用户要求由 5 个改为 10 个，图高相应加高以容纳 10 根横条。 */}
      <Row gutter={[12, 12]}>
        <Col xs={24} xl={12}>
          <ChartCard
            title={t('fme.chartTopTitle')}
            extra={<ExplainIcon text={t('fme.chartHint')} placement="bottomLeft" icon="question" />}
          >
            <ExplainIcon text={t('fme.chartTopSub')} placement="bottomLeft" icon="question" />
            {topChartRows.length
              ? <ReactECharts
                  option={topChart}
                  style={{ height: 460 }}
                  notMerge
                  onEvents={{ click: (p: any) => { if (p?.name) openFmeDrilldown(p, String(p.name), 'sites') } }}
                />
              : <Empty description={t('fme.noData')} />}
          </ChartCard>
        </Col>
        <Col xs={24} xl={12}>
          <ChartCard
            title={t('fme.chartBottomTitle')}
            extra={<ExplainIcon text={t('fme.chartHint')} placement="bottomLeft" icon="question" />}
          >
            <ExplainIcon text={t('fme.chartBottomSub')} placement="bottomLeft" icon="question" />
            {bottomChartRows.length
              ? <ReactECharts
                  option={bottomChart}
                  style={{ height: 460 }}
                  notMerge
                  onEvents={{ click: (p: any) => { if (p?.name) openFmeDrilldown(p, String(p.name), 'sites') } }}
                />
              : <Empty description={t('fme.noData')} />}
          </ChartCard>
        </Col>
      </Row>

      <Card title={t('fme.tableTitle')} extra={<Text type="secondary">{t('fme.generated', { v: data?.meta.generated_at || '-' })}</Text>} style={cardStyle}>
        <Table rowKey="fme_name" loading={loading} dataSource={rows} columns={columns} pagination={{ pageSize: 20, showSizeChanger: true }} scroll={{ x: 1180 }} size="small" />
      </Card>
      {data?.meta.wo && <Text type="secondary">{t('fme.woMeta', { source: data.meta.wo.source_rows, matched: data.meta.wo.matched_rows, unmatched: data.meta.wo.unmatched_rows, field: data.meta.wo.time_field || '-' })}</Text>}
    </Space>

    {/* ====== 下钻弹窗（项目统一风格：DraggableClickModal，跟随主题） ====== */}
    <DraggableClickModal
      open={drillOpen}
      anchor={drillAnchor}
      onClose={() => setDrillOpen(false)}
      width="94%"
      title={
        <span style={{ color: WH.text }}>
          {siteWoSite ? t('fme.drillSiteWo') + ' · ' + siteWoSite : drillTitle}
          {!siteWoSite && <Tag color="cyan" style={{ borderRadius: 10, marginLeft: 8 }}>
            {t('common.records', { n: drillTab === 'sites' ? visibleSiteRows.length : visibleWoRows.length })}
          </Tag>}
        </span>
      }
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--wh-space-sm)', marginBottom: '0.75rem' }}>
        <Input
          prefix={<SearchOutlined />}
          placeholder={t('common.searchAllFields')}
          allowClear
          size="middle"
          style={{ width: 'min(100%, 21.875rem)' }}
          value={drillSearch}
          onChange={e => setDrillSearch(e.target.value)}
        />
        <Space>
          {siteWoSite && <Button onClick={() => { setSiteWoSite(''); setSiteWoRows(null) }}>{t('fme.drillBack')}</Button>}
          <Button type="primary" icon={<DownloadOutlined />} onClick={exportDrill}
            disabled={!(drillTab === 'sites' ? visibleSiteRows.length : visibleWoRows.length)}>
            {t('common.exportExcel')}
          </Button>
        </Space>
      </div>

      {siteWoSite ? (
        siteWoLoading ? <Spin style={{ display: 'block', margin: '3.75rem auto' }} />
          : <Table dataSource={visibleWoRows} columns={woColumns} size="small"
              rowKey={(r: any) => String(r.wo_no ?? r.tt_no ?? Math.random())}
              pagination={{ pageSize: 15, size: 'small', showTotal: (n: number) => t('common.itemsTotal', { n }) }}
              scroll={{ x: 'max-content' }} />
      ) : drillLoading ? (
        <Spin style={{ display: 'block', margin: '3.75rem auto' }} />
      ) : (
        <>
          {(drillTab === 'sites' ? siteMeta.truncated : woMeta.truncated) &&
            <Alert type="warning" showIcon style={{ marginBottom: 8 }}
              message={t('fme.drillTruncated', { n: drillTab === 'sites' ? siteRows.length : woRows.length })} />}
          <Tabs
            activeKey={drillTab}
            onChange={k => setDrillTab(k as 'sites' | 'wo')}
            items={[
              {
                key: 'sites',
                label: `${t('fme.drillTabSites')} (${siteMeta.total})`,
                children: (
                  <Table dataSource={visibleSiteRows} columns={siteColumns} size="small"
                    rowKey={(r: any) => String(r.site_id ?? r.site_name ?? Math.random())}
                    pagination={{ pageSize: 15, size: 'small', showTotal: (n: number) => t('common.itemsTotal', { n }) }}
                    scroll={{ x: 'max-content' }}
                    locale={{ emptyText: <Empty description={t('fme.drillNoData')} /> }} />
                ),
              },
              {
                key: 'wo',
                label: `${t('fme.drillTabWo')} (${woMeta.total})`,
                children: (
                  <Table dataSource={visibleWoRows} columns={woColumns} size="small"
                    rowKey={(r: any) => String(r.wo_no ?? r.tt_no ?? Math.random())}
                    pagination={{ pageSize: 15, size: 'small', showTotal: (n: number) => t('common.itemsTotal', { n }) }}
                    scroll={{ x: 'max-content' }}
                    locale={{ emptyText: <Empty description={t('fme.drillNoData')} /> }} />
                ),
              },
            ]}
          />
        </>
      )}
    </DraggableClickModal>
  </div>
}
