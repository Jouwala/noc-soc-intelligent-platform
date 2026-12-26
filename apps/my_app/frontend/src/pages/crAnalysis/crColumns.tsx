/* ============================================================================
 * CR 变更分析 —— 类别表格 / 子类别表格的列定义
 * ============================================================================
 *
 * 从 `CrChangeAnalysis.tsx` 拆出（AGENTS.md 第三节 2 的单文件 500 行上限）。
 *
 * 这里的列定义**每个数字都可点击下钻**（AGENTS.md 第三节 1b 的硬要求），
 * 点击时把 metric + 维度交给页面提供的 `onDrill` 回调 —— 列定义本身不取数。
 * ========================================================================== */

import type { ColumnsType } from 'antd/es/table'
import { Typography } from 'antd'

import ColumnFilterControl from '../../components/ColumnFilterControl'
import { fmtRate, rateColor, COUNT_FIELDS, type CatRow, type Metric, type SubRow } from './crTypes'
import type { ChartColors } from './crCharts'
import { subApplicant, type SubColumnWidths } from './crSubTable'

const { Text } = Typography

/** 点击下钻的签名：metric + 类别 + 子类别 + 月份 + 鼠标坐标（弹窗定位）+ 申请人
 *  creator 只在子类别表下钻时传（与概览子类别聚合的 GROUP BY 维度一致），
 *  其余调用方省略即表示不按申请人收窄。 */
export type OnDrill = (
  metric: Metric, category: string, sub: string, month: string,
  at?: { x: number; y: number }, creator?: string,
) => void

/** 可点击的数字单元：整格可点，光标 + 悬停虚线下划线提示可交互 */
export function DrillNum({ value, onClick, color, strong, hint }: {
  value: number | string
  onClick: (e: React.MouseEvent<HTMLElement>) => void
  color?: string
  strong?: boolean
  /** 悬停提示（可访问性 + 可发现性）。由调用方传入已翻译文案，本组件不取 i18n */
  hint: string
}) {
  return (
    <span
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={e => {
        if (e.key === 'Enter' || e.key === ' ') onClick(e as unknown as React.MouseEvent<HTMLElement>)
      }}
      style={{
        cursor: 'pointer', color, fontWeight: strong ? 700 : undefined,
        textDecoration: 'underline dotted', textUnderlineOffset: 3,
      }}
      title={hint}
    >
      {value}
    </span>
  )
}

/**
 * 类别明细表的列定义。
 * 计数列直接落到同名 metric；**比率列落到它的分子**（达成率→已执行、
 * 按时率→按时、关闭率→已关闭），这样点开明细的行数与比率的分母口径自洽。
 */
export function categoryColumns(
  t: (k: string) => string, onDrill: OnDrill, C: ChartColors,
): ColumnsType<CatRow> {
  const hint = t('cr.drill.clickHint')
  const numCol = (titleKey: string, field: typeof COUNT_FIELDS[number], color?: string) => ({
    title: t(titleKey),
    dataIndex: field,
    align: 'right' as const,
    sorter: (a: CatRow, b: CatRow) => a[field] - b[field],
    render: (v: number, r: CatRow) => (
      <DrillNum
        value={v} color={color} hint={hint}
        onClick={e => onDrill(field, r.category, '', '', { x: e.clientX, y: e.clientY })}
      />
    ),
  })

  const rateCol = (
    titleKey: string, field: 'completion_rate' | 'on_time_rate' | 'closure_rate', metric: Metric,
  ) => ({
    title: t(titleKey),
    dataIndex: field,
    align: 'right' as const,
    width: 110,
    sorter: (a: CatRow, b: CatRow) => (a[field] ?? -1) - (b[field] ?? -1),
    render: (v: number | null, r: CatRow) => (
      <DrillNum
        value={fmtRate(v)} color={rateColor(v)} strong hint={hint}
        onClick={e => onDrill(metric, r.category, '', '', { x: e.clientX, y: e.clientY })}
      />
    ),
  })

  return [
    {
      title: t('cr.col.category'), dataIndex: 'category', fixed: 'left' as const, width: 150,
      render: (v: string) => <Text strong>{v}</Text>,
    },
    numCol('cr.col.total', 'total', C.total),
    numCol('cr.col.planned', 'planned', C.planned),
    numCol('cr.col.executed', 'executed', C.executed),
    numCol('cr.col.unexecuted', 'unexecuted', C.unexecuted),
    numCol('cr.col.onTime', 'on_time', C.onTime),
    numCol('cr.col.delayed', 'delayed', C.delayed),
    numCol('cr.col.closed', 'closed', C.closed),
    numCol('cr.col.open', 'open', C.open),
    rateCol('cr.kpi.completionRate', 'completion_rate', 'executed'),
    rateCol('cr.kpi.onTimeRate', 'on_time_rate', 'on_time'),
    rateCol('cr.kpi.closureRate', 'closure_rate', 'closed'),
  ]
}

export interface SubColumnOptions {
  category: string
  applicant: string
  neType: string
  widths: SubColumnWidths
  onCategory: (v: string) => void
  onApplicant: (v: string) => void
  onNeType: (v: string) => void
}

/** 子类别（设备类型）表的列定义。列头过滤只驱动回调，完整数据过滤在表格组件里完成。 */
export function subCategoryColumns(
  t: (k: string, params?: Record<string, string | number>) => string,
  onDrill: OnDrill, C: ChartColors, options: SubColumnOptions,
): ColumnsType<SubRow> {
  const hint = t('cr.drill.clickHint')
  const { widths } = options
  // 列头过滤统一走 ColumnFilterControl（禁止 antd 手写 filterDropdown / filterIcon）
  const filterTitle = (title: string, value: string, onChange: (v: string) => void) => (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}>
      {title}
      <ColumnFilterControl label={title} value={value} onChange={onChange} />
    </span>
  )
  return [
    {
      title: filterTitle(t('cr.col.category'), options.category, options.onCategory),
      dataIndex: 'category', width: widths.category, ellipsis: true,
      render: (v: string) => <Text>{v}</Text>,
    },
    {
      title: filterTitle(t('cr.col.subCategory'), options.neType, options.onNeType),
      dataIndex: 'sub_category', width: widths.neType, ellipsis: true,
      render: (v: string, r: SubRow) => (
        <DrillNum value={v} hint={hint}
          onClick={e => onDrill('total', r.category, v, '', { x: e.clientX, y: e.clientY }, r.creator)} />
      ),
    },
    {
      title: filterTitle(t('cr.col.applicant'), options.applicant, options.onApplicant),
      dataIndex: 'creator_name', width: widths.applicant, ellipsis: true,
      // 展示自然姓名；过滤与下钻用保留的原始工号，两者不混用（见 crTypes.SubRow）。
      render: (_v: string, r: SubRow) => <Text>{subApplicant(r)}</Text>,
    },
    {
      title: t('cr.col.total'), dataIndex: 'total', align: 'right' as const, width: widths.total,
      sorter: (a: SubRow, b: SubRow) => a.total - b.total,
      render: (v: number, r: SubRow) => (
        <DrillNum value={v} hint={hint}
          onClick={e => onDrill('total', r.category, r.sub_category, '', { x: e.clientX, y: e.clientY }, r.creator)} />
      ),
    },
    {
      title: t('cr.col.executed'), dataIndex: 'executed', align: 'right' as const, width: widths.executed,
      sorter: (a: SubRow, b: SubRow) => a.executed - b.executed,
      render: (v: number, r: SubRow) => (
        <DrillNum value={v} color={C.executed} hint={hint}
          onClick={e => onDrill('executed', r.category, r.sub_category, '', { x: e.clientX, y: e.clientY }, r.creator)} />
      ),
    },
  ]
}
