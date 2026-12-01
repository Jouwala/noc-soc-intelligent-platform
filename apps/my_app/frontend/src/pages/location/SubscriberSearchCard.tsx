/* ============================================================================
 * location/SubscriberSearchCard —— 左侧栏最上方的「查询订阅者」卡片
 * ============================================================================
 * 2026-11-23 起号码搜索曾浮在地图右上角（SubscriberSearchOverlay）。
 * 2026-12-01 用户要求：做成左侧栏里的单独组件，放在「最近一圈站点」上面，
 * 不再盖住地图。输入、时间窗、查询结果提示都留在这张卡里；轨迹表仍在
 * 下方的 SubscriberPanel，点开诊断仍走页面上的抽屉。
 *
 * 门户 `?maponly=1` 不渲染左侧栏，因此这张卡不会出现在地图页签里
 * （2026-11-30「页签里不要显示 Find subscriber」仍然成立）。
 * ========================================================================== */
import { Button, DatePicker, Input, Tag } from 'antd'
import { MobileOutlined, SearchOutlined } from '@ant-design/icons'

import { useI18n } from '../../i18n'
import { WH, useIsMobile } from '../../theme'
import { CardBase } from '../../components/cards'
import { ExplainIcon } from '../../components/MetricExplain'
import {
  clampRange, disabledRangeProps, PAGE_RETENTION_HOURS, type VmaxRange,
} from '../vmaxWindow'

const { RangePicker } = DatePicker

export default function SubscriberSearchCard({
  msisdn, onMsisdnChange, onSearch,
  loading, diagLoading, searched, resultMsisdn,
  cellCount, missing, hasResult, onOpen,
  range, onRangeChange,
}: {
  msisdn: string
  onMsisdnChange: (v: string) => void
  onSearch: () => void
  /** 查询时间窗（默认最近 3 小时，最多回看 24 小时） */
  range: VmaxRange
  onRangeChange: (r: VmaxRange) => void
  loading: boolean
  diagLoading: boolean
  searched: boolean
  resultMsisdn?: string
  cellCount: number
  missing: number
  hasResult: boolean
  onOpen: () => void
}) {
  const { t } = useI18n()
  const isMobile = useIsMobile()
  const busy = loading || diagLoading

  return (
    <CardBase
      title={(
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <MobileOutlined style={{ color: WH.teal }} />
          {t('loc.search.title')}
        </span>
      )}
      extra={resultMsisdn ? (
        <Tag color="cyan" style={{ marginInlineEnd: 0, maxInlineSize: '9rem' }}>
          {resultMsisdn}
        </Tag>
      ) : undefined}
      bodyStyle={{ padding: 12 }}
    >
      <div style={{ display: 'flex', gap: 6 }}>
        <Input
          prefix={<SearchOutlined style={{ color: WH.textDim }} />}
          value={msisdn}
          onChange={(e) => onMsisdnChange(e.target.value)}
          onPressEnter={onSearch}
          placeholder={t('loc.search.placeholder')}
          maxLength={24}
          allowClear
          style={{ flex: '1 1 auto', minInlineSize: 0 }}
        />
        <Button type="primary" loading={busy} onClick={onSearch}>
          {t('loc.search.button')}
        </Button>
      </div>

      {/* 时间窗：默认最近 3 小时，最多回看 24 小时；点「查询」才生效。
          窄栏里选择器放不下时换行，不把按钮挤出卡片。 */}
      <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, marginTop: 8 }}>
        <span style={{ fontSize: 11, color: WH.textMuted }}>
          {t('loc.search.time')}
        </span>
        <RangePicker
          size="small"
          value={range}
          allowClear={false}
          showTime={{ format: 'HH:mm' }}
          format="MM-DD HH:mm"
          minuteStep={5}
          style={{ flex: '1 1 12rem', minInlineSize: 0 }}
          onChange={(v) => {
            if (v && v[0] && v[1]) onRangeChange(clampRange([v[0], v[1]]))
          }}
          {...disabledRangeProps(PAGE_RETENTION_HOURS)}
        />
        <ExplainIcon text={t('loc.search.rangeHint')} size="0.8rem" />
      </div>

      <div style={{ marginTop: 6, fontSize: 11, color: WH.textMuted, lineHeight: 1.5 }}>
        {busy
          ? t('loc.sub.loading')
          : searched && hasResult
            ? (
              <span>
                {t('loc.sub.cells', { n: cellCount })}
                {missing > 0 ? ` · ${t('loc.sub.missingCoords', { n: missing })}` : ''}
                <Button type="link" size="small" style={{ paddingInline: 6 }} onClick={onOpen}>
                  {t('loc.search.openDiag')}
                </Button>
              </span>
            )
            : null}
        {!busy && searched && !hasResult && (
          <span>{t('loc.sub.noCells')}</span>
        )}
        {!busy && !searched && (
          <span style={{ display: 'block' }}>
            {isMobile ? t('loc.search.hint') : t('loc.search.hint2')}
          </span>
        )}
      </div>
    </CardBase>
  )
}
