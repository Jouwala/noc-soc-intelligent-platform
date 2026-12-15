/** 表格检索的纯函数：与后端 Snag 搜索同口径，前端进度表也复用。 */
export function foldTableText(value: unknown): string {
  return String(value ?? '')
    .normalize('NFKD')
    .toLowerCase()
    .replace(/\p{M}/gu, '')
    .replace(/\s+/g, ' ')
    .trim()
}

/** 模糊搜索：忽略大小写与重音，按空白拆词，所有词都要出现在检索文本中。 */
export function matchesAllTableTerms(values: readonly unknown[], query: string): boolean {
  const haystack = foldTableText(values.join(' '))
  return foldTableText(query).split(' ').filter(Boolean).every(token => haystack.includes(token))
}

/** 进度表目前只有县名有真实值：县名同时接受全局模糊搜索和该列的包含过滤。 */
export function filterProgressCounties(
  counties: readonly string[], query: string, countyFilter: string,
): string[] {
  const needle = foldTableText(countyFilter)
  return counties.filter(county => {
    const folded = foldTableText(county)
    return matchesAllTableTerms([county], query) && (!needle || folded.includes(needle))
  })
}

/** 表格单元格是否有可展示的数据；空串、纯空白、null/undefined、空数组都算空。 */
export function hasCellData(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(hasCellData)
  if (value === null || value === undefined) return false
  return typeof value === 'number' ? Number.isFinite(value) : String(value).trim() !== ''
}

export interface SnagVisibilityRow {
  site_name?: unknown; county?: unknown; site_id?: unknown; category?: unknown
  auditor?: unknown; pm_date?: unknown; snag_description?: unknown; check_item?: unknown
  action_taken?: unknown; status?: unknown; spare_needed?: unknown; plan_date?: unknown
  attachments?: readonly unknown[]; wo_num?: unknown; parent_wo_num?: unknown
  assigned_to?: readonly unknown[]; processed_by?: readonly unknown[]
}

/**
 * Snag 表各数据列在当前页是否有真实值。当前页为空时保持全表头，只有返回了行才隐藏整列空列。
 * Photos 必须检查 attachments 数组本身，不能检查 length（0 是有限数字，不是可展示值）。
 */
export function snagColumnVisibility(rows: readonly SnagVisibilityRow[]) {
  const keep = (populated: boolean) => rows.length === 0 || populated
  const any = (pick: (row: SnagVisibilityRow) => unknown) => rows.some(row => hasCellData(pick(row)))
  return {
    site_name: keep(any(row => row.site_name)),
    county: keep(any(row => row.county)),
    site_id: keep(any(row => row.site_id)),
    category: keep(any(row => row.category)),
    auditor: keep(any(row => row.auditor)),
    pm_date: keep(any(row => row.pm_date)),
    snag_description: keep(any(row => row.snag_description || row.check_item)),
    action_taken: keep(any(row => row.action_taken)),
    status: keep(any(row => row.status)),
    spare_needed: keep(any(row => row.spare_needed)),
    plan_date: keep(any(row => row.plan_date)),
    photos: keep(any(row => row.attachments)),
    work_order: keep(any(row => row.wo_num || row.parent_wo_num)),
    assigned: keep(any(row => row.processed_by?.length ? row.processed_by : row.assigned_to)),
  }
}
