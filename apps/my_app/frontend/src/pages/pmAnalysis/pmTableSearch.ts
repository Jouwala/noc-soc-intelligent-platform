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
