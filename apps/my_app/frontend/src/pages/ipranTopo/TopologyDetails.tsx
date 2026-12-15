/* 设备 / 链路详情。告警名、发生时间、流量利用率接口没给时显示 N/A，不编造。 */
import { useMemo } from 'react'
import { Empty, Spin, Table, Tabs } from 'antd'

import { WH } from '../../theme'
import { useI18n } from '../../i18n'
import { formatDateTime } from '../../datetime'
import { ExplainIcon } from '../../components/MetricExplain'
import { analyzeNode, type GraphFault } from './faultAnalysis'
import { linkStateOf } from './graphAlgorithms'
import TopoTrendChart from './TopoTrendChart'
import { buildDesignByBoardPair, resolveRowDesignDb } from './designValue'
import type { LayerKey, OpticalMeta, TopoEdge, TopoIndex, TopoNode, Tier, TrafficMeta } from './types'

interface Props {
  nodes: TopoNode[]
  edges: TopoEdge[]
  idx: TopoIndex
  focus: number
  selectedEdge: number
  fault: GraphFault
  /** 当前层 key：趋势接口按层的速率规则（10GE/25GE/100GE）解析端口带宽 */
  layer: LayerKey
  /** 本层端口流量取数结果（点链路时按需取；未取过为 undefined） */
  traffic?: TrafficMeta | null
  /** 正在为本层取端口流量 */
  trafficLoading?: boolean
  /** 本层光功率叠加的取数结果（切到光功率模式时取；未取过为 undefined） */
  optical?: OpticalMeta | null
  onFocus: (i: number) => void
}

function trafficText(v: number | null | undefined, na: string): string {
  return typeof v === 'number' && Number.isFinite(v) ? `${v}%` : na
}

/** dBm / dB 一律保留一位小数；缺值显示 N/A（不拿 0 冒充） */
function dbText(v: number | null | undefined, na: string): string {
  return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(1) : na
}

export default function TopologyDetails({
  nodes, edges, idx, focus, selectedEdge, fault, layer, traffic, trafficLoading, optical, onFocus,
}: Props) {
  const { t } = useI18n()
  const na = t('ipranTopo.detail.na')
  const tierName = (tier: Tier) => {
    switch (tier) {
      case 0: return t('ipranTopo.tier.0')
      case 1: return t('ipranTopo.tier.1')
      case 2: return t('ipranTopo.tier.2')
      default: return t('ipranTopo.tier.3')
    }
  }
  const linkText = (e: TopoEdge) => {
    const s = linkStateOf(e)
    if (s === 'failed') return t('ipranTopo.link.state.failed')
    if (s === 'partial') return t('ipranTopo.link.state.partial')
    return t('ipranTopo.link.state.normal')
  }
  const node = focus >= 0 ? nodes[focus] : null
  const edge = selectedEdge >= 0 ? edges[selectedEdge] : null
  const impact = useMemo(
    () => (node ? analyzeNode(idx, nodes, edges, focus, fault) : null),
    [node, idx, nodes, edges, focus, fault],
  )
  /* DWDM：这条边对应的设计值链路（按 UME 链路名匹配）。折叠边可能对应两条
     并行链路（ODC↔Orange 40/32 dB），所以是数组；站内 self-loop 没有设计值，
     返回空数组、不显示这一块。 */
  const designLinks = useMemo(() => {
    if (layer !== 'dwdm' || !optical?.design || !edge) return []
    const names = new Set((edge.ports || []).map((p) => p.toLowerCase()))
    return (optical.design.links || []).filter((l) => names.has(l.link.toLowerCase()))
  }, [layer, optical, edge])
  /* Link details 表格逐行取设计值：新响应直接用 row.designDb，旧响应/旧缓存
     没有该字段时按后端已判定的方向板卡对回查（见 designValue.ts 注释）。 */
  const designByPair = useMemo(
    () => (layer === 'dwdm' ? buildDesignByBoardPair(optical?.design) : new Map<string, number>()),
    [layer, optical],
  )

  if (!node && !edge) return null

  const ifaceRows = node
    ? (idx.adj[focus] || []).map((a) => ({
      key: `${a.e}-${a.n}`,
      peer: nodes[a.n]?.name ?? '—',
      peerIndex: a.n,
      gb: edges[a.e]?.gb,
      state: edges[a.e] ? linkText(edges[a.e]) : na,
      ports: edges[a.e]?.ports?.[0] || na,
      util: trafficText(edges[a.e]?.rxUtil, na),
    }))
    : []

  const reasonText = (reasons: string[]) => reasons.map((r) => {
    if (r === 'deviceDown') return t('ipranTopo.impact.reasonDown')
    if (r === 'upstreamMost') return t('ipranTopo.impact.reasonUpstream')
    return t('ipranTopo.impact.reasonNoTime')
  }).join(' · ')

  return (
    <>
      {edge && (
        <div style={{ fontSize: 12, color: WH.textMuted, marginBottom: 8, lineHeight: 1.8 }}>
          <div>{nodes[idx.byId[edge.s]]?.name} ↔ {nodes[idx.byId[edge.t]]?.name}</div>
          <div>{linkText(edge)} · {t('ipranTopo.tip.edgeBreakdown', {
            up: Math.max(0, edge.n - edge.down), down: edge.down, total: edge.n,
          })}</div>
          <div>{t('ipranTopo.detail.capacity', { gb: edge.gb == null ? na : `${edge.gb}G` })}</div>
          <div>{t('ipranTopo.detail.util', { rx: trafficText(edge.rxUtil, na), tx: trafficText(edge.txUtil, na) })}</div>
          {/* 端口流量是点链路时按需取的：取到之前显示加载中，取完把本层覆盖数与
              每条物理链路的方向利用率一起摊开。覆盖不足是「算不全」，常驻可见。 */}
          {trafficLoading && !traffic && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <Spin size="small" />
              <span>{t('ipranTopo.detail.trafficLoading')}</span>
            </div>
          )}
          {traffic && (
            <div style={{ color: traffic.matchedEdges ? WH.textDim : WH.warn }}>
              {traffic.matchedEdges
                ? t('ipranTopo.detail.trafficCoverage', {
                  m: traffic.matchedEdges, n: traffic.totalEdges,
                  at: traffic.sampledAt ? formatDateTime(traffic.sampledAt) : na,
                })
                : t('ipranTopo.detail.trafficNone')}
            </div>
          )}
          {traffic && edge.rxUtil == null && edge.txUtil == null && (
            <div style={{ color: WH.warn }}>{t('ipranTopo.detail.trafficEdgeNone')}</div>
          )}
          {/* 趋势：按这条边自己的物理链路名回头查 KPI 历史（近 24 小时）。
              取数口径与上面那行「当前值」完全同源，所以趋势最右一个点与
              `接收/发送利用率` 那一行应当一致；不一致就是时间窗或端口取错。 */}
          <div style={{ marginTop: 8 }}>
            <TopoTrendChart
              layer={layer}
              sName={nodes[idx.byId[edge.s]]?.name || ''}
              tName={nodes[idx.byId[edge.t]]?.name || ''}
              ports={edge.ports}
              hours={24}
            />
          </div>
          {(edge.utilPorts?.length ?? 0) > 0 && (
            <Table
              size="small"
              pagination={false}
              style={{ marginTop: 6 }}
              dataSource={edge.utilPorts!.map((p, i) => ({ key: i, ...p }))}
              columns={[
                {
                  title: t('ipranTopo.col.port'), dataIndex: 'port', ellipsis: true,
                  render: (v: string, r) => <span title={`${r.me} / ${v}`}>{v}</span>,
                },
                {
                  title: t('ipranTopo.col.gb'), dataIndex: 'gb', width: 62,
                  render: (v: number | null) => (v == null ? na : `${v}G`),
                },
                {
                  title: t('ipranTopo.detail.utilSide'), dataIndex: 'side', width: 92,
                  render: (v: string) => (v === 'dst'
                    ? t('ipranTopo.detail.sideDst') : t('ipranTopo.detail.sideSrc')),
                },
                {
                  title: t('ipranTopo.col.rxUtil'), dataIndex: 'rx', width: 92,
                  render: (v: number | null) => trafficText(v, na),
                },
                {
                  title: t('ipranTopo.col.txUtil'), dataIndex: 'tx', width: 92,
                  render: (v: number | null) => trafficText(v, na),
                },
              ]}
            />
          )}
          {/* 光功率是切到「光功率」着色时才取的：日粒度、不是实时值，必须把
              采样时刻标出来；本层没匹配到就明说 N/A，不静默。 */}
          {optical && (
            <div style={{ color: optical.matchedEdges ? WH.textDim : WH.warn }}>
              {optical.matchedEdges
                ? t('ipranTopo.detail.opticalCoverage', {
                  m: optical.matchedEdges, n: optical.totalEdges,
                  at: optical.sampledAt ? formatDateTime(optical.sampledAt) : na,
                })
                : t('ipranTopo.detail.opticalNone')}
            </div>
          )}
          {edge.rxDbm != null && (
            <div style={{ color: WH.textMuted }}>
              {t('ipranTopo.detail.opticalEdge', {
                dbm: dbText(edge.rxDbm, na),
                loss: edge.lossDb == null ? na : dbText(edge.lossDb, na),
              })}
            </div>
          )}
          {optical && edge.rxDbm == null && (
            <div style={{ color: WH.warn }}>{t('ipranTopo.detail.opticalEdgeNone')}</div>
          )}
          {/* DWDM 设计值校验：实测衰耗 > 设计值 = 超设计（详见后端 dwdm_design.py） */}
          {designLinks.length > 0 && (
            <div style={{ marginTop: 6, paddingTop: 6, borderTop: 'var(--wh-card-border)' }}>
              <div style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4 }}>
                {t('ipranTopo.detail.designTitle')}
                <ExplainIcon
                  text={t('ipranTopo.design.rule', { date: optical?.design?.reportDate || na })}
                />
              </div>
              {designLinks.map((l) => (
                <div
                  key={l.link}
                  style={{ color: l.status === 'high' ? WH.danger : l.status === 'noData' ? WH.warn : WH.ok }}
                  title={l.link}
                >
                  {t('ipranTopo.detail.designLine', {
                    design: dbText(l.designDb, na),
                    loss: dbText(l.lossDb, na),
                    delta: l.deltaDb == null ? na : `${l.deltaDb > 0 ? '+' : ''}${l.deltaDb.toFixed(2)}`,
                  })}
                  {' · '}
                  {l.status === 'high'
                    ? t('ipranTopo.design.status.high')
                    : l.status === 'noData'
                      ? t('ipranTopo.design.status.noData')
                      : t('ipranTopo.design.status.normal')}
                </div>
              ))}
            </div>
          )}
          {(edge.opticalPorts?.length ?? 0) > 0 && (
            <Table
              size="small"
              pagination={false}
              style={{ marginTop: 6 }}
              dataSource={edge.opticalPorts!.map((p, i) => ({ key: i, ...p }))}
              columns={[
                {
                  title: t('ipranTopo.col.portPair'), dataIndex: 'port',
                  render: (v: string, r) => (
                    <div title={`${r.me} / ${v}`}>
                      <div style={{ whiteSpace: 'normal', wordBreak: 'break-all' }}>{v}</div>
                      <div style={{ color: WH.textDim, fontSize: 11, whiteSpace: 'normal',
                        wordBreak: 'break-all' }} title={`${r.peerMe} / ${r.peerPort}`}>
                        {r.peerPort}
                      </div>
                      {r.inferred && (
                        <div style={{ color: WH.warn, fontSize: 10 }}>
                          {t('ipranTopo.detail.inferred')}
                        </div>
                      )}
                    </div>
                  ),
                },
                {
                  title: t('ipranTopo.col.outDbm'), dataIndex: 'outDbm', width: 74,
                  render: (v: number | null) => dbText(v, na),
                },
                {
                  title: t('ipranTopo.col.inDbm'), dataIndex: 'inDbm', width: 80,
                  render: (v: number | null) => dbText(v, na),
                },
                {
                  title: t('ipranTopo.col.peerInDbm'), dataIndex: 'peerInDbm', width: 84,
                  render: (v: number | null) => dbText(v, na),
                },
                {
                  title: t('ipranTopo.col.lossDb'), dataIndex: 'lossDb', width: 74,
                  render: (v: number | null) => dbText(v, na),
                },
                {
                  title: (
                    <span>
                      {t('ipranTopo.col.designDb')}
                      <ExplainIcon text={t('ipranTopo.detail.designColExplain', {
                        date: optical?.design?.reportDate || na,
                      })} />
                    </span>
                  ),
                  dataIndex: 'designDb', width: 92,
                  render: (_v: number | null | undefined, r) => dbText(resolveRowDesignDb(r, designByPair), na),
                },
                {
                  title: t('ipranTopo.col.minInDbm'), dataIndex: 'minInDbm', width: 84,
                  render: (v: number | null) => dbText(v, na),
                },
              ]}
            />
          )}
          {/* 全部物理链路名都列出来；之前只显示前 6 条，后面的被隐藏了 */}
          <div style={{ whiteSpace: 'pre-line', color: WH.textDim }}>
            {edge.ports.join('\n') || na}
          </div>
        </div>
      )}
      {node && impact && (
        <Tabs size="small" items={[
          {
            key: 'overview',
            label: t('ipranTopo.detail.overview'),
            children: (
              <div style={{ fontSize: 12, color: WH.textMuted, lineHeight: 1.8 }}>
                <div>{node.name}</div>
                <div>{tierName(node.tier)} · {node.model || na} · IP {node.ip || na}</div>
                <div style={{ color: node.up ? WH.ok : WH.danger }}>
                  {node.up ? t('ipranTopo.tip.up') : t('ipranTopo.tip.down')}
                </div>
                <div>{t('ipranTopo.focus.alarms', {
                  crit: node.crit, major: node.major, minor: node.minor, warn: node.warn,
                })}</div>
                {node.tier === 3 && idx.parent[focus] >= 0 && (
                  <div>{t('ipranTopo.focus.parent', { name: nodes[idx.parent[focus]].name })}</div>
                )}
              </div>
            ),
          },
          {
            key: 'if',
            label: t('ipranTopo.detail.interfaces'),
            children: (
              <Table size="small" pagination={false} scroll={{ y: 240 }} dataSource={ifaceRows} columns={[
                { title: t('ipranTopo.col.peer'), dataIndex: 'peer',
                  render: (v: string, r) => <a onClick={() => onFocus(r.peerIndex)}>{v}</a> },
                { title: t('ipranTopo.col.gb'), dataIndex: 'gb', width: 80,
                  render: (v: number | null) => (v == null ? na : `${v}G`) },
                { title: t('ipranTopo.col.status'), dataIndex: 'state', width: 120 },
                { title: t('ipranTopo.detail.utilCol'), dataIndex: 'util', width: 90 },
                { title: t('ipranTopo.col.ports'), dataIndex: 'ports', ellipsis: true },
              ]} />
            ),
          },
          {
            key: 'alarms',
            label: t('ipranTopo.detail.alarms'),
            children: (
              <div style={{ fontSize: 12, color: WH.textMuted, lineHeight: 1.8 }}>
                <div>{t('ipranTopo.focus.alarms', {
                  crit: node.crit, major: node.major, minor: node.minor, warn: node.warn,
                })}</div>
                <div>{t('ipranTopo.detail.alarmName')}：{na}</div>
                <div>{t('ipranTopo.detail.alarmTime')}：{na}</div>
                <div style={{ color: WH.textDim }}>{t('ipranTopo.detail.alarmHint')}</div>
              </div>
            ),
          },
          {
            key: 'impact',
            label: t('ipranTopo.detail.impact'),
            children: (
              <div style={{ fontSize: 12, color: WH.textMuted, lineHeight: 1.8 }}>
                <div style={{ color: WH.warn }}>{t('ipranTopo.impact.disclaimer')}</div>
                <div>{t('ipranTopo.impact.graph', {
                  n: fault.candidates.length,
                  state: fault.evidence === 'candidate'
                    ? t('ipranTopo.impact.candidate') : t('ipranTopo.impact.insufficient'),
                })}</div>
                {fault.candidates.slice(0, 8).map((c) => (
                  <div key={c.index}>
                    <a onClick={() => onFocus(c.index)}>{nodes[c.index]?.name}</a>
                    <span> · {reasonText(c.reasons)}</span>
                  </div>
                ))}
                <div>{t('ipranTopo.impact.altPaths', {
                  n: impact.alternatePaths == null ? na : String(impact.alternatePaths),
                })}</div>
                <div>{impact.ringIntact ? t('ipranTopo.impact.ringYes') : t('ipranTopo.impact.ringNo')}</div>
                <div>{t('ipranTopo.impact.upstream', {
                  names: impact.upstream.map((i) => nodes[i]?.name).join(', ') || na,
                })}</div>
                <div>{t('ipranTopo.impact.impacted', { n: impact.impacted.length })}</div>
                {impact.impacted.length === 0
                  ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('ipranTopo.impact.none')} />
                  : impact.impacted.slice(0, 12).map((i) => (
                    <div key={i}><a onClick={() => onFocus(i)}>{nodes[i]?.name}</a></div>
                  ))}
              </div>
            ),
          },
        ]} />
      )}
    </>
  )
}
