/* ============================================================================
 * site5g/NetworkKpiPanel —— 右栏：5G 站点告警汇总 + 全网 5G 指标（全部 9 项）
 * ============================================================================
 * 数据来源见 model.ts 顶部的四个接口。这里只做展示：
 *   · 告警汇总 / Top 站点条形图：`realtime_alarm` 里落到 5G 工参站点上的行；
 *   · 全网指标：`ran_kpi_15mins` 的 5G 页签（Object Group = all），
 *     每张卡画 Day0（今天）/ Day1（昨天）/ Day7（7 天前）三条 15 分钟曲线，
 *     与 `?page=ran_kpi_15mins` 的 5G 页签同一份数据、同一个 `buildDayOption`。
 * 指标清单与「站点 KPI 实时查询」的 5G 指标一一对应（METRICS）。
 * ========================================================================== */
import { useMemo } from 'react'
import { Alert, Col, Empty, Row, Select, Space, Tag, Typography } from 'antd'
import ReactECharts from '../../components/ECharts'
import { CardBase, StatCard } from '../../components/cards'
import { ExplainLabel, ExplainPopover } from '../../components/MetricExplain'
import { useI18n } from '../../i18n'
import { axisLabel, axisLine, darkTooltip, useTheme } from '../../theme'
import type { Overview15 } from '../ranKpi15m/helpers'
import { buildDayOption, compareDay0Day1, fmtVsPct } from '../ranKpi15m/helpers'
import {
  alarmStats, metricTitle, networkMetricWidget, topAlarmSites,
  METRICS, type AlarmIndex, type Site5gSite,
} from './model'

const { Text } = Typography

function AlarmSitesChart({
  index, sites, isDark,
}: {
  index: AlarmIndex
  sites: Site5gSite[]
  isDark: boolean
}) {
  const { t } = useI18n()
  const { palette } = useTheme()
  const rows = useMemo(() => topAlarmSites(index, sites, 8), [index, sites])
  const option = useMemo(() => {
    const cats = rows.map(r => `${r.site.name} (${r.site.id})`)
    return {
      backgroundColor: 'transparent',
      tooltip: { ...darkTooltip(isDark), trigger: 'axis' as const, axisPointer: { type: 'shadow' as const } },
      grid: { left: 8, right: 24, top: 8, bottom: 6, containLabel: true },
      xAxis: {
        type: 'value' as const,
        minInterval: 1,
        splitLine: { show: false },
        axisLabel: { ...axisLabel(isDark), fontSize: 10 },
        axisLine: axisLine(isDark),
      },
      yAxis: {
        type: 'category' as const,
        data: cats,
        inverse: true,
        axisLabel: { ...axisLabel(isDark), fontSize: 10, width: 150, overflow: 'truncate' as const },
        axisLine: axisLine(isDark),
        axisTick: { show: false },
      },
      series: [{
        type: 'bar' as const,
        name: t('site5g.alarm.cardTotal'),
        data: rows.map(r => r.count),
        barMaxWidth: 14,
        itemStyle: { color: palette.sev.Critical, borderRadius: [0, 3, 3, 0] },
      }],
    }
  }, [rows, isDark, palette, t])

  return <ReactECharts option={option} notMerge style={{ height: 200 }} opts={{ renderer: 'canvas' }} />
}

export default function NetworkKpiPanel({
  overview, overviewError, overviewLoading, alarms, sites, onOpenSite,
}: {
  overview: Overview15 | null
  overviewError: string
  overviewLoading: boolean
  alarms: AlarmIndex
  sites: Site5gSite[]
  onOpenSite: (site: Site5gSite) => void
}) {
  const { t } = useI18n()
  const { isDark, palette } = useTheme()
  const stats = useMemo(() => alarmStats(alarms), [alarms])
  const severe = stats.critical + stats.major

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--wh-space-md)' }}>
      {/* 当前 5G 站点告警（realtime_alarm） */}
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
              explainText={t('site5g.alarm.explainTotal')} />
          </Col>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.cardSites')} value={stats.affected} accentColor={palette.sev.Warning}
              explainText={t('site5g.alarm.explainSites', { n: sites.length })} />
          </Col>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.cardSevere')} value={severe} accentColor={palette.zteOrange}
              explainText={t('site5g.alarm.explainSevere')} />
          </Col>
          <Col span={6}>
            <StatCard dense title={t('site5g.alarm.card5gSites')} value={sites.length} accentColor={palette.teal}
              explainText={t('site5g.alarm.explain5gSites')} />
          </Col>
        </Row>

        <div style={{ marginTop: 10 }}>
          {stats.total > 0 ? (
            <>
              <Text style={{ fontSize: 12 }}>{t('site5g.alarm.bySite')}</Text>
              <AlarmSitesChart index={alarms} sites={sites} isDark={isDark} />
              <Text type="secondary" style={{ fontSize: 11 }}>
                {t('site5g.alarm.listHint')}
              </Text>
              <div style={{ marginTop: 6 }}>
                <Select
                  showSearch
                  allowClear
                  size="small"
                  style={{ width: '100%' }}
                  placeholder={t('site5g.alarm.pickSite')}
                  optionFilterProp="label"
                  onChange={(v) => {
                    const s = sites.find(x => x.id === v)
                    if (s) onOpenSite(s)
                  }}
                  options={sites
                    .filter(s => (alarms.bySite.get(s.id)?.length || 0) > 0)
                    .map(s => ({
                      value: s.id,
                      label: `${s.name} (${s.id}) · ${alarms.bySite.get(s.id)?.length || 0}`,
                    }))}
                />
              </div>
            </>
          ) : (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              style={{ margin: '8px 0' }}
              description={<span style={{ fontSize: 12 }}>{t('site5g.alarm.none', { n: sites.length })}</span>}
            />
          )}
        </div>
      </CardBase>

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
                <CardBase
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
                </CardBase>
              </Col>
            )
          })}
        </Row>
      )}
    </div>
  )
}
