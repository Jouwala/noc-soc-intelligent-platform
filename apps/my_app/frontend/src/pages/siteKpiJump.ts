/* ============================================================================
 * siteKpiJump —— 地图扇面点开后，去完整「站点 KPI 实时查询」页的地址
 * ============================================================================
 * 点扇面本身不再离开地图：右侧抽屉只看 PRB。抽屉里的链接用这里拼出的地址
 * 在新标签页打开完整页，并带上站名、站点 ID、制式，完整页会自动开查。
 * ========================================================================== */

export type SectorTarget = {
  prio: number
  name: string
  id: string
  tech: '4G' | '5G'
  /** 点中的扇区号；null 表示工参没有扇区，抽屉展示该站全部小区的 PRB */
  sector: number | null
}

export function siteKpiPageUrl(opts: { name: string; id: string; tech: '4G' | '5G' }): string {
  const url = new URL(window.location.href)
  url.searchParams.set('page', 'site_kpi_rt')
  const name = opts.name.trim()
  const id = opts.id.trim()
  if (name) url.searchParams.set('site', name)
  else url.searchParams.delete('site')
  if (id) url.searchParams.set('siteId', id)
  else url.searchParams.delete('siteId')
  url.searchParams.set('tech', opts.tech)
  return url.toString()
}

/** 同一下点击里 LTE / NR 都会命中时，只让 prio 高的那层打开抽屉。 */
let pending: SectorTarget | null = null
let scheduled = false
let handler: ((target: SectorTarget) => void) | null = null

export function setSectorClickHandler(fn: ((target: SectorTarget) => void) | null): void {
  handler = fn
}

export function claimSectorClick(opts: SectorTarget): void {
  if (!opts.name.trim() && !opts.id.trim()) return
  if (!pending || opts.prio >= pending.prio) pending = opts
  if (scheduled) return
  scheduled = true
  queueMicrotask(() => {
    scheduled = false
    const won = pending
    pending = null
    if (won) handler?.(won)
  })
}
