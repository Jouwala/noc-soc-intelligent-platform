/**
 * 图表卡复制图片的纯工具层（不依赖 React / AntD）。
 *
 * ECharts 实例在 React 侧由 `components/ECharts.tsx` 统一创建；这里只约定
 * 工具栏需要的最小接口，Chart.js / 其它图表库后续可提供适配器复用同一套
 * 像素比、data URL → PNG Blob 与剪贴板写入逻辑。
 */

export interface ChartImageSource {
  getWidth?: () => number
  resize?: () => void
  getDataURL: (opts: {
    type: 'png'
    pixelRatio: number
    backgroundColor: string
  }) => string
}

/** 窄图表卡复制时提升像素比：输出宽度尽量不低于约 1200px，封顶 4x，避免内存失控。 */
export function chartExportPixelRatio(width: number): number {
  const safeWidth = Number.isFinite(width) && width > 0 ? width : 600
  return Math.max(2, Math.min(4, Math.ceil(1200 / safeWidth)))
}

/** ECharts `getDataURL` 返回 base64 data URL；转成 Blob 供 Async Clipboard API 写入。 */
export function chartDataUrlToPngBlob(dataUrl: string): Blob {
  const parts = String(dataUrl || '').split(',')
  const header = parts[0] || ''
  if (parts.length !== 2 || !/^data:image\/png;base64$/i.test(header)) {
    throw new Error('invalid chart PNG data URL')
  }
  const bin = atob(parts[1])
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i)
  return new Blob([bytes], { type: 'image/png' })
}

/**
 * 把当前图表以不透明 PNG 写入系统剪贴板。
 * 不支持图片剪贴板的浏览器会明确 reject，由调用方显示失败提示；不静默降级成文字/下载。
 */
export async function copyChartImageToClipboard(
  chart: ChartImageSource,
  backgroundColor: string,
): Promise<void> {
  if (
    typeof navigator === 'undefined'
    || !navigator.clipboard
    || typeof navigator.clipboard.write !== 'function'
    || typeof ClipboardItem === 'undefined'
  ) {
    throw new Error('clipboard image API unavailable')
  }
  const width = Math.max(1, Number(chart.getWidth?.() ?? 600) || 600)
  const dataUrl = chart.getDataURL({
    type: 'png',
    pixelRatio: chartExportPixelRatio(width),
    backgroundColor,
  })
  const png = chartDataUrlToPngBlob(dataUrl)
  await navigator.clipboard.write([new ClipboardItem({ 'image/png': png })])
}
