/** 紧凑网管节点：图标、型号、站名、告警点和焦点圈一起按屏幕像素绘制。
 * 缩放只改变节点在画布上的位置和相互距离，不把这些字形越缩越小。
 */
import { WH } from '../../theme'
import type { TopoNode } from './types'
import { shortModel, wrapName } from './deviceGlyphModel'
import DwdmDeviceGlyph from './DwdmDeviceGlyph'
import { COMPACT_DWDM_STYLE as S, dwdmDisplayName } from './compactDwdmLayout'

interface Props {
  x: number
  y: number
  v: TopoNode
  cap: number
  fill?: string | null
  focused: boolean
  impacted: boolean
}

export default function DwdmTopoNode({ x, y, v, cap, fill, focused, impacted }: Props) {
  const lines = wrapName(dwdmDisplayName(v.name))
  return (
    <g data-dwdm-node={v.name} transform={`translate(${x} ${y}) scale(${cap})`}>
      <DwdmDeviceGlyph v={v} fill={fill} />
      {v.crit > 0 && (
        <circle cx={20} cy={-20} r={S.alarmRadius} fill={WH.sev.Critical}
          stroke={WH.mapBg} strokeWidth={1.3} />
      )}
      {v.crit === 0 && v.major > 0 && (
        <circle cx={20} cy={-20} r={S.alarmRadius - 0.6} fill={WH.sev.Major}
          stroke={WH.mapBg} strokeWidth={1.3} />
      )}
      {focused && (
        <circle r={28} fill="none" stroke={WH.teal} strokeWidth={2} strokeDasharray="4 3" />
      )}
      {impacted && !focused && (
        <circle r={32} fill="none" stroke={WH.sev.Major} strokeWidth={1.4} />
      )}
      <text className="wh-dwdm-model" y={S.modelBaseline} fontSize={S.modelFontSize} fontWeight={500} textAnchor="middle"
        fill={WH.textMuted} stroke={WH.mapBg} strokeWidth={2.4} strokeLinejoin="round" paintOrder="stroke">
        {shortModel(v.model)}
      </text>
      {lines.map((line, k) => (
        <text key={k} className="wh-dwdm-name" y={S.nameBaseline + k * S.nameLineHeight} fontSize={S.nameFontSize} fontWeight={500}
          textAnchor="middle" fill={WH.text} stroke={WH.mapBg} strokeWidth={2.8}
          strokeLinejoin="round" paintOrder="stroke">
          {line}
        </text>
      ))}
      <rect x={-24} y={-24} width={48} height={48} fill="transparent" />
    </g>
  )
}
