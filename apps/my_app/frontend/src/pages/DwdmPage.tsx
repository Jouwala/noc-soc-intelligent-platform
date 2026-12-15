/* ============================================================================
 * DWDM 光衰专页（?page=dwdm）
 * ============================================================================
 * 需求（2026-12-09 用户原话）：「新建一个页面 ?page=dwdm 给 /v3/olbrportal/
 * Key Services Monitoring 里面的 DWDM 点击使用，只要 ?page=ipranTopo&layer=dwdm
 * &layout=nms&view=topo&color=optical 的地图，和 DWDM link attenuation details
 * (design value)，地图默认 DWDM--NMS--By received power」。
 *
 * 所以本页 = **一张 DWDM 的网管（NMS）拓扑画布**（默认按收光功率着色）
 * + **常驻的光衰明细表**。不画统计卡、告警榜、层页签、搜索与导出 ——
 * 那些是 ?page=ipranTopo 的诊断视图，本页只回答「DWDM 这张网现在怎么样、
 * 哪几条链路超设计」。
 *
 * 层固定 `dwdm`（本页只服务 DWDM，没有「切到别的层」这回事）；2026-12-09
 * 用户要求页面上**只留地图 + 明细**、不要顶部工具条，所以布局/着色不再提供
 * 切换控件，默认固定 nms / optical（仍认地址栏的 `layout` / `color` 深链）——
 * 用户点进来的第一眼就是门户那张卡的同一口径。桌面端左图占 2/3、右表占 1/3；
 * 专页按固定两行五列站位绘制（compactDwdmLayout.ts），保留全部连接，
 * 避免大网间距产生大片空白；分栏与高度用本页 dwdmPage.css 的 `.wh-dwdm-layout`。
 *
 * 数据只取一次 `getIpranTopoGraph('dwdm', …, optical=1)`：`meta.optical`
 * 同一份同时喂地图着色与明细表，与 ?page=ipranTopo 的 DWDM 层同源；
 * 判定规则在后端 `backend/services/ipran_topo/dwdm_design.py`，本页不重算。
 * ========================================================================== */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Drawer, Empty, Spin } from 'antd'
import { AimOutlined, FullscreenExitOutlined, FullscreenOutlined, ReloadOutlined } from '@ant-design/icons'

import { WH } from '../theme'
import { useI18n } from '../i18n'
import { CardBase } from '../components/cards'
import { ExplainIcon } from '../components/MetricExplain'
import { formatDateTime } from '../datetime'
import { getIpranTopoGraph } from '../api'
import NmsTopoCanvas from './ipranTopo/NmsTopoCanvas'
import TopoCanvas from './ipranTopo/TopoCanvas'
import TopologyDetails from './ipranTopo/TopologyDetails'
import TopologyLegend from './ipranTopo/TopologyLegend'
import DwdmAttenuationTable from './ipranTopo/DwdmAttenuationTable'
import { buildIndex } from './ipranTopo/layouts'
import { cachedLayout } from './ipranTopo/layoutCache'
import { compactDwdmLayout } from './ipranTopo/compactDwdmLayout'
import { analyzeGraph } from './ipranTopo/faultAnalysis'
import { COLOR_OPTIONS, LAYOUT_OPTIONS } from './ipranTopo/TopologyControls'
import type { ColorMode, LayoutKey, TopoResp } from './ipranTopo/types'
import type { DwdmCanvasSize } from './ipranTopo/compactDwdmLayout'
import './ipranTopo/dwdmPage.css'

type ViewCmd = { seq: number; kind: 'in' | 'out' | 'fit' }

/** 布局 / 着色都支持地址栏深链，但**层固定 dwdm**；非法值回落到本页默认档。 */
function readLayout(): LayoutKey {
  try {
    const v = new URLSearchParams(window.location.search).get('layout')
    return LAYOUT_OPTIONS.some((o) => o.value === v) ? (v as LayoutKey) : 'nms'
  } catch { return 'nms' }
}

function readColor(): ColorMode {
  try {
    const v = new URLSearchParams(window.location.search).get('color')
    return COLOR_OPTIONS.some((o) => o.value === v) ? (v as ColorMode) : 'optical'
  } catch { return 'optical' }
}

/** 量画布本体（不是 window）：卡片变宽、变矮、全屏都会触发重新计算并 Fit View。 */
function useCanvasSize() {
  const [size, setSize] = useState<DwdmCanvasSize>({ width: 0, height: 0 })
  const observer = useRef<ResizeObserver | null>(null)
  const ref = useCallback((el: HTMLDivElement | null) => {
    observer.current?.disconnect()
    observer.current = null
    if (!el) return
    const measure = () => {
      const box = el.getBoundingClientRect()
      const width = Math.round(box.width)
      const height = Math.round(box.height)
      setSize((prev) => prev.width === width && prev.height === height ? prev : { width, height })
    }
    measure()
    observer.current = new ResizeObserver(measure)
    observer.current.observe(el)
  }, [])
  useEffect(() => () => observer.current?.disconnect(), [])
  return [ref, size] as const
}

export default function DwdmPage() {
  const { t } = useI18n()
  const [canvasRef, canvasSize] = useCanvasSize()
  const mapHostRef = useRef<HTMLDivElement | null>(null)
  const [fullscreen, setFullscreen] = useState(false)
  const [resp, setResp] = useState<TopoResp | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [layoutKey] = useState<LayoutKey>(readLayout)
  const [colorMode] = useState<ColorMode>(readColor)
  const [focus, setFocus] = useState(-1)
  const [selectedEdge, setSelectedEdge] = useState(-1)
  const [viewCmd, setViewCmd] = useState<ViewCmd | null>(null)
  /* 快速连点「重新取数」时只认最后一次响应（与 IpranTopo 同一条） */
  const reqSeq = useRef(0)

  const load = useCallback(async (opts?: { silent?: boolean; force?: boolean }) => {
    const seq = ++reqSeq.current
    const silent = !!opts?.silent
    if (!silent) { setLoading(true); setError('') }
    try {
      /* optical=1 是必须的：地图按收光功率着色 + 右栏设计值判定都靠它。
         traffic=0 —— DWDM 这层没有端口流量（与 IpranTopo 的层默认档一致）。 */
      const r = await getIpranTopoGraph('dwdm', opts?.force ? 1 : 0, 0, 1)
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
  /* 自动刷新：本页已登记 AR_INPLACE_REFRESH_PAGES，到点只静默重取，不重挂载 */
  useEffect(() => {
    const onRefresh = () => { void load({ silent: true }) }
    document.addEventListener('myapp-refresh', onRefresh)
    return () => document.removeEventListener('myapp-refresh', onRefresh)
  }, [load])
  useEffect(() => {
    const sync = () => setFullscreen(document.fullscreenElement === mapHostRef.current)
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  /* 2026-12-09 用户要求去掉顶部工具条：布局 / 着色不再有切换控件，只认地址栏
     深链（门户卡片本来就带 layout=nms&color=optical），所以不再回写 URL。 */

  const nodes = useMemo(() => resp?.nodes ?? [], [resp])
  const edges = useMemo(() => resp?.edges ?? [], [resp])
  const idx = useMemo(() => buildIndex(nodes, edges), [nodes, edges])
  const meta = resp?.meta
  /* 该层没有网管布局时退回力导向（与 IpranTopo 同一条）。只影响绘制，不改地址栏；
     DWDM 目前有布局，兜底而已。 */
  const effLayout: LayoutKey = resp && layoutKey === 'nms' && !resp.meta?.nms?.available
    ? 'force' : layoutKey
  const layout = useMemo(
    () => {
      const result = cachedLayout(effLayout, nodes, idx, edges)
      return effLayout === 'nms' ? compactDwdmLayout(result, nodes, canvasSize) : result
    },
    [effLayout, nodes, idx, edges, canvasSize],
  )
  /* 网管布局要后端给出坐标（meta.nms.available）才画，否则退回普通画布 */
  const nmsMode = effLayout === 'nms' && !!meta?.nms?.available
  const focusSafe = focus >= 0 && focus < nodes.length ? focus : -1
  const fault = useMemo(() => analyzeGraph(idx, nodes, edges), [idx, nodes, edges])
  const design = meta?.optical?.design
  const sampledAt = meta?.optical?.sampledAt ?? null

  const bumpView = (kind: ViewCmd['kind']) => setViewCmd((prev) => ({ seq: (prev?.seq ?? 0) + 1, kind }))
  const toggleFullscreen = useCallback(() => {
    const host = mapHostRef.current
    if (!host) return
    if (document.fullscreenElement === host) void document.exitFullscreen().catch(() => undefined)
    else void host.requestFullscreen().catch(() => undefined)
  }, [])

  const metaLine = meta ? t('ipranTopo.meta.line', {
    sec: (meta.elapsedSec ?? 0).toFixed(2),
    at: formatDateTime(meta.fetchedAt),
    cached: meta.cached ? t('ipranTopo.meta.cached') : '',
  }) : null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)', flex: 1, minHeight: 0 }}>
      {/* 2026-12-09 用户明确要求：第一行（布局 / 着色 / 重新取数工具条）不显示，
          页面只留下面「左图 + 右表」两块；刷新与取数时刻收进地图卡片标题栏。 */}

      {/* 取数失败 / 降级：用户正在看的可能不是本次结果，常驻（属状态，不是口径说明） */}
      {error && <Alert type="error" showIcon message={error} style={{ flexShrink: 0 }} />}
      {meta?.stale && !error && (
        <Alert type="warning" showIcon message={t('ipranTopo.warn.stale')} style={{ flexShrink: 0 }} />
      )}

      {/* 左：地图（默认 DWDM--NMS--By received power）占 2/3；右：光衰明细（设计值判定）
          占 1/3。`.wh-dwdm-layout`（dwdmPage.css）用 2fr / 1fr 的 grid 分配，两栏共用
          可用高度；少量设备使用紧凑网管坐标，窄于 xl 断点时自动上下排。 */}
      <div className="wh-dwdm-layout">
        <div ref={mapHostRef} className="wh-dwdm-map-host">
          <CardBase className="wh-dwdm-map"
          title={<span style={{ whiteSpace: 'normal' }}>{t('ipranTopo.canvas.title')}</span>}
          extra={(
            <div className="wh-dwdm-actions">
              <ExplainIcon text={t('ipranTopo.canvas.hint')} placement="bottomLeft" icon="question" />
              {metaLine && <span className="wh-dwdm-meta" style={{ color: WH.textDim, fontSize: 12 }}>{metaLine}</span>}
              <Button size="small" icon={<ReloadOutlined />} loading={loading}
                onClick={() => void load({ force: true })}>
                {t('ipranTopo.btn.refresh')}
              </Button>
              <Button size="small" aria-label={t('ipranTopo.btn.zoomIn')} title={t('ipranTopo.btn.zoomIn')} onClick={() => bumpView('in')}>+</Button>
              <Button size="small" aria-label={t('ipranTopo.btn.zoomOut')} title={t('ipranTopo.btn.zoomOut')} onClick={() => bumpView('out')}>−</Button>
              <Button size="small" icon={<AimOutlined />} aria-label={t('ipranTopo.btn.fit')} title={t('ipranTopo.btn.fit')} onClick={() => bumpView('fit')} />
              <Button size="small" icon={fullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
                title={fullscreen ? t('ipranTopo.btn.exitFullscreen') : t('ipranTopo.btn.fullscreen')}
                aria-label={fullscreen ? t('ipranTopo.btn.exitFullscreen') : t('ipranTopo.btn.fullscreen')}
                onClick={toggleFullscreen} />
            </div>
          )}
          style={{
            /* 由 .wh-dwdm-layout 的 2fr 轨道占 2/3（与 ?page=ipcore 的 2/3:1/3 对齐）。 */
            minWidth: 0, minHeight: 360,
            display: 'flex', flexDirection: 'column', overflow: 'hidden',
          }}
          bodyStyle={{
            flex: '1 1 0%', minHeight: 0, height: 'auto',
            display: 'flex', flexDirection: 'column', overflow: 'hidden',
          }}
        >
          {loading && !resp ? <Spin /> : nodes.length === 0 ? <Empty description={t('ipranTopo.empty')} /> : (
            <>
              {/* 绝对定位铺满卡片剩余高度（原因见 IpranTopo 同位置的注释：
                  flex 分到的高度对百分比是不确定的，画布会塌成 0） */}
              <div className="wh-dwdm-scroll" role="region" aria-label={t('ipranTopo.canvas.title')} tabIndex={0}>
              <div ref={canvasRef} className="wh-dwdm-canvas">
                <div style={{ position: 'absolute', inset: 0 }}>
                  {nmsMode ? (
                    canvasSize.width > 0 && canvasSize.height > 0 ? <NmsTopoCanvas
                      fill
                      dwdmCompact
                      viewport={canvasSize}
                      nodes={nodes} edges={edges} idx={idx} layout={layout}
                      colorMode={colorMode} focus={focusSafe}
                      trafficAt={meta?.traffic?.sampledAt ? formatDateTime(meta.traffic.sampledAt) : null}
                      opticalAt={sampledAt ? formatDateTime(sampledAt) : null}
                      selectedEdge={selectedEdge}
                      viewCmd={viewCmd} resetKey={`dwdm:${effLayout}`}
                      onToggleFocus={(i) => { setFocus((prev) => (prev === i ? -1 : i)); setSelectedEdge(-1) }}
                      onSelectEdge={(i) => { setSelectedEdge(i); setFocus(-1) }}
                      onBackgroundClick={() => { setFocus(-1); setSelectedEdge(-1) }}
                    /> : <Spin />
                  ) : (
                    <TopoCanvas
                      fill
                      nodes={nodes} edges={edges} idx={idx} layout={layout}
                      colorMode={colorMode} focus={focusSafe}
                      /* 本页只有 DWDM：标签全显示、平行链路折叠（与网管视图同一口径） */
                      showAllLabels foldParallel
                      selectedEdge={selectedEdge}
                      markGeo={effLayout === 'geo'}
                      trafficAt={null}
                      opticalAt={sampledAt ? formatDateTime(sampledAt) : null}
                      opticalDaily={false}
                      viewCmd={viewCmd} resetKey={`dwdm:${effLayout}`}
                      onToggleFocus={(i) => { setFocus((prev) => (prev === i ? -1 : i)); setSelectedEdge(-1) }}
                      onSelectEdge={(i) => { setSelectedEdge(i); setFocus(-1) }}
                      onBackgroundClick={() => { setFocus(-1); setSelectedEdge(-1) }}
                    />
                  )}
                </div>
              </div>
              </div>
              <div style={{ flexShrink: 0 }}>
                <TopologyLegend colorMode={colorMode} tierCounts={meta?.tierCounts} />
                {nmsMode && (
                  <div style={{ color: WH.textDim, fontSize: 11, padding: '0 2px' }}>
                    {t('ipranTopo.nms.legend')}
                  </div>
                )}
              </div>
            </>
          )}
        </CardBase>
        </div>

        <CardBase
          title={<span style={{ whiteSpace: 'normal' }}>{t('ipranTopo.design.drawerTitle')}</span>}
          style={{
            /* 由 .wh-dwdm-layout 的 1fr 轨道占 1/3，表格在卡片内滚动。 */
            minWidth: 0, minHeight: 0,
            /* 明细表 14 行 + 展开方向，天然比一屏高。这里按「页头之外可用高度」封顶，
               否则它会按内容撑高整行，把地图一起拉出视口（实测 1000px 视口下地图
               底边被推到 1200+）。`--wh-page-min-height` 已扣掉页头与内容边距；
               2026-12-09 去掉顶部工具条后只需再留一个栏间距，不再减 4.5rem。 */
            maxHeight: 'calc(var(--wh-page-min-height) - 1rem)',
            display: 'flex', flexDirection: 'column', overflow: 'hidden',
          }}
          bodyStyle={{ flex: '1 1 0%', minHeight: 0, height: 'auto', overflow: 'auto' }}
        >
          {/* 表格与下钻抽屉共用一份（DwdmAttenuationTable）；右栏占 1/3 页宽，
              仍用紧凑列宽保证五列都在可视区内（完整列宽见 8b 的下钻抽屉） */}
          <DwdmAttenuationTable
            design={design}
            loading={!meta?.optical}
            sampledAt={sampledAt}
            compact
          />
        </CardBase>
      </div>

      {/* 点节点 / 点链路：与 ?page=ipranTopo 同一个详情抽屉（画布自己的交互，不是另一块内容） */}
      <Drawer
        getContainer={() => mapHostRef.current ?? document.body}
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
            nodes={nodes} edges={edges} idx={idx} fault={fault} layer="dwdm"
            focus={focusSafe} selectedEdge={selectedEdge}
            traffic={meta?.traffic} optical={meta?.optical}
            onFocus={(i) => { setFocus(i); setSelectedEdge(-1) }}
          />
        )}
      </Drawer>
    </div>
  )
}
