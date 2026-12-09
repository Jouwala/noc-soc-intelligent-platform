/* 拓扑工具条：层 / 布局 / 着色 / 搜索 / 过滤 / 缩放。文案全部走 i18n。 */
import { Button, Input, Segmented, Select, Space, Switch } from 'antd'
import { DownloadOutlined, DownOutlined, HeatMapOutlined, ReloadOutlined, UpOutlined } from '@ant-design/icons'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import { CardBase } from '../../components/cards'
import { LAYER_KEYS, LAYER_LABEL_KEY } from './layerDefs'
import type { ColorMode, LayerKey, LayoutKey, Tier } from './types'

export type TierFilter = 'all' | Tier
export type StatusFilter = 'all' | 'up' | 'down' | 'alarm'

interface TopoOption<T extends string> { value: T; labelKey: string }

/* 布局 / 着色选项的唯一清单：拓扑工具条与 Weathermap 视图右侧的「显示隐藏选项」
   浮层共用同一份，加新档位时两边不会漏。 */
export const LAYOUT_OPTIONS: TopoOption<LayoutKey>[] = [
  { value: 'force', labelKey: 'ipranTopo.layout.force' },
  { value: 'geo', labelKey: 'ipranTopo.layout.geo' },
  { value: 'tier', labelKey: 'ipranTopo.layout.tier' },
  { value: 'nms', labelKey: 'ipranTopo.layout.nms' },
]
export const COLOR_OPTIONS: TopoOption<ColorMode>[] = [
  { value: 'tier', labelKey: 'ipranTopo.color.tier' },
  { value: 'up', labelKey: 'ipranTopo.color.up' },
  { value: 'sev', labelKey: 'ipranTopo.color.sev' },
  { value: 'traffic', labelKey: 'ipranTopo.color.traffic' },
  { value: 'optical', labelKey: 'ipranTopo.color.optical' },
]

interface Props {
  layer: LayerKey
  onLayer: (k: LayerKey) => void
  layoutKey: LayoutKey
  onLayout: (k: LayoutKey) => void
  /** 当前层是否有 UME 网管布局（没布局时禁用「网管」选项） */
  nmsAvailable?: boolean
  /** 网管视图下「全量标签 / 折叠平行链路」仍不适用，置灰；着色自 2026-12-08 起可选 */
  nmsMode?: boolean
  colorMode: ColorMode
  onColor: (k: ColorMode) => void
  showAllLabels: boolean
  onAllLabels: (v: boolean) => void
  foldParallel: boolean
  onFold: (v: boolean) => void
  loading: boolean
  onRefresh: () => void
  onExport: () => void
  canExport: boolean
  metaLine: string | null
  query: string
  onQuery: (v: string) => void
  onLocate: () => void
  tierFilter: TierFilter
  onTier: (v: TierFilter) => void
  statusFilter: StatusFilter
  onStatus: (v: StatusFilter) => void
  onZoomIn: () => void
  onZoomOut: () => void
  onFit: () => void
  /** 是否展开被收起的其余布局/着色档位（默认只留「网管」与「按在线状态」） */
  showMore: boolean
  onToggleMore: () => void
  /** 切到整屏 Weathermap 视图（只读流量图） */
  onWeathermap?: () => void
}

export default function TopologyControls(p: Props) {
  const { t } = useI18n()
  /* 收起时只留当前档位，默认即「网管」/「按在线状态」；展开后恢复全量。
     保留当前档位而不是写死默认值：URL 深链或 Weathermap 右侧浮层切过档后，
     工具条仍要把选中的那一档显示出来，不能出现「画布是地理、控件却空着」。 */
  const layoutOptions = (p.showMore ? LAYOUT_OPTIONS : LAYOUT_OPTIONS.filter((o) => o.value === p.layoutKey))
    .map((o) => ({
      label: t(o.labelKey), value: o.value,
      disabled: o.value === 'nms' && !p.nmsAvailable,
    }))
  /* 着色档**不随「更多」收起**（2026-12-08）：网管视图默认按流量负载上色，
     用户最常做的第一件事就是从「按层级 / 按在线状态 / 按流量负载」里换一档；
     收起来只留当前档，看起来就像「点了没反应」。五档字数都短，一行放得下。 */
  const colorOptions = COLOR_OPTIONS.map((o) => ({ label: t(o.labelKey), value: o.value }))
  const tierName = (tier: Tier) => {
    switch (tier) {
      case 0: return t('ipranTopo.tier.0')
      case 1: return t('ipranTopo.tier.1')
      case 2: return t('ipranTopo.tier.2')
      default: return t('ipranTopo.tier.3')
    }
  }
  return (
    <>
      <CardBase bodyStyle={{ padding: 'var(--wh-space-sm) var(--wh-space-md)' }}>
        <Space wrap size={12} align="center">
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.layer')}</span>
          <Segmented className="wh-seg" size="small" value={p.layer}
            onChange={(v) => p.onLayer(v as LayerKey)}
            options={LAYER_KEYS.map((k) => ({ label: t(LAYER_LABEL_KEY[k]), value: k }))} />
          <span style={{ color: WH.textDim, fontSize: 12 }}>{t('ipranTopo.layer.hint')}</span>
        </Space>
      </CardBase>
      <CardBase bodyStyle={{ padding: 'var(--wh-space-sm) var(--wh-space-md)' }}>
        <Space wrap size={12} align="center">
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.layout')}</span>
          <Segmented className="wh-seg" size="small" value={p.layoutKey}
            onChange={(v) => p.onLayout(v as LayoutKey)}
            options={layoutOptions} />
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.color')}</span>
          <Segmented className="wh-seg" size="small" value={p.colorMode}
            onChange={(v) => p.onColor(v as ColorMode)}
            options={colorOptions} />
          <Button size="small" type="text" icon={p.showMore ? <UpOutlined /> : <DownOutlined />}
            onClick={p.onToggleMore} title={t('ipranTopo.opt.moreHint')}>
            {p.showMore ? t('ipranTopo.opt.less') : t('ipranTopo.opt.more')}
          </Button>
          <Switch size="small" checked={p.showAllLabels} onChange={p.onAllLabels} disabled={p.nmsMode}
            checkedChildren={t('ipranTopo.opt.allLabels')} unCheckedChildren={t('ipranTopo.opt.allLabels')} />
          <Switch size="small" checked={p.foldParallel} onChange={p.onFold} disabled={p.nmsMode}
            checkedChildren={t('ipranTopo.opt.fold')} unCheckedChildren={t('ipranTopo.opt.fold')} />
          <Button size="small" onClick={p.onZoomIn}>{t('ipranTopo.btn.zoomIn')}</Button>
          <Button size="small" onClick={p.onZoomOut}>{t('ipranTopo.btn.zoomOut')}</Button>
          <Button size="small" onClick={p.onFit}>{t('ipranTopo.btn.fit')}</Button>
          <Button icon={<ReloadOutlined />} loading={p.loading} onClick={p.onRefresh}>{t('ipranTopo.btn.refresh')}</Button>
          <Button icon={<DownloadOutlined />} disabled={!p.canExport} onClick={p.onExport}>{t('ipranTopo.btn.export')}</Button>
          {p.onWeathermap && (
            <Button size="small" type="primary" ghost icon={<HeatMapOutlined />} onClick={p.onWeathermap}>
              {t('ipranTopo.view.weathermap')}
            </Button>
          )}
          {p.metaLine && <span style={{ color: WH.textDim, fontSize: 12 }}>{p.metaLine}</span>}
        </Space>
      </CardBase>
      <CardBase bodyStyle={{ padding: 'var(--wh-space-sm) var(--wh-space-md)' }}>
        <Space wrap size={12} align="center">
          <Input.Search allowClear size="small" style={{ width: 240 }}
            placeholder={t('ipranTopo.toolbar.searchPh')}
            value={p.query} onChange={(e) => p.onQuery(e.target.value)} onSearch={p.onLocate} />
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.filterTier')}</span>
          <Select size="small" style={{ width: 140 }} value={p.tierFilter}
            onChange={(v) => p.onTier(v)}
            options={[
              { value: 'all', label: t('ipranTopo.filter.all') },
              { value: 0, label: tierName(0) },
              { value: 1, label: tierName(1) },
              { value: 2, label: tierName(2) },
              { value: 3, label: tierName(3) },
            ]} />
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.filterStatus')}</span>
          <Select size="small" style={{ width: 140 }} value={p.statusFilter}
            onChange={(v) => p.onStatus(v)}
            options={[
              { value: 'all', label: t('ipranTopo.filter.all') },
              { value: 'up', label: t('ipranTopo.filter.up') },
              { value: 'down', label: t('ipranTopo.filter.down') },
              { value: 'alarm', label: t('ipranTopo.filter.alarm') },
            ]} />
        </Space>
      </CardBase>
    </>
  )
}
