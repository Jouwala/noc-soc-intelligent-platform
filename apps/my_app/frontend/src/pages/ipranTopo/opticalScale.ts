/* ============================================================================
 * 收光功率色阶（光功率模式）
 * ============================================================================
 * 上色值 = 链路**最差的一端收光**（`Input Optical Power(dBm)` 日均值取最小），
 * 口径在后端 `topo_optical.py`。这里只定义「多少 dBm 算好/差」。
 *
 * 阈值是**运维初值，不是厂商门限**，定的时候看了两件事（2026-12-06 报表，IP RAN 138 条边）：
 *   1. 实测分布：每边最差收光中位 -8.3 dBm、p5 -17.8 dBm，-6/-10/-14/-18 四刀切下去
 *      大致是 45/46/22/16/9 条，五档都有人，不会一档吃满；
 *   2. 常见 10G/25G 模块收光灵敏度约 -14 ~ -20 dBm，所以 -14 以下才叫「弱」。
 * 换一批模块或换站点，只改这个文件，不要在图例/画布各写一套。
 *
 * 与 `trafficScale.ts` 同一套约定：
 *   - 没有数据（null / undefined / 非有限数）返回 NA 灰，调用方画虚线且不标数字；
 *   - 区间左闭右开（`-6` 归入「≥ -6」）。
 * ========================================================================== */

export interface OpticalBin {
  /** 区间上沿（不含）；最后一档为 Infinity */
  max: number
  color: string
  /** 图例文案（dBm 区间本身与语言无关，不进 i18n） */
  label: string
}

/** 从差到好排列，查找时取第一个 `v < max` 的档 */
export const OPTICAL_BINS: OpticalBin[] = [
  { max: -18, color: '#ff4d4f', label: '< -18' },
  { max: -14, color: '#ff8a2b', label: '-18 ~ -14' },
  { max: -10, color: '#f5c400', label: '-14 ~ -10' },
  { max: -6, color: '#7cb518', label: '-10 ~ -6' },
  { max: Number.POSITIVE_INFINITY, color: '#00b96b', label: '≥ -6' },
]

/** 未匹配到光功率（端口不在报表里 / 没有收光计数器）时的链路颜色：中性浅灰虚线 */
export const OPTICAL_NA_COLOR = '#9aa0a6'

/** 收光功率 → 颜色。缺数据返回 `OPTICAL_NA_COLOR`，调用方据此画虚线并省略标签。 */
export function opticalColor(dbm: number | null | undefined): string {
  if (dbm == null || !Number.isFinite(dbm)) return OPTICAL_NA_COLOR
  for (const bin of OPTICAL_BINS) {
    if (dbm < bin.max) return bin.color
  }
  return OPTICAL_BINS[OPTICAL_BINS.length - 1].color
}

/** 画布上的 dBm 标签；缺数据返回空串（调用方据此不画标签）。 */
export function opticalLabel(dbm: number | null | undefined): string {
  if (dbm == null || !Number.isFinite(dbm)) return ''
  return `${dbm.toFixed(1)} dBm`
}

/** 图例用：从好到差（与画布上「绿=正常、红=弱」的阅读顺序一致） */
export function opticalBinsForLegend(): OpticalBin[] {
  return [...OPTICAL_BINS].reverse()
}
