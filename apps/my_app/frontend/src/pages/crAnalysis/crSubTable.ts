import { foldTableText, matchesAllTableTerms } from '../pmAnalysis/pmTableSearch'
import type { SubRow } from './crTypes'

/** 五列都按固定像素分配；表宽取合计值，宽屏不再把余量全塞给 NE Type。 */
export const SUB_COLUMN_WIDTHS = { category: 220, neType: 240, applicant: 280, total: 130, executed: 130 } as const
export type SubColumnWidths = typeof SUB_COLUMN_WIDTHS
export const SUB_TABLE_WIDTH = Object.values(SUB_COLUMN_WIDTHS).reduce((a, b) => a + b, 0)

export function subApplicant(row: SubRow) {
  return row.creator_name || row.creator
}

export function subApplicantOptions(rows: SubRow[]) {
  return [...new Set(rows.map(subApplicant).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' }))
}

/**
 * 全量结果上的搜索与列过滤；先过滤再由表格分页。
 * 搜索复用统一检索口径（忽略大小写/重音、按空白分词、跨列 AND）；
 * 申请人以展示名或原始工号匹配，避免同名人或工号回退时漏行。
 */
export function filterSubRows(
  rows: SubRow[], query: string, applicant: string, neType = '', category = '',
) {
  return rows.filter(r => matchesAllTableTerms([
    r.category, r.sub_category, subApplicant(r), r.creator, r.total, r.executed,
  ], query)
    && filterSubApplicant(r, applicant)
    && filterSubNeType(r, neType)
    && filterSubCategory(r, category))
}

/** 类别列过滤：与 ColumnFilterControl 的包含文本口径一致（忽略大小写/重音）。 */
export function filterSubCategory(row: SubRow, value: string) {
  const term = foldTableText(value)
  return !term || foldTableText(row.category).includes(term)
}

/** 申请人列过滤：包含匹配展示名或原始工号，两者任一命中都保留。 */
export function filterSubApplicant(row: SubRow, value: string) {
  const term = foldTableText(value)
  return !term
    || foldTableText(subApplicant(row)).includes(term)
    || foldTableText(row.creator || '').includes(term)
}

/** 设备类型列过滤：包含匹配，忽略大小写/重音，仅使用原始 NE Type 文本。 */
export function filterSubNeType(row: SubRow, value: string) {
  const term = foldTableText(value)
  return !term || foldTableText(row.sub_category).includes(term)
}
