import { useEffect, useRef } from 'react'
import { CloseOutlined } from '@ant-design/icons'
import { useI18n } from '../i18n'
import { formatUtcTimestamp, type AlertItem } from './realtimeAlertsV2Model'

interface Props {
  alert: AlertItem | null
  onClose: () => void
}

/** 右侧原始日志与指标快照抽屉；用原生 dialog 的模态语义、Esc 与焦点归还。 */
export default function RealtimeAlertsV2Drawer({ alert, onClose }: Props) {
  const { t } = useI18n()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const closeBtnRef = useRef<HTMLButtonElement>(null)
  const visible = Boolean(alert)
  const alertId = alert?.id

  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    if (visible) {
      if (!dialog.open) {
        dialog.showModal()
        window.requestAnimationFrame(() => closeBtnRef.current?.focus())
      }
    } else if (dialog.open) {
      dialog.close()
    }
  }, [visible, alertId])

  return (
    <dialog
      ref={dialogRef} className="alerts-v2-drawer"
      aria-labelledby="alerts-v2-drawer-title"
      onClose={onClose}
      onMouseDown={event => { if (event.target === event.currentTarget) onClose() }}
    >
      {alert && (
        <div className="alerts-v2-drawer-inner">
          <header className="alerts-v2-drawer-header">
            <h2 id="alerts-v2-drawer-title">{t('alertsV2.drawer.title', { id: alert.id })}</h2>
            <button
              ref={closeBtnRef} type="button" className="alerts-v2-drawer-close"
              onClick={onClose} aria-label={t('alertsV2.drawer.closeLabel')}
            >
              ESC / <CloseOutlined aria-hidden />
            </button>
          </header>
          <div className="alerts-v2-drawer-body">
            <div className="alerts-v2-drawer-rule">{alert.rule_name}</div>
            <dl className="alerts-v2-kv-list">
              <div className="alerts-v2-kv"><dt>{t('alertsV2.col.severity')}</dt><dd>{alert.severity} <span className="alerts-v2-muted">({alert.severity_source ?? '—'})</span></dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.col.status')}</dt><dd>{alert.status}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.col.raised_at')}</dt><dd>{formatUtcTimestamp(alert.raised_at)}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.site')}</dt><dd>{alert.site_name} <span className="alerts-v2-muted">@{alert.site_id}</span></dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.regionTech')}</dt><dd>{alert.region} / {alert.tech} / {alert.network_type}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.alarmCode')}</dt><dd>{alert.alarm_code ?? '—'}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.object')}</dt><dd>{alert.object_name ?? '—'}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.vendor')}</dt><dd>{alert.vendor ?? '—'}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.duration')}</dt><dd>{alert.duration}</dd></div>
              <div className="alerts-v2-kv"><dt>TT</dt><dd>{alert.tt_id ?? '—'}</dd></div>
              <div className="alerts-v2-kv"><dt>{t('alertsV2.drawer.upstreamAck')}</dt><dd>{alert.upstream_ack ?? '—'}</dd></div>
              {alert.triage_updated_by && (
                <div className="alerts-v2-kv">
                  <dt>{t('alertsV2.drawer.triage')}</dt>
                  <dd>{alert.triage_updated_by} · {formatUtcTimestamp(alert.triage_updated_at)}</dd>
                </div>
              )}
            </dl>
            <h3 className="alerts-v2-section-label">{t('alertsV2.drawer.rawMessage')}</h3>
            <pre className="alerts-v2-pre">{alert.message}</pre>
            <h3 className="alerts-v2-section-label">{t('alertsV2.drawer.metrics')}</h3>
            <pre className="alerts-v2-pre">
              {Object.keys(alert.metrics).length ? JSON.stringify(alert.metrics, null, 2) : t('alertsV2.drawer.noMetrics')}
            </pre>
            <h3 className="alerts-v2-section-label">{t('alertsV2.drawer.rawRecord')}</h3>
            <pre className="alerts-v2-pre">{JSON.stringify(alert.raw, null, 2)}</pre>
          </div>
        </div>
      )}
    </dialog>
  )
}
