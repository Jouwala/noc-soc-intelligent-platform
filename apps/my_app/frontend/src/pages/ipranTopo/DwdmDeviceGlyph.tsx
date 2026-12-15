/** DWDM 专页的紧凑设备图标：全部占 46×46px，用同尺寸色块和不同形状区分设备类型。
 * 正常着色使用与普通画布相同的型号族色；切到 tier/sev/up 时沿用画布传入的状态底色。
 */
import type { TopoNode } from './types'
import { DEVICE_PALETTE, familyOf, type DeviceFamily } from './deviceGlyphModel'

const INK: Record<DeviceFamily, string> = {
  switch: '#3b2b04',
  sdh: '#052e2a',
  router: '#3d0d0b',
  dwdm: '#ffffff',
  ext: '#30230e',
}

function Pictogram({ family, ink }: { family: DeviceFamily; ink: string }) {
  if (family === 'dwdm') {
    return (
      <g stroke={ink} strokeWidth={1.7} strokeLinejoin="round" strokeLinecap="round">
        <rect x={-12} y={-11} width={24} height={8} rx={1.8} />
        <rect x={-12} y={3} width={24} height={8} rx={1.8} />
        <path d="M-8-7h1M-3-7h6M-8 7h1M-3 7h6" strokeWidth={2.2} />
      </g>
    )
  }
  if (family === 'router') {
    return (
      <g stroke={ink} strokeWidth={2.1} strokeLinecap="round" strokeLinejoin="round">
        <path d="M-12-5h23M-8-9l-4.5 4L-8-1M12 5h-23M8 1l4.5 4L8 9" />
      </g>
    )
  }
  if (family === 'sdh') {
    return (
      <g stroke={ink} strokeWidth={1.8} strokeLinejoin="round">
        <circle r={11} />
        <path d="M0-6L6 0L0 6L-6 0Z" />
        <circle r={1.6} fill={ink} stroke="none" />
      </g>
    )
  }
  if (family === 'ext') {
    return (
      <g stroke={ink} strokeWidth={1.8} strokeLinejoin="round" strokeLinecap="round">
        <path d="M-11 7H9A4.5 4.5 0 0 0 10-2A8 8 0 0 0-5-6A6.5 6.5 0 0 0-11 1A3.5 3.5 0 0 0-11 7Z" />
      </g>
    )
  }
  return (
    <g stroke={ink} strokeWidth={1.8} strokeLinejoin="round">
      <rect x={-12} y={-10} width={24} height={20} rx={3} />
      <path d="M-8-4h1M-2-4h1M4-4h1M-8 4h1M-2 4h1M4 4h1" strokeWidth={2.6} strokeLinecap="round" />
    </g>
  )
}

export default function DwdmDeviceGlyph({ v, fill }: { v: TopoNode; fill?: string | null }) {
  const family = familyOf(v)
  const base = fill ?? DEVICE_PALETTE[family].left
  const ink = fill ? '#ffffff' : INK[family]
  return (
    <g data-dwdm-glyph={family} transform="scale(1.15)">
      <rect data-dwdm-glyph-bg x={-20} y={-20} width={40} height={40} rx={9}
        fill={base} stroke="rgba(0,0,0,.38)" strokeWidth={1.1} />
      <path d="M-19-11V-14.5Q-19-19-14.5-19H14.5Q19-19 19-14.5V-11Q0-17-19-11Z"
        fill="rgba(255,255,255,.17)" />
      <rect x={-19.25} y={-19.25} width={38.5} height={38.5} rx={8.25}
        fill="none" stroke="rgba(255,255,255,.18)" strokeWidth={.8} />
      <Pictogram family={family} ink={ink} />
    </g>
  )
}
