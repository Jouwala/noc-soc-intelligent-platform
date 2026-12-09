/* DWDM 链路光衰明细（下钻抽屉，2026-12-08）。
 *
 * 从右栏「DWDM 链路光衰」卡进入，也可以在门户 DWDM 卡深链打开
 * （`?page=ipranTopo&layer=dwdm&layout=nms&drill=attenuation`）。
 *
 * 一张总表 + 每行展开方向明细：
 *   · 总表 = 设计值配置里的 14 条跨站链路（不是拓扑折叠后的 23 条边；
 *     站内 self-loop 没有设计值，没法判定，不混进来）；
 *   · 展开 = 这条链路的各个方向（板卡对 / 站点对兜底、是否推断）。
 *
 * 口径全部取接口字段，前端只排版（判定规则见后端 dwdm_design.py）。
 */
import { Drawer, Spin, Table } from 'antd'
import type { ColumnsType } from 'antd/es/table'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import CalcChainNote from '../../components/CalcChainNote'
import { ExplainIcon, ExplainPopover } from '../../components/MetricExplain'
import { formatDateTime } from '../../datetime'
import type { OpticalDesignDirection, OpticalDesignLink, OpticalDesignMeta } from './types'

interface Props {
  open: boolean
  onClose: () => void
  design?: OpticalDesignMeta | null
  /** 光功率还没取回来（设计值校验要等 ?optical=1 的响应）：先转圈，不要先报错 */
  loading?: boolean
  sampledAt: string | null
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

export default function DwdmAttenuationDrawer({ open, onClose, design, loading, sampledAt }: Props) {
  const { t } = useI18n()
  const na = t('ipranTopo.detail.na')
  const at = sampledAt ? formatDateTime(sampledAt) : na
  const links = design?.links || []

  const statusText = (s: string) => (s === 'high'
    ? t('ipranTopo.design.status.high')
    : s === 'noData' ? t('ipranTopo.design.status.noData') : t('ipranTopo.design.status.normal'))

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
          <div style={{ color: WH.textDim, fontSize: 11, wordBreak: 'break-all' }}>
            {r.directions[0] ? `${r.directions[0].src} → ${r.directions[0].dst}` : r.link}
          </div>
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
      dataIndex: 'designDb', width: 108,
      render: (v: number) => dbText(v, na, 1),
    },
    {
      title: (
        <span>{t('ipranTopo.design.col.loss')}
          <ExplainIcon text={t('ipranTopo.design.explainLoss')} />
        </span>
      ),
      dataIndex: 'lossDb', width: 112,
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
      dataIndex: 'deltaDb', width: 100,
      render: (v: number | null) => (
        <span style={{ color: typeof v === 'number' && v > 0 ? WH.danger : WH.ok }}>
          {signedText(v, na)}
        </span>
      ),
    },
    {
      title: t('ipranTopo.design.col.status'), dataIndex: 'status', width: 96,
      render: (v: string) => statusChip(v, statusText(v)),
    },
  ]

  return (
    <Drawer
      placement="right"
      width="min(96vw, 72rem)"
      open={open}
      onClose={onClose}
      destroyOnClose
      title={t('ipranTopo.design.drawerTitle')}
    >
      {loading && !design ? (
        <div style={{ padding: 24, textAlign: 'center' }}><Spin /></div>
      ) : !design || design.error ? (
        <div style={{ color: WH.warn, fontSize: 12, lineHeight: 1.6 }}>
          {t('ipranTopo.design.error', {
            msg: design?.error || t('ipranTopo.design.noDataReason'),
          })}
        </div>
      ) : (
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
            expandable={{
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
      )}
    </Drawer>
  )
}
