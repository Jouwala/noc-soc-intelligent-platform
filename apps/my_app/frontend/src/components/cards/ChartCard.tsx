/**
 * 带统一「最大化 / 复制图表图片」工具栏的图表卡。
 *
 * 用法（NativeBoard 等 ECharts 页面）：
 *   <ChartCard title={w.title} getChart={() => chartRef.current?.getEchartsInstance()}>
 *     <ReactECharts ref={chartRef} ... />
 *   </ChartCard>
 *
 * 最大化用原生 <dialog>.showModal()：top layer、Esc、焦点约束与返回由浏览器负责，
 * 不依赖页面 z-index；同源 iframe（如门户嵌入）里也只铺满该 iframe 的可视区域。
 * 关闭时卸载最大化卡片并恢复普通卡片，随后显式把焦点还给新的最大化按钮，同时
 * resize 图表实例。复制逻辑见 utils/chartImage.ts；失败不静默。
 */
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
  type SyntheticEvent,
} from 'react'
import { createPortal } from 'react-dom'
import {
  CheckOutlined,
  CopyOutlined,
  ExclamationCircleOutlined,
  FullscreenExitOutlined,
  FullscreenOutlined,
} from '@ant-design/icons'
import CardBase, { type CardBaseProps } from './CardBase'
import { ChartCardContext, type ChartGetter, type RegisterChart } from './chartCardContext'
import { useI18n } from '../../i18n'
import { useTheme } from '../../theme'
import { copyChartImageToClipboard } from '../../utils/chartImage'

export interface ChartCardProps extends Omit<CardBaseProps, 'extra'> {
  /** 沿用原卡头右侧的标签 / 说明图标；统一工具栏追加在它们之后、卡片最右侧。 */
  extra?: ReactNode
  /** 兼容 antd Card 的 styles={{ body }} 写法，便于旧 Card 直接换成 ChartCard。 */
  styles?: { body?: CSSProperties }
  /** 返回当前 ECharts 实例；缺省时自动取内部 ReactECharts 通过 context 注册的实例。 */
  getChart?: ChartGetter
  /** 无障碍名称里的图表标题；缺省取字符串 title。 */
  chartLabel?: string
  /** 复制图片的底色覆盖；默认用当前主题的不透明面板色。 */
  exportBackground?: string
}

type CopyFeedback = 'ok' | 'err' | null

export default function ChartCard({
  children,
  title,
  extra,
  styles,
  className,
  style,
  bodyStyle,
  getChart,
  chartLabel,
  exportBackground,
  ...rest
}: ChartCardProps) {
  const { t } = useI18n()
  const { palette } = useTheme()
  const [maximized, setMaximized] = useState(false)
  const [feedback, setFeedback] = useState<CopyFeedback>(null)
  const dialogRef = useRef<HTMLDialogElement | null>(null)
  const maxButtonRef = useRef<HTMLButtonElement | null>(null)
  const feedbackTimerRef = useRef<number | null>(null)
  const copyJobRef = useRef(0)
  const restoreFocusRef = useRef(false)
  const getChartRef = useRef(getChart)
  getChartRef.current = getChart
  const chartsRef = useRef<ChartGetter[]>([])

  const registerChart = useCallback<RegisterChart>((getter) => {
    chartsRef.current.push(getter)
    return () => {
      const idx = chartsRef.current.indexOf(getter)
      if (idx >= 0) chartsRef.current.splice(idx, 1)
    }
  }, [])

  const label = chartLabel || (typeof title === 'string' ? title : t('chartTools.defaultTitle'))
  const maxLabel = t('chartTools.maximizeLabel', { title: label })
  const copyLabel = t('chartTools.copyLabel', { title: label })
  const mergedBodyStyle = bodyStyle ?? styles?.body

  const clearFeedbackTimer = useCallback(() => {
    if (feedbackTimerRef.current !== null) {
      window.clearTimeout(feedbackTimerRef.current)
      feedbackTimerRef.current = null
    }
  }, [])

  const showFeedback = useCallback((tone: Exclude<CopyFeedback, null>) => {
    clearFeedbackTimer()
    setFeedback(tone)
    feedbackTimerRef.current = window.setTimeout(() => {
      setFeedback(null)
      feedbackTimerRef.current = null
    }, 2000)
  }, [clearFeedbackTimer])

  const handleCopy = useCallback(() => {
    const job = ++copyJobRef.current
    clearFeedbackTimer()
    setFeedback(null)
    const chart = getChartRef.current?.() ?? chartsRef.current[0]?.() ?? null
    if (!chart) {
      showFeedback('err')
      return
    }
    void copyChartImageToClipboard(chart, exportBackground || palette.panel).then(
      () => {
        if (copyJobRef.current === job) showFeedback('ok')
      },
      (err) => {
        if (copyJobRef.current !== job) return
        console.warn('copy chart image', err)
        showFeedback('err')
      },
    )
  }, [clearFeedbackTimer, exportBackground, palette.panel, showFeedback])

  const closeMax = useCallback(() => {
    restoreFocusRef.current = true
    setMaximized(false)
  }, [])

  const toggleMax = useCallback(() => {
    if (maximized) {
      closeMax()
      return
    }
    copyJobRef.current += 1
    clearFeedbackTimer()
    setFeedback(null)
    setMaximized(true)
  }, [clearFeedbackTimer, closeMax, maximized])

  useEffect(() => () => {
    clearFeedbackTimer()
    copyJobRef.current += 1
  }, [clearFeedbackTimer])

  useEffect(() => {
    if (!maximized) {
      if (!restoreFocusRef.current) return
      restoreFocusRef.current = false
      const raf = requestAnimationFrame(() => {
        maxButtonRef.current?.focus()
        try { (getChartRef.current?.() ?? chartsRef.current[0]?.())?.resize?.() } catch { /* 图表已卸载则忽略 */ }
      })
      return () => cancelAnimationFrame(raf)
    }
    const dialog = dialogRef.current
    if (!dialog) return
    if (!dialog.open) dialog.showModal()
    let lateTimer = 0
    const resize = () => {
      try { (getChartRef.current?.() ?? chartsRef.current[0]?.())?.resize?.() } catch { /* 忽略过渡期间的已销毁实例 */ }
    }
    const raf = requestAnimationFrame(() => {
      requestAnimationFrame(resize)
      lateTimer = window.setTimeout(resize, 120)
    })
    window.addEventListener('resize', resize)
    return () => {
      cancelAnimationFrame(raf)
      window.clearTimeout(lateTimer)
      window.removeEventListener('resize', resize)
      if (dialog.open) dialog.close()
    }
  }, [maximized])

  const actions = (
    <div className="wh-chart-tool-group" role="group" aria-label={t('chartTools.group')}>
      {extra}
      <span
        className={`wh-chart-tool-feedback${feedback ? ' is-visible' : ''}${feedback === 'err' ? ' is-error' : ''}`}
        role="status"
        aria-live="polite"
      >
        {feedback === 'ok' ? t('chartTools.copied') : feedback === 'err' ? t('chartTools.copyFail') : ''}
      </span>
      <button
        ref={maxButtonRef}
        type="button"
        className="wh-chart-tool-btn"
        title={maximized ? t('chartTools.restore') : t('chartTools.maximize')}
        aria-label={maxLabel}
        aria-pressed={maximized}
        onClick={toggleMax}
      >
        {maximized ? <FullscreenExitOutlined aria-hidden="true" /> : <FullscreenOutlined aria-hidden="true" />}
      </button>
      <button
        type="button"
        className={`wh-chart-tool-btn${feedback === 'ok' ? ' is-ok' : feedback === 'err' ? ' is-err' : ''}`}
        title={t('chartTools.copy')}
        aria-label={copyLabel}
        onClick={handleCopy}
      >
        {feedback === 'ok'
          ? <CheckOutlined aria-hidden="true" />
          : feedback === 'err'
            ? <ExclamationCircleOutlined aria-hidden="true" />
            : <CopyOutlined aria-hidden="true" />}
      </button>
    </div>
  )

  const cardClass = [
    'wh-chart-card',
    maximized ? 'wh-chart-card--maximized' : '',
    className || '',
  ].filter(Boolean).join(' ')
  const card = (
    <CardBase
      {...rest}
      title={title}
      extra={actions}
      className={cardClass}
      style={maximized ? { ...style, height: '100%', margin: 0 } : style}
      bodyStyle={maximized
        ? { ...mergedBodyStyle, flex: '1 1 auto', minHeight: 0, height: 'auto', overflow: 'hidden' }
        : mergedBodyStyle}
    >
      <ChartCardContext.Provider value={registerChart}>
        {children}
      </ChartCardContext.Provider>
    </CardBase>
  )
  if (!maximized) return card

  const placeholderHeight = style?.height ?? 320
  const onDialogCancel = (event: SyntheticEvent<HTMLDialogElement>) => {
    event.preventDefault()
    closeMax()
  }
  const onDialogClick = (event: ReactMouseEvent<HTMLDialogElement>) => {
    if (event.target === event.currentTarget) closeMax()
  }
  return (
    <>
      <div aria-hidden="true" style={{ height: placeholderHeight, width: '100%' }} />
      {createPortal(
        <dialog
          ref={dialogRef}
          className="wh-chart-dialog"
          data-chart-max-dialog=""
          aria-label={label}
          onCancel={onDialogCancel}
          onClick={onDialogClick}
          style={{
            '--wh-glass-card': palette.panel,
            '--wh-glass-blur-card': '0px',
          } as CSSProperties}
        >
          {card}
        </dialog>,
        document.body,
      )}
    </>
  )
}
