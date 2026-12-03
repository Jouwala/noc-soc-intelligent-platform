/* ============================================================================
 * location/LocationMapLayers —— 位置页 / Coverage&User 的两块图层开关
 * ============================================================================
 *
 * 左上 LAYERS：覆盖 RSRP / 用户分布 / 人口密度 / 评估 四项。
 * 右上 工参：2G / 3G / LTE / 5G NR 小区，版式与 LAYERS 相同，顶边与 LAYERS 齐平。
 * 地名注记与道路不在这里：底图规则自带缩放下限（gismap/pmtilesPaint.ts
 * 的 AUTO_BASEMAP_DETAIL），放大才画，缩回去自然消失。
 * ========================================================================== */
import { useI18n } from '../../i18n'
import { LayerToggleControl } from '../gismap/LayerToggleControl'

/** 两块浮层共用的上边距：LAYERS 与 PROJECT PARAMETER 顶边必须齐平。
 *  以前右上工参写死 top=74（当年 Leaflet 的 +/- 在右上，要避让）；现在缩放控件在左上，
 *  74 只会让右侧面板比 LAYERS 低 64 px（2026-12-03 用户要求「高度对齐」）。 */
const PANEL_TOP = 10

export function LocationMapLayers({
  showLayers = true,
  showCoverage, onCoverage,
  showDensity, onDensity,
  showLbrPdHi, onLbrPdHi,
  showComposite, onComposite,
  showG2, onG2,
  showG3, onG3,
  showCells, onCells,
  showNr, onNr,
}: {
  /** 是否渲染左上 LAYERS。完整位置页（`?page=location`）2026-12-03 起不显示它 ——
   *  四类数据图层的开关仍留在 Coverage&User（`?page=coverage` / `?maponly=1`）。
   *  右上「工参」不受本开关影响，任何时候都渲染。 */
  showLayers?: boolean
  showCoverage: boolean
  onCoverage: (next: boolean) => void
  showDensity: boolean
  onDensity: (next: boolean) => void
  showLbrPdHi: boolean
  onLbrPdHi: (next: boolean) => void
  showComposite: boolean
  onComposite: (next: boolean) => void
  showG2: boolean
  onG2: (next: boolean) => void
  showG3: boolean
  onG3: (next: boolean) => void
  showCells: boolean
  onCells: (next: boolean) => void
  showNr: boolean
  onNr: (next: boolean) => void
}) {
  const { t } = useI18n()
  return (
    <>
      {showLayers && (
        <LayerToggleControl
          title={t('gis.layerTitle')}
          top={PANEL_TOP}
          items={[
            {
              key: 'coverage',
              label: t('loc.cov.layer'),
              hint: t('loc.cov.layerHint'),
              checked: showCoverage,
              onChange: onCoverage,
            },
            {
              key: 'density',
              label: t('loc.den.layer'),
              hint: t('loc.den.layerHint'),
              checked: showDensity,
              onChange: onDensity,
            },
            {
              key: 'lbrPopDensityHi',
              label: t('loc.lbrpdhi.layer'),
              hint: t('loc.lbrpdhi.layerHint'),
              checked: showLbrPdHi,
              onChange: onLbrPdHi,
            },
            {
              key: 'compositeAssess',
              label: t('loc.cmp.layer'),
              hint: t('loc.cmp.layerHint'),
              checked: showComposite,
              onChange: onComposite,
            },
          ]}
        />
      )}
      <LayerToggleControl
        title={t('loc.param.title')}
        placement="top-right"
        top={PANEL_TOP}
        panelId="loc-project-param-panel"
        items={[
          {
            key: 'g2Cells',
            label: t('loc.g2.layer'),
            hint: t('loc.g2.layerHint'),
            checked: showG2,
            onChange: onG2,
          },
          {
            key: 'g3Cells',
            label: t('loc.g3.layer'),
            hint: t('loc.g3.layerHint'),
            checked: showG3,
            onChange: onG3,
          },
          {
            key: 'lteCells',
            label: t('loc.cell.layer'),
            hint: t('loc.cell.layerHint'),
            checked: showCells,
            onChange: onCells,
          },
          {
            key: 'nrCells',
            label: t('loc.nr.layer'),
            hint: t('loc.nr.layerHint'),
            checked: showNr,
            onChange: onNr,
          },
        ]}
      />
    </>
  )
}
