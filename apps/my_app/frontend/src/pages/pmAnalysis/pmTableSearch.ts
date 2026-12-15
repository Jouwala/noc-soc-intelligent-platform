/** 表格检索的纯函数：与后端 Snag 搜索同口径，前端进度表也复用。 */
export function foldTableText(value: unknown): string {
  return String(value ?? '')
    .normalize('NFKD')
    .toLowerCase()
    .replace(/[\u0300-\u036f]/g, '')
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
