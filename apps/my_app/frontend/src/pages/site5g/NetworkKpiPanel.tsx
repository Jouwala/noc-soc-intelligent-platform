/* ============================================================================
 * site5g/NetworkKpiPanel —— 右栏：5G 站点告警汇总 + 全网 5G 指标（全部 9 项）
 * ============================================================================
 * 数据来源见 model.ts 顶部的四个接口。这里只做展示：
 *   · 告警汇总：四张统计卡。数字可点，下钻行数与卡片数字一致（AlarmStatDrill）；
 *   · 全网指标：`ran_kpi_15mins` 的 5G 页签（Object Group = all），
 *     每张卡画 Day0（今天）/ Day1（昨天）/ Day7（7 天前）三条 15 分钟曲线，
 *     与 `?page=ran_kpi_15mins` 的 5G 页签同一份数据、同一个 `buildDayOption`。
 * 指标清单与「站点 KPI 实时查询」的 5G 指标一一对应（METRICS）。
 * ========================================================================== */
import { useMemo, useState, type MouseEvent } from 'react'
import { Alert, Col, Empty, Row, Space, Tag, Typography } from 'antd'
import ReactECharts from '../../components/ECharts'
import { ChartCard, CardBase, StatCard } from '../../components/cards'
import { ExplainLabel, ExplainPopover } from '../../components/MetricExplain'
import { useI18n } from '../../i18n'
import { useTheme } from '../../theme'
import type { Overview15 } from '../ranKpi15m/helpers'
import { buildDayOption, compareDay0Day1, fmtVsPct } from '../ranKpi15m/helpers'
import AlarmStatDrill from './AlarmStatDrill'
import {
  alarmStats, metricTitle, networkMetricWidget,
  METRICS, type AlarmDrillKind, type AlarmIndex, type Site5gSite,
} from './model'

const { Text } = Typography

export default function NetworkKpiPanel({
  overview, overviewError, overviewLoading, alarms, sites, onOpenSite, alarmTruncation,
}: {
  overview: Overview15 | null
  overviewError: string
  overviewLoading: boolean
  alarms: AlarmIndex
  sites: Site5gSite[]
  onOpenSite: (site: Site5gSite) => void
  /** 告警明细被接口上限截断时传入，下钻弹窗里常驻说明。 */
  alarmTruncation?: { shown: number; total: number } | null
}) {
  const { t } = useI18n()
  const { isDark, palette } = useTheme()
  const stats = useMemo(() => alarmStats(alarms), [alarms])
  const severe = stats.critical + stats.major
  const [drill, setDrill] = useState<{ kind: AlarmDrillKind; anchor: { x: number; y: number } } | null>(null)
  const openDrill = (kind: AlarmDrillKind) => (e: MouseEvent<HTMLButtonElement>) => {
    setDrill({ kind, anchor: { x: e.clientX, y: e.clientY } })
  }
  const valueLabel = (name: string, n: number) => t('site5g.alarm.drillValue', { name, n })

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)' }}>
      {/* 当前 5G 站点告警（realtime_alarm）：只要四张卡，数字点开下钻 */}
      <CardBase
        size="small"
        title={(
          <ExplainLabel
            label={t('site5g.alarm.title')}
            text={t('site5g.alarm.explain')}
          />
        )}
        extra={<Text type="secondary" style={{ fontSize: 11 }}>{t('site5g.alarm.matched', { n: stats.total })}</Text>}
      >
        <Row gutter={[8, 8]}>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.cardTotal')} value={stats.total} accentColor={palette.sev.Critical}
              explainText={t('site5g.alarm.explainTotal')}
              onValueClick={openDrill('total')}
              valueButtonLabel={valueLabel(t('site5g.alarm.cardTotal'), stats.total)} />
          </Col>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.cardSites')} value={stats.affected} accentColor={palette.sev.Warning}
              explainText={t('site5g.alarm.explainSites', { n: sites.length })}
              onValueClick={openDrill('affected')}
              valueButtonLabel={valueLabel(t('site5g.alarm.cardSites'), stats.affected)} />
          </Col>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.cardSevere')} value={severe} accentColor={palette.zteOrange}
              explainText={t('site5g.alarm.explainSevere')}
              onValueClick={openDrill('severe')}
              valueButtonLabel={valueLabel(t('site5g.alarm.cardSevere'), severe)} />
          </Col>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.card5gSites')} value={sites.length} accentColor={palette.teal}
              explainText={t('site5g.alarm.explain5gSites')}
              onValueClick={openDrill('inventory')}
              valueButtonLabel={valueLabel(t('site5g.alarm.card5gSites'), sites.length)} />
          </Col>
        </Row>
      </CardBase>
      <AlarmStatDrill
        kind={drill?.kind ?? null}
        anchor={drill?.anchor ?? null}
        alarms={alarms}
        sites={sites}
        truncation={alarmTruncation ?? null}
        onClose={() => setDrill(null)}
        onOpenSite={onOpenSite}
      />

      {/* 全网 5G 指标：全部指标，不提供勾选 */}
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 8 }}>
        <Text strong style={{ fontSize: 14 }}>{t('site5g.kpi.title')}</Text>
        <Space size={6}>
          <Tag color="cyan" style={{ marginInlineEnd: 0 }}>{t('site5g.kpi.all')}</Tag>
          {overview?.meta?.latest && (
            <Text type="secondary" style={{ fontSize: 11 }}>{t('site5g.kpi.latest', { t: overview.meta.latest })}</Text>
          )}
        </Space>
      </div>

      {overviewError && (
        <Alert type="error" showIcon message={t('site5g.kpi.failed')} description={overviewError} />
      )}
      {!overviewError && overviewLoading && !overview && (
        <CardBase><Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t('site5g.kpi.loading')} /></CardBase>
      )}

      {overview && (
        <Row gutter={[10, 10]}>
          {METRICS.map((def) => {
            const w = networkMetricWidget(overview, def)
            const noData = !w || w.empty || !!w.error || w.rows.length === 0
            const vs = w && !noData ? compareDay0Day1(w) : null
            const vsColor = vs?.pct != null && Math.abs(vs.pct) > 10 ? 'orange' : 'default'
            return (
              <Col key={def.key} xs={24} lg={12}>
                <ChartCard
                  size="small"
                  title={(
                    <ExplainLabel
                      label={<span style={{ fontSize: 12 }}>{metricTitle(t, def)}</span>}
                      text={t('site5g.kpi.explainCard', { name: t(def.labelKey) })}
                    />
                  )}
                  extra={vs?.pct != null ? (
                    <ExplainPopover placement="bottom" text={t('site5g.kpi.vsHint', { time: vs.last0 })}>
                      <Tag color={vsColor} style={{ marginInlineEnd: 0, fontSize: 10, cursor: 'help' }}>
                        {t('site5g.kpi.vs', { pct: fmtVsPct(vs.pct) })}
                      </Tag>
                    </ExplainPopover>
                  ) : null}
                  bodyStyle={{ padding: 6 }}
                >
                  <div style={{ height: 190 }}>
                    {!noData && w ? (
                      <ReactECharts
                        option={buildDayOption(w, isDark)}
                        notMerge
                        style={{ width: '100%', height: '100%' }}
                        opts={{ renderer: 'canvas' }}
                      />
                    ) : (
                      <Empty
                        image={Empty.PRESENTED_IMAGE_SIMPLE}
                        style={{ marginTop: 36 }}
                        description={(
                          <span style={{ fontSize: 12 }}>
                            {w?.error || w?.empty_reason || t('site5g.kpi.metricMissing')}
                          </span>
                        )}
                      />
                    )}
                  </div>
                </ChartCard>
              </Col>
            )
          })}
        </Row>
      )}
    </div>
  )
}
