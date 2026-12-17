import { useEffect, useState } from 'react'
import { Button, Input, Popover, Space } from 'antd'
import { FilterFilled, FilterOutlined } from '@ant-design/icons'
import { useI18n } from '../i18n'
import { WH } from '../theme'

interface Props {
  /** 列标题（用于气泡标题与按钮的无障碍名称） */
  label: string
  /** 已生效的包含文本；空串表示未启用筛选 */
  value?: string
  /** 应用/清除：空串清除该列，非空则按包含文本过滤 */
  onChange: (value: string) => void
}

/**
 * 列头文本过滤入口：平时只显示小漏斗，点击才打开输入框。
 * 过滤本身由调用方执行（服务端分页表格必须随请求下推，不能只筛当前页）。
 */
export default function ColumnFilterControl({ label, value = '', onChange }: Props) {
  const { t } = useI18n()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState(value)

  useEffect(() => {
    if (open) setDraft(value)
  }, [open, value])

  const apply = () => {
    onChange(draft.trim())
    setOpen(false)
  }
  const clear = () => {
    setDraft('')
    onChange('')
    setOpen(false)
  }
  const active = !!value

  return (
    <Popover
      trigger="click"
      open={open}
      onOpenChange={setOpen}
      placement="bottomLeft"
      title={t('table.colFilterPanelTitle', { col: label })}
      content={
        <div style={{ width: 260 }}>
          <Input
            autoFocus
            allowClear
            size="small"
            value={draft}
            maxLength={200}
            placeholder={t('table.colFilterValuePh')}
            aria-label={t('table.colFilterPanelTitle', { col: label })}
            onChange={event => setDraft(event.target.value)}
            onPressEnter={apply}
          />
          <div style={{ margin: 'var(--wh-space-sm) 0', fontSize: 12, color: WH.textMuted }}>
            {t('table.colFilterHint')}
          </div>
          <Space>
            <Button type="primary" size="small" onClick={apply}>{t('table.colFilterApply')}</Button>
            <Button size="small" onClick={clear} disabled={!active && !draft}>{t('table.colFilterClear')}</Button>
          </Space>
        </div>
      }
    >
      <Button
        type="text"
        size="small"
        style={{ width: 22, height: 22, minWidth: 22, padding: 0 }}
        onClick={event => event.stopPropagation()}
        aria-label={`${t('table.colFilterTitle')}: ${label}`}
        aria-expanded={open}
        icon={active
          ? <FilterFilled style={{ color: WH.blue }} />
          : <FilterOutlined style={{ color: WH.textDim }} />}
      />
    </Popover>
  )
}
