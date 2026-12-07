/* RAN 资产台账 —— 「资产台账明细（按设备）」。
 *
 * 站点名右侧是站点 ID（nbiId）。BP 只收细型号名含 BP 的板卡，其余板卡在 BBU Other。
 * 汇总列里的「板卡型号 / 射频型号 / 天馈型号」三列各按 vendorunittypename 拆成子列
 * （Board models ▸ VBPe3p | VSWd1…），单元格只放该型号台数，不并入「其他」。
 *
 * 宽表：横向滚动，首列站点钉住，表体限高让列头跟着滚。
 * 型号名用单行省略，完整名字留在 DOM 里（悬停气泡再报这一列的台数）。
 */
import { useEffect, useMemo, useRef } from 'react'
import { Button, Empty, Table, Tooltip, Typography } from 'antd'
import type { ColumnsType } from 'antd/es/table'
import { DownloadOutlined } from '@ant-design/icons'

import { CardBase } from '../../components/cards'
import { ExplainIcon, ExplainPopover } from '../../components/MetricExplain'
import { WH, useTheme } from '../../theme'
import { buildSummaryColumns, type T } from './ranInventoryColumns'
import { exportDevice } from './ranInventoryExport'
import {
  buildDeviceGroups, buildDeviceIndex, deviceCount, deviceSummaryCount, deviceSummaryText,
  type DeviceGroup, type DeviceNamePick,
} from './ranInventoryDevices'
import { int, type DeviceCat, type DeviceDef, type ModelDef, type NeRow } from './ranInventoryTypes'
import type { ModelMaps } from './ranInventoryModels'

const { Text } = Typography

const COL_W = 84

/** 三组子列的父标题：板卡型号 / 射频型号 / 天馈型号 */
const MODEL_TITLE: Record<DeviceCat, string> = {
  pack: 'ranInv.col.modelPack',
  RRU: 'ranInv.col.modelRru',
  antenna: 'ranInv.col.modelAnt',
}

const nameStyle = {
  display: 'inline-block',
  maxWidth: COL_W - 12,
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  verticalAlign: 'bottom',
  fontFamily: 'monospace',
  fontSize: 11,
} as const

/** BP / RRU 摘要列：单行省略，完整串放 Tooltip */
const statStyle = {
  display: 'block',
  maxWidth: 218,
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
  fontFamily: 'monospace',
  fontSize: 11,
} as const

/** 把主题色转成半透明底色：表头用深一点的带色底，三组一眼分开 */
function tint(hex: string, alpha: number): string {
  const h = (hex || '').replace('#', '')
  if (h.length !== 6) return hex
  const n = parseInt(h, 16)
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`
}

/** 每个细型号一列，挂在「板卡型号 / 射频型号 / 天馈型号」父标题下面。 */
function modelColumns(p: {
  t: T
  maps: Map<string, Map<number, number>>
  groups: DeviceGroup[]
  colors: Record<DeviceCat, string>
}): ColumnsType<NeRow> {
  const { t, maps, groups, colors } = p
  return groups.map(g => {
    const accent = colors[g.cat] || colors.pack
    return {
      title: (
        <span>
          <Text strong style={{ fontSize: 12, color: accent }}>{t(MODEL_TITLE[g.cat])}</Text>
          <Text style={{ fontSize: 11, marginLeft: 6, color: accent, opacity: 0.8 }}>{int(g.total)}</Text>
        </span>
      ),
      key: `dev-${g.cat}`,
      // 组头：带色底 + 同色下边框；子列：更浅的同色底，整组贯穿同一颜色
      onHeaderCell: () => ({ style: { background: tint(accent, 0.16), borderBottom: `2px solid ${accent}` } }),
      children: g.cols.map(col => ({
        title: (
          <Tooltip title={t('ranInv.tip.deviceCol', { name: col.name, n: col.n })}>
            <span style={{ ...nameStyle, color: accent }}>{col.name}</span>
          </Tooltip>
        ),
        key: `dev-${col.idx}`,
        width: COL_W,
        align: 'right' as const,
        onHeaderCell: () => ({ style: { background: tint(accent, 0.08) } }),
        sorter: (a: NeRow, b: NeRow) =>
          deviceCount(maps.get(a.id), col.idx) - deviceCount(maps.get(b.id), col.idx),
        render: (_: unknown, r: NeRow) => {
          const v = deviceCount(maps.get(r.id), col.idx)
          return (
            <ExplainPopover text={t('ranInv.tip.device', { name: col.name, n: v })}>
              <span>{v ? <Text>{int(v)}</Text> : <Text type="secondary">·</Text>}</span>
            </ExplainPopover>
          )
        },
      })),
    }
  })
}

export default function RanInventoryDeviceTable(p: {
  t: T
  rows: NeRow[]
  modelIndex: Map<string, ModelMaps>
  modelDefs: Record<string, ModelDef[]>
  /** 缺这字段（旧接口）时不要说成「没有设备」 */
  deviceDefs?: DeviceDef[]
  loading: boolean
  generatedAt: string
  onOpen: (ne: NeRow, at?: { x: number; y: number }) => void
}) {
  const { t, rows, modelIndex, modelDefs, deviceDefs, loading, generatedAt, onOpen } = p
  const { palette } = useTheme()
  const catColors = useMemo(
    () => ({ pack: palette.teal, RRU: palette.blue, antenna: palette.indigo }),
    [palette],
  )
  const deviceReady = Array.isArray(deviceDefs)
  const regionRef = useRef<HTMLDivElement>(null)

  const deviceIndex = useMemo(() => buildDeviceIndex(rows), [rows])
  const groups = useMemo(
    () => buildDeviceGroups(rows, deviceIndex, deviceDefs || []),
    [rows, deviceIndex, deviceDefs],
  )
  // BP 只收细型号名含 BP 的板卡；其余板卡进 BBU Other；RRU 仍是射频。
  // 例：1*VBPe1p+1*VBPe3p ｜ 1*VSWd1+1*VFC1+1*VPDc1
  const statColumns = useMemo(() => {
    const make = (
      key: string, titleKey: string, explainKey: string, color: string,
      cat: DeviceCat, pick: DeviceNamePick,
    ) => ({
      title: <>{t(titleKey)}<ExplainIcon text={t(explainKey)} /></>,
      key,
      width: 240,
      sorter: (a: NeRow, b: NeRow) =>
        deviceSummaryCount(deviceIndex.get(a.id), deviceDefs || [], cat, pick)
        - deviceSummaryCount(deviceIndex.get(b.id), deviceDefs || [], cat, pick),
      render: (_: unknown, r: NeRow) => {
        const text = deviceSummaryText(deviceIndex.get(r.id), deviceDefs || [], cat, pick)
        return text
          ? <Tooltip title={text}><Text style={{ ...statStyle, color }}>{text}</Text></Tooltip>
          : <Text type="secondary">—</Text>
      },
    })
    return [
      make('bpStat', 'ranInv.col.bpStat', 'ranInv.explain.bpStat', catColors.pack, 'pack', 'bp'),
      make('bbuOther', 'ranInv.col.bbuOther', 'ranInv.explain.bbuOther', WH.warn, 'pack', 'other'),
      make('rruStat', 'ranInv.col.rruStat', 'ranInv.explain.rruStat', catColors.RRU, 'RRU', 'all'),
    ]
  }, [t, deviceIndex, deviceDefs, catColors])

  const columns = useMemo(() => {
    const base = buildSummaryColumns({ t, maps: modelIndex, defs: modelDefs, siteId: true })
    // 旧接口 / 当前筛选里没有设备：保持原来的三列型号文本，别把表拆空
    if (!deviceReady || !groups.length) return base
    const head = base.slice(0, base.findIndex((c: any) => c.key === 'modelPack'))
    const tail = base.slice(base.findIndex((c: any) => c.key === 'modelAnt') + 1)
    return [
      ...head,
      ...statColumns,
      ...modelColumns({ t, maps: deviceIndex, groups, colors: catColors }),
      ...tail,
    ]
  }, [t, modelIndex, modelDefs, deviceReady, statColumns, deviceIndex, groups, catColors])

  const groupCols = groups.reduce((s, g) => s + g.cols.length, 0)
  // 站点→机龄的固定列合计 2550（站点 190 / 站点 ID 108 / Site Type 96 /
  // 2G 116 / 3G 132 / 4G 190 / 5G 120 / … / 机龄 84）+ BP/BBU Other/RRU 三列摘要 720
  const scrollX = groups.length ? 2550 + 720 + groupCols * COL_W : 3270

  useEffect(() => {
    const root = regionRef.current
    if (!root) return
    const scroller = root.querySelector<HTMLElement>('.ant-table-body, .ant-table-content')
    if (!scroller) return
    scroller.tabIndex = 0
    scroller.setAttribute('role', 'region')
    scroller.setAttribute('aria-labelledby', 'ran-inv-device-caption')
  }, [columns, rows, loading])

  return (
    <CardBase
      title={(
        <span id="ran-inv-device-caption">
          {t('ranInv.table.byDevice')}
          <ExplainIcon text={t('ranInv.explain.device')} />
        </span>
      )}
      extra={(
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {!deviceReady
              ? t('ranInv.device.pending')
              : groupCols
                ? t('ranInv.device.note', { n: groupCols })
                : t('ranInv.device.emptyCols')}
          </Text>
          <Button
            size="small"
            icon={<DownloadOutlined />}
            disabled={!rows.length}
            onClick={() => void exportDevice({
              t, rows, groups, deviceIndex, deviceDefs: deviceDefs || [], generatedAt,
            })}
          >
            {t('common.exportExcel')}
          </Button>
        </span>
      )}
    >
      <div ref={regionRef}>
        <Table<NeRow>
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={rows}
          loading={loading}
          scroll={{ x: scrollX, y: 560 }}
          pagination={{ pageSize: 20, showSizeChanger: true, showTotal: (n) => t('ranInv.total', { n }) }}
          onRow={(r) => ({
            onClick: (e) => onOpen(r, { x: e.clientX, y: e.clientY }),
            style: { cursor: 'pointer' },
          })}
          locale={{ emptyText: <Empty description={loading ? t('ranInv.loading') : t('ranInv.empty')} /> }}
        />
      </div>
    </CardBase>
  )
}
