/* ============================================================================
 * OLIB GIS 拓扑 —— 链路详情弹窗
 * ============================================================================
 * 2026-12-09：点链路不再弹 Leaflet 默认气泡（白底方框）也不再出悬浮方块，
 * 改为项目统一的「可拖动下钻弹窗」DraggableClickModal（与看板下钻、MW 页
 * KPI 弹窗同一个组件）：
 *   · 以点击点为中心弹出，可拖标题栏移动，× / Esc / 点空白地图关闭；
 *   · 内容取页面已有字段，不重算口径；
 *   · **流量**这一栏如实写「无数据」——两层链路都是 PDF 示意图（骨干=第 2 页
 *     人工梳理、PDF 链路=第 1 页矢量线段），没有实时流量/容量/时延；
 *     要看流量得去 MW 微波页，这里不伪造。
 * ========================================================================== */
import { Descriptions, Typography } from 'antd'

import DraggableClickModal from '../../components/DraggableClickModal'
import { useI18n } from '../../i18n'
import { haversineKm } from '../location/geo'
import type { CoreLinkType } from '../networkTopology/topologyData'
import type { FiberGroup, FiberLink, GeoLink } from './types'

/** 弹窗的数据：哪一层 + 那条链路。 */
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
  detail, linkTypeLabel, anchor, onClose,
}: {
  detail: LinkDetail | null
  /** 骨干链路类型 → 文案（与图例同一套键，由页面传入，避免这里重复 switch） */
  linkTypeLabel: (type: CoreLinkType) => string
  /** 点击处的视口坐标，弹窗以它为中心弹出 */
  anchor?: { x: number; y: number } | null
  onClose: () => void
}) {
  const { t } = useI18n()
  const link = detail?.link ?? null

  const typeText = !detail
    ? '—'
    : detail.kind === 'backbone'
      ? `${t('olibV2.link.kind.backbone')} · ${linkTypeLabel(detail.link.type)}`
      : `${t('olibV2.link.kind.fiber')} · ${t(fiberGroupKey(detail.link.group))}`

  const km = link && link.a.lat != null && link.a.lng != null && link.b.lat != null && link.b.lng != null
    ? haversineKm(
      { lat: link.a.lat as number, lon: link.a.lng as number },
      { lat: link.b.lat as number, lon: link.b.lng as number },
    )
    : null

  const sourceKey = detail?.kind === 'backbone'
    ? 'olibV2.link.source.backbone'
    : 'olibV2.link.source.fiber'

  return (
    <DraggableClickModal
      open={!!detail}
      title={link ? `${link.a.name} ↔ ${link.b.name}` : t('olibV2.link.title')}
      anchor={anchor ?? null}
      onClose={onClose}
      width="min(92vw, 44rem)"
      maxWidth="44rem"
      placement="top"
      /* 点遮罩（弹窗外的地图区域）关闭：看链路时点一下别处就能收起，不必非按 × */
      maskClosable
    >
      {link && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)' }}>
          <Descriptions
            size="small"
            bordered
            column={1}
            items={[
              { key: 'type', label: t('olibV2.link.type'), children: typeText },
              { key: 'a', label: t('olibV2.link.coordA'), children: fmtCoord(link.a.lat, link.a.lng) },
              { key: 'b', label: t('olibV2.link.coordB'), children: fmtCoord(link.b.lat, link.b.lng) },
              {
                key: 'dist',
                label: t('olibV2.link.distance'),
                children: km == null ? '—' : `${km.toFixed(1)} km`,
              },
              { key: 'traffic', label: t('olibV2.link.traffic'), children: t('olibV2.link.noTraffic') },
              { key: 'src', label: t('olibV2.link.source'), children: t(sourceKey) },
            ]}
          />
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: 0 }}>
            {t('olibV2.link.whereTraffic')}
          </Typography.Paragraph>
          <Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: 0 }}>
            {t('olibV2.link.note')}
          </Typography.Paragraph>
        </div>
      )}
    </DraggableClickModal>
  )
}
