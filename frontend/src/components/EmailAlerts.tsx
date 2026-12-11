import { useEffect, useState, type FormEvent } from 'react'
import { changeEmailRecipient, fetchEmailAlerts, type EmailAlerts as AlertSettings } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

export function EmailAlerts() {
  const { t } = useLocale()
  const [settings, setSettings] = useState<AlertSettings | null>(null)
  const [address, setAddress] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchEmailAlerts(controller.signal).then(result => {
      setSettings(result); setError(false)
    }).catch(cause => {
      if (!controller.signal.aborted) {
        console.error('Email alert settings failed to load:', cause)
        setError(true)
      }
    })
    return () => controller.abort()
  }, [refresh])

  async function change(value: string, remove: boolean) {
    setBusy(true); setError(false)
    try {
      await changeEmailRecipient(value, remove)
      setSettings(await fetchEmailAlerts())
      setAddress('')
    } catch (cause) {
      console.error('Email recipient update failed:', cause)
      setError(true)
    } finally {
      setBusy(false)
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!busy) void change(address, false)
  }

  return <div className="email-alerts">
    <div className="page-heading"><div><p className="eyebrow">{t('monitoringEyebrow')}</p>
      <h1>{t('emailAlerts')}</h1><p className="page-description">{t('emailAlertsDescription')}</p></div>
      <button className="button secondary" onClick={() => setRefresh(value => value + 1)} disabled={busy}>
        <Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    {error && <div className="error-message" role="alert">{t('emailAlertsError')}</div>}
    {!settings && !error && <div className="empty-state" role="status">
      <span className="spinner large" /><p>{t('emailLoading')}</p>
    </div>}
    {settings && <div className="email-alerts-content" aria-busy={busy}>
      <section className="email-status records-panel" aria-labelledby="email-status-title">
        <div className="email-status-connection">
          <span className={`email-status-icon ${settings.configured ? 'is-configured' : 'is-unconfigured'}`}>
            <Icon name={settings.configured ? 'mail' : 'alert'} size={20} />
          </span>
          <div>
            <h2 id="email-status-title">{t('emailDeliveryStatus')}</h2>
            <span className={`email-status-badge ${settings.configured ? 'is-configured' : 'is-unconfigured'}`}>
              <span aria-hidden="true" />{t(settings.configured ? 'emailStatusConfigured' : 'emailStatusNotConfigured')}
            </span>
            <p>{t(settings.configured ? 'emailConfigured' : 'emailNotConfigured')}</p>
          </div>
        </div>
        <dl className="email-status-metrics">
          <div><dt>{t('emailPending')}</dt><dd>{settings.pending}</dd></div>
          <div className={settings.failed > 0 ? 'has-failures' : ''}>
            <dt>{t('emailFailing')}</dt><dd>{settings.failed}</dd>
          </div>
        </dl>
      </section>
      <section className="email-recipients records-panel" aria-labelledby="email-recipients-title">
        <div className="panel-heading">
          <div><h2 id="email-recipients-title">{t('emailRecipients')}</h2>
            <p>{t('emailRecipientsHint')}</p></div>
          <span className="email-recipient-count">{t('emailRecipientCount', { count: settings.recipients.length })}</span>
        </div>
        <ul className="email-recipient-list">{settings.recipients.map(recipient => <li key={recipient}>
          <span className="email-recipient-icon"><Icon name="mail" size={17} /></span>
          <span className="email-recipient-address">{recipient}</span>
          {recipient === settings.mandatory
            ? <strong className="email-required-badge">{t('emailMandatory')}</strong>
            : <button className="button secondary compact email-remove" disabled={busy}
              onClick={() => { void change(recipient, true) }}
              aria-label={t('emailRemoveRecipient', { address: recipient })}>
              <Icon name="trash" size={15} />{t('emailRemove')}</button>}
        </li>)}</ul>
        <form className="email-add-form" onSubmit={submit}>
          <div><h3>{t('emailAdd')}</h3><p>{t('emailAddHint')}</p></div>
          <div className="email-add-controls">
            <label>{t('emailAddress')}<input type="email" autoComplete="email" required maxLength={254}
              value={address} disabled={busy} onChange={event => setAddress(event.target.value)} /></label>
            <button className="button primary" disabled={busy} type="submit">
              <Icon name="plus" size={16} />{t('emailAdd')}</button>
          </div>
        </form>
      </section>
    </div>}
  </div>
}
