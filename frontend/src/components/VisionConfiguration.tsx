import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, fetchVisionConfig, saveVisionConfig, type VisionConfig, type VisionConnection } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

const modelOptions = ['gpt-6.2-sol', 'gpt-6-luna'] as const
type ConnectionDraft = { endpoint: string; deployment: string; key: string; customModel: boolean }

function draft(connection?: VisionConnection | null): ConnectionDraft {
  return {
    endpoint: connection?.endpoint ?? '', deployment: connection?.deployment ?? '', key: '',
    customModel: !modelOptions.some(model => model === connection?.deployment),
  }
}

function ConnectionFields({ value, saved, onChange }: {
  value: ConnectionDraft; saved: VisionConnection | null; onChange: (value: ConnectionDraft) => void
}) {
  const { t } = useLocale()
  return <>
    <label>{t('visionEndpoint')}<input type="url" required maxLength={2048} value={value.endpoint}
      onChange={event => onChange({ ...value, endpoint: event.target.value })} />
      <span className="field-hint">{t('visionEndpointHint')}</span></label>
    <label>{t('visionModel')}<select value={value.customModel ? 'custom' : value.deployment} onChange={event => {
      const customModel = event.target.value === 'custom'
      onChange({ ...value, customModel, deployment: customModel ? '' : event.target.value })
    }}>
      {modelOptions.map(model => <option key={model} value={model}>{model}</option>)}
      <option value="custom">{t('visionCustomModel')}</option>
    </select></label>
    {value.customModel && <label>{t('visionCustomModel')}<input required maxLength={200} value={value.deployment}
      onChange={event => onChange({ ...value, deployment: event.target.value })} /></label>}
    <label>{t('visionApiKey')}<input type="password" autoComplete="new-password" maxLength={4096} value={value.key}
      required={!saved?.configured || value.endpoint.trim().replace(/\/+$/, '') !== saved.endpoint.replace(/\/+$/, '')}
      onChange={event => onChange({ ...value, key: event.target.value })} />
      <span className="field-hint">{t('visionKeyHint')}</span></label>
  </>
}

export function VisionConfiguration() {
  const { t } = useLocale()
  const [config, setConfig] = useState<VisionConfig | null>(null)
  const [primary, setPrimary] = useState(() => draft())
  const [secondary, setSecondary] = useState(() => draft())
  const [dual, setDual] = useState(false)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<'load' | 'save' | 'conflict' | 'validation' | null>(null)
  const [saved, setSaved] = useState(false)
  const [refresh, setRefresh] = useState(0)

  function applyConfig(result: VisionConfig) {
    setConfig(result); setPrimary(draft(result)); setSecondary(draft(result.secondary)); setDual(result.dual_verification)
  }

  useEffect(() => {
    const controller = new AbortController()
    void fetchVisionConfig(controller.signal).then(result => {
      applyConfig(result); setLoading(false); setError(null)
    }).catch(cause => {
      if (!controller.signal.aborted) {
        console.error('Vision settings failed to load:', cause)
        setLoading(false); setError('load')
      }
    })
    return () => controller.abort()
  }, [refresh])

  function reload() {
    setLoading(true); setSaved(false); setError(null); setRefresh(value => value + 1)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!config || busy) return
    setBusy(true); setError(null); setSaved(false)
    const connection = (value: ConnectionDraft) => ({
      endpoint: value.endpoint.trim(), deployment: value.deployment.trim(), api_key: value.key || null,
    })
    try {
      const result = await saveVisionConfig({
        ...connection(primary), revision: config.revision, dual_verification: dual,
        secondary: dual ? connection(secondary) : config.secondary ? {
          endpoint: config.secondary.endpoint, deployment: config.secondary.deployment, api_key: null,
        } : null,
      })
      applyConfig(result); setSaved(true)
    } catch (cause) {
      console.error('Vision settings could not be saved:', cause)
      setError(cause instanceof ApiError && cause.code === 'validationError' ? 'validation' :
        cause instanceof ApiError && cause.code === 'visionConflict' ? 'conflict' : 'save')
    } finally {
      setBusy(false)
    }
  }

  const feedback = <>
    {error && <div className="error-message rules-notice" role="alert">
      {t(error === 'load' ? 'visionLoadError' : error === 'conflict' ? 'visionConflict' :
        error === 'validation' ? 'visionValidation' : 'visionSaveError')}
      {(error === 'load' || error === 'conflict') && <button type="button" className="text-button" onClick={reload}>{t('tryAgain')}</button>}
    </div>}
    {saved && <p className="notice success-notice" role="status"><Icon name="check" size={18} />{t('visionSaved')}</p>}
  </>

  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('monitoringEyebrow')}</p>
      <h1>{t('visionSettings')}</h1><p className="page-description">{t('visionDescription')}</p></div>
      <button className="button secondary" onClick={reload} disabled={loading || busy}>
        <Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    <div className="coverage-banner"><Icon name="info" size={21} />
      <div><strong>{t('visionSharedTitle')}</strong><p>{t('visionSharedHint')}</p></div></div>
    {!config && feedback}
    {loading ? <div className="empty-state" role="status"><span className="spinner large" /><p>{t('visionLoading')}</p></div> :
      config && <form className="rules-form" onSubmit={event => { void submit(event) }}>
        <fieldset disabled={busy}>
          <section className="records-panel rules-card">
            <div className="panel-heading"><div className="section-heading">
              <span className="stat-icon teal"><Icon name="sliders" size={20} /></span><h2>{t('visionConnection')}</h2>
            </div><span className="count-badge">{t(config.configured ? 'visionConfigured' : 'visionNotConfigured')}</span></div>
            <div className="rules-card-body">
              <p>{t('visionCompatibility')}</p>
              <ConnectionFields value={primary} saved={config}
                onChange={value => { setPrimary(value); setSaved(false) }} />
              <label className="report-option"><input type="checkbox" checked={dual}
                onChange={event => { setDual(event.target.checked); setSaved(false) }} /> {t('visionDual')}</label>
              <p className="field-hint">{t('visionDualHint')}</p>
            </div>
          </section>
          {dual && <section className="records-panel rules-card">
            <div className="panel-heading"><h2>{t('visionSecondaryConnection')}</h2>
              <span className="count-badge">{t(config.secondary?.configured ? 'visionConfigured' : 'visionNotConfigured')}</span></div>
            <div className="rules-card-body">
              <ConnectionFields value={secondary} saved={config.secondary}
                onChange={value => { setSecondary(value); setSaved(false) }} />
            </div>
          </section>}
          <div>{feedback}
            <button className="button primary" type="submit" disabled={busy}>
            {busy ? <span className="spinner" /> : <Icon name="check" size={16} />}{t(busy ? 'visionSaving' : 'visionSave')}</button>
            <p className="field-hint">{t('visionSaveHint')}</p>
          </div>
        </fieldset>
      </form>}
  </>
}
