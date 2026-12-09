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
 * 层固定 `dwdm`（本页只服务 DWDM，没有「切到别的层」这回事），布局与着色
 * 可切且默认 nms / optical —— 用户点进来的第一眼就是门户那张卡的同一口径。
 *
 * 数据只取一次 `getIpranTopoGraph('dwdm', …, optical=1)`：`meta.optical`
 * 同一份同时喂地图着色与明细表，与 ?page=ipranTopo 的 DWDM 层同源；
 * 判定规则在后端 `backend/services/ipran_topo/dwdm_design.py`，本页不重算。
 * ========================================================================== */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, Button, Drawer, Empty, Segmented, Space, Spin } from 'antd'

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
import { analyzeGraph } from './ipranTopo/faultAnalysis'
import { COLOR_OPTIONS, LAYOUT_OPTIONS } from './ipranTopo/TopologyControls'
import type { ColorMode, LayoutKey, TopoResp } from './ipranTopo/types'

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

export default function DwdmPage() {
  const { t } = useI18n()
  const [resp, setResp] = useState<TopoResp | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [layoutKey, setLayoutKey] = useState<LayoutKey>(readLayout)
  const [colorMode, setColorMode] = useState<ColorMode>(readColor)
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
  /* 地址栏保留布局 / 着色，便于分享同一视角；层恒为 dwdm，不用写也不用读 */
  useEffect(() => {
    const url = new URL(window.location.href)
    url.searchParams.set('page', 'dwdm')
    url.searchParams.set('layer', 'dwdm')
    url.searchParams.set('layout', layoutKey)
    url.searchParams.set('color', colorMode)
    window.history.replaceState(window.history.state, '', url)
  }, [layoutKey, colorMode])

  const nodes = useMemo(() => resp?.nodes ?? [], [resp])
  const edges = useMemo(() => resp?.edges ?? [], [resp])
  const idx = useMemo(() => buildIndex(nodes, edges), [nodes, edges])
  const layout = useMemo(
    () => cachedLayout(layoutKey, nodes, idx, edges),
    [layoutKey, nodes, idx, edges],
  )
  const meta = resp?.meta
  /* 网管布局要后端给出坐标（meta.nms.available）才画，否则退回普通画布 */
  const nmsMode = layoutKey === 'nms' && !!meta?.nms?.available
  const focusSafe = focus >= 0 && focus < nodes.length ? focus : -1
  const fault = useMemo(() => analyzeGraph(idx, nodes, edges), [idx, nodes, edges])
  const design = meta?.optical?.design
  const sampledAt = meta?.optical?.sampledAt ?? null

  const bumpView = (kind: ViewCmd['kind']) => setViewCmd((prev) => ({ seq: (prev?.seq ?? 0) + 1, kind }))

  /* 该层没有网管布局时退回力导向（与 IpranTopo 同一条），避免停在「选中 NMS、
     画的却是力导向兜底」这种控件与画布对不上的状态。DWDM 目前有布局，兜底而已。 */
  useEffect(() => {
    if (layoutKey === 'nms' && resp && !resp.meta?.nms?.available) setLayoutKey('force')
  }, [layoutKey, resp])

  const metaLine = meta ? t('ipranTopo.meta.line', {
    sec: (meta.elapsedSec ?? 0).toFixed(2),
    at: formatDateTime(meta.fetchedAt),
    cached: meta.cached ? t('ipranTopo.meta.cached') : '',
  }) : null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)', flex: 1, minHeight: 0 }}>
      {/* 工具条：只留「地图自己」需要的三件事 —— 布局、着色、重新取数。
          层固定 DWDM（没有页签），搜索 / 过滤 / 导出属于完整诊断页，这里不画。 */}
      <CardBase bodyStyle={{ padding: 'var(--wh-space-sm) var(--wh-space-md)' }} style={{ flexShrink: 0 }}>
        <Space wrap size={12} align="center">
          <b style={{ color: WH.teal, fontSize: 13 }}>{t('ipranTopo.layer.dwdm')}</b>
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.layout')}</span>
          <Segmented
            className="wh-seg" size="small" value={layoutKey}
            onChange={(v) => setLayoutKey(v as LayoutKey)}
            options={LAYOUT_OPTIONS.map((o) => ({
              label: t(o.labelKey), value: o.value,
              disabled: o.value === 'nms' && !meta?.nms?.available,
            }))}
          />
          <span style={{ color: WH.textMuted, fontSize: 13 }}>{t('ipranTopo.toolbar.color')}</span>
          <Segmented
            className="wh-seg" size="small" value={colorMode}
            onChange={(v) => setColorMode(v as ColorMode)}
            options={COLOR_OPTIONS.map((o) => ({ label: t(o.labelKey), value: o.value }))}
          />
          <Button size="small" loading={loading} onClick={() => void load({ force: true })}>
            {t('ipranTopo.btn.refresh')}
          </Button>
          {metaLine && <span style={{ color: WH.textDim, fontSize: 12 }}>{metaLine}</span>}
        </Space>
      </CardBase>

      {/* 取数失败 / 降级：用户正在看的可能不是本次结果，常驻（属状态，不是口径说明） */}
      {error && <Alert type="error" showIcon message={error} style={{ flexShrink: 0 }} />}
      {meta?.stale && !error && (
        <Alert type="warning" showIcon message={t('ipranTopo.warn.stale')} style={{ flexShrink: 0 }} />
      )}

      {/* 左：地图（默认 DWDM--NMS--By received power）；右：光衰明细（设计值判定）。
          两栏 basis 加起来放不下时自动换行，窄屏变成上下排。 */}
      <div style={{ display: 'flex', gap: 12, alignItems: 'stretch', flex: 1, minHeight: 0, flexWrap: 'wrap' }}>
        <CardBase
          title={<span style={{ whiteSpace: 'normal' }}>{t('ipranTopo.canvas.title')}</span>}
          extra={(
            <Space size={2}>
              <ExplainIcon text={t('ipranTopo.canvas.hint')} placement="bottomLeft" icon="question" />
              <Button size="small" title={t('ipranTopo.btn.zoomIn')} onClick={() => bumpView('in')}>+</Button>
              <Button size="small" title={t('ipranTopo.btn.zoomOut')} onClick={() => bumpView('out')}>−</Button>
              <Button size="small" title={t('ipranTopo.btn.fit')} onClick={() => bumpView('fit')}>⛶</Button>
            </Space>
          )}
          style={{
            flex: '3 1 620px', minWidth: 0, minHeight: 360,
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
              <div style={{ flex: '1 1 0%', minHeight: 0, position: 'relative' }}>
                <div style={{ position: 'absolute', inset: 0 }}>
                  {nmsMode ? (
                    <NmsTopoCanvas
                      fill
                      nodes={nodes} edges={edges} idx={idx} layout={layout}
                      colorMode={colorMode} focus={focusSafe}
                      trafficAt={meta?.traffic?.sampledAt ? formatDateTime(meta.traffic.sampledAt) : null}
                      opticalAt={sampledAt ? formatDateTime(sampledAt) : null}
                      selectedEdge={selectedEdge}
                      viewCmd={viewCmd} resetKey={`dwdm:${layoutKey}`}
                      onToggleFocus={(i) => { setFocus((prev) => (prev === i ? -1 : i)); setSelectedEdge(-1) }}
                      onSelectEdge={(i) => { setSelectedEdge(i); setFocus(-1) }}
                      onBackgroundClick={() => { setFocus(-1); setSelectedEdge(-1) }}
                    />
                  ) : (
                    <TopoCanvas
                      fill
                      nodes={nodes} edges={edges} idx={idx} layout={layout}
                      colorMode={colorMode} focus={focusSafe}
                      /* 本页只有 DWDM：标签全显示、平行链路折叠（与网管视图同一口径） */
                      showAllLabels foldParallel
                      selectedEdge={selectedEdge}
                      markGeo={layoutKey === 'geo'}
                      trafficAt={null}
                      opticalAt={sampledAt ? formatDateTime(sampledAt) : null}
                      opticalDaily={false}
                      viewCmd={viewCmd} resetKey={`dwdm:${layoutKey}`}
                      onToggleFocus={(i) => { setFocus((prev) => (prev === i ? -1 : i)); setSelectedEdge(-1) }}
                      onSelectEdge={(i) => { setSelectedEdge(i); setFocus(-1) }}
                      onBackgroundClick={() => { setFocus(-1); setSelectedEdge(-1) }}
                    />
                  )}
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

        <CardBase
          title={<span style={{ whiteSpace: 'normal' }}>{t('ipranTopo.design.drawerTitle')}</span>}
          style={{
            flex: '2 1 520px', minWidth: 0, minHeight: 0,
            /* 明细表 14 行 + 展开方向，天然比一屏高。这里按「页头之外可用高度」封顶，
               否则它会按内容撑高整行，把地图一起拉出视口（实测 1000px 视口下地图
               底边被推到 1200+）。`--wh-page-min-height` 已扣掉页头与内容边距，
               再减 4.5rem ≈ 工具条 + 间距，剩下的就是左图右表应有的高度。 */
            maxHeight: 'calc(var(--wh-page-min-height) - 4.5rem)',
            display: 'flex', flexDirection: 'column', overflow: 'hidden',
          }}
          bodyStyle={{ flex: '1 1 0%', minHeight: 0, height: 'auto', overflow: 'auto' }}
        >
          {/* 表格与下钻抽屉共用一份（DwdmAttenuationTable）；窄栏里给横向滚动兜底 */}
          <DwdmAttenuationTable
            design={design}
            loading={!meta?.optical}
            sampledAt={sampledAt}
            scrollX={560}
          />
        </CardBase>
      </div>

      {/* 点节点 / 点链路：与 ?page=ipranTopo 同一个详情抽屉（画布自己的交互，不是另一块内容） */}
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
