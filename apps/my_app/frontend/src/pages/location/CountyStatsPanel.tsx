/* ============================================================================
 * location/CountyStatsPanel —— 地图右下角「按州统计」表格
 * ============================================================================
 * 2026-12-03 用户要求「给各个图层添加个按照州的统计表格，放到地图的右下角」。
 *
 * · 数据：静态 layers/county_stats.json（约 10 KB，离线生成，见 backend/services/ngi_data/ngi_county_stats.py），
 *   第一次有图层打开时才取（no-cache 协商），不碰任何后端接口；15 个 county 一行 + 合计行。
 * · 位置：和各图层图例一样 portal 进右下停靠区（mapDock.useRightDock，纵向 flex 自动上下排开，
 *   不会盖住图例）；本面板 `order: 100` 排在最下面（最靠近地图底边），图例在它上方。
 * · 随图层出现：覆盖 RSRP → 覆盖页签；用户分布 → 用户页签；2G/3G/LTE/5G NR 小区 → 站点页签（只列已打开的制式）；
 *   人口密度 → 人口页签；综合评估 → 综合页签。没有任何相关图层打开时整块不渲染。
 * · 默认折叠（2026-12-03 用户要求）：只留标题条，点整条标题（或右侧箭头）展开；
 *   展开后列头可点击排序，表体有最大高度，超出滚动，避免把上方图例顶出地图。
 * ========================================================================== */
import { useEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import L from 'leaflet'

import { useMap } from '../../components/LeafletMap'
import { numLocale, useI18n } from '../../i18n'
import { WH } from '../../theme'
import {
  activeTabs, columnsFor, countySlug, fmtValue, openTechs, parseCountyStats, sortRows,
  type CountyRow, type CountyStats, type OpenLayers, type SortState, type StatTab,
} from './countyStats'
import { useRightDock } from './mapDock'

const URL = `${import.meta.env.BASE_URL}layers/county_stats.json`

let cache: Promise<CountyStats> | null = null
function loadStats(): Promise<CountyStats> {
  if (cache) return cache
  const p = fetch(URL, { cache: 'no-cache' }).then((r) => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    return r.json()
  }).then(parseCountyStats)
  cache = p
  p.catch(() => { if (cache === p) cache = null })
  return p
}

export function CountyStatsPanel(props: OpenLayers) {
  const tabs = activeTabs(props)
  if (!tabs.length) return null
  return <PanelInner open={props} tabs={tabs} />
}

function PanelInner({ open, tabs }: { open: OpenLayers; tabs: StatTab[] }) {
  const map = useMap()
  const { t, locale } = useI18n()
  const host = useRightDock(map)
  const boxRef = useRef<HTMLDivElement | null>(null)
  const [stats, setStats] = useState<CountyStats | null>(null)
  const [error, setError] = useState('')
  /* 默认折叠：整块只留标题条，用户点击标题展开（2026-12-03 用户要求）。 */
  const [folded, setFolded] = useState(true)
  const [picked, setPicked] = useState<StatTab | null>(null)
  const [sort, setSort] = useState<SortState>({ col: 'name', dir: 'asc' })

  useEffect(() => {
    let alive = true
    loadStats().then((s) => { if (alive) setStats(s) }).catch((e: Error) => { if (alive) setError(e.message) })
    return () => { alive = false }
  }, [])

  useEffect(() => {
    const el = boxRef.current
    if (!el) return
    L.DomEvent.disableClickPropagation(el)
    L.DomEvent.disableScrollPropagation(el)
  }, [host, folded])

  const tab: StatTab = picked && tabs.includes(picked) ? picked : tabs[0]
  const nl = numLocale(locale)
  const nameOf = (r: CountyRow) => t(`loc.cty.name.${countySlug(r.key)}`)
  const cols = useMemo(
    () => (stats ? columnsFor(tab, openTechs(open), stats.labels) : []),
    [stats, tab, open.g2, open.g3, open.g4, open.g5], // eslint-disable-line react-hooks/exhaustive-deps
  )
  const rows = useMemo(
    () => (stats ? sortRows(stats.counties, cols, stats.total, sort, nameOf) : []),
    [stats, cols, sort, locale], // eslint-disable-line react-hooks/exhaustive-deps
  )

  if (!host) return null

  const box: CSSProperties = {
    pointerEvents: 'auto', order: 100, minWidth: 250, maxWidth: 'min(400px, calc(100vw - 40px))', padding: '6px 8px', borderRadius: 8,
    background: WH.cardBg, border: WH.cardBorder, boxShadow: '0 2px 8px rgba(0,0,0,0.16)',
    color: WH.text, fontSize: 11, lineHeight: 1.45,
  }
  const dim: CSSProperties = { color: WH.textDim }
  const th: CSSProperties = {
    position: 'sticky', top: 0, background: WH.cardBg, textAlign: 'right', padding: '2px 4px', fontWeight: 600,
    whiteSpace: 'nowrap', cursor: 'pointer', userSelect: 'none', borderBottom: WH.cardBorder,
  }
  const td: CSSProperties = { textAlign: 'right', padding: '1px 4px', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }
  const arrow = (id: string) => (sort.col === id ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : '')
  const clickSort = (id: string) => setSort((s) => (s.col === id
    ? { col: id, dir: s.dir === 'asc' ? 'desc' : 'asc' }
    : { col: id, dir: id === 'name' ? 'asc' : 'desc' }))
  const tabBtn = (k: StatTab): CSSProperties => ({
    padding: '0 7px', fontSize: 11, borderRadius: 10, cursor: 'pointer', lineHeight: '18px',
    border: WH.cardBorder, background: k === tab ? WH.text : 'transparent', color: k === tab ? WH.cardBg : WH.text,
  })

  return createPortal(
    <div ref={boxRef} className="loc-cty-panel" style={box}>
      <button
        type="button"
        onClick={() => setFolded((v) => !v)}
        title={folded ? t('loc.cty.expand') : t('loc.cty.collapse')}
        aria-label={`${t('loc.cty.title')} · ${folded ? t('loc.cty.expand') : t('loc.cty.collapse')}`}
        aria-expanded={!folded}
        style={{
          display: 'flex', alignItems: 'center', gap: 6, width: '100%', padding: 0,
          border: 0, background: 'transparent', color: WH.text, font: 'inherit',
          cursor: 'pointer', textAlign: 'left',
        }}
      >
        <span style={{ fontWeight: 600, flex: 1 }}>{t('loc.cty.title')}</span>
        <span
          aria-hidden="true"
          style={{ padding: '0 6px', fontSize: 11, lineHeight: '16px', border: WH.cardBorder, borderRadius: 4 }}
        >
          {folded ? '▲' : '▼'}
        </span>
      </button>
      {!folded && (
        <>
          <div style={{ display: 'flex', gap: 4, margin: '4px 0', flexWrap: 'wrap' }}>
            {tabs.map((k) => (
              <button key={k} type="button" style={tabBtn(k)} onClick={() => setPicked(k)}>{t(`loc.cty.tab.${k}`)}</button>
            ))}
          </div>
          {!stats && !error && <div style={dim}>{t('loc.cty.loading')}</div>}
          {error && <div style={{ color: '#d92d20' }}>{t('loc.cty.error', { msg: error })}</div>}
          {stats && (
            <>
              <div style={{ maxHeight: 'min(270px, 34vh)', overflowY: 'auto', overflowX: 'auto' }}>
                <table style={{ borderCollapse: 'collapse', width: '100%' }}>
                  <thead>
                    <tr>
                      <th style={{ ...th, textAlign: 'left' }} onClick={() => clickSort('name')}>{t('loc.cty.col.county')}{arrow('name')}</th>
                      {cols.map((c) => (
                        <th key={c.id} style={th} title={c.titleKey ? t(c.titleKey) : undefined} onClick={() => clickSort(c.id)}>
                          {t(c.labelKey)}{arrow(c.id)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.key}>
                        <td style={{ ...td, textAlign: 'left' }}>{nameOf(r)}</td>
                        {cols.map((c) => <td key={c.id} style={td}>{fmtValue(c.get(r, stats.total), c.fmt, nl)}</td>)}
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr style={{ fontWeight: 600 }}>
                      <td style={{ ...td, textAlign: 'left', borderTop: WH.cardBorder }}>{t('loc.cty.total')}</td>
                      {cols.map((c) => (
                        <td key={c.id} style={{ ...td, borderTop: WH.cardBorder }}>{fmtValue(c.get(stats.total, stats.total), c.fmt, nl)}</td>
                      ))}
                    </tr>
                  </tfoot>
                </table>
              </div>
              <div style={dim}>{t(`loc.cty.note.${tab}`, { good: stats.method.good_dbm, weak: stats.method.weak_dbm, cell: stats.method.cell_m })}</div>
              <div style={dim}>{t('loc.cty.outside', {
                samples: stats.outside.users.samples.toLocaleString(nl), pop: stats.outside.pop.pop.toLocaleString(nl),
              })}</div>
              <div style={dim}>{t('loc.cty.built', { date: stats.built_at.slice(0, 10) })}</div>
            </>
          )}
        </>
      )}
    </div>,
    host,
  )
}
