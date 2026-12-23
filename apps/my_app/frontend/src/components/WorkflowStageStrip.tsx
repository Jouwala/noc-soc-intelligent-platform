/* ============================================================================
 * WorkflowStageStrip —— CR / PM 顶部 Workflow 共用的卡片式步骤条
 * ============================================================================
 *
 * 视觉直接复用 WO/TT 页的 `.wo-workflow` / `.wf-*` 命名空间（见 index.css）：
 * 序号 + 图标、阶段名、大数字 + 占比、进度条、底部信息、节点间 SVG 箭头，
 * hover 说明与键盘操作与 WO 保持同一套交互。CR 与 PM 只是数据语义不同，
 * 因此把「卡片结构 + 响应式列数 + 下钻点击」收敛在这里，两个页面各写一层
 * 很薄的适配器（CrWorkflowMilestones / PmMilestones），避免复制两套实现。
 *
 * 语义（用户确认的推荐口径）：
 *   - 主数字 = waiting（当前卡在该阶段）
 *   - 占比 = waiting ÷ inFlight；inFlight <= 0 时显示「—」（不是 0.0%）
 *   - done（已完成 / 走过该阶段）在数字右侧的明细位单独显示且可点击
 *   - waiting_max_days（最长等待天数）等底部信息由调用方的 footNote 传入
 *   - 瓶颈：非终态阶段里 waiting 最大且 > 0 的阶段（并列都标）
 *   - 终态（Closed）：主数字显示 done，点击走原来的 Closed 下钻
 *
 * 点击语义与旧版一致：点卡片/主数字 → waiting 下钻（waiting 为 0 时不触发）；
 * 点「已完成」→ done 下钻；Closed → 调用方原来的状态下钻。
 *
 * 响应式列数沿用 WO 的 ResizeObserver 方案（不能用媒体查询硬编码：
 * 行末是否画箭头必须与真实列数同源），7 个阶段宽屏一行排布，窄屏均衡折行。
 * 颜色复用 WO 既有阶段配色 class（不改 `.wf-stage--waitAccept` 等规则），
 * 只用 `.workflow-strip` 补充标题 / 瓶颈 / 底部信息等本组件的专属样式。
 * ========================================================================== */

import { useCallback, useRef, useState, type ReactNode } from 'react'
import { Empty, Tooltip } from 'antd'

import { useI18n } from '../i18n'

export interface WorkflowStageItem {
  /** 阶段 key，回调原样带回 */
  key: string
  /** 已翻译的阶段名 */
  label: string
  /** 复用 WO 既有阶段配色 class（如 wf-stage--waitAccept），不新增硬编码色值 */
  toneClass: string
  icon: ReactNode
  /** 当前卡在该阶段的数量（主数字） */
  waiting: number
  /** 已完成 / 走过该阶段的数量 */
  done: number
  /** 终态（Closed）：主数字显示 done，点击触发 onTerminal */
  terminal?: boolean
  /** 已翻译的底部信息（最长等待 / 平均停留等），null 表示不显示 */
  footNote?: ReactNode
}

export interface WorkflowStageStripProps {
  /** 卡片标题（已翻译）；同时作为 region 的可访问名称 */
  title: string
  /** 标题右侧摘要 / 提示（已翻译） */
  extra?: ReactNode
  items: WorkflowStageItem[]
  /** 在途总数，占比分母 */
  inFlight: number
  /** 空态文案（已翻译） */
  emptyText: string
  /** 主数字的语义标签（CR「等待中」/ PM「当前滞留」），用于 tooltip 与 aria */
  waitingLabel: string
  onWaiting: (key: string, at: { x: number; y: number }) => void
  onDone: (key: string, at: { x: number; y: number }) => void
  onTerminal: (key: string, at: { x: number; y: number }) => void
}

type Pt = { x: number; y: number }

const pointOf = (e: React.MouseEvent<HTMLElement>): Pt => ({ x: e.clientX, y: e.clientY })

export default function WorkflowStageStrip({
  title, extra, items, inFlight, emptyText, waitingLabel, onWaiting, onDone, onTerminal,
}: WorkflowStageStripProps) {
  const { t } = useI18n()
  const stageCount = items.length
  const [cols, setCols] = useState(0)
  const roRef = useRef<ResizeObserver | null>(null)

  /* 列数测量：与 WO 页同一套规则（回调 ref 保证空态 → 有数据时重新挂载必触发）。
   * 7 个阶段宽屏一行铺满；更窄时按 3 列 / 2 列与舒适卡宽均衡折行。 */
  const stagesRef = useCallback((el: HTMLDivElement | null) => {
    roRef.current?.disconnect()
    roRef.current = null
    if (!el || stageCount <= 0) return
    let lastW = -1
    const compute = () => {
      const w = el.clientWidth
      if (!w || w === lastW) return
      lastW = w
      const gap = parseFloat(getComputedStyle(el).columnGap || '') || 38
      const MIN_CARD_W = 180
      const DENSE_GAP = 32
      const DENSE_MIN_CARD_W = 96
      let perRow: number
      if (w < 620) perRow = 2
      else if (w < 1000) perRow = 3
      else {
        const singleRowW = (w - (stageCount - 1) * DENSE_GAP) / stageCount
        if (singleRowW >= DENSE_MIN_CARD_W) perRow = stageCount
        else {
          const fit = Math.max(1, Math.floor((w + gap) / (MIN_CARD_W + gap)))
          perRow = Math.min(stageCount, fit, 6)
        }
      }
      setCols(Math.max(1, Math.ceil(stageCount / Math.ceil(stageCount / perRow))))
    }
    compute()
    const ro = new ResizeObserver(compute)
    ro.observe(el)
    roRef.current = ro
  }, [stageCount])

  const effectiveCols = cols || stageCount
  // 瓶颈：非终态里 waiting 最多且 > 0 的阶段（多个并列时都高亮）
  const worst = Math.max(0, ...items.filter(it => !it.terminal).map(it => it.waiting))

  const shareText = (waiting: number) => (
    inFlight > 0 ? `${((waiting / inFlight) * 100).toFixed(1)}%` : '—'
  )

  return (
    <div
      className="wo-workflow workflow-strip"
      role="region"
      aria-label={title}
      data-wf-dense={effectiveCols >= 8 ? '1' : '0'}
      style={{ ['--wf-cols' as any]: effectiveCols }}
    >
      <header className="wf-header">
        <div className="wf-header-main">
          <div className="wf-title">{title}</div>
          {extra && <div className="wf-subtitle">{extra}</div>}
        </div>
      </header>

      {stageCount ? (
        <div className="wf-stages" role="list" ref={stagesRef}>
          {items.map((item, idx) => {
            const isBottleneck = !item.terminal && item.waiting > 0 && item.waiting === worst
            const isLast = idx === stageCount - 1
            const canPrimary = !!item.terminal || item.waiting > 0
            const pct = item.terminal || inFlight <= 0 ? null : (item.waiting / inFlight) * 100
            const share = pct == null ? '—' : `${pct.toFixed(1)}%`
            const primaryAt = (e: React.MouseEvent<HTMLElement>) => {
              const at = pointOf(e)
              if (item.terminal) onTerminal(item.key, at)
              else if (item.waiting > 0) onWaiting(item.key, at)
            }
            const ariaPrimary = item.terminal
              ? t('wfStrip.ariaTerminal', { stage: item.label, done: item.done })
              : item.waiting > 0
                ? t('wfStrip.ariaWaiting', {
                  stage: item.label, label: waitingLabel, waiting: item.waiting, pct: share,
                })
                : t('wfStrip.ariaWaitingNone', {
                  stage: item.label, label: waitingLabel, pct: share,
                })
            const tip = (
              <div style={{ minWidth: 220, lineHeight: 1.6 }}>
                <div style={{ fontWeight: 700, marginBottom: 4 }}>
                  {item.terminal
                    ? t('wfStrip.tipTerminal', { stage: item.label, done: item.done })
                    : t('wfStrip.tipTitle', { stage: item.label, label: waitingLabel, waiting: item.waiting })}
                </div>
                {!item.terminal && (
                  <div>
                    {inFlight > 0
                      ? t('wfStrip.tipShare', {
                        label: waitingLabel, waiting: item.waiting, inFlight, pct: share,
                      })
                      : t('wfStrip.tipNoDenom')}
                  </div>
                )}
                <div>{t('wfStrip.tipDone', { done: item.done })}</div>
                {item.footNote && <div>{item.footNote}</div>}
                <div style={{ opacity: 0.85, marginTop: 4 }}>{t('wfStrip.tipDrill')}</div>
              </div>
            )

            return (
              <Tooltip key={item.key} title={tip} placement="top">
                <article
                  role="listitem"
                  className={[
                    'wf-stage',
                    item.toneClass,
                    isBottleneck ? 'wf-stage--bottleneck' : '',
                    item.terminal ? 'wf-stage--terminal' : '',
                    canPrimary ? 'wf-stage--clickable' : '',
                  ].filter(Boolean).join(' ')}
                  style={{ ['--progress' as any]: `${pct == null ? 0 : pct.toFixed(2)}%` }}
                  tabIndex={canPrimary ? 0 : undefined}
                  aria-label={ariaPrimary}
                  onClick={canPrimary ? primaryAt : undefined}
                  onKeyDown={canPrimary
                    ? e => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        primaryAt(e as unknown as React.MouseEvent<HTMLElement>)
                      }
                    }
                    : undefined}
                >
                  {/* ① 顶部：序号 + 图标（与 WO 同构）；瓶颈时额外给一个文字徽标 */}
                  <div className="wf-top">
                    <div className="wf-number">{String(idx + 1).padStart(2, '0')}</div>
                    <div className="wf-icon" aria-hidden="true">{item.icon}</div>
                    {isBottleneck && (
                      <span className="wf-bottleneck-tag">{t('wfStrip.bottleneck')}</span>
                    )}
                  </div>

                  {/* ② 中部：阶段名 + 主数字（waiting / Closed 为 done）+ 占比 + done 明细 */}
                  <div className="wf-mid">
                    <div className="wf-names">
                      <h3 className="wf-name">{item.label}</h3>
                    </div>
                    <div className="wf-metrics">
                      <div className="wf-figures">
                        <button
                          type="button"
                          className="wf-count-btn"
                          disabled={!canPrimary}
                          aria-label={ariaPrimary}
                          onClick={e => {
                            e.stopPropagation()
                            if (canPrimary) primaryAt(e)
                          }}
                          onKeyDown={e => e.stopPropagation()}
                        >
                          <span className="wf-count">{item.terminal ? item.done : item.waiting}</span>
                        </button>
                        <div className="wf-percent">{share}</div>
                      </div>
                      {!item.terminal && (
                        <ul className="wf-subrows">
                          <li>
                            <button
                              type="button"
                              className="wf-subrow"
                              aria-label={t('wfStrip.ariaDone', { stage: item.label, done: item.done })}
                              onClick={e => {
                                e.stopPropagation()
                                onDone(item.key, pointOf(e))
                              }}
                              onKeyDown={e => e.stopPropagation()}
                            >
                              <span className="wf-subrow-name">{t('wfStrip.done')}</span>
                              <span className="wf-subrow-count">{item.done}</span>
                            </button>
                          </li>
                        </ul>
                      )}
                    </div>
                  </div>

                  {/* ③ 底部：进度条（宽度 = --progress） */}
                  <div className="wf-progress" aria-hidden="true"><span /></div>
                  {/* ④ 进度条下方：最长等待 / 平均停留等底部信息 */}
                  <div className="wf-foot">
                    {item.terminal ? t('wfStrip.done') : item.footNote}
                  </div>

                  {/* 节点间箭头：与 WO 同一个 SVG；行末与最后一格不画，按真实列数判断 */}
                  {!isLast && (idx + 1) % effectiveCols !== 0 && (
                    <svg className="wf-arrow" viewBox="0 0 32 24" aria-hidden="true" focusable="false">
                      <path d="M1 12 H17" fill="none" stroke="currentColor" strokeWidth="6" strokeLinecap="round" />
                      <path d="M16.8 1.6 L30.4 12 L16.8 22.4 Z" fill="currentColor" />
                    </svg>
                  )}
                </article>
              </Tooltip>
            )
          })}
        </div>
      ) : (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={<span style={{ color: 'var(--wf-muted)' }}>{emptyText}</span>}
        />
      )}
    </div>
  )
}
