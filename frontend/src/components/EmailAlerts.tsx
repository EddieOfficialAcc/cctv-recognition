import { useEffect, useState, type FormEvent } from 'react'
import { changeEmailRecipient, fetchEmailAlerts, type EmailAlerts as AlertSettings } from '../api'
import { useLocale } from '../localization'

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

  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('monitoringEyebrow')}</p>
      <h1>{t('emailAlerts')}</h1><p className="page-description">{t('emailAlertsDescription')}</p></div>
      <button className="button secondary" onClick={() => setRefresh(value => value + 1)} disabled={busy}>{t('refresh')}</button>
    </div>
    {error && <div className="error-message" role="alert">{t('emailAlertsError')}</div>}
    {settings && <section className="records-panel rules-card">
      <div className="panel-heading"><h2>{t('emailRecipients')}</h2></div>
      <div className="rules-card-body">
        <p>{t(settings.configured ? 'emailConfigured' : 'emailNotConfigured')}</p>
        <p>{t('emailQueue', { pending: settings.pending, failed: settings.failed })}</p>
        <ul>{settings.recipients.map(recipient => <li key={recipient}>
          {recipient} {recipient === settings.mandatory
            ? <strong>{t('emailMandatory')}</strong>
            : <button className="text-button" disabled={busy} onClick={() => { void change(recipient, true) }}
              aria-label={t('emailRemoveRecipient', { address: recipient })}>{t('emailRemove')}</button>}
        </li>)}</ul>
        <form onSubmit={submit}>
          <label>{t('emailAddress')}<input type="email" required maxLength={254} value={address} disabled={busy}
            onChange={event => setAddress(event.target.value)} /></label>
          <button className="button primary" disabled={busy} type="submit">{t('emailAdd')}</button>
        </form>
      </div>
    </section>}
  </>
}
