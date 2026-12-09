/* ============================================================================
 * OLIB GIS 拓扑 —— IPRAN 真实链路的流量索引
 * ============================================================================
 * 2026-12-09：用户要求「点链路弹出该链路的流量信息，如 ?page=ipcore」。
 * 这页的线是 PDF 光纤示意图（没有流量），但 IPRAN 拓扑里有**真实**的 UME
 * 链路与 15 分钟利用率（`GET /api/ipran-topo/graph?layer=ipran&traffic=1`，
 * 101 网元 / 144 条折叠边 / 138 条带 RX-TX 利用率）。
 *
 * 本模块把 IPRAN 图按**站点**折叠成「站点对 → 链路聚合」，供页面在点击
 * PDF/骨干链路时按两端站点下标查同站点对的 IPRAN 链路：
 *   · 站点匹配：先按规范化站名（去掉尾部编号，如 Buchanan2 ≡ Buchanan 2），
 *     再退回 2 km 内的最近站点（IPRAN 的 site 名与 OLIB 站名拼写略有差异）；
 *   · 聚合口径：同站点对的多条 IPRAN 链路取 **最大** RX/TX 利用率与最大容量，
 *     down 求和；趋势图取其中利用率最高的一条（best）。
 *
 * ⚠ 这是「同一站点对的 IPRAN 链路」，不是光纤本身。PDF 层是示意图，没有
 *   自己的流量；界面上必须把来源写清楚，不能把 IPRAN 的数值冒充成光纤流量。
 * ========================================================================== */
import { useEffect, useMemo, useState } from 'react'

import { getIpranTopoGraph } from '../../api'
import { cachedGet } from '../../cache'
import type { TopoEdge, TopoNode, TopoResp } from '../ipranTopo/types'
import type { GeoSite } from './types'

/** 前端缓存 5 分钟；后端本身对同层有 120s 缓存。 */
const TTL_MS = 5 * 60 * 1000
/** 站名对不上时的坐标兜底半径（km）。取 2km：再大容易在蒙罗维亚把邻站点错。 */
const NEAR_KM = 2

const norm = (s: string | undefined | null): string => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '')
/** 去掉尾部编号：Buchanan2 / Buchanan 2 → buchanan；Sanniquellie2 → sanniquellie */
const keyName = (s: string | undefined | null): string => norm(s).replace(/\d+$/, '')

function haversineKm(a: [number, number], b: [number, number]): number {
  const R = 6371.0088
  const rad = (d: number) => (d * Math.PI) / 180
  const dLat = rad(b[0] - a[0])
  const dLon = rad(b[1] - a[1])
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(dLon / 2) ** 2
  return 2 * R * Math.asin(Math.sqrt(h))
}

const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null

/** 一条 IPRAN 折叠边（设备到设备）在站点视角下的视图。 */
export interface IpRanEdgeView {
  sName: string
  tName: string
  rx: number | null
  tx: number | null
  gb: number | null
  down: number
  n: number
  ports: string[]
}

/** 同一站点对的聚合。 */
export interface IpRanPairTraffic {
  edges: IpRanEdgeView[]
  rx: number | null
  tx: number | null
  /** max(rx, tx)：地图按它分级着色 */
  util: number | null
  gb: number | null
  down: number
  /** 趋势图代表边：RX/TX 利用率最高的一条 */
  best: IpRanEdgeView
  /** name = 站名匹配；geo = 坐标兜底 */
  matchedBy: 'name' | 'geo'
}

/** 某个站点在 IPRAN 图里关联的链路（没有同站点对链路时给用户看「两端有数据」）。 */
export interface IpRanSiteTraffic {
  site: string
  edges: IpRanEdgeView[]
  maxRx: number | null
  maxTx: number | null
}

export interface IpRanIndex {
  pair: (a: number, b: number) => IpRanPairTraffic | null
  site: (i: number) => IpRanSiteTraffic | null
  sampledAt: string | null
  /** 有 IPRAN 链路的站点对数量 / IPRAN 折叠边总数（用于界面上的覆盖说明） */
  pairCount: number
  edgeCount: number
}

/** 把 IPRAN 图按 OLIB 站点下标折叠成站点对索引。 */
export function buildIpRanIndex(resp: TopoResp, sites: GeoSite[]): IpRanIndex {
  const byNorm = new Map<string, number>()
  const byKey = new Map<string, number>()
  for (const s of sites) {
    if (!s.located) continue
    const n = norm(s.name)
    if (n && !byNorm.has(n)) byNorm.set(n, s.index)
    const k = keyName(s.name)
    if (k && !byKey.has(k)) byKey.set(k, s.index)
  }
  const located = sites.filter((s) => s.located && s.lat != null && s.lng != null)

  /* IPRAN 节点 → OLIB 站点下标（站名优先，坐标兜底） */
  const siteOfNode = new Map<string, { idx: number; by: 'name' | 'geo' }>()
  for (const node of (resp.nodes || []) as TopoNode[]) {
    const raw = (node as TopoNode & { site?: string }).site || node.name
    const hit = byNorm.get(norm(raw)) ?? byKey.get(keyName(raw))
    if (hit != null) {
      siteOfNode.set(node.id, { idx: hit, by: 'name' })
      continue
    }
    const lat = num((node as unknown as { lat?: number }).lat)
    const lng = num((node as unknown as { lon?: number }).lon)
    if (lat == null || lng == null) continue
    let best: { idx: number; d: number } | null = null
    for (const s of located) {
      const d = haversineKm([lat, lng], [s.lat as number, s.lng as number])
      if (d <= NEAR_KM && (!best || d < best.d)) best = { idx: s.index, d }
    }
    if (best) siteOfNode.set(node.id, { idx: best.idx, by: 'geo' })
  }

  const pairs = new Map<string, IpRanPairTraffic & { by: 'name' | 'geo' }>()
  const bySite = new Map<number, IpRanEdgeView[]>()
  const byId = new Map<string, TopoNode>()
  for (const n of (resp.nodes || []) as TopoNode[]) byId.set(n.id, n)

  for (const e of (resp.edges || []) as TopoEdge[]) {
    const sa = siteOfNode.get(e.s)
    const sb = siteOfNode.get(e.t)
    if (!sa || !sb || sa.idx === sb.idx) continue
    const na = byId.get(e.s)
    const nb = byId.get(e.t)
    const view: IpRanEdgeView = {
      sName: na?.name || '',
      tName: nb?.name || '',
      rx: num(e.rxUtil),
      tx: num(e.txUtil),
      gb: num(e.gb),
      down: e.down || 0,
      n: e.n || 1,
      ports: (e.ports || []).filter(Boolean),
    }
    const lo = Math.min(sa.idx, sb.idx)
    const hi = Math.max(sa.idx, sb.idx)
    const key = `${lo}-${hi}`
    let p = pairs.get(key)
    if (!p) {
      p = { edges: [], rx: null, tx: null, util: null, gb: null, down: 0, best: view, matchedBy: 'name', by: 'name' }
      pairs.set(key, p)
    }
    p.edges.push(view)
    p.down += view.down
    p.rx = maxOf(p.rx, view.rx)
    p.tx = maxOf(p.tx, view.tx)
    p.util = maxOf(p.util, score(view) < 0 ? null : score(view))
    p.gb = maxOf(p.gb, view.gb)
    if (score(view) > score(p.best)) p.best = view
    if (sa.by === 'geo' || sb.by === 'geo') p.by = 'geo'
    for (const idx of [sa.idx, sb.idx]) {
      const list = bySite.get(idx) || []
      list.push(view)
      bySite.set(idx, list)
    }
  }
  for (const p of pairs.values()) p.matchedBy = p.by

  const sampledAt = (resp.meta?.traffic as { sampledAt?: string } | undefined)?.sampledAt || null
  const siteName = new Map<number, string>()
  for (const s of sites) siteName.set(s.index, s.name)

  return {
    pair: (a, b) => pairs.get(`${Math.min(a, b)}-${Math.max(a, b)}`) || null,
    site: (i) => {
      const edges = bySite.get(i)
      if (!edges?.length) return null
      let rx: number | null = null
      let tx: number | null = null
      for (const e of edges) { rx = maxOf(rx, e.rx); tx = maxOf(tx, e.tx) }
      return { site: siteName.get(i) || '', edges, maxRx: rx, maxTx: tx }
    },
    sampledAt,
    pairCount: pairs.size,
    edgeCount: (resp.edges || []).length,
  }
}

const maxOf = (a: number | null, b: number | null): number | null =>
  (a == null ? b : b == null ? a : Math.max(a, b))
const score = (e: IpRanEdgeView): number => Math.max(e.tx ?? -1, e.rx ?? -1)

/** 页面级取数 + 建索引。失败不阻断地图：返回 error，抽屉里显示「加载失败」。 */
export function useIpRanTraffic(sites: GeoSite[]) {
  const [resp, setResp] = useState<TopoResp | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let alive = true
    cachedGet<TopoResp>('ipran:graph:ipran:traffic', () => getIpranTopoGraph('ipran', 0, 1), TTL_MS)
      .then((r) => { if (alive) { setResp(r.data); setError(null) } })
      .catch((e: unknown) => {
        if (alive) setError(e instanceof Error ? e.message : String(e))
      })
    return () => { alive = false }
  }, [])

  const index = useMemo(() => (resp ? buildIpRanIndex(resp, sites) : null), [resp, sites])
  return { index, loading: !resp && !error, error }
}
