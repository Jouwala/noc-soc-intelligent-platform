import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  chartDataUrlToPngBlob,
  chartExportPixelRatio,
  copyChartImageToClipboard,
  type ChartImageSource,
} from '../../utils/chartImage'

const PNG_SIGNATURE_B64 = 'iVBORw0KGgo='
const PNG_DATA_URL = `data:image/png;base64,${PNG_SIGNATURE_B64}`

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('chartExportPixelRatio', () => {
  it('窄卡按约 1200px 输出宽度提升像素比，封顶 4x', () => {
    expect(chartExportPixelRatio(300)).toBe(4)
    expect(chartExportPixelRatio(100)).toBe(4)
    expect(chartExportPixelRatio(600)).toBe(2)
    expect(chartExportPixelRatio(1200)).toBe(2)
  })

  it('宽度异常时回落到 600px 基准，不产生 NaN / Infinity', () => {
    expect(chartExportPixelRatio(0)).toBe(2)
    expect(chartExportPixelRatio(Number.NaN)).toBe(2)
    expect(chartExportPixelRatio(Number.POSITIVE_INFINITY)).toBe(2)
  })
})

describe('chartDataUrlToPngBlob', () => {
  it('把 ECharts 的 PNG data URL 解成 image/png Blob', async () => {
    const blob = chartDataUrlToPngBlob(PNG_DATA_URL)
    expect(blob.type).toBe('image/png')
    expect(Array.from(new Uint8Array(await blob.arrayBuffer())))
      .toEqual([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])
  })

  it('拒绝非 PNG / 非 base64 data URL', () => {
    expect(() => chartDataUrlToPngBlob('data:image/jpeg;base64,AAAA')).toThrow('invalid chart PNG data URL')
    expect(() => chartDataUrlToPngBlob('not-a-data-url')).toThrow('invalid chart PNG data URL')
  })
})

describe('copyChartImageToClipboard', () => {
  it('用当前主题底色、提升后的像素比导出并写入 PNG 剪贴板项', async () => {
    const write = vi.fn().mockResolvedValue(undefined)
    class FakeClipboardItem {
      constructor(public readonly items: Record<string, Blob>) {}
    }
    vi.stubGlobal('ClipboardItem', FakeClipboardItem)
    vi.stubGlobal('navigator', { clipboard: { write } })
    const chart: ChartImageSource = {
      getWidth: () => 300,
      getDataURL: vi.fn(() => PNG_DATA_URL),
    }

    await copyChartImageToClipboard(chart, '#08122c')

    expect(chart.getDataURL).toHaveBeenCalledWith({
      type: 'png',
      pixelRatio: 4,
      backgroundColor: '#08122c',
    })
    expect(write).toHaveBeenCalledTimes(1)
    const item = write.mock.calls[0][0][0] as FakeClipboardItem
    expect(item).toBeInstanceOf(FakeClipboardItem)
    expect(item.items['image/png'].type).toBe('image/png')
    expect(item.items['image/png'].size).toBe(8)
  })

  it('剪贴板不支持图片时明确失败，不静默成功', async () => {
    vi.stubGlobal('ClipboardItem', undefined)
    vi.stubGlobal('navigator', { clipboard: { write: vi.fn() } })
    const chart: ChartImageSource = { getDataURL: vi.fn(() => PNG_DATA_URL) }
    await expect(copyChartImageToClipboard(chart, '#ffffff'))
      .rejects.toThrow('clipboard image API unavailable')
  })
})
