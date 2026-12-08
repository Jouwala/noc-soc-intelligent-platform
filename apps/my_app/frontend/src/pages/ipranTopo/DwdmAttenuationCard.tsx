/* DWDM 链路光衰的「设计值」摘要卡（2026-12-08）。
 *
 * 位置：拓扑页右栏，统计卡下面、告警榜上面；只在 layer === 'dwdm' 时出现。
 * 数字与「关键服务监控 · DWDM」卡同源：后端 dwdm_design.assess 一份计算，
 * 页面不重算 —— 重算会造出「门户说 8 条、页面说 6 条」这种新问题。
 *
 * 口径（详见后端 dwdm_design.py）：
 *   · 实测衰耗 ≤ 设计值 = 正常，> 设计值 = 超设计；
 *   · 没有实测值 = 无数据（判定不了，不是 0 dB）；
 *   · 「异常」= 超设计 + 无数据 —— 只有实测且在预算内才算确认正常。
 */
import { Button } from 'antd'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import { CardBase } from '../../components/cards'
import { ExplainIcon, ExplainPopover } from '../../components/MetricExplain'
import { formatDateTime } from '../../datetime'
import type { OpticalDesignMeta } from './types'

interface Props {
  design: OpticalDesignMeta
  /** 光功率采样时刻（与设计值报表日期分开写，两者不是同一份数据） */
  sampledAt: string | null
  onOpen: () => void
}

export default function DwdmAttenuationCard({ design, sampledAt, onOpen }: Props) {
  const { t } = useI18n()
  const na = t('ipranTopo.detail.na')
  const at = sampledAt ? formatDateTime(sampledAt) : na
  const reportDate = design.reportDate || na
  const rule = t('ipranTopo.design.rule', { date: reportDate })
  const bad = design.high + design.noData
  return (
    <CardBase
      size="small"
      style={{ flexShrink: 0 }}
      bodyStyle={{ padding: '8px 12px 10px' }}
      title={<span style={{ whiteSpace: 'normal' }}>{t('ipranTopo.design.title')}</span>}
      extra={<ExplainIcon text={rule} placement="bottomRight" />}
    >
      {design.error ? (
        <div style={{ color: WH.warn, fontSize: 12, lineHeight: 1.5 }}>
          {t('ipranTopo.design.error', { msg: design.error })}
        </div>
      ) : (
        <>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 6, flexWrap: 'wrap' }}>
            <ExplainPopover text={rule}>
              <b style={{
                fontSize: 26, lineHeight: 1, fontVariantNumeric: 'tabular-nums',
                color: bad ? WH.danger : WH.ok,
              }}>{design.total}</b>
            </ExplainPopover>
            <span style={{ fontSize: 12, color: WH.textMuted }}>{t('ipranTopo.design.unit')}</span>
            <span style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 6 }}>
              <span style={{ fontSize: 12, color: bad ? WH.danger : WH.ok }}>
                {bad
                  ? t('ipranTopo.design.abnormal', { n: bad })
                  : t('ipranTopo.design.allOk')}
              </span>
              <Button size="small" type="link" style={{ padding: 0, height: 'auto' }} onClick={onOpen}>
                {t('ipranTopo.design.open')}
              </Button>
            </span>
          </div>
          <div style={{ fontSize: 11, color: WH.textDim, marginTop: 4, lineHeight: 1.5 }}>
            {t('ipranTopo.design.breakdown', {
              high: design.high, normal: design.normal, noData: design.noData,
            })}
          </div>
          <div style={{ fontSize: 11, color: WH.textDim, lineHeight: 1.5 }}>
            {t('ipranTopo.design.sampled', { at, date: reportDate })}
          </div>
        </>
      )}
    </CardBase>
  )
}
