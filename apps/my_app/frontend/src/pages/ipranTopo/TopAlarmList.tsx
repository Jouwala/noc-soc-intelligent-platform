/* 紧急告警最多的网元（Top 10）。
 *
 * 从 IpranTopo 的右栏抽出来，供两个页面共用：
 *   · ?page=ipranTopo —— 四层完整页，右栏统计卡下面
 *   · ?page=ipcore    —— 门户「关键服务监控 · IPCORE」落地页，只留地图 + 统计卡 + 本榜
 * 口径不在这里重算：候选 = 层内（tier>0）且 critical/major > 0 的网元，按
 * critical 降序、major 次之，取前 10。与统计卡、画布角标同一份 nodes 数组。
 * 点网元名由页面决定聚焦到画布；本组件不持有选中态。 */
import { useMemo } from 'react'
import { Empty } from 'antd'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import { CardBase } from '../../components/cards'
import { ExplainIcon, ExplainPopover } from '../../components/MetricExplain'
import type { TopoIndex, TopoNode, Tier } from './types'

interface Props {
  nodes: TopoNode[]
  idx: TopoIndex
  onFocus: (i: number) => void
}

export default function TopAlarmList({ nodes, idx, onFocus }: Props) {
  const { t } = useI18n()

  const tierName = (tier: Tier) => {
    switch (tier) {
      case 0: return t('ipranTopo.tier.0')
      case 1: return t('ipranTopo.tier.1')
      case 2: return t('ipranTopo.tier.2')
      default: return t('ipranTopo.tier.3')
    }
  }

  const topRows = useMemo(
    () => nodes
      .filter((v) => v.tier > 0 && (v.crit > 0 || v.major > 0))
      .sort((a, b) => b.crit - a.crit || b.major - a.major)
      .slice(0, 10),
    [nodes],
  )

  return (
    <CardBase
      style={{
        flex: '1 1 0%', minHeight: 0,
        display: 'flex', flexDirection: 'column', overflow: 'hidden',
      }}
      bodyStyle={{ flex: '1 1 0%', minHeight: 0, height: 'auto', overflow: 'auto' }}
      title={
        <span style={{ whiteSpace: 'normal', lineHeight: 1.35 }}>{t('ipranTopo.alarmTitle')}</span>
      }>
      {topRows.length
        ? (
          <>
            <div style={{ fontSize: 12, color: WH.textDim, marginBottom: 6 }}>
              {t('ipranTopo.alarmHint')}
            </div>
            <div style={{
              display: 'flex', alignItems: 'center', gap: 8,
              fontSize: 12, color: WH.textDim, padding: '0 4px 4px',
            }}>
              <span style={{ flex: 1, minWidth: 0 }}>{t('ipranTopo.col.name')}</span>
              <span>{t('ipranTopo.col.crit')} <ExplainIcon text={t('ipranTopo.critExplain')} /></span>
            </div>
            {topRows.map((r) => {
              const sub = `${tierName(r.tier)} · ${r.site || '—'} · ${t('ipranTopo.col.major')} ${r.major} · ${t('ipranTopo.col.minor')} ${r.minor} · ${t('ipranTopo.col.warn')} ${r.warn}`
              return (
                <div key={r.id} style={{
                  display: 'flex', alignItems: 'center', gap: 8,
                  height: '3rem', padding: '0 4px', overflow: 'hidden',
                  borderTop: 'var(--wh-card-border)',
                }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <a
                      title={r.name}
                      onClick={() => onFocus(idx.byId[r.id])}
                      style={{
                        display: 'block', fontWeight: 600, fontSize: 12, lineHeight: '1.1rem',
                        whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                      }}
                    >{r.name}</a>
                    <div title={sub} style={{
                      color: WH.textDim, fontSize: 11, lineHeight: '1rem',
                      whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                    }}>{sub}</div>
                  </div>
                  <ExplainPopover text={t('ipranTopo.critTip', {
                    name: r.name, crit: r.crit, major: r.major, minor: r.minor, warn: r.warn,
                  })}>
                    <b style={{
                      fontVariantNumeric: 'tabular-nums', fontSize: 16, lineHeight: 1,
                      color: r.crit > 0 ? WH.sev.Critical : WH.textMuted,
                    }}>{r.crit}</b>
                  </ExplainPopover>
                </div>
              )
            })}
          </>
        )
        : <Empty description={t('ipranTopo.alarmEmpty')} />}
    </CardBase>
  )
}
