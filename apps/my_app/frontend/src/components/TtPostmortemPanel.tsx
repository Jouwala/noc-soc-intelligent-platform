/**
 * TT 复盘报告生成面板 —— 嵌入 EflowQa 页面。
 *
 * 功能：输入 TT 单号 → 调用 /api/eflow-qa/_tt_postmortem/{tt_no} → 展示
 *   - SLA 超期告警条（is_breached / 超期多久 / 超期归因）
 *   - TT 单信息（含 建单人 / FO 接单人 / FO 填报人 / 关单人 等**责任人**）
 *   - ⏱ 时间都花哪了（分段耗时 + 占比 + 责任方 + 瓶颈定位）
 *   - ① 里程碑时间轴（每跳的 时间 / 执行方 / 操作人 / 数据来源；缺失标红、未证实标金）
 *   - ② 该做的动作 · 实际做的动作（契约必需 vs 实际执行，三态：已执行/未证实/未执行）
 *   - ③ 系统判定根因 vs NOC 填写根因（+ 同站历史告警指纹）
 *   - ④ 改进建议
 *   - "下载 Markdown 报告"按钮（POST /_tt_postmortem_export_md/{tt_no} → Blob 下载）
 *
 * 2026-12-09 用户定稿：面板**不再展示**③偏离清单 / ⑤派单机制 / ⑤b 规则逐条比对 /
 * ⑤c 指派明细 / ⑥阶段时长这五张卡（内容与「责任人」「时间都花哪了」「该做 vs 实做」
 * 三处重复，且规则名/结论是中文上游数据）。完整版仍在 Markdown 导出里（0~7 节）。
 * 说明性注释分两档：
 *   - **常驻**：归属判定依据、`*_detail` 原文、根因错位理由 —— 这些是「为什么这么判」；
 *   - **收进标题旁的问号**：未证实口径、缺失动作清单、以及「时间都花哪了」的
 *     瓶颈 / 未覆盖区间 / 统计窗口 —— 各卡片标题后面挂一个 `?`
 *     （`components/CalcChainNote` 的 `trigger="icon"`），点开在气泡里读。
 *     这类提示**不占行**：不点就只有一个图标，不做常驻展开条、也不占一整行。
 *
 * 不修改 EflowQa 任何已有代码 —— 仅通过 props 传入 onClose（由父级控制显隐）。
 */
import { useCallback, useState } from 'react'
import {
  Alert,
  Button,
  Card,
  Descriptions,
  Drawer,
  Empty,
  Input,
  Space,
  Spin,
  Table,
  Tag,
  Timeline,
  Typography,
  message,
} from 'antd'
import {
  CloseCircleOutlined,
  CloseOutlined,
  DownloadOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
  ExclamationCircleOutlined,
  CheckCircleOutlined,
  QuestionCircleOutlined,
} from '@ant-design/icons'

import { exportTtPostmortemMd, getTtPostmortem } from '../api'
import { useI18n } from '../i18n'
import { evText, nodeTextFromZh, ownerTextFromZh } from '../utils/ttVocab'
import CalcChainNote from './CalcChainNote'

const { Text, Title } = Typography

type Milestone = {
  key: string
  label: string
  // unknown = 未证实：库中取不到该动作的证据，但也不能断定没做
  actor: 'system' | 'human' | 'unknown'
  time: string | null
  time_present: boolean
  source: string
  raw?: string
  detail?: string
  ok?: boolean
  operator?: string | null
  gap_from_prev_s?: number | null
  // none = 无现场动作证据；wo_steps = 有出发/到场/离场明细
  evidence?: 'none' | 'wo_steps' | null
  wo_steps?: { label: string; operator: string | null; time: string | null; source: string }[]
  wo_creator_kind?: string | null
}

type ExpectedAction = {
  key: string
  label: string
  actor: string
  required: boolean
  done: boolean
  // done=已执行 / unproven=未证实 / missing=未执行
  status?: 'done' | 'unproven' | 'missing'
  evidence?: string | null
  time: string | null
  operator?: string | null
  detail?: string
}

type Deviation = {
  code: string
  kind: 'missing' | 'late' | 'out_of_order' | 'data_conflict'
  severity: 'critical' | 'major' | 'minor'
  label: string
  expected: string
  actual: string
  impact: string
}

type SiteHistoryRow = {
  tt_no: string
  alarmcode: string
  codename: string
  reason_type: string
  raised: string | null
  cleared: string | null
  is_self: boolean
}

type TimeSegment = {
  key: string
  label: string
  // 阶段短名：现场响应等待 / 建单时延 / 接单等待 / 告警清除 …
  phase?: string
  phase_label?: string
  owner: string
  owner_kind: string
  seconds: number
  pct: number | null
  from: string | null
  to: string | null
  threshold_s: number | null
  over_threshold: boolean
  over_by_s: number | null
}

type Sla = {
  status: string | null
  is_breached: boolean
  total_s: number | null
  total_text: string | null
  deadline: string | null
  finished_at: string | null
  over_seconds: number | null
  over_source: string | null
  over_text: string | null
  wait_in_hand_s: number | null
  cause: string
}

type People = {
  creator?: string | null
  creator_kind?: string | null
  fo_acceptor?: string | null
  fo_processer?: string | null
  confirmer?: string | null
  last_processer?: string | null
  last_processer_group?: string | null
  wo_no?: string | null
  wo_creator?: string | null
  wo_current_handler?: string | null
  wo_people?: { step: string; operator: string | null; time: string | null; source: string }[]
  by_action?: { action: string; operator: string | null; time: string | null; actor: string; done: boolean }[]
}

type DispatchRuleEval = {
  rule_name: string | null
  status: string | null
  priority: number | null
  description: string | null
  update_time: string | null
  wants_keys: string[]
  miss_keys: string[]
  target: string
  verdict: 'matched' | 'blocked_by_status' | 'not_applicable' | 'unknown_scope'
  why: string
}

type DispatchAnalysis = {
  trigger_step: string
  step_meaning: string
  signature: Record<string, boolean>
  site_subtype: string | null
  alarm_name: string | null
  alarm_code: string | null
  has_wo: boolean
  rules_at_step: DispatchRuleEval[]
  candidate_rules: (string | null)[]
  blocked_rules: {
    rule_name: string | null; status: string | null
    description: string | null; update_time: string | null; priority: number | null
  }[]
  active_candidate_rules: (string | null)[]
  wo_active_rules: (string | null)[]
  other_active_rules: { rule_name: string | null; target: string }[]
  manual_by_design: boolean
  manual_rules: { rule_name: string | null; status: string | null; description: string | null }[]
  wo_capable_active_rules: { rule_name: string | null; wants_keys: string[]; applies: boolean }[]
  fallback_rules: {
    rule_name: string | null; priority: number | null
    status: string | null; description: string | null
  }[]
  overall: string
  conclusion: string
  caveat: string
}

type Report = {
  tt_no: string
  found: boolean
  message?: string
  site?: {
    site_id: string; site_name: string; site_subtype: string | null
    site_class?: string | null; vip_site?: string | null; hub_site?: string | null
    region?: string | null; ne_name?: string | null; moc?: string | null
    site_outage?: string | null
  }
  ticket?: {
    title?: string | null; ticket_type?: string | null
    ticket_severity?: string | null; alarm_severity?: string | null
    alarm_code?: string | null; alarm_name?: string | null
    status?: string | null; domain?: string | null; tt_source?: string | null
    sla_status?: string | null; sla_deadline?: string | null
    fault_duration_time?: string | null; impacted_service?: string | null
    alarm_occur_time?: string | null; alarm_clear_time?: string | null
    created_time?: string | null; last_modified_time?: string | null
    wo_no?: string | null
  }
  people?: People
  sla?: Sla
  time_spent?: {
    total_seconds: number | null
    // 统计窗口：终点取所有已知活动的最晚时间（含现场动作）
    window?: { start?: string | null; end?: string | null }
    segments: TimeSegment[]
    segments_sum_s: number | null
    unaccounted_s: number | null
    unaccounted_note?: string | null
    bottleneck?: TimeSegment | null
    bottleneck_note?: string
    over_threshold_count?: number
  }
  noc_filled?: any
  system_judged?: any
  consistency?: boolean | null
  mismatch_type?: string
  confidence?: 'high' | 'medium' | 'low'
  note?: string
  history_match?: string
  timeline?: Milestone[]
  expected_actions?: ExpectedAction[]
  missing_actions?: { key: string; label: string; actor: string; reason: string }[]
  deviations?: Deviation[]
  site_history?: SiteHistoryRow[]
  timeline_meta?: {
    window?: { start?: string; end?: string }
    total_seconds?: number | null
    stage_count?: number
    done_count?: number
    deviation_count?: number
    max_severity?: string | null
  }
  dispatch_path?: {
    category: string
    explanation: string
    wo_no?: string
    wo_creator?: string
    fo_assign_to?: string
  }
  dispatch_analysis?: DispatchAnalysis
  /** 承接方：IPT（第三方，按设计不建 WO）/ ZTE（自维） */
  dispatch_owner?: string
  /** 归属判定的依据（悬浮说明"为什么判成 IPT/ZTE"） */
  owner_detail?: {
    owner?: string
    owner_label?: string
    is_third_party?: boolean
    evidence?: string[]
  }
  /** 告警码 + 告警名（告警 ID 看不出是什么告警，悬浮/并列显示名字） */
  alarm_code?: string | null
  alarm_name?: string | null
  assignment?: {
    channel?: string | null
    channel_rules?: { rule_name: string | null; priority: number | null }[]
    channel_note?: string
    // 建单环节（TT 层）
    tt_create_assign_to?: string | null
    tt_create_assignee_group?: string | null
    tt_create_operator_group?: string | null
    tt_next_status?: string | null
    tt_current_handler?: string | null
    create_unassigned?: boolean
    create_note?: string | null
    // 工单层（WO）—— 真正落到人的地方
    wo_no?: string | null
    wo_current_handler?: string | null
    wo_create_assign_to?: string | null
    wo_assignee_group?: string | null
    // 结论
    assigned_persons?: string[]
    assigned_groups?: string[]
    effective_scope?: 'person' | 'group' | 'none'
    conclusion?: string
    unassigned?: boolean
    group_pools?: {
      stage: string; rule_name: string | null; priority: number | null
      handler_name: string | null; handler_id: string | null; description: string | null
    }[]
  }
  rules_snapshot?: {
    down_alarm_codes_active: string[]
    down_alarm_codes_stopped: string[]
    active_rule_count: number
    stopped_rule_count: number
  }
  durations?: {
    create_to_accept_seconds?: number | null
    accept_to_process_seconds?: number | null
    process_to_confirm_seconds?: number | null
    total_seconds?: number | null
  }
  suggested_actions?: string[]
}

/* 2026-12-09：偏离清单（③）/ 派单机制（⑤）/ 规则逐条比对（⑤b）/ 指派明细（⑤c）/
   阶段时长（⑥）五张卡已按用户要求从面板撤下，对应的颜色表与枚举映射
   （CATEGORY_COLOR / DISPATCH_OVERALL_COLOR / VERDICT_COLOR / SEVERITY_COLOR
   以及各自的 *LabelKey）一并删除。词条仍留在 i18n 字典里：Markdown 导出与
   NocAnalyst 的旧口径还会引用，且将来若恢复卡片不必重建译文。 */

/** 置信度枚举（后端只发 high / medium / low 三值） */
const confLabelKey = (v?: string): string => {
  switch (v) {
    case 'high': return 'ttPm.conf.high'
    case 'medium': return 'ttPm.conf.medium'
    case 'low': return 'ttPm.conf.low'
    default: return ''
  }
}

/* 告警链路关联方式与 NOC 看板同一套后端取值，直接复用 noc.linkage.* 词条，
   不再造一份键，免得两处译名日后走偏。 */
const linkageLabelKey = (v?: string): string => {
  switch (v) {
    case 'exact': return 'noc.linkage.exact'
    case 'site_fallback': return 'noc.linkage.site_fallback'
    case 'site_reason_fallback': return 'noc.linkage.site_reason_fallback'
    case 'site_fallback_unrelated': return 'noc.linkage.site_fallback_unrelated'
    default: return ''
  }
}

/** 秒 → 人读时长；缺失返回 '-'（不要用 0 冒充"瞬时"）。
    单位走 i18n，所以 t 由调用方注入；组件内用同名 fmtGap 包装，调用点不用改。 */
type TFn = (key: string, params?: Record<string, string | number>) => string
function fmtGapT(t: TFn, sec?: number | null): string {
  if (sec == null) return '-'
  if (sec < 60) return t('ttPm.durSec', { n: sec })
  if (sec < 3600) return t('ttPm.durMin', { n: Math.round(sec / 60) })
  if (sec < 86400) return t('ttPm.durHour', { n: (sec / 3600).toFixed(2) })
  return t('ttPm.durDay', { n: (sec / 86400).toFixed(2) })
}

/** 阶段（_PHASE_LABEL 的 9 个 key）→ 文案键 */
const phaseLabelKey = (v?: string): string => {
  switch (v) {
    case 'detect': return 'ttPm.phase.detect'
    case 'assign': return 'ttPm.phase.assign'
    case 'dispatch': return 'ttPm.phase.dispatch'
    case 'onsite_wait': return 'ttPm.phase.onsite_wait'
    case 'onsite_work': return 'ttPm.phase.onsite_work'
    case 'clear': return 'ttPm.phase.clear'
    case 'handle': return 'ttPm.phase.handle'
    case 'close': return 'ttPm.phase.close'
    case 'other': return 'ttPm.phase.other'
    default: return ''
  }
}

/* 里程碑全名 / 分段短名 / 责任方的中文词表已抽到 utils/ttVocab.ts ——
   noc_analyst 的概览与下钻显示的是同一批后端中文，两边各写一份必然漂移。 */

export default function TtPostmortemPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { t } = useI18n()
  const fmtGap = (sec?: number | null) => fmtGapT(t, sec)
  /** 里程碑名：后端给的是中文硬编码。只有原文正好是标准里程碑名才替换成当前语言，
      「现场·出发」这类带子类型的标签保持原样（替换会丢信息）。 */
  const nodeLabel = (raw?: string | null) => nodeTextFromZh(t, raw)
  const phaseLabel = (phase?: string | null, raw?: string | null) => {
    const k = phaseLabelKey(phase || undefined)
    return k ? t(k) : raw || ''
  }
  const ownerLabel = (v?: string | null) => ownerTextFromZh(t, v)
  const confLabel = (v?: string | null) => {
    const k = confLabelKey(v || undefined)
    return k ? t(k) : v || '-'
  }
  const lnkLabel = (v?: string | null) => {
    const k = linkageLabelKey(v || undefined)
    return k ? t(k) : v || '-'
  }
  /** 分段名按 key 用当前语言重建。后端 key 形如 "{phase}:{目标事件}"，
   *  起点 = 时间上紧邻的前一段的目标事件（首段起点固定为告警发生）。
   *  注意：表格里段是按耗时排序展示的，数组相邻 ≠ 时间相邻，必须按 from 重排。 */
  const segLabel = (r: TimeSegment) => {
    const segs = report?.time_spent?.segments ?? []
    const chrono = [...segs].sort((a, b) => String(a.from || '').localeCompare(String(b.from || '')))
    const idx = chrono.findIndex(s => s.key === r.key && s.from === r.from)
    const parts = r.key.split(':')
    const toKey = parts[1] || ''
    const fromKey = idx <= 0 ? 'alarm_occur' : (chrono[idx - 1]?.key.split(':')[1] || '')
    /* 任何一端认不出来就返回空串，让调用方回落到后端给的原文标签，
       免得拼出「A → 」这种半截文案。 */
    if (idx < 0 || !toKey || !fromKey) return ''
    const fromText = evText(t, fromKey, 'short')
    const toText = toKey === 'tail' ? t('ttPm.short.tail') : evText(t, toKey, 'short')
    if (!fromText || !toText) return ''
    return `${fromText} → ${toText}`
  }
  const [ttNo, setTtNo] = useState('')
  const [loading, setLoading] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [report, setReport] = useState<Report | null>(null)
  const [error, setError] = useState('')

  const run = useCallback(async () => {
    const clean = ttNo.trim().toUpperCase()
    if (!clean) return
    setLoading(true)
    setError('')
    try {
      const r = await getTtPostmortem(clean)
      setReport(r.data as Report)
    } catch (e: any) {
      setError(e?.response?.data?.detail || e?.message || t('ttPm.queryFailed'))
      setReport(null)
    } finally {
      setLoading(false)
    }
  }, [ttNo])

  const exportMd = useCallback(async () => {
    if (!report?.found) return
    setExporting(true)
    try {
      const r = await exportTtPostmortemMd(report.tt_no)
      const blob = new Blob([r.data.content], { type: 'text/markdown;charset=utf-8' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = r.data.filename
      a.click()
      URL.revokeObjectURL(url)
      message.success(t('ttPm.downloaded', { f: r.data.filename }))
    } catch (e: any) {
      message.error(t('ttPm.downloadFailed', { msg: e?.response?.data?.detail || e?.message }))
    } finally {
      setExporting(false)
    }
  }, [report, t])

  /* 「Handled by」这一格要同时回答两件事：承接方分类（ZTE 自维 / IPT 第三方）
     与工单实际落到了谁手里。只有分类标签时，有 WO 的单看起来像"没人接"。
     两个值都只读后端已解析好的字段，前端不另做归属判断：
       - wo_no   → `ticket.wo_no`（build_tt_postmortem 的 ticket 块）
       - 处理人  → WO 层解析出的 `assignment.assigned_persons`（已去重、带工号）；
                   时间轴子视图构建失败时退回 `eflow_wo.current_handler` 原文 */
  const woNo = report?.ticket?.wo_no || null
  const woWho = (report?.assignment?.assigned_persons || []).join(', ')
    || report?.people?.wo_current_handler || ''

  /* 「② 该做 vs 实做」标题上的问号里装两段说明：未证实口径、缺失动作清单。
     2026-12-09 定稿：这类提示不再各占一行，统一收进标题旁的 ?（CalcChainNote icon 形态），
     点开才显示，不点就只有一个 icon。 */
  const hasUnproven = (report?.expected_actions || [])
    .some(a => (a.status || (a.done ? 'done' : 'missing')) === 'unproven')
  const missingActions = report?.missing_actions || []
  const actSections = [
    ...(hasUnproven ? [{
      title: t('ttPm.unprovenAlert'),
      lines: [
        `${t('ttPm.unprovenDesc')}fe_robot${t('ttPm.unprovenDesc2')}${t('ttPm.unprovenDesc3')}。`,
        t('ttPm.unprovenTip'),
      ],
    }] : []),
    ...(missingActions.length ? [{
      title: t('ttPm.missingCount', { n: missingActions.length }),
      lines: missingActions.map(m => `${nodeLabel(m.label)}：${m.reason}`),
    }] : []),
  ]

  /* 「⏱ 时间都花哪了」标题上的问号：瓶颈定位 / 未覆盖区间 / 统计窗口。
     同样是 icon 形态 —— 三段都是长句，常驻会把这卡片撑得比表格还高。 */
  const ts = report?.time_spent
  const segSections = [
    ...(ts?.bottleneck_note ? [{
      title: t('ttPm.bottleneckNote'), lines: [ts.bottleneck_note],
    }] : []),
    ...(ts?.unaccounted_note ? [{
      title: t('ttPm.unaccountedTitle'), lines: [ts.unaccounted_note],
    }] : []),
    ...(ts?.window?.start ? [{
      lines: [t('ttPm.statWindow', { a: ts.window.start || '-', b: ts.window.end || '-' })],
    }] : []),
  ]

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={
        <Space>
          <ThunderboltOutlined style={{ color: '#722ed1' }} />
          <span>{t('ttPm.title')}</span>
        </Space>
      }
      width={Math.min(960, typeof window !== 'undefined' ? window.innerWidth - 40 : 960)}
      destroyOnClose
      extra={
        <Button icon={<CloseOutlined />} onClick={onClose} type="text" />
      }
    >
      <Space.Compact style={{ width: '100%' }}>
        <Input
          placeholder={t('ttPm.placeholder')}
          value={ttNo}
          onChange={e => setTtNo(e.target.value)}
          onPressEnter={run}
          allowClear
          size="large"
        />
        <Button type="primary" size="large" icon={<ThunderboltOutlined />} loading={loading} onClick={run}>
          {t('ttPm.generate')}
        </Button>
      </Space.Compact>

      {error && <Alert type="error" showIcon message={error} style={{ marginTop: 12 }} />}

      <Spin spinning={loading} style={{ marginTop: 12 }}>
        {report && !report.found && (
          <Empty description={report.message || t('ttPm.notFound')} />
        )}

        {report && report.found && (
          <div style={{ marginTop: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
            {/* SLA 超期告警条：最重要的复盘结论之一，放在最上面 */}
            {report.sla && (
              <Alert
                type={report.sla.is_breached ? 'error' : 'success'}
                showIcon
                icon={report.sla.is_breached ? <CloseCircleOutlined /> : <CheckCircleOutlined />}
                message={
                  <Space size={8} wrap>
                    <Text strong>SLA {report.sla.status || '-'}</Text>
                    {report.sla.is_breached
                      ? <Tag color="red">{t('ttPm.slaBreached', { d: fmtGap(report.sla.over_seconds) })}</Tag>
                      : <Tag color="green">{t('ttPm.slaOnTime')}</Tag>}
                    {report.sla.total_text && <Tag>{t('ttPm.slaDuration')} {report.sla.total_text}</Tag>}
                    {report.sla.deadline && <Tag>{t('ttPm.slaDeadline')} {report.sla.deadline}</Tag>}
                    {report.sla.over_text && <Text type="secondary">{t('ttPm.slaMargin')} {report.sla.over_text}</Text>}
                  </Space>
                }
                description={report.sla.cause}
              />
            )}

            {/* TT 单信息（含责任人） */}
            <Card size="small" title={
              <Space>
                <Text strong>{report.tt_no}</Text>
                <Tag color="blue">{report.ticket?.ticket_severity}</Tag>
                <Tag>{report.ticket?.status}</Tag>
                <Text type="secondary">{report.site?.site_name}</Text>
                {report.site?.site_subtype && <Tag color="cyan">{report.site.site_subtype}</Tag>}
                {report.site?.vip_site === 'Yes' && <Tag color="gold">VIP</Tag>}
                {report.site?.hub_site === 'Yes' && <Tag color="purple">Hub</Tag>}
              </Space>
            }
              extra={
                <Button icon={<DownloadOutlined />} onClick={exportMd} loading={exporting} size="small">
                  {t('ttPm.downloadMd')}
                </Button>
              }
            >
              {report.ticket?.title && (
                <div style={{ marginBottom: 8 }}>
                  <Text type="secondary">{t('ttPm.fieldTitle')}</Text><Text strong>{report.ticket.title.trim()}</Text>
                </div>
              )}
              <Descriptions size="small" column={3} bordered>
                {/* 告警码与告警名分两格：`ticket.alarm_name` 后端**从来不发**
                    （只有顶层 `alarm_name` 由 resolve_alarm_name() 解析），
                    原先「告警级别」那格实际显示的是 alarm_severity=告警 ID（如 1005001），
                    对读者没有意义。2026-12-09 按要求改成「告警名称」= 告警码对应的名字。 */}
                <Descriptions.Item label={t('ttPm.fAlarmCode')}>{report.ticket?.alarm_code || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fAlarmName')}>{report.alarm_name || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fReasonType')}>{report.system_judged?.reason_type || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fAlarmOccur')}>{report.ticket?.alarm_occur_time || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fAlarmClear')}>{report.ticket?.alarm_clear_time || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fFaultDuration')}>{report.ticket?.fault_duration_time || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fCreated')}>{report.ticket?.created_time || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fLastModified')}>{report.ticket?.last_modified_time || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fImpactedService')}>{report.ticket?.impacted_service || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fSiteClass')}>{report.site?.site_class || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fRegion')}>{report.site?.region || '-'}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fWoNo')}>{report.ticket?.wo_no || <Text type="danger">{t('ttPm.none')}</Text>}</Descriptions.Item>
                <Descriptions.Item label={t('ttPm.fOwner')} span={2}>
                  {/* 不用 antd Space：它会给每个子节点再包一层 .ant-space-item，
                      证据块设不了 flexBasis:100%，会和 Tag 挤在同一行。 */}
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                    <Tag color={report.dispatch_owner === 'IPT' ? 'purple' : 'blue'}>
                      {report.dispatch_owner === 'IPT' ? t('ttPm.ownerIpt') : t('ttPm.ownerZte')}
                    </Tag>
                    {/* 有 WO：直接说清落到谁手里（这一格叫 Handled by，光有分类看不出有人在做） */}
                    {woNo ? (
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {woWho
                          ? t('ttPm.ownerWoDispatched', { no: woNo, who: woWho })
                          : t('ttPm.ownerWoUnassigned', { no: woNo })}
                      </Text>
                    ) : report.dispatch_owner === 'IPT' ? (
                      /* IPT 单按设计不建 WO，说明清楚，避免被误读成"漏派单" */
                      <Text type="secondary" style={{ fontSize: 12 }}>{t('ttPm.ownerIptNoWo')}</Text>
                    ) : (
                      <Text type="danger" style={{ fontSize: 12 }}>{t('ttPm.ownerZteNoWo')}</Text>
                    )}
                    {/* 归属判定依据：原先藏在 ⓘ 的气泡里，鼠标不悬停就看不到；
                        用户定稿改为常驻（这类"为什么这么判"的注释必须能直接读到）。 */}
                    {(report.owner_detail?.evidence?.length ?? 0) > 0 && (
                      <div style={{ flexBasis: '100%', fontSize: 11, color: 'var(--wh-text-3, #8c8c8c)' }}>
                        <span>{t('ttPm.ownerWhy')}</span>
                        <ul style={{ margin: '2px 0 0 16px', padding: 0 }}>
                          {report.owner_detail!.evidence!.map((e, i) => <li key={i}>{e}</li>)}
                        </ul>
                      </div>
                    )}
                  </div>
                </Descriptions.Item>
              </Descriptions>

              {/* 责任人：谁建的 / 谁接的 / 谁处理的 / 谁关的 */}
              {report.people && (
                <div style={{ marginTop: 10 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>{t('ttPm.owners')}</Text>
                  <Descriptions size="small" column={3} bordered style={{ marginTop: 4 }}>
                    <Descriptions.Item label={t('ttPm.pCreator')}>
                      {report.people.creator || '-'}
                      <Tag style={{ marginLeft: 4 }} color={report.people.creator_kind === '系统自动' ? 'default' : 'blue'}>
                        {report.people.creator_kind === '系统自动'
                          ? t('ttPm.auto')
                          : report.people.creator_kind === '人工'
                            ? t('ttPm.actor.human')
                            : report.people.creator_kind}
                      </Tag>
                    </Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pFoAcceptor')}>{report.people.fo_acceptor || '-'}</Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pFoProcesser')}>{report.people.fo_processer || '-'}</Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pConfirmer')}>{report.people.confirmer || '-'}</Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pLastHandler')}>{report.people.last_processer || '-'}</Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pHandlerGroup')}>{report.people.last_processer_group || '-'}</Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pWoCreator')}>{report.people.wo_creator || '-'}</Descriptions.Item>
                    <Descriptions.Item label={t('ttPm.pWoHandler')}>{report.people.wo_current_handler || '-'}</Descriptions.Item>
                  </Descriptions>
                </div>
              )}

              {/* WO 现场动作责任人（有 WO 才有） */}
              {report.people?.wo_people && report.people.wo_people.length > 0 && (
                <div style={{ marginTop: 10 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>{t('ttPm.pOnsiteOwners')}</Text>
                  <Table
                    size="small"
                    rowKey={(r) => `${r.step}-${r.time}-${r.operator}`}
                    style={{ marginTop: 4 }}
                    pagination={false}
                    dataSource={report.people.wo_people}
                    columns={[
                      { title: t('ttPm.colStep'), dataIndex: 'step', width: 110 },
                      { title: t('ttPm.colTime'), dataIndex: 'time', width: 175, render: (v: string | null) => v || '-' },
                      { title: t('ttPm.colOperator'), dataIndex: 'operator', render: (v: string | null) => v || '-' },
                      { title: t('ttPm.colSource'), dataIndex: 'source', width: 200, render: (v: string) => <Text type="secondary" style={{ fontSize: 11 }}>{v}</Text> },
                    ]}
                  />
                </div>
              )}
            </Card>

            {/* 时间都花哪了 —— 复盘重点 */}
            {report.time_spent?.segments && report.time_spent.segments.length > 0 && (
              <Card size="small" title={
                <Space size={4}>
                  <Text strong>{t('ttPm.segTitle')}</Text>
                  <Tag color="blue">{t('ttPm.totalElapsed')} {fmtGap(report.time_spent.total_seconds)}</Tag>
                  {(report.time_spent.over_threshold_count ?? 0) > 0 && (
                    <Tag color="red">{t('ttPm.overThrCount', { n: report.time_spent.over_threshold_count ?? 0 })}</Tag>
                  )}
                  {segSections.length > 0 && (
                    <CalcChainNote
                      trigger="icon"
                      title={t('ttPm.segNoteTitle')}
                      sections={segSections}
                    />
                  )}
                </Space>
              }>
                <Table
                  size="small"
                  rowKey="key"
                  pagination={false}
                  dataSource={report.time_spent.segments}
                  columns={[
                    {
                      title: t('ttPm.colPhase'), dataIndex: 'label',
                      render: (v: string, r: TimeSegment) => (
                        <Space size={4} wrap>
                          {r.phase_label && <Tag color="geekblue">{phaseLabel(r.phase, r.phase_label)}</Tag>}
                          <Text strong={r.key === report.time_spent?.bottleneck?.key}>{segLabel(r) || v}</Text>
                        </Space>
                      ),
                    },
                    {
                      title: t('ttPm.colElapsed'), dataIndex: 'seconds', width: 120,
                      defaultSortOrder: 'descend',
                      sorter: (a: TimeSegment, b: TimeSegment) => a.seconds - b.seconds,
                      render: (v: number) => <Text strong>{fmtGap(v)}</Text>,
                    },
                    {
                      title: t('ttPm.colPct'), dataIndex: 'pct', width: 150,
                      render: (v: number | null) => (
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <div style={{
                            height: 8, borderRadius: 4, background: '#1677ff',
                            width: `${Math.max(2, Math.min(100, v ?? 0))}%`, maxWidth: 80,
                          }} />
                          <Text type="secondary" style={{ fontSize: 12 }}>{v ?? 0}%</Text>
                        </div>
                      ),
                    },
                    {
                      title: t('ttPm.colOwner'), dataIndex: 'owner', width: 200,
                      render: (v: string) => v ? <Tag color={v === '系统/流程' ? 'default' : 'blue'}>{ownerLabel(v)}</Tag> : '-',
                    },
                    {
                      title: t('ttPm.colOverThr'), dataIndex: 'over_threshold', width: 150,
                      render: (v: boolean, r: TimeSegment) => (
                        v
                          ? <Tag color="red">{t('ttPm.overBy', { d: fmtGap(r.over_by_s) })}</Tag>
                          : (r.threshold_s ? <Tag color="green">{t('ttPm.normal')}</Tag> : <Text type="secondary">—</Text>)
                      ),
                    },
                  ]}
                />
              </Card>
            )}

            {/* 里程碑时间轴 */}
            {report.timeline && report.timeline.length > 0 && (
              <Card size="small" title={t('ttPm.tlTitle', { d: report.timeline_meta?.done_count ?? 0, s: report.timeline_meta?.stage_count ?? 0 })}>
                <Timeline
                  items={report.timeline.map(m => {
                    const missing = !m.time_present
                    // 未证实（unknown）用金色问号，区别于"缺失"（红）与"有证据"（蓝/绿）
                    const unproven = m.actor === 'unknown'
                    return {
                      color: missing ? (unproven ? 'gold' : 'red') : m.actor === 'human' ? 'blue' : 'green',
                      dot: missing
                        ? (unproven ? <QuestionCircleOutlined /> : <CloseCircleOutlined />)
                        : undefined,
                      children: (
                        <div style={{ opacity: missing ? 0.85 : 1 }}>
                          <Space size={6} wrap>
                            <Text strong={!missing} delete={missing}>{nodeLabel(m.label)}</Text>
                            <Tag color={m.actor === 'human' ? 'blue' : unproven ? 'gold' : 'green'}>
                              {m.actor === 'human' ? t('ttPm.actor.human') : unproven ? t('ttPm.actor.unknown') : t('ttPm.actor.system')}
                            </Tag>
                            <Text code style={{ fontSize: 12 }}>{m.time || t('ttPm.missingParen')}</Text>
                            {m.gap_from_prev_s != null && (
                              <Text type="secondary" style={{ fontSize: 12 }}>
                                {t('ttPm.gapFromPrev', { d: fmtGap(m.gap_from_prev_s) })}
                              </Text>
                            )}
                            {m.operator && <Tag>{m.operator}</Tag>}
                          </Space>
                          {m.detail && (
                            <div style={{ fontSize: 12, color: 'var(--wh-text-2, #666)', marginTop: 2 }}>
                              {m.detail}
                            </div>
                          )}
                          {!missing && (
                            <div style={{ fontSize: 11, color: 'var(--wh-text-3, #999)' }}>
                              {t('ttPm.sourceOf')}{m.source}
                            </div>
                          )}
                          {/* 原文（*_detail 的原始文本）常驻展开：Tooltip 里的长文本
                              复制不了、移动端也读不到，而复盘恰恰要靠它核对解析是否走样。 */}
                          {!missing && m.raw && (
                            <div style={{
                              fontSize: 11, color: 'var(--wh-text-3, #999)', marginTop: 2,
                              whiteSpace: 'pre-wrap', wordBreak: 'break-word',
                              fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
                            }}>
                              {t('ttPm.raw')} {m.raw}
                            </div>
                          )}
                        </div>
                      ),
                    }
                  })}
                />
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {t('ttPm.tlWindow', { a: report.timeline_meta?.window?.start || '-', b: report.timeline_meta?.window?.end || '-', c: fmtGap(report.timeline_meta?.total_seconds) })}
                </Text>
              </Card>
            )}

            {/* 应做 vs 实做 */}
            {report.expected_actions && report.expected_actions.length > 0 && (
              <Card size="small" title={
                <Space size={4}>
                  <Text strong>{t('ttPm.actTitle')}</Text>
                  {actSections.length > 0 && (
                    <CalcChainNote
                      trigger="icon"
                      title={t('ttPm.actHintTitle')}
                      sections={actSections}
                    />
                  )}
                </Space>
              }>
                <Table
                  size="small"
                  rowKey="key"
                  pagination={false}
                  dataSource={report.expected_actions}
                  columns={[
                    { title: t('ttPm.colMilestone'), dataIndex: 'label', width: 130, render: (v: string) => nodeLabel(v) },
                    {
                      title: t('ttPm.colContract'), dataIndex: 'required', width: 70,
                      render: (v: boolean) => <Tag color={v ? 'purple' : 'default'}>{v ? t('ttPm.required') : t('ttPm.conditional')}</Tag>,
                    },
                    {
                      title: t('ttPm.colShould'), dataIndex: 'key', width: 80,
                      render: () => <Tag color="blue">{t('ttPm.shouldRun')}</Tag>,
                    },
                    {
                      title: t('ttPm.colActual'), dataIndex: 'status', width: 104,
                      render: (v: ExpectedAction['status'], r: ExpectedAction) => {
                        const st = v || (r.done ? 'done' : 'missing')
                        if (st === 'done') return <Tag color="green" icon={<CheckCircleOutlined />}>{t('ttPm.done')}</Tag>
                        if (st === 'unproven') {
                          return <Tag color="gold" icon={<QuestionCircleOutlined />}>{t('ttPm.unproven')}</Tag>
                        }
                        return <Tag color="red" icon={<CloseCircleOutlined />}>{t('ttPm.notDone')}</Tag>
                      },
                    },
                    { title: t('ttPm.colTime'), dataIndex: 'time', width: 165, render: (v: string | null) => v || <Text type="danger">-</Text> },
                    { title: t('ttPm.colOperator'), dataIndex: 'operator', width: 170, render: (v: string | null) => v || '-' },
                  ]}
                />
              </Card>
            )}

            {/* ③ 一致性判定（原 ④；③偏离 / ⑤派单 / ⑤b规则 / ⑤c指派 / ⑥阶段时长
                五张卡 2026-12-09 按用户要求撤下，编号顺延为 ① ② ③ ④） */}
            <Card size="small" title={
              <Space>
                <Text strong>{t('ttPm.consTitle')}</Text>
                {report.consistency === false && (
                  <Tag color="red" icon={<ExclamationCircleOutlined />}>{report.mismatch_type}</Tag>
                )}
                {report.consistency === true && (
                  <Tag color="green" icon={<CheckCircleOutlined />}>{t('ttPm.consistent')}</Tag>
                )}
                {report.consistency == null && <Tag color="default">{t('ttPm.needReview')}</Tag>}
                <Tag>{t('ttPm.confidence', { c: confLabel(report.confidence) })}</Tag>
              </Space>
            }>
              {/* 判定理由原先挂在红色 Tag 的 Tooltip 上（不悬停看不到），现常驻。
                  这是一句"为什么判成错位"的结论，属于必须能直接读到的注释。 */}
              {report.consistency === false && report.note && (
                <Alert
                  type="warning"
                  showIcon
                  style={{ marginBottom: 8 }}
                  message={report.note}
                />
              )}
              <Descriptions size="small" column={1} bordered>
                <Descriptions.Item label={t('ttPm.nocFilled')}>{report.noc_filled?.root_cause} / {report.noc_filled?.sub_root_cause}</Descriptions.Item>
                {/* 旧写法把插值放在字符串属性里，花括号不展开、界面会显示字面量；改为 JSX 表达式。 */}
                <Descriptions.Item label={t('ttPm.sysJudged', { linkage: lnkLabel(report.system_judged?.linkage) })}>
                  {report.system_judged?.fault_domain}{t('ttPm.sysBasis', { b: report.system_judged?.basis || '-' })}
                </Descriptions.Item>
                {report.history_match && (
                  <Descriptions.Item label={t('ttPm.historyMatch')}>{report.history_match}</Descriptions.Item>
                )}
              </Descriptions>

              {/* 同站历史告警指纹：判定「反复同源故障」的关键佐证 */}
              {report.site_history && report.site_history.length > 0 && (
                <div style={{ marginTop: 10 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {t('ttPm.siteHistTitle')}
                  </Text>
                  <Table
                    size="small"
                    rowKey={(r) => `${r.tt_no}-${r.alarmcode}-${r.raised}`}
                    style={{ marginTop: 6 }}
                    pagination={false}
                    dataSource={report.site_history}
                    columns={[
                      {
                        title: 'TT', dataIndex: 'tt_no', width: 165,
                        render: (v: string, r: SiteHistoryRow) => (
                          <Space size={4}>
                            <Text code style={{ fontSize: 12 }}>{v}</Text>
                            {r.is_self && <Tag color="blue">{t('ttPm.thisTicket')}</Tag>}
                          </Space>
                        ),
                      },
                      { title: t('ttPm.fAlarmCode'), dataIndex: 'alarmcode', width: 80 },
                      { title: 'codename', dataIndex: 'codename', width: 150 },
                      {
                        title: 'reason_type', dataIndex: 'reason_type', width: 100,
                        render: (v: string) => <Tag color={v === 'TRM' ? 'orange' : 'default'}>{v}</Tag>,
                      },
                      { title: t('ttPm.colRaised'), dataIndex: 'raised', width: 165 },
                      { title: t('ttPm.colCleared'), dataIndex: 'cleared', width: 165 },
                    ]}
                  />
                </div>
              )}
            </Card>

            {/* 建议 */}
            {report.suggested_actions && report.suggested_actions.length > 0 && (
              <Card size="small" title={t('ttPm.suggTitle')}>
                <ul style={{ marginBottom: 0, paddingLeft: 20 }}>
                  {report.suggested_actions.map((s, i) => <li key={i}>{s}</li>)}
                </ul>
              </Card>
            )}

            <Space>
              <Button icon={<ReloadOutlined />} onClick={run}>{t('ttPm.regenerate')}</Button>
            </Space>
          </div>
        )}
      </Spin>
    </Drawer>
  )
}
