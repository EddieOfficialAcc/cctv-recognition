import { useEffect, useState, type FormEvent } from 'react'
import {
  channelStatusKeys, fetchChannels, fetchInspectionRuns, setManagedChannelExclusion, startSnapshotBatch,
  type CameraBrandFilter, type ChannelPage, type InspectionRun, type ManagedChannel,
} from '../api'
import { useLocale } from '../localization'
import { Dialog } from './Dialog'
import { Icon } from './Icon'

export function ChannelManagement({ onOpenBatch }: { onOpenBatch: (id: string) => void }) {
  const { t, formatDate, errorMessage } = useLocale()
  const [data, setData] = useState<ChannelPage | null>(null)
  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [excludedOnly, setExcludedOnly] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<Error | null>(null)
  const [saved, setSaved] = useState(false)
  const [audit, setAudit] = useState<InspectionRun | null>(null)
  const [captureRunning, setCaptureRunning] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [maximum, setMaximum] = useState(256)
  const [brand, setBrand] = useState<CameraBrandFilter>('')

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function load() {
      try {
        const params = new URLSearchParams({ page: String(page), search, excluded_only: String(excludedOnly) })
        if (status) params.set('status', status)
        const runs = await fetchInspectionRuns(controller.signal)
        const result = await fetchChannels(params, controller.signal)
        if (controller.signal.aborted) return
        const lastPage = Math.max(1, Math.ceil(result.total / result.page_size))
        if (page > lastPage) { setPage(lastPage); return }
        setData(result)
        setAudit(runs.find(run => run.channel_audit_max != null) ?? null)
        setCaptureRunning(runs.some(run => run.status === 'running'))
        setError(null)
        setLoading(false)
      } catch (cause) {
        if (controller.signal.aborted) return
        console.error('Channel inventory failed to load:', cause)
        setError(cause instanceof Error ? cause : new Error(String(cause)))
        setLoading(false)
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => { void load() }, 10000)
      }
    }
    timer = setTimeout(() => { void load() }, 250)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [page, search, status, excludedOnly, refresh])

  function reload() {
    setError(null); setLoading(true); setRefresh(value => value + 1)
  }

  async function toggle(item: ManagedChannel) {
    if (!item.recorder_key) return
    setBusy(true); setError(null); setSaved(false)
    try {
      await setManagedChannelExclusion(item.recorder_key, item.channel, !item.excluded)
      setSaved(true); reload()
    } catch (cause) {
      console.error('Channel exclusion failed to save:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally { setBusy(false) }
  }

  async function startAudit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true); setError(null); setSaved(false)
    try {
      const result = await startSnapshotBatch(true, brand, undefined, maximum)
      setAudit(result); setCaptureRunning(true); setConfirm(false); reload()
    } catch (cause) {
      console.error('Channel audit failed to start:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally { setBusy(false) }
  }

  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1
  return <>
    <div className="channel-management">
      <div className="page-heading">
        <div><p className="eyebrow">{t('operations')}</p><h1>{t('channelManagement')}</h1>
          <p className="page-description">{t('channelDescription')}</p></div>
        <div className="configuration-actions">
          <button className="button primary" disabled={busy || captureRunning || loading} onClick={() => setConfirm(true)}>
            <Icon name="camera" size={16} />{t('channelStartAudit')}
          </button>
          <button className="button secondary" disabled={loading} onClick={reload}>
            <Icon name="refresh" size={16} />{t('refresh')}
          </button>
        </div>
      </div>
      <aside className="channel-evidence-note">
        <span className="channel-note-icon" aria-hidden="true">i</span>
        <p>{t('channelEvidenceHint')}</p>
      </aside>
      {audit?.id && <div className="channel-audit-summary">
        <div>
          <strong>{t('channelLatestAudit')}</strong>
          <span>{audit.status === 'running' ? t('runCapturing') :
            t(audit.status === 'completed' ? 'runCompleted' : audit.status === 'stopped' ? 'runStopped' : 'runInterrupted')}</span>
          <span>{t('captureProgress', {
            done: audit.completed + audit.failed + audit.skipped, total: audit.total,
          })}</span>
        </div>
        <button className="text-button" onClick={() => audit.id && onOpenBatch(audit.id)}>{t('channelAuditDetails')}</button>
      </div>}
      {captureRunning && <p className="channel-notice" role="status">{t('channelCaptureRunning')}</p>}
      {saved && <p className="channel-notice channel-notice-success" role="status">{t('batchExclusionSaved')}</p>}
      {error && <p className="error-message channel-notice-error" role="alert">{errorMessage(error)}</p>}
      <section className="records-panel channel-records-panel" aria-label={t('channelManagement')}>
        <div className="channel-table-heading">
          <h2>{t('cameraChannel')}</h2>
          {data && <span className="count-badge">{t('recordCount', { count: data.total })}</span>}
        </div>
        <div className="filter-bar channel-filters">
          <label className="channel-search-filter">{t('channelSearch')}<input type="search" value={search} onChange={event => {
            setSearch(event.target.value); setPage(1); setLoading(true); setData(null)
          }} /></label>
          <label className="channel-status-filter">{t('scheduleStatus')}<select value={status} onChange={event => {
            setStatus(event.target.value); setPage(1); setLoading(true); setData(null)
          }}>
            <option value="">{t('allResults')}</option>
            {Object.entries(channelStatusKeys).map(([value, label]) => <option key={value} value={value}>{t(label)}</option>)}
          </select></label>
          <label className="channel-excluded-filter"><input type="checkbox" checked={excludedOnly} onChange={event => {
            setExcludedOnly(event.target.checked); setPage(1); setLoading(true); setData(null)
          }} />{t('channelExcludedOnly')}</label>
        </div>
        <div className="table-container channel-table-container" aria-busy={loading}>
          {loading && !data ? <div className="empty-state" role="status">{t('loadingTitle')}</div> :
            error && !data ? <div className="empty-state error-state">{t('loadErrorTitle')}</div> :
            data?.items.length ? <table className="channel-table">
              <thead><tr><th scope="col">{t('shopCode')}</th><th scope="col">{t('region')}</th>
                <th scope="col">{t('configurationBrand')}</th><th scope="col">{t('cameraChannel')}</th>
                <th scope="col">{t('configurationChannels')}</th><th scope="col">{t('scheduleStatus')}</th>
                <th scope="col">{t('channelCheckedAt')}</th><th scope="col">{t('actions')}</th></tr></thead>
              <tbody>{data.items.map((item, index) => <tr key={`${item.recorder_key}-${item.channel}-${index}`}>
                <td className="channel-shop-code"><strong>{item.shop_code}</strong></td>
                <td>{item.region}</td><td><span className="channel-brand">{item.brand}</span></td>
                <td className="channel-number">{item.channel || '—'}</td>
                <td className="channel-count">{item.configured_count ?? '—'}</td>
                <td className="channel-status-cell">
                  <span className={`channel-status channel-status-${item.status}`}>{t(channelStatusKeys[item.status])}</span>
                  {item.message && <small className="channel-status-message">{item.message}</small>}
                  {item.excluded && <small className="channel-exclusion-note">
                    {t(item.exclusion_reason === 'user' ? 'channelUserExcluded' : 'channelAutoExcluded')}
                  </small>}
                </td>
                <td className="channel-checked-at">{item.checked_at ? formatDate(item.checked_at, true) : '—'}</td>
                <td>{item.recorder_key && item.channel > 0 && <button className="text-button channel-action" disabled={busy}
                  onClick={() => { void toggle(item) }}>{t(item.excluded ? 'batchEnableChannel' : 'batchSkipChannel')}</button>}</td>
              </tr>)}</tbody>
            </table> : <div className="empty-state">{t('batchReportNoResults')}</div>}
        </div>
        <footer className="table-footer channel-table-footer">
          <div className="pagination">
            <button className="icon-button" disabled={loading || page === 1} aria-label={t('previousPage')}
              onClick={() => { setPage(page - 1); setLoading(true) }}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
            <span>{t('pageOf', { page, total: totalPages })}</span>
            <button className="icon-button" disabled={loading || page >= totalPages} aria-label={t('nextPage')}
              onClick={() => { setPage(page + 1); setLoading(true) }}><Icon name="chevron" size={16} /></button>
          </div>
        </footer>
      </section>
    </div>
    {confirm && <Dialog title={t('channelStartAudit')} subtitle={t('channelManagement')} onClose={() => setConfirm(false)} busy={busy}>
      <form className="dialog-body" id="dialog-description" onSubmit={event => { void startAudit(event) }}>
        <p>{t('channelAuditHint')}</p>
        <label>{t('configurationFilterBrand')}<select value={brand} disabled={busy} onChange={event => {
          const value = event.target.value
          if (value === '' || value === 'DAHAU' || value === 'HIKVISION') setBrand(value)
        }}>
          <option value="">{t('configurationAllBrands')}</option>
          <option value="DAHAU">DAHAU</option><option value="HIKVISION">HIKVISION</option>
        </select></label>
        <label>{t('channelMaximum')}<input type="number" min={1} max={256} required value={Number.isNaN(maximum) ? '' : maximum}
          disabled={busy} onChange={event => setMaximum(event.target.valueAsNumber)} /></label>
        {error && <p className="error-message" role="alert">{errorMessage(error)}</p>}
        <button className="button primary" disabled={busy}>{t(busy ? 'loadingTitle' : 'channelStartAudit')}</button>
      </form>
    </Dialog>}
  </>
}
