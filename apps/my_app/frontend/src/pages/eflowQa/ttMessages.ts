/**
 * TT 分析相关后端 error 文案的英文展示层。
 *
 * 现状：`inspect_tt.py`、`ran_ume_alarm_service.py`、`tt_rule_evidence.py` 的
 * `error` 字段是给人看的中文串（含动态站点名/异常原因），接口不会按
 * `Accept-Language` 翻译。英文界面直接渲染就会露出中文，这里按已知模板翻成英文。
 *
 * 约束：
 * - 只翻「后端固定模板」，认不出的原样返回 —— 最坏是英文界面看到一句中文，
 *   不会变成半截文案或吞掉站点名；
 * - 中文模式完全不经过这里（`lang !== 'en'` 直接返回原文）。
 */
type Rule = [RegExp, (m: RegExpMatchArray) => string]

const EN_RULES: Rule[] = [
  // ran_ume_alarm_service.py
  [/^告警发生时刻非法[:：]\s*(.*)$/, (m) => `Invalid alarm time: ${m[1]}`],
  [/^缺少站点名，无法关联 UME 告警$/, () => 'Missing site name; cannot correlate a UME alarm'],
  [/^UME 历史告警查询失败[:：]\s*(.*)$/, (m) => `UME history query failed: ${m[1]}`],
  [
    /^UME 近期历史中未找到站点 (.+) 在告警时刻附近的告警（可能已滚出保留期或站点名不一致）$/,
    (m) => `No UME alarm found around the alarm time for site ${m[1]} in recent history `
      + '(it may have aged out of the retention window or the site name may differ)',
  ],
  [/^请输入 Alarm Key \/ Alarm ID$/, () => 'Enter an Alarm Key / Alarm ID'],
  [/^UME 未返回该告警$/, () => 'UME did not return this alarm'],
  // eflow_qa.py::tt_ume_suggestion（2026-12-09 域归属与兜底）
  [
    /^该告警属于 iPRAN 传输域（告警键前缀 zte-r22-iprand），RAN UME 中没有这条告警$/,
    () => 'This alarm belongs to the iPRAN transport domain (alarm key prefix zte-r22-iprand); '
      + 'the RAN UME does not carry it',
  ],
  [
    /^该告警属于微波 UME 域（告警键前缀 zte-r22-mw），RAN UME 中没有这条告警$/,
    () => 'This alarm belongs to the microwave UME domain (alarm key prefix zte-r22-mw); '
      + 'the RAN UME does not carry it',
  ],
  [
    /^告警记录中没有 AID，且缺少站点\/发生时刻，无法查询 RAN UME 建议$/,
    () => 'The alarm record has no AID and no site/time; cannot query RAN UME suggestions',
  ],
  [
    /^RAN UME 中未找到该告警（已试 AID \/ 站点名 \/ 站点ID \/ 网元名），已改用告警码建议与同码历史兜底$/,
    () => 'Alarm not found in the RAN UME (tried AID / site name / site ID / NE name); '
      + 'fell back to the alarm-code suggestion and same-code ticket history',
  ],
  // tt_rule_evidence.py / inspect_tt.py
  [
    /^本地 eflow_tt 未找到该工单，推单规则无法判定$/,
    () => 'This TT is not in the local eflow_tt mirror; push order rules cannot judge it',
  ],
  [
    /^本地 eflow_tt 未找到该工单，规则引擎无法判定$/,
    () => 'This TT is not in the local eflow_tt mirror; the rule engine cannot judge it',
  ],
  [/^推单规则匹配失败[:：]\s*(.*)$/, (m) => `Push rule matching failed: ${m[1]}`],
  [/^规则文件信息读取失败[:：]\s*(.*)$/, (m) => `Failed to read rule file info: ${m[1]}`],
  [/^规则匹配失败[:：]\s*(.*)$/, (m) => `Rule matching failed: ${m[1]}`],
  [/^规则未命中$/, () => 'No rule matched'],
  [/^未找到工单 (.+)$/, (m) => `Ticket not found: ${m[1]}`],
  [/^数据库不存在[:：]\s*(.*)$/, (m) => `Database not found: ${m[1]}`],
  [/^数据库里没有 eflow_tt 表$/, () => 'The database has no eflow_tt table'],
  [/^eflow_tt 表里找不到 tt_no 列$/, () => 'The eflow_tt table has no tt_no column'],
]

export function localizeTtMessage(text: unknown, lang: string): string {
  const s = String(text ?? '')
  if (lang !== 'en' || !s) return s
  for (const [re, render] of EN_RULES) {
    const m = s.match(re)
    if (m) return render(m)
  }
  return s
}
