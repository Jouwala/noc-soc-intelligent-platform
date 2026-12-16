/* DWDM 链路光衰明细（设计值判定）—— 表格本体，2026-12-09 从下钻抽屉里拆出。
 *
 * 两个落点共用同一份：
 *   · `DwdmAttenuationDrawer`（?page=ipranTopo&layer=dwdm&drill=attenuation 的抽屉）；
 *   · `DwdmPage`（?page=dwdm，门户「关键服务监控 · DWDM」卡的落点）——那里表格常驻，
 *     不需要再点一次抽屉。
 * 拆开是为了让两个落点的数字、列、口径说明只有一份，不出现「抽屉说 8 条、专页说 6 条」。
 *
 * 一张总表 + 每行展开方向明细：
 *   · 总表 = 设计値配置里的 14 条跨站链路（不是拓扑折叠后的 23 条边；
 *     站内 self-loop 没有设计值，没法判定，不混进来）；
 *   · 展开 = 这条链路的各个方向（板卡对 / 站点对兜底、是否推断）。
 *
 * 口径全部取接口字段，前端只排版（判定规则见后端 dwdm_design.py）。
 */
import { Spin, Table } from 'antd'
import type { ColumnsType } from 'antd/es/table'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import CalcChainNote from '../../components/CalcChainNote'
import { ExplainIcon, ExplainPopover } from '../../components/MetricExplain'
import { formatDateTime } from '../../datetime'
import type { OpticalDesignDirection, OpticalDesignLink, OpticalDesignMeta } from './types'

interface Props {
  design?: OpticalDesignMeta | null
  /** 设计值校验要等 `?optical=1` 的响应落地：先转圈，不要先报错 */
  loading?: boolean
  sampledAt: string | null
  /** 窄栏紧凑模式（2026-12-09）：`?page=dwdm` 右栏约占 1/3 页宽（窄屏上下堆叠），
   *  完整列宽会把「Status」挤出可视区。紧凑模式下收窄四个定宽列，
   *  并把每行第二行的方向名放进展开行（展开后本来就有 src → dst），
   *  五列在窄栏里都能看见，不靠横向滚动。抽屉里仍用完整列宽。
   *  表头单行见 index.css 的 `.wh-dwdm-atten-compact`：窄栏用 12px 表头
   *  （1200~1359px 再降一档到 11px）和精简的「实测」文案，并给
   *  Design/Delta 留足宽度，避免折成两行。 */
  compact?: boolean
}

function dbText(v: number | null | undefined, na: string, digits = 1): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : na
}

function signedText(v: number | null | undefined, na: string): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return na
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}`
}

/** 状态胶囊：颜色跟主题令牌走，不用 antd Tag 的固定色值。 */
function statusChip(status: string, label: string) {
  const color = status === 'high' ? WH.danger : status === 'noData' ? WH.warn : WH.ok
  return (
    <span style={{
      display: 'inline-block', padding: '0 6px', borderRadius: 9, fontSize: 11,
      lineHeight: '18px', color, border: `1px solid ${color}`, whiteSpace: 'nowrap',
    }}>{label}</span>
  )
}

export default function DwdmAttenuationTable({
  design, loading, sampledAt, compact,
}: Props) {
  const { t } = useI18n()
  const na = t('ipranTopo.detail.na')
  const at = sampledAt ? formatDateTime(sampledAt) : na
  const links = design?.links || []
  /* 紧凑模式下的列宽（2026-12-16）：表头不折行后，Design/Delta 需各留
   * 几像素给「Design dB / Delta dB + ⓘ」；展开列从 antd 默认 48 收到 32，
   * 省下的宽度仍留给 Link（站点对），不挤压表格内容。 */
  const w = compact
    ? { design: 78, loss: 74, delta: 70, status: 86 }
    : { design: 108, loss: 112, delta: 100, status: 96 }

  const statusText = (s: string) => (s === 'high'
    ? t('ipranTopo.design.status.high')
    : s === 'noData' ? t('ipranTopo.design.status.noData') : t('ipranTopo.design.status.normal'))
  /* 窄栏里「Measured loss dB」在 12px 表头中仍放不下（Design/Delta 放得下）；
   * 紧凑表头只说 Loss dB，完整口径仍由旁边的 ⓘ 解释，抽屉继续用完整列名。 */
  const lossTitle = compact
    ? t('ipranTopo.design.col.lossCompact')
    : t('ipranTopo.design.col.loss')

  const dirColumns: ColumnsType<OpticalDesignDirection> = [
    {
      title: t('ipranTopo.design.col.dir'), dataIndex: 'src',
      render: (_v, r) => (
        <div style={{ whiteSpace: 'normal', wordBreak: 'break-all' }}>
          <div>{r.src}</div>
          <div style={{ color: WH.textDim }}>→ {r.dst}</div>
          <div style={{ color: WH.textDim, fontSize: 11 }}>
            {r.match === 'span' ? t('ipranTopo.design.matchSpan') : t('ipranTopo.design.matchExact')}
            {r.inferred ? ` · ${t('ipranTopo.design.inferred')}` : ''}
          </div>
        </div>
      ),
    },
    {
      title: t('ipranTopo.design.col.loss'), dataIndex: 'lossDb', width: 96,
      render: (v: number) => dbText(v, na, 2),
    },
    {
      title: t('ipranTopo.design.col.delta'), dataIndex: 'deltaDb', width: 96,
      render: (v: number) => (
        <span style={{ color: v > 0 ? WH.danger : WH.ok }}>{signedText(v, na)}</span>
      ),
    },
    {
      title: t('ipranTopo.design.col.status'), dataIndex: 'status', width: 92,
      render: (v: string) => statusChip(v, statusText(v)),
    },
  ]

  const columns: ColumnsType<OpticalDesignLink> = [
    {
      title: t('ipranTopo.design.col.link'), dataIndex: 'link',
      render: (_v, r) => (
        <div style={{ whiteSpace: 'normal' }}>
          <div style={{ fontWeight: 600 }}>{r.a} ↔ {r.b}</div>
          {/* 窄栏紧凑模式省掉这一行：展开行里本来就有每个方向的 src → dst */}
          {!compact && (
            <div style={{ color: WH.textDim, fontSize: 11, wordBreak: 'break-all' }}>
              {r.directions[0] ? `${r.directions[0].src} → ${r.directions[0].dst}` : r.link}
            </div>
          )}
        </div>
      ),
    },
    {
      title: (
        <span>{t('ipranTopo.design.col.design')}
          <ExplainIcon text={t('ipranTopo.design.explainDesign', {
            date: design?.reportDate || na,
          })} />
        </span>
      ),
      dataIndex: 'designDb', width: w.design,
      render: (v: number) => dbText(v, na, 1),
    },
    {
      title: (
        <span>{lossTitle}
          <ExplainIcon text={t('ipranTopo.design.explainLoss')} />
        </span>
      ),
      dataIndex: 'lossDb', width: w.loss,
      render: (v: number | null, r) => (
        <ExplainPopover text={t('ipranTopo.design.explainLossRow', {
          a: r.a, b: r.b, design: dbText(r.designDb, na, 1), loss: dbText(v, na, 2),
        })}>
          <span>{dbText(v, na, 2)}</span>
        </ExplainPopover>
      ),
    },
    {
      title: (
        <span>{t('ipranTopo.design.col.delta')}
          <ExplainIcon text={t('ipranTopo.design.explainDelta')} />
        </span>
      ),
      dataIndex: 'deltaDb', width: w.delta,
      render: (v: number | null) => (
        <span style={{ color: typeof v === 'number' && v > 0 ? WH.danger : WH.ok }}>
          {signedText(v, na)}
        </span>
      ),
    },
    {
      title: t('ipranTopo.design.col.status'), dataIndex: 'status', width: w.status,
      render: (v: string) => statusChip(v, statusText(v)),
    },
  ]

  if (loading && !design) {
    return <div style={{ padding: 24, textAlign: 'center' }}><Spin /></div>
  }
  if (!design || design.error) {
    return (
      <div style={{ color: WH.warn, fontSize: 12, lineHeight: 1.6 }}>
        {t('ipranTopo.design.error', {
          msg: design?.error || t('ipranTopo.design.noDataReason'),
        })}
      </div>
    )
  }

  return (
    <>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
        <b style={{ fontSize: 22, fontVariantNumeric: 'tabular-nums' }}>{design.total}</b>
        <span style={{ color: WH.textMuted }}>{t('ipranTopo.design.unit')}</span>
        <span style={{ marginLeft: 8, fontSize: 12, color: design.abnormal ? WH.danger : WH.ok }}>
          {design.abnormal
            ? t('ipranTopo.design.abnormal', { n: design.abnormal })
            : t('ipranTopo.design.allOk')}
        </span>
        <span style={{ fontSize: 12, color: WH.textDim }}>
          {t('ipranTopo.design.breakdown', {
            high: design.high, normal: design.normal, noData: design.noData,
          })}
        </span>
      </div>
      <div style={{ fontSize: 12, color: WH.textDim, margin: '4px 0 8px' }}>
        {t('ipranTopo.design.sampled', { at, date: design.reportDate || na })}
      </div>
      <CalcChainNote
        title={t('ipranTopo.design.calcTitle')}
        sections={[{
          title: t('ipranTopo.design.calcHead'),
          lines: [
            t('ipranTopo.design.rule', { date: design.reportDate || na }),
            t('ipranTopo.design.calcScope', { n: design.total }),
            t('ipranTopo.design.calcMatch'),
          ],
        }]}
        style={{ marginBottom: 8 }}
      />
      <Table<OpticalDesignLink>
        size="small"
        rowKey="link"
        pagination={false}
        dataSource={links}
        columns={columns}
        className={compact ? 'wh-dwdm-atten-compact' : undefined}
        expandable={{
          columnWidth: compact ? 32 : undefined,
          expandedRowRender: (r) => (
            <Table<OpticalDesignDirection>
              size="small"
              rowKey={(d) => `${d.src}>${d.dst}`}
              pagination={false}
              dataSource={r.directions}
              columns={dirColumns}
            />
          ),
          rowExpandable: (r) => r.directions.length > 0,
        }}
      />
    </>
  )
}
