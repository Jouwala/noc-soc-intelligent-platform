/* ============================================================================
 * OLIB GIS 拓扑 —— 地图链路详情
 * ============================================================================
 * 2026-12-09：点链路不再弹 Leaflet 默认气泡（白底方框，和主题不搭），
 * 改为在右栏展开这张卡 —— 与「点站点 → 站点详情」同一套交互：
 *   点空白取消、点另一条线换一条、卡右上角 × 关闭。
 *
 * 两层链路共用这一张卡：
 *   · backbone —— PDF 第 2 页人工梳理的 CORE_LINKS（现有 / DWDM / 铁路 / P25A）；
 *   · fiber    —— PDF 第 1 页数字化的站点对边（40G / 10G / IPRAN / P26 / 规划 / 基础）。
 * 两者都**不是光缆实际走向**，所以卡里只报两端、类型、坐标、直线距离与来源，
 * 不编造容量 / 利用率 / 时延。文案里的 `**强调**` 由 i18n 原样保留（这里没有
 * Markdown 渲染需求，直接输出纯文本）。
 * ========================================================================== */
import { Button } from 'antd'
import { CloseOutlined } from '@ant-design/icons'

import { CardBase } from '../../components/cards'
import { useI18n } from '../../i18n'
import { haversineKm } from '../location/geo'
import type { CoreLinkType } from '../networkTopology/topologyData'
import type { FiberGroup, FiberLink, GeoLink } from './types'

/** 右栏详情的数据：哪一层 + 那条链路。 */
export type LinkDetail =
  | { kind: 'backbone'; link: GeoLink }
  | { kind: 'fiber'; link: FiberLink }

/** 分组 → 文案键（显式 switch：动态拼键会被 check:i18n 拦下）。 */
function fiberGroupKey(group: FiberGroup): string {
  switch (group) {
    case 'f40': return 'olibV2.fiber.f40'
    case 'f10': return 'olibV2.fiber.f10'
    case 'ipran': return 'olibV2.fiber.ipran'
    case 'p26': return 'olibV2.fiber.p26'
    case 'plan': return 'olibV2.fiber.plan'
    default: return 'olibV2.fiber.base'
  }
}

const fmtCoord = (lat?: number, lng?: number): string =>
  (lat == null || lng == null ? '—' : `${lat.toFixed(4)}, ${lng.toFixed(4)}`)

export default function V2LinkDetail({
  detail, linkTypeLabel, onClose,
}: {
  detail: LinkDetail | null
  /** 骨干链路类型 → 文案（与图例同一套键，由页面传入，避免这里重复 switch） */
  linkTypeLabel: (type: CoreLinkType) => string
  onClose: () => void
}) {
  const { t } = useI18n()
  if (!detail) return null

  const { kind, link } = detail
  const { a, b } = link
  const fiber = kind === 'fiber' ? link : null
  const typeText = kind === 'backbone'
    ? `${t('olibV2.link.kind.backbone')} · ${linkTypeLabel(link.type)}`
    : `${t('olibV2.link.kind.fiber')} · ${t(fiberGroupKey(fiber!.group))}`
  const km = (a.lat != null && a.lng != null && b.lat != null && b.lng != null)
    ? haversineKm(
      { lat: a.lat as number, lon: a.lng as number },
      { lat: b.lat as number, lon: b.lng as number },
    )
    : null

  return (
    <CardBase
      className="olibv2-link-detail"
      title={t('olibV2.link.title')}
      extra={(
        <Button
          type="text"
          size="small"
          icon={<CloseOutlined />}
          aria-label={t('olibV2.link.close')}
          onClick={onClose}
        />
      )}
    >
      <div className="olibv2-kv"><span>{t('olibV2.link.endpoints')}</span><b>{a.name} ↔ {b.name}</b></div>
      <div className="olibv2-kv"><span>{t('olibV2.link.type')}</span><b>{typeText}</b></div>
      <div className="olibv2-kv">
        <span>{t('olibV2.link.coordA')}</span>
        <b className="olibv2-mono">{fmtCoord(a.lat, a.lng)}</b>
      </div>
      <div className="olibv2-kv">
        <span>{t('olibV2.link.coordB')}</span>
        <b className="olibv2-mono">{fmtCoord(b.lat, b.lng)}</b>
      </div>
      {km != null && (
        <div className="olibv2-kv">
          <span>{t('olibV2.link.distance')}</span>
          <b className="olibv2-mono">{km.toFixed(1)} km</b>
        </div>
      )}
      <div className="olibv2-detail-note">
        {t(kind === 'backbone' ? 'olibV2.link.source.backbone' : 'olibV2.link.source.fiber')}
      </div>
      <div className="olibv2-detail-note">{t('olibV2.link.note')}</div>
    </CardBase>
  )
}
