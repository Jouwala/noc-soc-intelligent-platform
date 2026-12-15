/**
 * DWDM 光功率明细行的设计值取值（Link details 的「设计值 dB」列）。
 *
 * 后端 `dwdm_design.attach_design_to_rows()` 已按 UME 链路名把 `designDb` 贴到每行，
 * 新响应直接读 `row.designDb` 即可（口径真相源仍在后端，前端不重算判定）。
 *
 * 但前端产物可能先于后端重启生效（或拿到旧的图缓存响应），此时行上没有 `designDb`；
 * 这里用**后端已经判定好的** `meta.optical.design.links[].directions[]` 板卡对
 * `(src → dst)` 回查该链路的设计值 —— 只做查表，不重新判定状态，也不猜站点对，
 * 因此并行链路（同站点对、不同板卡、设计值 40/32 dB）仍各自取自己的值。
 * 查不到（站内 self-loop 等没有设计值的链路）返回 null，界面显示 N/A，不是 0 dB。
 */
import type { OpticalDesignMeta, OpticalPort } from './types'

/** 端口名开头的板卡：`EONA2520[0-2-28]-OTS_TTP_So:1(OUT)` → `EONA2520[0-2-28]`（与后端 dwdm_design.board_of 同口径） */
const BOARD_PORT_RE = /^([^\-\[\]]+\[\d+-\d+-\d+\])-/

/** `(Kakata, EONA2520[0-2-28]-OTS_TTP_So:1(OUT))` → `Kakata-EONA2520[0-2-28]`；解析不出返回 null。 */
export function boardOf(me: string | null | undefined, port: string | null | undefined): string | null {
  const site = String(me ?? '').trim()
  const m = BOARD_PORT_RE.exec(String(port ?? '').trim())
  if (!site || !m) return null
  return `${site}-${m[1]}`
}

function pairKey(src: string, dst: string): string {
  return `${src.trim().toLowerCase()}|${dst.trim().toLowerCase()}`
}

/** 后端已判定的方向板卡对 → 所属链路的设计值（dB）。 */
export function buildDesignByBoardPair(design?: OpticalDesignMeta | null): Map<string, number> {
  const map = new Map<string, number>()
  for (const link of design?.links || []) {
    if (typeof link.designDb !== 'number' || !Number.isFinite(link.designDb)) continue
    for (const dir of link.directions || []) {
      if (!dir.src || !dir.dst) continue
      map.set(pairKey(dir.src, dir.dst), link.designDb)
    }
  }
  return map
}

/**
 * 一行的设计值：优先用后端贴好的 `row.designDb`；旧响应缺该字段时按本行
 * `(本端板卡 → 对端板卡)` 从后端已判定的方向里回查。都没有返回 null。
 */
export function resolveRowDesignDb(
  row: Pick<OpticalPort, 'designDb' | 'me' | 'port' | 'peerMe' | 'peerPort'>,
  designByPair: Map<string, number>,
): number | null {
  if (typeof row.designDb === 'number' && Number.isFinite(row.designDb)) return row.designDb
  const src = boardOf(row.me, row.port)
  const dst = boardOf(row.peerMe, row.peerPort)
  if (!src || !dst) return null
  const hit = designByPair.get(pairKey(src, dst))
  return typeof hit === 'number' && Number.isFinite(hit) ? hit : null
}
