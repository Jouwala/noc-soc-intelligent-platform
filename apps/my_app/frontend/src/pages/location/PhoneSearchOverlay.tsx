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
 * 交互刻意做成「按钮 → 展开小面板」而不是常驻输入框：门户里这块画布只有
 * 约 730×410，常驻一张 280px 宽的卡片会吃掉小半张地图；收起时只占一个
 * 30px 高的按钮，紧贴在 Leaflet 缩放控件右侧（左上角 left:52，与 +/− 同一水平带）。
 *
 * 数据仍由页面（pages/LocationMap.tsx）持有的同一个 useVmaxDiagnosis 提供：
 * 输入框、查询按钮、结果统计只是它的受控视图，查询后地图由
 * LocationMapView 的 CenterController 自动缩放到轨迹小区。本组件不取数、
 * 不碰地图实例，保持纯展示，便于每个调用方按需复用。
 * ========================================================================== */
import { useEffect, useState } from 'react'
import { Button, Input } from 'antd'
import { CloseOutlined, PhoneOutlined } from '@ant-design/icons'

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
  /** 是否已经查过（false 时显示输入提示，而不是「没查到」） */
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
  const [open, setOpen] = useState(false)
  const busy = loading

  /* Esc 收起面板。只在本组件展开时挂监听，避免地图页常驻一个全局键盘监听。 */
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  /* 点浮层不把事件交给地图：否则在输入框里按下鼠标会被 Leaflet 当成拖动开始，
     双击会缩放地图。与 LayerToggleControl / CoordinateSearchOverlay 同一处理。 */
  const stop = (e: { stopPropagation: () => void }) => e.stopPropagation()

  const status = (() => {
    if (busy) return t('loc.sub.loading')
    if (error && !hasResult) {
      return <span style={{ color: WH.danger }}>{t('loc.phone.failed', { msg: error })}</span>
    }
    if (!searched) return t('loc.phone.hint')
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
      style={{
        position: 'absolute',
        left: 52,
        top: 10,
        zIndex: 1200,
        width: open ? 280 : 'auto',
        maxWidth: 'calc(100% - 62px)',
      }}
      onMouseDown={stop}
      onDoubleClick={stop}
      onWheel={stop}
    >
      {!open ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          title={t('loc.phone.hint')}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            height: 30,
            padding: '0 10px',
            background: WH.cardBg,
            border: WH.cardBorder,
            borderRadius: 6,
            boxShadow: '0 2px 8px rgba(0,0,0,0.16)',
            color: WH.text,
            fontSize: 12,
            fontWeight: 600,
            cursor: 'pointer',
            whiteSpace: 'nowrap',
          }}
        >
          <PhoneOutlined style={{ color: WH.teal }} />
          {t('loc.phone.button')}
        </button>
      ) : (
        <div
          style={{
            background: WH.cardBg,
            border: WH.cardBorder,
            borderRadius: 'var(--wh-radius-md, 10px)',
            boxShadow: 'var(--wh-card-shadow)',
            padding: '9px 11px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
            <PhoneOutlined style={{ color: WH.teal }} />
            <span style={{ fontSize: 12, fontWeight: 600, color: WH.text }}>
              {t('loc.phone.title')}
            </span>
            <button
              type="button"
              onClick={() => setOpen(false)}
              title={t('loc.phone.collapse')}
              aria-label={t('loc.phone.collapse')}
              style={{
                marginLeft: 'auto',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                width: 20,
                height: 20,
                padding: 0,
                background: 'transparent',
                border: 'none',
                borderRadius: 4,
                color: WH.textMuted,
                cursor: 'pointer',
              }}
            >
              <CloseOutlined style={{ fontSize: 11 }} />
            </button>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <Input
              autoFocus
              size="small"
              value={msisdn}
              onChange={(e) => onMsisdnChange(e.target.value)}
              onPressEnter={onSearch}
              placeholder={t('loc.search.placeholder')}
              maxLength={24}
              allowClear
              aria-label={t('loc.search.placeholder')}
              style={{ flex: '1 1 auto', minWidth: 0 }}
            />
            <Button type="primary" size="small" loading={busy} onClick={onSearch}>
              {t('loc.search.button')}
            </Button>
          </div>
          <div style={{ marginTop: 6, fontSize: 11, lineHeight: 1.5, color: WH.textMuted }}>
            {status}
          </div>
        </div>
      )}
    </div>
  )
}
