/* ============================================================================
 * OLIB GIS 拓扑 —— 链路详情抽屉（含 IPRAN 实时流量）
 * ============================================================================
 * 2026-12-09 第三版（用户要求「点链路弹流量，如 ?page=ipcore」）：
 *   · 交互形态照 ipcore 点链路的抽屉：右侧滑出、两端站点 + 链路状态 +
 *     容量 + RX/TX 利用率 + 24h 趋势 + 采样槽位；
 *   · 数据取 IPRAN 拓扑（`useIpRanTraffic`，按站点对折叠）。本页的 PDF/骨干
 *     链路本身没有流量，所以抽屉里明确写「同站点对的 IPRAN 链路」并给出
 *     匹配口径（站名 / 坐标）；
 *   · 没有同站点对链路时，退一步展示**两端站点**在 IPRAN 里的链路汇总，
 *     而不是只丢一句「无数据」。
 *
 * 不伪造：没有 KPI 的字段显示 —，并写明是「IPRAN 没有采集到」，不是 0。
 * ========================================================================== */
import { Alert, Descriptions, Drawer, Empty, Spin, Tag, Typography } from 'antd'

import { useI18n } from '../../i18n'
import { renderRich } from '../../utils/richText'
import { haversineKm } from '../location/geo'
import TopoTrendChart from '../ipranTopo/TopoTrendChart'
import type { CoreLinkType } from '../networkTopology/topologyData'
import type { IpRanIndex, IpRanSiteTraffic } from './ipranTraffic'
import type { FiberGroup, FiberLink, GeoLink } from './types'

/** 抽屉的数据：哪一层 + 那条链路。 */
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
const pct = (v: number | null): string => (v == null ? '—' : `${v.toFixed(2)}%`)

/** 两端站点在 IPRAN 里的链路汇总（没有同站点对链路时的兜底信息）。 */
function SiteSummary({
  data, title,
}: {
  data: IpRanSiteTraffic | null
  title: string
}) {
  const { t } = useI18n()
  if (!data) {
    return (
      <div className="olibv2-detail-note">
        {title} — {t('olibV2.traffic.siteEmpty')}
      </div>
    )
  }
  const top = [...data.edges]
    .sort((a, b) => Math.max(b.tx ?? -1, b.rx ?? -1) - Math.max(a.tx ?? -1, a.rx ?? -1))
    .slice(0, 4)
  return (
    <div style={{ marginBottom: 8 }}>
      <div className="olibv2-legend-sec" style={{ marginBottom: 2 }}>
        {title}
        <span style={{ fontWeight: 400, marginLeft: 6 }}>
          {t('olibV2.traffic.siteSummary', {
            n: data.edges.length, rx: pct(data.maxRx), tx: pct(data.maxTx),
          })}
        </span>
      </div>
      <div className="olibv2-link-list">
        {top.map((e, i) => {
          const peer = e.sName && data.site && e.sName.includes(data.site) ? e.tName : e.sName
          return (
            <div key={`${peer}-${i}`} className="olibv2-kv">
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                {peer || '—'}
              </span>
              <b className="olibv2-mono">
                RX {pct(e.rx)} · TX {pct(e.tx)}
                {e.gb != null ? ` · ${e.gb}G` : ''}
              </b>
            </div>
          )
        })}
      </div>
    </div>
  )
}

export default function V2LinkDetail({
  detail, traffic, loading, error, linkTypeLabel, onClose,
}: {
  detail: LinkDetail | null
  /** IPRAN 站点对索引（null = 还没加载好） */
  traffic: IpRanIndex | null
  loading: boolean
  error: string | null
  /** 骨干链路类型 → 文案（与图例同一套键，由页面传入，避免这里重复 switch） */
  linkTypeLabel: (type: CoreLinkType) => string
  onClose: () => void
}) {
  const { t } = useI18n()
  const link = detail?.link ?? null
  const pair = detail && traffic && link ? traffic.pair(link.a.index, link.b.index) : null
  const siteA = detail && traffic && link ? traffic.site(link.a.index) : null
  const siteB = detail && traffic && link ? traffic.site(link.b.index) : null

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
    <Drawer
      open={!!detail}
      onClose={onClose}
      placement="right"
      width="min(96vw, 48rem)"
      destroyOnHidden
      title={link ? `${link.a.name} ↔ ${link.b.name}` : t('olibV2.link.title')}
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
              { key: 'src', label: t('olibV2.link.source'), children: t(sourceKey) },
            ]}
          />

          <div>
            <div className="olibv2-legend-sec">{t('olibV2.traffic.title')}</div>

            {loading && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 0' }}>
                <Spin size="small" />
                <span>{t('olibV2.traffic.loading')}</span>
              </div>
            )}

            {error && (
              <Alert
                type="warning"
                showIcon
                message={t('olibV2.traffic.error')}
                description={<span className="olibv2-error-raw">{error}</span>}
              />
            )}

            {!loading && !error && pair && (
              <>
                <div className="olibv2-matchsum">
                  <Tag color="blue">
                    {t('olibV2.traffic.matched', {
                      n: pair.edges.length,
                      by: pair.matchedBy === 'name' ? t('olibV2.traffic.byName') : t('olibV2.traffic.byGeo'),
                    })}
                  </Tag>
                  {pair.down > 0 && <Tag color="red">{t('olibV2.traffic.someDown', { n: pair.down })}</Tag>}
                  {traffic?.sampledAt && (
                    <span className="olibv2-toolbar-info">
                      {t('olibV2.traffic.sampled', { at: traffic.sampledAt })}
                    </span>
                  )}
                </div>

                <Descriptions
                  size="small"
                  bordered
                  column={2}
                  items={[
                    {
                      key: 'state',
                      label: t('olibV2.traffic.state'),
                      children: pair.down > 0
                        ? t('olibV2.traffic.someDown', { n: pair.down })
                        : t('olibV2.traffic.allUp'),
                    },
                    {
                      key: 'cap',
                      label: t('olibV2.traffic.capacity'),
                      children: pair.gb == null ? '—' : `${pair.gb}G`,
                    },
                    { key: 'rx', label: 'RX', children: pct(pair.rx) },
                    { key: 'tx', label: 'TX', children: pct(pair.tx) },
                  ]}
                />

                {pair.best.ports.length > 0 && (
                  <div style={{ marginTop: 8 }}>
                    <Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: '0 0 4px' }}>
                      {t('olibV2.traffic.trendHint', { a: pair.best.sName, b: pair.best.tName })}
                    </Typography.Paragraph>
                    <TopoTrendChart
                      layer="ipran"
                      sName={pair.best.sName}
                      tName={pair.best.tName}
                      ports={pair.best.ports.slice(0, 12)}
                      hours={24}
                    />
                  </div>
                )}
                <div className="olibv2-detail-note">{renderRich(t('olibV2.traffic.note'))}</div>
              </>
            )}

            {!loading && !error && traffic && !pair && (
              <>
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description={t('olibV2.traffic.none')}
                  style={{ margin: '4px 0 10px' }}
                />
                <SiteSummary data={siteA} title={t('olibV2.traffic.siteTitle', { site: link.a.name })} />
                <SiteSummary data={siteB} title={t('olibV2.traffic.siteTitle', { site: link.b.name })} />
                <div className="olibv2-detail-note">
                  {t('olibV2.traffic.coverage', { pairs: traffic.pairCount, edges: traffic.edgeCount })}
                </div>
                <div className="olibv2-detail-note">{t('olibV2.traffic.note')}</div>
              </>
            )}

            {!loading && !error && !traffic && (
              <div className="olibv2-detail-note">{t('olibV2.traffic.loading')}</div>
            )}
          </div>

          <Typography.Paragraph type="secondary" style={{ fontSize: 12, margin: 0 }}>
            {t('olibV2.link.note')}
          </Typography.Paragraph>
        </div>
      )}
    </Drawer>
  )
}
