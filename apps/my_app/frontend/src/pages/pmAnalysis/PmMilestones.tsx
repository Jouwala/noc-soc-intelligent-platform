/* ============================================================================
 * PM 执行分析 —— Workflow 里程碑条（页面 KPI 之上）
 * ============================================================================
 *
 * 顺序**严格对齐 eFlow 的 Workflow History**（`queryAllSteps`，payload
 * `eflow-pm-task`），由后端 `pm_workflow_service._MILESTONE_DEFS` 给出：
 *
 *   Create → Schedule → Accept → Process → PMManagerApprove
 *          → FLMLeaderApprove → Closed
 *
 * 视觉与交互统一复用 `components/WorkflowStageStrip.tsx`（WO 页同款卡片式
 * 步骤条）。本文件只做 PM 数据到共享模型的适配：
 *
 *   - 主数字 = `waiting`（当前滞留），占比 = waiting ÷ inFlight
 *   - `done`（已完成 / 走过该节点）在右侧明细位单独显示并可点击
 *   - `waiting_max_days`（无滞留时退回 `avg_days` 平均停留）作为底部信息
 *   - 点击主数字/卡片 → 当前滞留明细；点击已完成 → 走过该节点的明细
 *   - Closed 是终态：主数字显示 done，点击仍走原来的已关闭下钻
 *
 * 数字关系见后端 `_milestones()` 的 docstring。
 * ========================================================================== */

import type { ReactNode } from 'react'
import {
  AuditOutlined, CalendarOutlined, CheckCircleOutlined, FileAddOutlined,
  InboxOutlined, SafetyCertificateOutlined, ToolOutlined,
} from '@ant-design/icons'

import WorkflowStageStrip, {
  type WorkflowStageItem,
} from '../../components/WorkflowStageStrip'
import { useI18n } from '../../i18n'
import { fmtDays, type Milestone, type MilestoneKey } from './pmTypes'

/** 里程碑显示名 → i18n key。显式 switch（动态拼 key 会被 check:i18n 拦下） */
export function milestoneLabelKey(k: MilestoneKey): string {
  switch (k) {
    case 'created': return 'pm.ms.created'
    case 'scheduled': return 'pm.ms.scheduled'
    case 'accepted': return 'pm.ms.accepted'
    case 'processed': return 'pm.ms.processed'
    case 'pm_approved': return 'pm.ms.pmApproved'
    case 'flm_approved': return 'pm.ms.flmApproved'
    case 'closed': return 'pm.ms.closed'
  }
}

/** 下钻类型，与后端 `drill_workflow` 的 kind 同值 */
export type MsKind = 'arrived' | 'current' | 'done'

/** 阶段图标：按流程动作取意象（创建/排期/受理/处理/两级审批/关闭） */
const MILESTONE_ICON: Record<MilestoneKey, ReactNode> = {
  created: <FileAddOutlined />,
  scheduled: <CalendarOutlined />,
  accepted: <InboxOutlined />,
  processed: <ToolOutlined />,
  pm_approved: <AuditOutlined />,
  flm_approved: <SafetyCertificateOutlined />,
  closed: <CheckCircleOutlined />,
}

/** 复用 WO 既有阶段配色 class（紫→蓝→青→橙→橙红→青绿→绿），不改 WO 规则 */
const MILESTONE_TONE: Record<MilestoneKey, string> = {
  created: 'wf-stage--reassign',
  scheduled: 'wf-stage--waitAccept',
  accepted: 'wf-stage--arriveSite',
  processed: 'wf-stage--waitProcess',
  pm_approved: 'wf-stage--waitConfirmFO',
  flm_approved: 'wf-stage--waitConfirm',
  closed: 'wf-stage--closed',
}

interface Props {
  milestones: Milestone[]
  total: number
  inFlight: number
  /** 等待该节点下一环节的明细 */
  onWaiting: (key: MilestoneKey, at: { x: number; y: number }) => void
  /** 走到该节点的明细 */
  onDone: (key: MilestoneKey, at: { x: number; y: number }) => void
  /** Closed 节点的已完成数（kind=done） */
  onClosed: (at: { x: number; y: number }) => void
}

export default function PmMilestones({
  milestones, total, inFlight, onWaiting, onDone, onClosed,
}: Props) {
  const { t } = useI18n()

  const items: WorkflowStageItem[] = milestones.map(m => ({
    key: m.key,
    label: t(milestoneLabelKey(m.key)),
    toneClass: MILESTONE_TONE[m.key],
    icon: MILESTONE_ICON[m.key],
    waiting: m.waiting,
    done: m.done,
    terminal: m.key === 'closed',
    // 最长等待：只有真有人卡着才显示；已离开环节给平均停留作参照（与旧版一致）
    footNote: m.waiting_max_days != null
      ? t('pm.ms.longest', { d: fmtDays(m.waiting_max_days) })
      : m.avg_days != null
        ? t('pm.ms.avg', { d: fmtDays(m.avg_days) })
        : null,
  }))

  return (
    <WorkflowStageStrip
      title={t('pm.ms.title')}
      extra={<>{t('pm.ms.summary', { n: total, inFlight })} · {t('pm.ms.hint')}</>}
      items={items}
      inFlight={inFlight}
      emptyText={t('pm.ms.empty')}
      waitingLabel={t('pm.ms.waiting')}
      onWaiting={(key, at) => onWaiting(key as MilestoneKey, at)}
      onDone={(key, at) => onDone(key as MilestoneKey, at)}
      onTerminal={(_, at) => onClosed(at)}
    />
  )
}
