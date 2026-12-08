import { useEffect, useRef, useState } from 'react'
import { fetchInspectionItems, fetchInspectionRuns, fetchSnapshotBatch, inspectionStatusKeys as statusKeys, regionKeys, setSnapshotChannelExcluded, startSnapshotBatch, stopSnapshotBatchBrand, type CameraBrandFilter, type CaptureItemFilters, type InspectionItem, type InspectionItemPage, type InspectionRun, type RecognitionRecord } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'
import { Dialog } from './Dialog'
import { BatchLibrary } from './BatchLibrary'
import { BatchSnapshotGallery } from './BatchSnapshotGallery'
import { reportCameraName } from '../reportShops'

export function InspectionProgress({ run, manual, onViewReport, onStop, stopBusy }: {
  run: InspectionRun; manual: boolean; onViewReport?: (filters: CaptureItemFilters) => void
  onStop?: (brand: Exclude<CameraBrandFilter, ''>) => void; stopBusy?: boolean
}) {
  const { t } = useLocale()
  const id = run.id
  const processed = run.completed + run.failed + run.skipped
  function reviewActions(failed: number, skipped: number, brand: CaptureItemFilters['brand'] = '') {
    return onViewReport && <div className="configuration-actions">
      <button className="text-button" disabled={!failed}
        onClick={() => onViewReport({ status: 'failed', brand })}>{t('captureViewFailed', { count: failed })}</button>
      <button className="text-button" disabled={!skipped}
        onClick={() => onViewReport({ status: 'skipped', brand })}>{t('captureViewSkipped', { count: skipped })}</button>
    </div>
  }
  return <div className="worker-panel-body">
    {run.brand_progress?.length ? <div className="capture-brand-progress">
      {run.brand_progress.map(group => {
        const name = group.brand === 'DAHAU' ? 'Dahua' : group.brand === 'HIKVISION' ? 'Hikvision' : t('captureBrandUnknown')
        const done = group.completed + group.failed + group.skipped
        const requested = group.brand !== 'UNKNOWN' && (run.stop_requested?.includes(group.brand) ?? false)
        const canStop = group.brand !== 'UNKNOWN' && manual && run.status === 'running' &&
          onStop && run.capture_brands?.includes(group.brand)
        return <section className="capture-brand-card" key={group.brand} aria-label={name}>
          <div className="capture-brand-heading"><strong>{name}</strong>
            <span>{t('captureProgress', { done, total: group.total })}</span></div>
          <progress max={Math.max(1, group.total)} value={done}
            aria-label={t('captureBrandProgressLabel', { brand: name })} />
          <p role="status">{t('captureBrandCounts', {
            saved: group.saved, failed: group.failed, skipped: group.skipped,
            stopped: group.stopped, interrupted: group.interrupted,
          })}</p>
          {reviewActions(group.failed, group.skipped, group.brand)}
          {group.brand === 'UNKNOWN' && <p className="field-hint">{t('captureBrandUnknownHint')}</p>}
          {canStop && group.brand !== 'UNKNOWN' && <button className="button secondary" disabled={stopBusy || requested}
            onClick={() => onStop(group.brand === 'HIKVISION' ? 'HIKVISION' : 'DAHAU')}>
            {t(requested ? 'captureStoppingBrand' : 'captureStopBrand', { brand: name })}
          </button>}
        </section>
      })}
    </div> : <>
      <label>{t('captureProgress', { done: processed, total: run.total })}
        <progress max={Math.max(1, run.total)} value={processed} aria-label={t('captureProgressLabel')} />
      </label>
      <p role="status">{t('captureSaved', { count: run.saved })}</p>
      {Boolean(run.stopped) && <p role="status">{t('captureStoppedCount', { count: run.stopped ?? 0 })}</p>}
      <p className="field-hint">{t('captureBrandUnknownHint')}</p>
      {reviewActions(run.failed, run.skipped)}
    </>}
    {!run.brand_progress?.length && manual && run.status === 'running' && onStop && <div className="configuration-actions">
      {run.capture_brands?.map(brand => {
        const requested = run.stop_requested?.includes(brand) ?? false
        const name = brand === 'DAHAU' ? 'Dahua' : 'Hikvision'
        return <button key={brand} className="button secondary" disabled={stopBusy || requested}
          onClick={() => onStop(brand)}>{t(requested ? 'captureStoppingBrand' : 'captureStopBrand', { brand: name })}</button>
      })}
    </div>}
    {Boolean(run.stop_requested?.length) && run.status === 'running' && <p role="status">{t('captureStoppingHint')}</p>}
    {run.error && <p className="error-message" role="alert">{t('batchFailureDetail', { reason: run.error })}</p>}
    {manual && id && onViewReport && <div className="configuration-actions">
      <button className="text-button" onClick={() => onViewReport({ status: '', brand: '' })}>{t('batchViewReport')}</button>
    </div>}
  </div>
}

export function InspectionReports({ onSelect, onSchedules, initialBatch, initialFailures = false }: {
  onSelect: (record: RecognitionRecord) => void; onSchedules: () => void; initialBatch?: string; initialFailures?: boolean
}) {
  const { t, formatDate, errorMessage } = useLocale()
  const [runs, setRuns] = useState<InspectionRun[]>([])
  const [selected, setSelected] = useState(initialBatch ?? '')
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<InspectionItemPage | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<Error | null>(null)
  const [itemsError, setItemsError] = useState<Error | null>(null)
  const [captureDetails, setCaptureDetails] = useState(Boolean(initialBatch && initialFailures))
  const [captureFilters, setCaptureFilters] = useState<CaptureItemFilters>({
    status: initialBatch && initialFailures ? 'failed' : 'issues', brand: '',
  })
  const captureLog = useRef<HTMLDetailsElement>(null)
  const focusInitialFailures = useRef(Boolean(initialBatch && initialFailures))
  const [starting, setStarting] = useState(false)
  const [startError, setStartError] = useState<Error | null>(null)
  const [stopBusy, setStopBusy] = useState(false)
  const [stopError, setStopError] = useState<Error | null>(null)
  const [confirmBatch, setConfirmBatch] = useState(false)
  const [captureBrand, setCaptureBrand] = useState<CameraBrandFilter>('')
  const [captureLimit, setCaptureLimit] = useState('')
  const [recheckSkipped, setRecheckSkipped] = useState(false)
  const [exclusionBusy, setExclusionBusy] = useState<string | null>(null)
  const [exclusionError, setExclusionError] = useState<Error | null>(null)
  const [exclusionSaved, setExclusionSaved] = useState(false)
  const run = runs.find(entry => entry.id === selected)
  const itemRevision = run ? `${run.status}:${run.completed}:${run.failed}:${run.skipped}:${run.interrupted}:${run.stopped}:${run.saved}` : ''

  useEffect(() => {
    if (!focusInitialFailures.current || !run || run.id !== initialBatch || !captureLog.current) return
    focusInitialFailures.current = false
    captureLog.current.scrollIntoView({ block: 'start' })
    captureLog.current.querySelector('summary')?.focus()
  }, [run, initialBatch])

  useEffect(() => {
    const controller = new AbortController()
    void fetchInspectionRuns(controller.signal).then(async result => {
      if (selected && !result.some(run => run.id === selected)) {
        result = [...result, await fetchSnapshotBatch(selected, controller.signal)]
      }
      if (controller.signal.aborted) return
      setRuns(result)
      setError(null)
      setLoading(false)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Inspection runs failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
      setLoading(false)
    })
    return () => controller.abort()
  }, [refresh, selected])

  useEffect(() => {
    if (error || !runs.some(run => run.status === 'running')) return
    const timer = setInterval(() => setRefresh(value => value + 1), 2000)
    return () => clearInterval(timer)
  }, [runs, error])

  useEffect(() => {
    if (!selected || !captureDetails) return
    const controller = new AbortController()
    void fetchInspectionItems(selected, page, controller.signal, captureFilters).then(result => {
      if (controller.signal.aborted) return
      const lastPage = Math.max(1, Math.ceil(result.total / result.page_size))
      if (page > lastPage) { setItems(null); setPage(lastPage); return }
      setItems(result); setItemsError(null)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Inspection items failed to load:', cause)
      setItemsError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [selected, page, refresh, itemRevision, captureDetails, captureFilters])

  function filterCaptures(filters: CaptureItemFilters) {
    setCaptureFilters(filters); setPage(1); setItems(null); setItemsError(null)
    setExclusionError(null); setExclusionSaved(false)
  }

  function viewCaptureReport(filters: CaptureItemFilters) {
    filterCaptures(filters); setCaptureDetails(true)
    captureLog.current?.scrollIntoView({ block: 'start' })
    captureLog.current?.querySelector('summary')?.focus()
  }

  function selectBatch(id: string) {
    focusInitialFailures.current = false
    setSelected(id); setItems(null); setItemsError(null); setPage(1); setCaptureDetails(false)
    setCaptureFilters({ status: 'issues', brand: '' })
    setExclusionError(null); setExclusionSaved(false); setStopError(null); setError(null)
  }

  function reload() {
    setLoading(true); setError(null); setRefresh(value => value + 1)
  }

  async function captureAll() {
    setConfirmBatch(false); setStarting(true); setStartError(null)
    try {
      const batch = await startSnapshotBatch(recheckSkipped, captureBrand, captureLimit ? Number(captureLimit) : undefined)
      setRecheckSkipped(false)
      setCaptureLimit('')
      setRuns(current => [batch, ...current]); selectBatch(batch.id)
      setError(null); setRefresh(value => value + 1)
    } catch (cause) {
      console.error('Snapshot batch failed to start:', cause)
      setStartError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setStarting(false)
    }
  }

  async function toggleExclusion(item: InspectionItem) {
    setExclusionBusy(item.id); setExclusionError(null); setExclusionSaved(false)
    try {
      const result = await setSnapshotChannelExcluded(selected, item.id, !item.excluded)
      setItems(current => current ? { ...current, items: current.items.map(entry =>
        entry.id === item.id ? { ...entry, excluded: result.skip } : entry) } : current)
      setExclusionSaved(true)
    } catch (cause) {
      console.error('Channel exclusion update failed:', cause)
      setExclusionError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setExclusionBusy(null)
    }
  }

  async function stopCapture(brand: Exclude<CameraBrandFilter, ''>) {
    if (!run?.id) return
    setStopBusy(true); setStopError(null)
    try {
      await stopSnapshotBatchBrand(run.id, brand)
    } catch (cause) {
      console.error('Snapshot capture stop failed:', cause)
      setStopError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setStopBusy(false); setRefresh(value => value + 1)
    }
  }

  const totalPages = items ? Math.max(1, Math.ceil(items.total / items.page_size)) : 1
  return <>
    <div className="page-heading inspection-page-heading"><div><p className="eyebrow">{t('operations')}</p><h1>{t('inspectionReports')}</h1>
      <p className="page-description">{t('inspectionReportsDescription')}</p></div>
      <div className="configuration-actions">
        {selected && <button className="button secondary" type="button"
          onClick={() => selectBatch('')}>
          <Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} />{t('batchBackLibrary')}
        </button>}
        <button className="button secondary" onClick={reload} disabled={loading}><Icon name="refresh" size={16} />{t('refresh')}</button>
      </div>
    </div>
    <section className="inspection-actions" aria-label={t('inspectionStartOptions')}>
      <div className="inspection-action">
        <div><h2>{t('manualCaptureTitle')}</h2><p>{t('manualCaptureHint')}</p></div>
        <button className="button primary" disabled={starting || runs.some(run => run.status === 'running')}
          onClick={() => setConfirmBatch(true)}><Icon name="camera" size={16} />{t(starting ? 'batchStarting' : 'manualCaptureStart')}</button>
      </div>
      <div className="inspection-action">
        <div><h2>{t('automaticCheckTitle')}</h2><p>{t('automaticCheckHint')}</p></div>
        <button className="button secondary" onClick={onSchedules}><Icon name="clock" size={16} />{t('monitoringManageSchedules')}</button>
      </div>
    </section>
    {starting && <p role="status">{t('batchStartingHint')}</p>}
    {startError && <div className="error-message inspection-start-error" role="alert">{errorMessage(startError)}</div>}
    <div className="inspection-results-heading"><h2>{t('inspectionResultsTitle')}</h2><p>{t('inspectionResultsHint')}</p>
      <p className="inspection-storage-reminder">{t('batchStorageReminder')}</p>
    </div>
    {!error && <div hidden={Boolean(selected)}>
      <BatchLibrary revision={refresh} active={!selected} onOpen={selectBatch} />
    </div>}
    {(selected || error || stopError) && <div className="batch-review">
    {run && <div className="batch-detail-heading">
      <h2>{run.schedule_name || t('batchSourceManual')} · {formatDate(run.started_at, true)} · {selected.slice(0, 8)}</h2>
    </div>}
    {selected && <section className="records-panel report-selection" aria-label={t('batchRun')}>
    <div className="filter-bar">
      <label>{t('batchRun')} <select value={selected} disabled={!runs.length}
        onChange={event => selectBatch(event.target.value)}>
        {!runs.length && <option value="">{t(loading ? 'loadingTitle' : 'reportChooseRun')}</option>}
        {runs.map(entry => <option key={entry.id} value={entry.id}>
          {`${entry.schedule_name ? `${entry.schedule_name} · ` : ''}${formatDate(entry.started_at, true)} · ${entry.id?.slice(0, 8)}`}
        </option>)}
      </select></label>
      {run && <span className="badge">{t(statusKeys[run.status] ?? 'runUnknown')}</span>}
    </div>
    </section>}
    {error && <div className="error-message" role="alert">{errorMessage(error)}</div>}
    {stopError && <div className="error-message" role="alert">{errorMessage(stopError)}</div>}
    {selected && !run && !error && <p role="status">{t('loadingTitle')}</p>}
    {run?.id && <>
    <section className="records-panel report-capture-panel" aria-label={t('batchCaptureOverview')}>
      <div className="panel-heading"><h2>{t('batchCaptureOverview')}</h2>
        <span className="field-hint">{t('reportCounts', {
          total: run.total, completed: run.completed, failed: run.failed, skipped: run.skipped, interrupted: run.interrupted,
        })}</span>
      </div>
      <InspectionProgress run={run} manual onViewReport={viewCaptureReport}
        onStop={brand => { void stopCapture(brand) }} stopBusy={stopBusy} />
    </section>
    <details className="report-help capture-log" ref={captureLog} open={captureDetails}
      onToggle={event => setCaptureDetails(event.currentTarget.open)}>
      <summary>{t('batchCaptureLog')}</summary>
    <div className="report-help-content">
      <p>{t('batchCaptureLogHint')}</p>
      {captureFilters.status === 'failed' && <p className="field-hint">{t('captureFailureInterpretation')}</p>}
      <div className="filter-bar capture-log-filters">
        <label>{t('result')}<select value={captureFilters.status}
          onChange={event => filterCaptures({ ...captureFilters, status: event.target.value })}>
          <option value="issues">{t('captureIssues')}</option>
          <option value="">{t('captureAllResults')}</option>
          {['failed', 'skipped', 'completed', 'pending', 'capturing', 'captured', 'stopped', 'interrupted'].map(status =>
            <option key={status} value={status}>{t(statusKeys[status] ?? 'runUnknown')}</option>)}
        </select></label>
        <label>{t('batchBrand')}<select value={captureFilters.brand} onChange={event => {
          const brand = event.target.value
          if (brand === '' || brand === 'DAHAU' || brand === 'HIKVISION' || brand === 'UNKNOWN') {
            filterCaptures({ ...captureFilters, brand })
          }
        }}>
          <option value="">{t('captureAllBrands')}</option>
          <option value="DAHAU">Dahua</option><option value="HIKVISION">Hikvision</option>
          <option value="UNKNOWN">{t('captureBrandUnknown')}</option>
        </select></label>
      </div>
    {exclusionError && <div className="error-message" role="alert">{errorMessage(exclusionError)}</div>}
    {exclusionSaved && <p role="status">{t('batchExclusionSaved')}</p>}
    {itemsError && <div className="error-message" role="alert">{errorMessage(itemsError)}
      <button className="text-button" onClick={() => { setItemsError(null); setRefresh(value => value + 1) }}>{t('refresh')}</button>
    </div>}
      <div className="table-container">
        <table><thead><tr><th scope="col">{t('shopCode')}</th><th scope="col">{t('cameraChannel')}</th>
          <th scope="col">{t('result')}</th><th scope="col">{t('captureTime')}</th>
          <th scope="col">{t('captureReason')}</th><th scope="col">{t('actions')}</th></tr></thead>
          <tbody>{items?.items.map(item => <tr key={item.id}>
            <td>{item.shop_code}<span className="cell-subtitle">{item.region === 'Hong Kong' || item.region === 'Macau' ?
              t(regionKeys[item.region]) : item.region}</span></td>
            <td>{reportCameraName(item.channel, item.camera_name)}
              {item.recorder_index !== undefined && <span className="cell-subtitle">{t('captureRecorder', { index: item.recorder_index })}</span>}</td>
            <td>{t(statusKeys[item.status] ?? 'runUnknown')}</td><td>{formatDate(item.captured_at, true)}</td>
            <td className="capture-reason">{item.message || t('captureNoDetails')}
              <span className="cell-subtitle">{item.coverage_method === 'recorder_titles' ? t('coverageTitles') :
              item.coverage_method === 'count_fallback' ? t('coverageFallback') :
              item.coverage_method === 'configured_count' ? t('coverageConfiguredCount') :
              item.coverage_method === 'channel_audit' ? t('coverageChannelAudit') :
              item.coverage_method === 'discovered_channel' ? t('coverageDiscoveredChannel') :
              item.coverage_method === 'excluded' ? t('coverageExcluded') : t('coverageNone')}</span></td><td>
              {item.can_exclude && <button className="text-button" disabled={exclusionBusy !== null || run.status === 'running'}
                onClick={() => { void toggleExclusion(item) }}>{t(item.excluded ? 'batchEnableChannel' : 'batchSkipChannel')}</button>}
            </td>
          </tr>)}</tbody>
        </table>
        {!items && !itemsError && <div className="empty-state" role="status">{t('loadingTitle')}</div>}
        {items?.total === 0 && <div className="empty-state" role="status">{t('captureNoMatches')}</div>}
      </div>
      <footer className="table-footer"><span>{items ? t('recordCount', { count: items.total }) : ''}</span>
        <div className="pagination">
          <button className="icon-button" disabled={!items || page === 1} aria-label={t('previousPage')}
            onClick={() => { setItems(null); setPage(value => value - 1) }}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
          <span>{t('pageOf', { page, total: totalPages })}</span>
          <button className="icon-button" disabled={!items || page >= totalPages} aria-label={t('nextPage')}
            onClick={() => { setItems(null); setPage(value => value + 1) }}><Icon name="chevron" size={16} /></button>
        </div></footer>
    </div>
    </details>
    <BatchSnapshotGallery key={run.id} run={{ ...run, id: run.id }} revision={refresh} onSelect={onSelect} />
    </>}
    </div>}
    {confirmBatch && <Dialog className="capture-confirmation" title={t('batchCaptureAll')} subtitle={t('batchConfirm')} onClose={() => setConfirmBatch(false)}>
      <form className="dialog-body" id="dialog-description" onSubmit={event => { event.preventDefault(); void captureAll() }}>
        <label>{t('batchBrand')}<select value={captureBrand} onChange={event => {
          const value = event.target.value
          if (value === '' || value === 'DAHAU' || value === 'HIKVISION') setCaptureBrand(value)
        }}>
          <option value="">{t('batchBrandBoth')}</option>
          <option value="DAHAU">Dahua</option>
          <option value="HIKVISION">Hikvision</option>
        </select></label>
        <label>{t('batchCaptureLimit')}<input type="number" min="1" max="2147483647" step="1"
          value={captureLimit} onChange={event => setCaptureLimit(event.target.value)} aria-describedby="capture-limit-hint" /></label>
        <p id="capture-limit-hint">{t('batchCaptureLimitHint')}</p>
        {captureLimit && <p>{t('aiConsent')}</p>}
        <p>{t('batchArchiveHint')}</p>
        <p>{t('batchSkipHint')}</p>
        <label className="report-option"><input type="checkbox" checked={recheckSkipped} onChange={event => setRecheckSkipped(event.target.checked)} />
          {t('batchRecheckSkipped')}</label>
        <button className="button primary" type="submit">{t('manualCaptureStart')}</button>
      </form>
    </Dialog>}
  </>
}
