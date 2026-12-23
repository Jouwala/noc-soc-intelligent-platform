/* ============================================================================
 * CR 变更分析 —— Workflow 里程碑条（页面顶部）
 * ============================================================================
 *
 * 顺序**严格对齐 eFlow 的 Workflow History**
 * （`/api/eflow-asset/v1/flow/runtime/queryAllSteps`，payload `eflow-cr`）：
 *
 *   Create → BO/FO Head Approval → Domain TD Approval → CM Head Approval
 *          → Start to Implement → Result Feedback → Closed
 *
 * 视觉与交互统一复用 `components/WorkflowStageStrip.tsx`（WO 页同款卡片式
 * 步骤条：序号 + 图标、阶段名、大数字 + 占比、进度条、底部信息、箭头、
 * 响应式列数、hover 说明与键盘下钻）。本文件只做 CR 数据到共享模型的适配：
 *
 *   - 主数字 = `waiting`（当前卡在该节点、等下一环节的 CR 数），占比 = waiting ÷ inFlight
 *   - `done`（已完成 / 走过该节点）在右侧明细位单独显示并可点击
 *   - `waiting_max_days` 作为底部信息，瓶颈（waiting 最大的非终态阶段）高亮
 *   - 点击主数字/卡片 → 当前滞留明细；点击已完成 → 走过该节点的明细
 *   - Closed 是终态：主数字显示 done，点击仍走原来的状态下钻
 *
 * 数字关系见后端 `cr_workflow_service._milestones()` 的 docstring。
 * ========================================================================== */

import type { ReactNode } from 'react'
import {
  AuditOutlined, CheckCircleOutlined, CheckSquareOutlined, CommentOutlined,
  FileAddOutlined, SafetyCertificateOutlined, ToolOutlined,
} from '@ant-design/icons'

import WorkflowStageStrip, {
  type WorkflowStageItem,
} from '../../components/WorkflowStageStrip'
import { useI18n } from '../../i18n'
import { fmtDays, type Milestone, type StepKey } from './crTypes'

/** 里程碑显示名 → i18n key。显式 switch（动态拼 key 会被 check:i18n 拦下） */
function milestoneLabelKey(k: Milestone['key']): string {
  switch (k) {
    case 'created': return 'cr.ms.created'
    case 'bo_fo': return 'cr.ms.bo_fo'
    case 'td': return 'cr.ms.td'
    case 'cm': return 'cr.ms.cm'
    case 'implement': return 'cr.ms.implement'
    case 'feedback': return 'cr.ms.feedback'
    case 'closed': return 'cr.ms.closed'
  }
}

/** 阶段图标：按流程动作取意象（创建/审批/实施/反馈/关闭） */
const MILESTONE_ICON: Record<Milestone['key'], ReactNode> = {
  created: <FileAddOutlined />,
  bo_fo: <AuditOutlined />,
  td: <SafetyCertificateOutlined />,
  cm: <CheckSquareOutlined />,
  implement: <ToolOutlined />,
  feedback: <CommentOutlined />,
  closed: <CheckCircleOutlined />,
}

/** 复用 WO 既有阶段配色 class（紫→蓝→青→橙→橙红→青绿→绿），不改 WO 规则 */
const MILESTONE_TONE: Record<Milestone['key'], string> = {
  created: 'wf-stage--reassign',
  bo_fo: 'wf-stage--waitAccept',
  td: 'wf-stage--arriveSite',
  cm: 'wf-stage--waitProcess',
  implement: 'wf-stage--waitConfirmFO',
  feedback: 'wf-stage--waitConfirm',
  closed: 'wf-stage--closed',
}

interface Props {
  milestones: Milestone[]
  total: number
  inFlight: number
  /** 等待该里程碑下一环节的明细（step 为本节点，「等待数」那一格） */
  onWaiting: (step: StepKey, at: { x: number; y: number }) => void
  /** 走到该里程碑的明细（「已完成数」那一格） */
  onDone: (step: StepKey, at: { x: number; y: number }) => void
  /** Closed 里程碑：走状态下钻（终态不在步骤表里） */
  onClosed: (at: { x: number; y: number }) => void
}

export default function CrWorkflowMilestones({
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
    footNote: m.waiting_max_days != null
      ? t('cr.ms.longest', { d: fmtDays(m.waiting_max_days) })
      : null,
  }))

  return (
    <WorkflowStageStrip
      title={t('cr.ms.title')}
      extra={t('cr.ms.summary', { total, open: inFlight })}
      items={items}
      inFlight={inFlight}
      emptyText={t('cr.flow.empty')}
      waitingLabel={t('cr.ms.waiting')}
      onWaiting={(step, at) => onWaiting(step as StepKey, at)}
      onDone={(step, at) => onDone(step as StepKey, at)}
      onTerminal={(_, at) => onClosed(at)}
    />
  )
}
