/* ============================================================================
 * location/PhoneSearchOverlay —— CCH Location 页签地图左上角的「搜索电话」
 * ============================================================================
 * 2026-12-06 用户要求：Customer Complaint Handling 的 Location 页签里，
 * 地图左上角加一个搜索电话按钮。
 *
 * 为什么需要它：`?locmap=1`（CCH Location 页签）只渲染画布，不渲染左侧栏，
 * 完整位置页左上方的「查询订阅者」卡片（SubscriberSearchCard）不会出现 ——
 * 嵌进门户后就没有任何入口能按号码在地图上查驻留小区。本组件补上这个入口。
 *
 * 2026-12-14：参考 GIS Map 的 Person 搜索框，改成直接可输入的紧凑单行。
 * 不再需要点按钮展开，也不显示卡片标题、关闭按钮与默认提示；查询状态仅在
 * 查询中或查询后出现。位置参考 personmap/MapSearch.tsx，避开缩放条；
 * 2026-12-14 再按用户要求将宽度减半，宽度上限 160px，窄屏同步减半。
 *
 * 数据仍由页面（pages/LocationMap.tsx）持有的同一个 useVmaxDiagnosis 提供：
 * 输入框、查询按钮、结果统计只是它的受控视图，查询后地图由
 * LocationMapView 的 CenterController 自动缩放到轨迹小区。本组件不取数、
 * 不碰地图实例，保持纯展示，便于每个调用方按需复用。
 * ========================================================================== */
import { useId } from 'react'
import { Input } from 'antd'

import { useI18n } from '../../i18n'
import { WH } from '../../theme'

export type PhoneSearchOverlayProps = {
  /** 输入框里的号码（与页面同一个 state，URL 带 msisdn 时也会同步） */
  msisdn: string
  onMsisdnChange: (v: string) => void
  onSearch: () => void
  /** CCA 查询中。这里**刻意不把 VMAX 四源诊断算进忙碌态**：地图只消费 CCA 的
   *  驻留小区，而四源诊断要串行跑约 20 秒；若等它，点完查询后会出现「驻留小区
   *  已经画出来了、状态还一直显示加载中」。诊断仍在后台继续，只是不挡地图。 */
  loading: boolean
  /** 是否已经查过（false 时状态行为空、不显示任何提示；见下方 `if (!searched) return null`） */
  searched: boolean
  /** 是否拿到了 CCA 结果（有结果不等于有坐标，cellCount 才是图上点数） */
  hasResult: boolean
  cellCount: number
  missing: number
  /** CCA 查询失败的原始信息；有结果时不显示，避免盖住已经画出来的轨迹 */
  error: string
}

export default function PhoneSearchOverlay({
  msisdn, onMsisdnChange, onSearch,
  loading, searched, hasResult, cellCount, missing, error,
}: PhoneSearchOverlayProps) {
  const { t } = useI18n()
  const statusId = useId()
  const busy = loading

  /* 点浮层不把事件交给地图：否则在输入框里按下鼠标会被 Leaflet 当成拖动开始，
     双击会缩放地图。与 LayerToggleControl / CoordinateSearchOverlay 同一处理。 */
  const stop = (e: { stopPropagation: () => void }) => e.stopPropagation()

  const status = (() => {
    if (busy) return t('loc.sub.loading')
    if (error && !hasResult) {
      return <span style={{ color: WH.danger }}>{t('loc.phone.failed', { msg: error })}</span>
    }
    if (!searched) return null
    if (!hasResult) return t('loc.sub.noCells')
    return (
      <>
        {t('loc.sub.cells', { n: cellCount })}
        {missing > 0 ? ` · ${t('loc.sub.missingCoords', { n: missing })}` : ''}
      </>
    )
  })()

  return (
    <div
      role="search"
      aria-label={t('loc.phone.button')}
      style={{
        position: 'absolute', left: 56, top: 12, zIndex: 1200,
        width: 'min(160px, calc(50% - 34px))',
      }}
      onMouseDown={stop}
      onDoubleClick={stop}
      onWheel={stop}
      onKeyDown={stop}
    >
      <Input.Search
        size="small"
        type="tel"
        inputMode="tel"
        enterKeyHint="search"
        name="msisdn"
        autoComplete="off"
        spellCheck={false}
        value={msisdn}
        onChange={(e) => onMsisdnChange(e.target.value)}
        onSearch={(_value, event, info) => {
          // 清空只改输入值；输入法确认候选与加载中重复提交都不触发查询。
          if (info?.source === 'clear' || busy) return
          if (event && 'isComposing' in event.nativeEvent && event.nativeEvent.isComposing) return
          onSearch()
        }}
        loading={busy}
        placeholder={t('loc.search.placeholder')}
        maxLength={24}
        allowClear
        aria-label={t('loc.search.placeholder')}
        aria-describedby={status ? statusId : undefined}
        aria-invalid={error && !hasResult ? true : undefined}
        status={error && !hasResult ? 'error' : undefined}
        style={{ background: WH.cardBg, backdropFilter: 'blur(6px)' }}
      />
      {status && (
        <div
          id={statusId}
          role="status"
          aria-live="polite"
          style={{
            marginTop: 4,
            padding: '3px 7px',
            fontSize: 11,
            lineHeight: 1.5,
            color: WH.textMuted,
            background: WH.cardBg,
            border: WH.cardBorder,
            borderRadius: 4,
          }}
        >
          {status}
        </div>
      )}
    </div>
  )
}
