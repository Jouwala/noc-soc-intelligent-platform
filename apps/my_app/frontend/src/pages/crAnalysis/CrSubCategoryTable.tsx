import { useEffect, useMemo, useState } from 'react'
import { Button, Input, Table, Typography } from 'antd'
import { SearchOutlined } from '@ant-design/icons'

import { useI18n } from '../../i18n'
import type { ChartColors } from './crCharts'
import { subCategoryColumns, type OnDrill } from './crColumns'
import {
  filterSubRows, subApplicantOptions, SUB_COLUMN_WIDTHS, SUB_TABLE_WIDTH,
} from './crSubTable'
import type { SubRow } from './crTypes'

const { Text } = Typography

/** CR 子类别表：搜索/列过滤在完整数据上先执行，再交给表格排序与分页。 */
export default function CrSubCategoryTable({ rows, loading, onDrill, C }: {
  rows: SubRow[]
  loading: boolean
  onDrill: OnDrill
  C: ChartColors
}) {
  const { t } = useI18n()
  const [query, setQuery] = useState('')
  const [neType, setNeType] = useState('')
  const [applicant, setApplicant] = useState('')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(12)

  const data = useMemo(() => filterSubRows(rows, query, applicant, neType), [rows, query, applicant, neType])
  const names = useMemo(() => subApplicantOptions(filterSubRows(rows, query, '', neType)), [rows, query, neType])
  const active = query.trim() !== '' || neType.trim() !== '' || applicant !== ''
  const columns = useMemo(() => subCategoryColumns(t, onDrill, C, {
    names, query, applicant, neType, widths: SUB_COLUMN_WIDTHS,
    onQuery: setQuery, onNeType: setNeType, onApplicant: setApplicant,
  }), [t, onDrill, C, names, query, applicant, neType])

  // 修改任一条件（含外部新数据）都先回第一页，避免停在已经不存在的页。
  useEffect(() => { setPage(1) }, [query, neType, applicant, rows])
  const clear = () => { setQuery(''); setNeType(''); setApplicant('') }

  return (
    <>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginBottom: 12 }}>
        <Input
          allowClear
          value={query}
          onChange={e => setQuery(e.target.value)}
          prefix={<SearchOutlined aria-hidden="true" />}
          placeholder={t('cr.sub.searchPh')}
          aria-label={t('cr.sub.searchPh')}
          style={{ width: 360, maxWidth: '100%' }}
        />
        <Button size="small" disabled={!active} onClick={clear}>{t('cr.sub.clearAll')}</Button>
        {active && (
          <Text type="secondary" role="status">
            {t('cr.sub.filtered', { shown: data.length, total: rows.length })}
          </Text>
        )}
        <Text type="secondary" style={{ fontSize: 12 }}>{t('cr.sub.searchScope')}</Text>
      </div>
      <Table
        className="cr-sub-table"
        rowKey={r => `${r.category}||${r.sub_category}||${r.creator}`}
        columns={columns}
        dataSource={data}
        loading={loading}
        size="small"
        scroll={{ x: SUB_TABLE_WIDTH }}
        pagination={{
          current: page, pageSize, showSizeChanger: true, pageSizeOptions: ['12', '25', '50'],
          onChange: (p, s) => { setPage(s !== pageSize ? 1 : p); setPageSize(s) },
        }}
      />
    </>
  )
}
