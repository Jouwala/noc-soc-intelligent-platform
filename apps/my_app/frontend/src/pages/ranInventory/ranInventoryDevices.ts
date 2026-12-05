/* RAN 资产台账 —— 按设备：板卡 / 射频 / 天馈各自按细型号拆列。
 *
 * 后端发 device_defs（全网字典，每条带 cat）+ 逐网元 dc（[下标, 数量]）。
 * 这里按**当前筛选结果**挑出真正出现过的型号，三类各成一组、组内按台数降序；
 * 没出现的型号不留空列，所以筛到某类网元时不会铺一排全是 · 的型号。
 */
import type { DeviceCat, DeviceDef, NeRow } from './ranInventoryTypes'

export type DeviceCol = { idx: number; name: string; family?: string; n: number }
export type DeviceGroup = { cat: DeviceCat; total: number; cols: DeviceCol[] }

const CAT_ORDER: DeviceCat[] = ['pack', 'RRU', 'antenna']

/** 整页只解码一次。缺 dc（后端还没带这个字段）时得到空 Map，表退回没有型号列。 */
export function buildDeviceIndex(rows: NeRow[]): Map<string, Map<number, number>> {
  const out = new Map<string, Map<number, number>>()
  for (const r of rows) {
    const m = new Map<number, number>()
    for (const pair of r.dc || []) m.set(pair[0], pair[1])
    out.set(r.id, m)
  }
  return out
}

export function deviceCount(map: Map<number, number> | undefined, idx: number): number {
  return map ? (map.get(idx) || 0) : 0
}

/** 细型号名含 BP（不区分大小写）才进 BP 列，如 VBPe3p / BPK_d / UBPG3。 */
export function isBpDeviceName(name: string): boolean {
  return (name || '').toUpperCase().includes('BP')
}

/** all = 该类全部；bp = 名字含 BP；other = 名字不含 BP（BBU Other）。 */
export type DeviceNamePick = 'all' | 'bp' | 'other'

function summaryItems(
  map: Map<number, number> | undefined,
  defs: DeviceDef[],
  cat: DeviceCat,
  pick: DeviceNamePick,
): { name: string; n: number }[] {
  if (!map) return []
  const items: { name: string; n: number }[] = []
  for (const [idx, n] of map) {
    if (!n) continue
    const def = defs[idx]
    if (!def || (def.cat || 'pack') !== cat) continue
    const name = def.name || `#${idx}`
    const bp = isBpDeviceName(name)
    if (pick === 'bp' && !bp) continue
    if (pick === 'other' && bp) continue
    items.push({ name, n })
  }
  items.sort((a, b) => b.n - a.n || a.name.localeCompare(b.name))
  return items
}

/** 「1*VBPe1p+1*VBPe3p」：某网元某类细型号的台数摘要，按台数降序、型号名升序。
 *  BP 列取 pack 里名字含 BP 的；BBU Other 取 pack 里其余的；RRU 列取 RRU。
 *  没有该类设备时返回空串（页面显示 —）。 */
export function deviceSummaryText(
  map: Map<number, number> | undefined,
  defs: DeviceDef[],
  cat: DeviceCat,
  pick: DeviceNamePick = 'all',
): string {
  const items = summaryItems(map, defs, cat, pick)
  if (!items.length) return ''
  return items.map(x => `${x.n}*${x.name}`).join('+')
}

/** 与 deviceSummaryText 同一筛选下的台数，供列头排序，不在页面上重算口径文字。 */
export function deviceSummaryCount(
  map: Map<number, number> | undefined,
  defs: DeviceDef[],
  cat: DeviceCat,
  pick: DeviceNamePick = 'all',
): number {
  return summaryItems(map, defs, cat, pick).reduce((s, x) => s + x.n, 0)
}

/** 当前筛选结果里数量 > 0 的细型号，按 板卡 / 射频 / 天馈 分组，组内按数量降序。 */
export function buildDeviceGroups(
  rows: NeRow[],
  index: Map<string, Map<number, number>>,
  defs: DeviceDef[],
): DeviceGroup[] {
  const tally = new Map<number, number>()
  for (const r of rows) {
    const m = index.get(r.id)
    if (!m) continue
    for (const [idx, n] of m) tally.set(idx, (tally.get(idx) || 0) + n)
  }
  const byCat = new Map<DeviceCat, DeviceCol[]>()
  for (const [idx, n] of tally) {
    if (n <= 0) continue
    const def = defs[idx]
    const cat = (def?.cat || 'pack') as DeviceCat
    const cols = byCat.get(cat) || []
    cols.push({ idx, name: def?.name || `#${idx}`, family: def?.family, n })
    byCat.set(cat, cols)
  }
  const groups: DeviceGroup[] = []
  for (const cat of CAT_ORDER) {
    const cols = byCat.get(cat)
    if (!cols || !cols.length) continue
    cols.sort((a, b) => b.n - a.n || a.name.localeCompare(b.name))
    groups.push({
      cat,
      total: cols.reduce((s, c) => s + c.n, 0),
      cols,
    })
  }
  return groups
}
