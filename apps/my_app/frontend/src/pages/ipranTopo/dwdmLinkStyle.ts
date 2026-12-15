/** DWDM 紧凑画布的链路笔触：只按既有收光色阶挑出较低的收光档加粗发光，不改颜色、状态或虚线规则。 */
import { OPTICAL_BINS } from './opticalScale'
import { COMPACT_DWDM_STYLE as S } from './compactDwdmLayout'
import type { ColorMode } from './types'

export function compactDwdmLinkStyle(
  colorMode: ColorMode,
  dbm: number | null | undefined,
  state: string,
  picked: boolean,
  active: boolean,
) {
  const known = typeof dbm === 'number' && Number.isFinite(dbm)
  const weak = known && dbm < OPTICAL_BINS[1].max
  const unknown = colorMode === 'optical' && !known
  const emphasize = colorMode === 'optical' ? weak : state !== 'normal'
  const width = (emphasize ? S.weakLinkWidth : unknown ? 2.5 : S.linkWidth) + (picked ? 1.5 : 0)
  const opacity = colorMode === 'optical'
    ? active ? (unknown ? 0.55 : emphasize ? 1 : 0.9) : 0.08
    : null
  return { width, emphasize, opacity }
}
