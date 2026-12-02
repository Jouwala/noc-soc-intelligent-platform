/* ============================================================================
 * location/useDensityGrid.ts —— 「用户分布」200 m 栅格的取数（只在打开开关后才拉）
 * ============================================================================
 *
 *   GET /api/ngi-coverage/meta                    与「覆盖 RSRP」共用一份（10 分钟缓存）
 *   GET /api/ngi-coverage/density?kpi=&cell_m=200   NGD1 二进制（约 2.9 万格、340 KB，
 *                                                  gzip 后约 240 KB），带 ETag
 *
 * 缓存策略与 useCoverageGrid 一致：模块级按「kpi + run_id + 行数 + 格宽」缓存，
 * 关掉再打开、切走再切回都不重下；后端每周同步一轮，run_id 一变自然失效。
 * 失败的请求不进缓存（一次网络抖动不该让图层在本次会话里永远打不开）。
 * ========================================================================== */
import { useEffect, useMemo, useState } from 'react'

import api from '../../api'
import { buildIndex, type GridIndex } from './coverageGrid'
import { densityScale, parseDensityBlob, type DensityGrid, type DensityScale } from './densityGrid'
import { errText, loadCoverageMeta, type CoverageKpi, type CoverageMeta } from './useCoverageGrid'

/** 源格点是 50 m，200 m = 4×4 个格（用户要求「当前 50×50，生成 200×200」） */
export const DENSITY_CELL_M = 200

export type DensityState = {
  meta: CoverageMeta | null
  kpi: CoverageKpi | null
  setKpi: (kpi: string) => void
  index: GridIndex<DensityGrid> | null
  scale: DensityScale | null
  cellM: number
  loading: boolean
  error: string
}

type Loaded = { key: string; index: GridIndex<DensityGrid>; scale: DensityScale }

const gridCache = new Map<string, Promise<Loaded>>()

function loadDensity(kpi: CoverageKpi, cellM: number): Promise<Loaded> {
  const key = `${kpi.kpi}@${kpi.run_id}:${kpi.rows}@${cellM}`
  const hit = gridCache.get(key)
  if (hit) return hit
  const p = api
    .get<ArrayBuffer>('/ngi-coverage/density', {
      params: { kpi: kpi.kpi, cell_m: cellM },
      responseType: 'arraybuffer',
      timeout: 120000,
    })
    .then(({ data }) => new Promise<Loaded>((resolve, reject) => {
      // 让出一帧再解包/建索引（约 2.9 万格），不与开关的点击反馈抢同一帧
      window.setTimeout(() => {
        try {
          const grid = parseDensityBlob(data)
          resolve({ key, index: buildIndex(grid), scale: densityScale(grid) })
        } catch (e) { reject(e) }
      }, 0)
    }))
  gridCache.set(key, p)
  p.catch(() => { if (gridCache.get(key) === p) gridCache.delete(key) })
  return p
}

export function useDensityGrid(enabled: boolean): DensityState {
  const [meta, setMeta] = useState<CoverageMeta | null>(null)
  const [kpiName, setKpiName] = useState<string>('')
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!enabled || meta) return
    let alive = true
    setLoading(true)
    setError('')
    loadCoverageMeta()
      .then((m) => { if (alive) setMeta(m) })
      .catch((e: unknown) => { if (alive) setError(errText(e)) })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [enabled, meta])

  const kpi = useMemo<CoverageKpi | null>(() => {
    const list = meta?.available ? meta.kpis || [] : []
    return list.find((k) => k.kpi === kpiName) || list[0] || null
  }, [meta, kpiName])

  // 切换 kpi 时旧索引不能配新色阶继续显示：只认与当前 kpi 同键的那份
  const kpiKey = kpi ? `${kpi.kpi}@${kpi.run_id}:${kpi.rows}@${DENSITY_CELL_M}` : ''

  useEffect(() => {
    if (!enabled || !kpi) return
    let alive = true
    setLoading(true)
    setError('')
    loadDensity(kpi, DENSITY_CELL_M)
      .then((l) => { if (alive) setLoaded(l) })
      .catch((e: unknown) => { if (alive) { setError(errText(e)); setLoaded(null) } })
      .finally(() => { if (alive) setLoading(false) })
    return () => { alive = false }
  }, [enabled, kpi])

  return {
    meta,
    kpi,
    setKpi: setKpiName,
    index: loaded && loaded.key === kpiKey ? loaded.index : null,
    scale: loaded && loaded.key === kpiKey ? loaded.scale : null,
    cellM: DENSITY_CELL_M,
    loading,
    error,
  }
}
