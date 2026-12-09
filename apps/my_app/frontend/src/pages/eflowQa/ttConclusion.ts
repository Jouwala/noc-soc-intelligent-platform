/**
 * 「TT 快速分析」结论卡片的展示裁剪。
 *
 * 后端 `backend/services/eflow_rules/tt_rule_evidence.py::render_local_conclusion`
 * 会生成 4 节：1 工单关键字段 / 2 判定结论 / 3 规则来源与责任人 / 4 处置建议。
 * 页面按 2026-12-09 的需求只保留前两节：
 * - 第 3 节内容（规则表文件、维护人、工单处理人、推单规则）下面「规则命中证据」块
 *   已经逐项给出且可下载，结论里再写一遍是重复；
 * - 第 4 节「处置建议」是人工判断，工具只提供数据，不再由页面给动作建议。
 * 因此第 3 节起（含第 4 节）整段不渲染。
 *
 * 另一个问题是英文标题里拼接了中文（`### 1. Ticket fields / 工单关键字段`），
 * 英文界面下把「 / 中文」后缀去掉；中文标题本身没有该后缀，不受影响。
 */
export function trimTtConclusion(markdown: string, lang: string): string {
  const md = String(markdown || '')
  if (!md) return ''

  // 从「### 3.」或「### 4.」开始整段丢弃（两节都由 render_local_conclusion 生成；
  // 第 3 节可能因缺规则表/处理人而整节省略，所以两节都要判断）。
  const kept: string[] = []
  for (const line of md.split('\n')) {
    if (/^###\s+(?:3|4)\.\s/.test(line)) break
    kept.push(line)
  }

  let out = kept.join('\n').replace(/\s+$/, '')
  if (lang === 'en') {
    // `### 1. Ticket fields / 工单关键字段` → `### 1. Ticket fields`
    out = out.replace(
      /^(#{2,4}\s+\d+\.\s+[^/\n]+?)\s*\/\s*[\u4e00-\u9fff][^\n]*$/gm,
      '$1',
    )
  }
  return out
}
