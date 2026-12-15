/* ============================================================================
 * IP Core 链路利用率（?page=ipcore）
 * ============================================================================
 * 门户「关键服务监控 / Key Services Monitoring · IPCORE」卡片的落地面。
 * 用户要的只有三块，所以这里刻意不做成第二个 ipranTopo：
 *
 *   ① 地图：固定 IP CORE 层 + UME 网管布局（NMS）+ 按流量负载着色；
 *   ② 统计卡片：与 ipranTopo 同一组六张（网元 / 链路 / 失联 / 紧急告警 / …）；
 *   ③ 紧急告警最多的网元（Top 10）。
 *
 * 层 / 布局 / 着色的切换、Weathermap、地理视图、导出、口径面板全部留在完整页
 * `?page=ipranTopo`。数据接口、布局算法、画布、统计卡与告警榜都复用 ipranTopo
 * 的组件，不另建第二套口径。
 *
 * 地图默认档（IP CORE → NMS → By traffic load）是硬编码的：首屏就以
 * `traffic=1` 取数（多读端口性能表），不存在「先按在线状态画一次再切流量」
 * 的闪跳。流量没覆盖到的链路仍画灰虚线 + N/A，底部常驻说明覆盖了多少条。
 * ========================================================================== */
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent as ReactMouseEvent } from 'react'
import { Alert, Button, Drawer, Empty, Space, Spin } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'

import { useI18n } from '../i18n'
import { WH } from '../theme'
import { CardBase } from '../components/cards'
import { ExplainIcon } from '../components/MetricExplain'
import { formatDateTime } from '../datetime'
import { getIpranTopoGraph } from '../api'
import NmsTopoCanvas from './ipranTopo/NmsTopoCanvas'
import TopologyDetails from './ipranTopo/TopologyDetails'
import TopologyLegend from './ipranTopo/TopologyLegend'
import TopologyMetrics from './ipranTopo/TopologyMetrics'
import TopAlarmList from './ipranTopo/TopAlarmList'
import TopoDrillModal, { type DrillKind } from './ipranTopo/TopoDrillModal'
import { buildIndex } from './ipranTopo/layouts'
import { cachedLayout } from './ipranTopo/layoutCache'
import { analyzeGraph } from './ipranTopo/faultAnalysis'
import { explainKeys } from './ipranTopo/layerDefs'
import type { LayerKey, TopoResp } from './ipranTopo/types'

/** 本页固定层：IP CORE。其它层请去完整页 ?page=ipranTopo。 */
const LAYER: LayerKey = 'ipcore'

type ViewCmd = { seq: number; kind: 'in' | 'out' | 'fit' }

export default function IpCore() {
  const { t } = useI18n()

  const [resp, setResp] = useState<TopoResp | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [focus, setFocus] = useState(-1)
  const [selectedEdge, setSelectedEdge] = useState(-1)
  const [viewCmd, setViewCmd] = useState<ViewCmd | null>(null)
  const [drill, setDrill] = useState<{ kind: DrillKind; anchor: { x: number; y: number } } | null>(null)
  const reqSeq = useRef(0)

  /* 取数：首屏就带 traffic=1（地图默认按流量负载）。
     silent 供顶栏「自动刷新」的原地刷新：不清 loading、失败保留上一帧。 */
  const load = useCallback(async (opts?: { silent?: boolean; force?: boolean }) => {
    const seq = ++reqSeq.current
    const silent = !!opts?.silent
    if (!silent) { setLoading(true); setError('') }
    try {
      const r = await getIpranTopoGraph(LAYER, opts?.force ? 1 : 0, 1, 0)
      if (seq !== reqSeq.current) return
      setResp(r.data as TopoResp)
      if (!silent) setError('')
    } catch (e: any) {
      if (seq !== reqSeq.current) return
      setError(e?.message || String(e))
    } finally {
      if (seq === reqSeq.current && !silent) setLoading(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  /* 原地刷新：与 ipranTopo 同一协议。页面已登记 AR_INPLACE_REFRESH_PAGES，
     到点只重拉数据，画布不重建、聚焦与抽屉不丢。 */
  useEffect(() => {
    const onInplaceRefresh = () => { void load({ silent: true }) }
    document.addEventListener('myapp-refresh', onInplaceRefresh)
    return () => document.removeEventListener('myapp-refresh', onInplaceRefresh)
  }, [load])

  const nodes = useMemo(() => resp?.nodes ?? [], [resp])
  const edges = useMemo(() => resp?.edges ?? [], [resp])
  const idx = useMemo(() => buildIndex(nodes, edges), [nodes, edges])
  /* 固定网管布局。该层 UME 没存布局时 layoutNms 自己退回力导向，不会白屏。 */
  const layout = useMemo(() => cachedLayout('nms', nodes, idx, edges), [nodes, idx, edges])
  const meta = resp?.meta
  const focusSafe = focus >= 0 && focus < nodes.length ? focus : -1
  const fault = useMemo(() => analyzeGraph(idx, nodes, edges), [idx, nodes, edges])

  const ne = meta?.ne ?? 0
  const ext = meta?.ext ?? 0
  const rawLinks = meta?.rawLinks ?? 0
  const folded = meta?.foldedLinks ?? 0
  const critNe = meta?.critNe ?? 0
  const critPct = ne ? Math.round((critNe * 100) / ne) : 0
  const downNe = useMemo(() => nodes.filter((v) => v.tier > 0 && !v.up).length, [nodes])
  const inLayer = useMemo(() => nodes.filter((v) => v.tier > 0).length, [nodes])

  const bumpView = (kind: ViewCmd['kind']) => setViewCmd((prev) => ({ seq: (prev?.seq ?? 0) + 1, kind }))
  const openDrill = (kind: DrillKind) => (e: ReactMouseEvent<HTMLDivElement>) =>
    setDrill({ kind, anchor: { x: e.clientX, y: e.clientY } })

  /* 流量覆盖是「这次算不全」而不是「怎么算」，必须常驻可见。
     与 ipranTopo 页底同一条口径文案（ipranTopo.warn.trafficPartial）。 */
  const trafficNote = useMemo(() => {
    const tm = meta?.traffic
    if (!tm || !tm.totalEdges) return ''
    if (tm.matchedEdges >= tm.totalEdges) return ''
    return t('ipranTopo.warn.trafficPartial', {
      m: tm.matchedEdges,
      n: tm.totalEdges,
      pct: Math.round((tm.matchedEdges * 100) / tm.totalEdges),
    })
  }, [meta, t])

  const zoomBtn: CSSProperties = {
    width: 30, height: 30, padding: 0, cursor: 'pointer',
    border: `1px solid ${WH.cardBorder}`, borderRadius: 4,
    background: WH.cardBg, color: WH.text, fontSize: 16, lineHeight: '28px',
  }

  return (
    <div style={{
      display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)',
      flex: 1, minHeight: 0,
    }}>
      {error && <Alert type="error" showIcon message={error} />}
      {meta?.stale && !error && <Alert type="warning" showIcon message={t('ipranTopo.warn.stale')} />}

      {/* 左图占 2/3、右栏（统计卡 + Top 10）占 1/3；窄于 xl 断点上下堆叠。
          右栏只在有数据时渲染，取数中 / 空数据时加 --single 让地图占满整行。 */}
      <div className={`wh-topo-split${nodes.length > 0 ? '' : ' wh-topo-split--single'}`}>
        {/* ---- 左：地图（占 2/3，吃掉下方全部高度） ---- */}
        <div style={{
          minWidth: 0, minHeight: 0,
          display: 'flex', flexDirection: 'column',
        }}>
          <CardBase
            title={t('ipcore.canvas.title')}
            extra={(
              <Space size={8}>
                <ExplainIcon text={t('ipcore.canvas.hint')} placement="bottomLeft" icon="question" />
                {meta?.traffic?.sampledAt && (
                  <span style={{ fontSize: 11, color: WH.textDim }}>
                    {t('ipranTopo.meta.traffic', { at: formatDateTime(meta.traffic.sampledAt) })}
                  </span>
                )}
                <Button size="small" icon={<ReloadOutlined />} loading={loading}
                  onClick={() => void load({ force: true })}>
                  {t('ipranTopo.btn.refresh')}
                </Button>
              </Space>
            )}
            style={{
              flex: 1, minHeight: 360, minWidth: 0,
              display: 'flex', flexDirection: 'column', overflow: 'hidden',
            }}
            bodyStyle={{
              flex: '1 1 0%', minHeight: 0, height: 'auto',
              display: 'flex', flexDirection: 'column', overflow: 'hidden',
            }}>
            {loading && !resp ? <Spin /> : nodes.length === 0 ? <Empty description={t('ipranTopo.empty')} /> : (
              <>
                <div style={{ flex: '1 1 0%', minHeight: 0, position: 'relative' }}>
                  <div style={{ position: 'absolute', inset: 0 }}>
                    <NmsTopoCanvas
                      fill
                      nodes={nodes} edges={edges} idx={idx} layout={layout}
                      colorMode="traffic" focus={focusSafe}
                      trafficAt={meta?.traffic?.sampledAt ? formatDateTime(meta.traffic.sampledAt) : null}
                      dimmed={null} impacted={null} selectedEdge={selectedEdge}
                      viewCmd={viewCmd} resetKey={`ipcore:nms`}
                      onToggleFocus={(i) => { setFocus((prev) => (prev === i ? -1 : i)); setSelectedEdge(-1) }}
                      onSelectEdge={(i) => { setSelectedEdge(i); setFocus(-1) }}
                      onBackgroundClick={() => { setFocus(-1); setSelectedEdge(-1) }}
                    />
                  </div>
                  {/* 缩放钮浮在画布上（与 maponly 同一套），不占卡片标题栏 */}
                  <div style={{
                    position: 'absolute', top: 12, right: 12, display: 'flex',
                    flexDirection: 'column', gap: 4, zIndex: 2,
                  }}>
                    <button type="button" style={zoomBtn} title={t('ipranTopo.btn.zoomIn')} onClick={() => bumpView('in')}>+</button>
                    <button type="button" style={zoomBtn} title={t('ipranTopo.btn.zoomOut')} onClick={() => bumpView('out')}>−</button>
                    <button type="button" style={zoomBtn} title={t('ipranTopo.btn.fit')} onClick={() => bumpView('fit')}>⛶</button>
                  </div>
                </div>
                <div style={{ flexShrink: 0 }}>
                  <TopologyLegend colorMode="traffic" tierCounts={meta?.tierCounts} />
                  <div style={{ color: WH.textDim, fontSize: 11, padding: '0 2px' }}>
                    {t('ipranTopo.nms.legend')}
                  </div>
                </div>
              </>
            )}
          </CardBase>
        </div>

        {/* ---- 右：统计卡 + 紧急告警 Top 10（占 1/3，与完整页同一套组件） ---- */}
        {nodes.length > 0 && (
          <div style={{
            minWidth: 0, maxWidth: '100%',
            minHeight: 0, alignSelf: 'stretch', overflow: 'hidden',
            display: 'flex', flexDirection: 'column', gap: 12,
          }}>
            <TopologyMetrics
              ne={ne} ext={ext} folded={folded} rawLinks={rawLinks}
              downNe={downNe} critNe={critNe} critPct={critPct}
              inLayer={inLayer} edges={edges} explain={explainKeys(LAYER)} onDrill={openDrill}
              columns={3}
            />
            <TopAlarmList nodes={nodes} idx={idx} onFocus={(i) => { setFocus(i); setSelectedEdge(-1) }} />
          </div>
        )}
      </div>

      {/* 流量覆盖不足：异常类信息，常驻；与完整页页底同一条口径。 */}
      {trafficNote && (
        <div style={{ flexShrink: 0 }}>
          <Alert type="warning" showIcon style={{ padding: '4px 12px' }}
            message={<div style={{ fontSize: 12, lineHeight: 1.45 }}>{trafficNote}</div>} />
        </div>
      )}

      {/* 点节点 / 链路滑出详情；与 ipranTopo 共用组件与宽度 */}
      <Drawer
        placement="right"
        width={selectedEdge >= 0 ? 'min(96vw, 64rem)' : 'min(95vw, 45rem)'}
        open={focusSafe >= 0 || selectedEdge >= 0}
        onClose={() => { setFocus(-1); setSelectedEdge(-1) }}
        title={focusSafe >= 0
          ? t('ipranTopo.focus.title', { name: nodes[focusSafe]?.name ?? '' })
          : t('ipranTopo.detail.linkTitle')}
        destroyOnClose
      >
        {(focusSafe >= 0 || selectedEdge >= 0) && (
          <TopologyDetails
            nodes={nodes} edges={edges} idx={idx} fault={fault} layer={LAYER}
            focus={focusSafe} selectedEdge={selectedEdge}
            traffic={meta?.traffic} trafficLoading={false} optical={meta?.optical}
            onFocus={(i) => { setFocus(i); setSelectedEdge(-1) }}
          />
        )}
      </Drawer>

      <TopoDrillModal
        kind={drill?.kind ?? null}
        anchor={drill?.anchor ?? null}
        nodes={nodes} edges={edges} idx={idx}
        onClose={() => setDrill(null)}
        onFocus={(i) => setFocus(i)}
      />
    </div>
  )
}
