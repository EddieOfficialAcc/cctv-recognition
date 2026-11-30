import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, fetchVisionConfig, saveVisionConfig, type VisionConfig } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

const modelOptions = ['gpt-6.2-sol', 'gpt-6-luna'] as const

export function VisionConfiguration() {
  const { t } = useLocale()
  const [config, setConfig] = useState<VisionConfig | null>(null)
  const [endpoint, setEndpoint] = useState('')
  const [deployment, setDeployment] = useState('')
  const [customModel, setCustomModel] = useState(false)
  const [key, setKey] = useState('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<'load' | 'save' | 'conflict' | 'validation' | null>(null)
  const [saved, setSaved] = useState(false)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchVisionConfig(controller.signal).then(result => {
      setConfig(result); setEndpoint(result.endpoint); setDeployment(result.deployment)
      setCustomModel(!modelOptions.some(model => model === result.deployment))
      setKey(''); setLoading(false); setError(null)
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
    try {
      const result = await saveVisionConfig({
        endpoint: endpoint.trim(), deployment: deployment.trim(), api_key: key || null, revision: config.revision,
      })
      setConfig(result); setEndpoint(result.endpoint); setDeployment(result.deployment); setKey(''); setSaved(true)
    } catch (cause) {
      console.error('Vision settings could not be saved:', cause)
      setError(cause instanceof ApiError && cause.code === 'validationError' ? 'validation' :
        cause instanceof ApiError && cause.code === 'visionConflict' ? 'conflict' : 'save')
    } finally {
      setBusy(false)
    }
  }

  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('monitoringEyebrow')}</p>
      <h1>{t('visionSettings')}</h1><p className="page-description">{t('visionDescription')}</p></div>
      <button className="button secondary" onClick={reload} disabled={loading || busy}>
        <Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    <div className="coverage-banner"><Icon name="info" size={21} />
      <div><strong>{t('visionSharedTitle')}</strong><p>{t('visionSharedHint')}</p></div></div>
    {error && <div className="error-message rules-notice" role="alert">
      {t(error === 'load' ? 'visionLoadError' : error === 'conflict' ? 'visionConflict' :
        error === 'validation' ? 'visionValidation' : 'visionSaveError')}
      {(error === 'load' || error === 'conflict') && <button className="text-button" onClick={reload}>{t('tryAgain')}</button>}
    </div>}
    {saved && <p className="notice success-notice" role="status"><Icon name="check" size={18} />{t('visionSaved')}</p>}
    {loading ? <div className="empty-state" role="status"><span className="spinner large" /><p>{t('visionLoading')}</p></div> :
      config && <form className="rules-form" onSubmit={event => { void submit(event) }}>
        <fieldset disabled={busy}>
          <section className="records-panel rules-card">
            <div className="panel-heading"><div className="section-heading">
              <span className="stat-icon teal"><Icon name="sliders" size={20} /></span><h2>{t('visionConnection')}</h2>
            </div><span className="count-badge">{t(config.configured ? 'visionConfigured' : 'visionNotConfigured')}</span></div>
            <div className="rules-card-body">
              <p>{t('visionCompatibility')}</p>
              <label>{t('visionEndpoint')}<input type="url" required maxLength={2048} value={endpoint}
                onChange={event => { setEndpoint(event.target.value); setSaved(false) }} />
                <span className="field-hint">{t('visionEndpointHint')}</span></label>
              <label>{t('visionModel')}<select value={customModel ? 'custom' : deployment} onChange={event => {
                const custom = event.target.value === 'custom'
                setCustomModel(custom); setDeployment(custom ? '' : event.target.value); setSaved(false)
              }}>
                {modelOptions.map(model => <option key={model} value={model}>{model}</option>)}
                <option value="custom">{t('visionCustomModel')}</option>
              </select></label>
              {customModel && <label>{t('visionCustomModel')}<input required maxLength={200} value={deployment}
                onChange={event => { setDeployment(event.target.value); setSaved(false) }} /></label>}
              <label>{t('visionApiKey')}<input type="password" autoComplete="new-password" maxLength={4096} value={key}
                required={!config.configured || endpoint.trim().replace(/\/+$/, '') !== config.endpoint.replace(/\/+$/, '')}
                onChange={event => { setKey(event.target.value); setSaved(false) }} />
                <span className="field-hint">{t('visionKeyHint')}</span></label>
              <div><button className="button primary" type="submit" disabled={busy}>
                {busy ? <span className="spinner" /> : <Icon name="check" size={16} />}{t(busy ? 'visionSaving' : 'visionSave')}</button></div>
            </div>
          </section>
        </fieldset>
      </form>}
  </>
}
