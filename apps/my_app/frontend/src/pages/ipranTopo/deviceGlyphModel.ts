/** 网管设备的型号族、配色与文本折行。纯函数，供普通/紧凑画布共用。 */
import type { TopoNode } from './types'

export type DeviceFamily = 'switch' | 'sdh' | 'router' | 'dwdm' | 'ext'

/** 设备图标的三个面：顶面最亮、左面主色、右面压暗。按型号分族，不按层级。 */
export const DEVICE_PALETTE: Record<DeviceFamily, { top: string; left: string; right: string }> = {
  switch: { top: '#ecd476', left: '#c9a227', right: '#a0801a' },
  sdh: { top: '#63c6b8', left: '#2f8f83', right: '#21695f' },
  router: { top: '#e28a84', left: '#c0504d', right: '#8f322e' },
  dwdm: { top: '#9b8ce8', left: '#6a5acd', right: '#4b3f9e' },
  ext: { top: '#dcc9a6', left: '#b08d57', right: '#85683d' },
}

export function familyOf(v: TopoNode): DeviceFamily {
  if (v.tier === 0) return 'ext'
  const m = (v.model || '').toLowerCase()
  if (m.includes('m6000')) return 'router'
  if (m.includes('zxone') || m.includes('dwdm') || m.includes('9700')) return 'dwdm'
  if (m.includes('9904') || m.includes('8902') || m.includes('9900')) return 'sdh'
  if (m.includes('9000')) return 'ext'
  return 'switch'
}

/** 图标上方只写型号族：`5960X-56QU-HF` → `5960X`，`15K-M6000-8S-Plus` → `M6000` */
export function shortModel(model: string): string {
  const parts = (model || '').split('-').filter(Boolean)
  if (!parts.length) return ''
  if (parts[0].toLowerCase() === '15k' && parts[1]) return parts[1]
  return parts[0]
}

/** 名称按 `-`/`_` 断行（网管导出也是这么折的），最多 3 行，超长截断。 */
export function wrapName(name: string, maxLines = 3): string[] {
  const raw = (name || '').trim()
  if (raw.length <= 16) return [raw]
  const chunks = raw.split(/(?<=[-_])/)
  const lines: string[] = []
  let cur = ''
  for (const c of chunks) {
    if ((cur + c).length > 16 && cur) { lines.push(cur); cur = c } else { cur += c }
  }
  if (cur) lines.push(cur)
  return lines.slice(0, maxLines).map((s, i, a) => (i === a.length - 1 && a.length === maxLines && s.length > 18
    ? `${s.slice(0, 17)}…` : s))
}
