import { useEffect, useState } from 'react'
import {
  ApiError, analysisSource, analysisStatusKeys, fetchAnalysis, fetchAnalysisReport, fetchAnalysisSettings, fetchRecord, outcomeKeys, regionKeys,
  checkFailedSignal, readFailedTimestamp, retryAnalysis, setAnalysisStopped, setAutoAnalysis, startBatchAnalysis,
  type AnalysisPage, type AnalysisSettings, type AnalysisStatus, type InspectionRun, type RecognitionRecord,
} from '../api'
import { useLocale } from '../localization'
import { Dialog } from './Dialog'
import { Icon } from './Icon'
import { matchesReportSearch, reportCameraName, useReportShops } from '../reportShops'
import { ReportShopCell, ReportShopNotice, ReportSnapshotLink } from './ReportShopDetails'
import { TargetedAnalysisDialog } from './TargetedAnalysisDialog'

export function AnalysisProgress({ summary, saved }: { summary: AnalysisPage['summary']; saved: number }) {
  const { t } = useLocale()
  return <div className="analysis-progress">
    <label>{t('aiProgress', { done: summary.completed + summary.failed, total: summary.total, saved })}
      <progress max={Math.max(1, summary.total)} value={summary.completed + summary.failed} aria-label={t('aiProgressLabel')} />
    </label>
    <p className="sr-only" role="status">{t('aiCounts', {
      queued: summary.queued, analyzing: summary.analyzing, completed: summary.completed,
      failed: summary.failed, stopped: summary.stopped, flagged: summary.flagged,
    })}</p>
    <dl className="analysis-metrics">
      {([
        ['queued', 'aiQueued'], ['analyzing', 'aiAnalyzing'], ['completed', 'runCompleted'],
        ['failed', 'runFailed'], ['stopped', 'runStopped'], ['flagged', 'flagged'],
      ] as const).map(([key, title]) => <div key={key} className={`analysis-metric analysis-metric-${key}`}>
        <dt>{t(title)}</dt><dd>{summary[key]}</dd>
      </div>)}
    </dl>
    {!summary.worker_online && (summary.queued > 0 || summary.analyzing > 0) &&
      <p className="error-message" role="alert">{t('aiOffline')}</p>}
    {summary.stop_requested && <p role="status">{t(summary.analyzing ? 'aiStoppingHint' : 'aiStoppedHint')}</p>}
  </div>
}

export function SnapshotAnalysis({ run, onSelect }: {
  run?: InspectionRun; onSelect: (record: RecognitionRecord) => void
}) {
  const { t, formatDate, errorMessage } = useLocale()
  const id = run?.id ?? ''
  const [settings, setSettings] = useState<AnalysisSettings | null>(null)
  const [data, setData] = useState<AnalysisPage | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [actionError, setActionError] = useState<Error | null>(null)
  const [reviewError, setReviewError] = useState<{ id: string; error: Error } | null>(null)
  const [busy, setBusy] = useState(false)
  const [autoSaved, setAutoSaved] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [confirm, setConfirm] = useState(false)
  const [targeted, setTargeted] = useState(false)
  const [limit, setLimit] = useState<20 | null>(20)
  const [view, setView] = useState(false)
  const shopDetails = useReportShops(view)
  const [status, setStatus] = useState<AnalysisStatus | ''>('')
  const [search, setSearch] = useState('')
  const [searchData, setSearchData] = useState<AnalysisPage | null>(null)
  const [searchError, setSearchError] = useState<Error | null>(null)
  const [searchRefresh, setSearchRefresh] = useState(0)
  const [page, setPage] = useState(1)
  const captureRunning = run?.status === 'running'
  const searching = view && Boolean(search.trim())
  const searchPolling = Boolean(captureRunning || data?.summary.queued || data?.summary.analyzing)
  const serverPage = searching ? 1 : page
  const serverStatus = searching ? '' : status

  useEffect(() => {
    const controller = new AbortController()
    void Promise.all([
      fetchAnalysisSettings(controller.signal),
      id ? fetchAnalysis(id, serverPage, serverStatus, controller.signal) : Promise.resolve(null),
    ]).then(([nextSettings, result]) => {
      if (controller.signal.aborted) return
      if (result && serverPage > Math.max(1, Math.ceil(result.total / result.page_size))) {
        setPage(Math.max(1, Math.ceil(result.total / result.page_size)))
        return
      }
      setSettings(nextSettings); setData(result); setError(null)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Snapshot AI review failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [id, serverPage, serverStatus, refresh])

  useEffect(() => {
    if (error || (!captureRunning && !data?.summary.queued && !data?.summary.analyzing)) return
    const timer = setInterval(() => setRefresh(value => value + 1), 2000)
    return () => clearInterval(timer)
  }, [captureRunning, data, error])

  useEffect(() => {
    if (!searching || !id) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    async function load() {
      try {
        const result = await fetchAnalysisReport(id, controller.signal)
        if (controller.signal.aborted) return
        setSearchData(result); setSearchError(null)
        if (searchPolling) timer = setTimeout(() => { void load() }, 2000)
      } catch (cause) {
        if (controller.signal.aborted) return
        console.error('Snapshot AI search failed to load:', cause)
        setSearchData(null)
        setSearchError(cause instanceof Error ? cause : new Error(String(cause)))
      }
    }
    void load()
    return () => { controller.abort(); if (timer) clearTimeout(timer) }
  }, [id, searching, searchPolling, searchRefresh])

  async function mutate(action: () => Promise<unknown>) {
    setBusy(true); setActionError(null)
    try {
      await action()
    } catch (cause) {
      console.error('Snapshot AI review action failed:', cause)
      setActionError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setBusy(false); setRefresh(value => value + 1); setSearchRefresh(value => value + 1)
    }
  }

  async function reviewRecord(recordId: string) {
    setBusy(true); setReviewError(null)
    try {
      const record = await fetchRecord(recordId)
      setView(false); setSearch(''); setPage(1); onSelect(record)
    } catch (cause) {
      console.error('Snapshot AI review action failed:', cause)
      setReviewError({ id: recordId, error: cause instanceof Error ? cause : new Error(String(cause)) })
    } finally {
      setBusy(false); setRefresh(value => value + 1)
    }
  }

  const waitingForShops = searching && !/^\d+$/.test(search.trim()) && shopDetails.loading
  const filtered = searching && searchData && !searchError && !waitingForShops ? searchData.items.filter(item =>
    (!status || item.status === status) && matchesReportSearch(item, shopDetails.shops, search)) : null
  const total = searching ? filtered?.length ?? 0 : data?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / 20))
  const currentPage = Math.min(page, totalPages)
  const rows = searching ? filtered?.slice((currentPage - 1) * 20, currentPage * 20) : data?.items
  const reportUrl = analysisSource(id) + '/report'
  return <section className="records-panel" aria-label={t('aiReview')}>
    <div className="panel-heading"><h2>{t('aiReview')}</h2>
      <button className="text-button" disabled={busy} onClick={() => setRefresh(value => value + 1)}>{t('refresh')}</button>
    </div>
    <div className="worker-panel-body">
      <p className="field-hint">{t('aiReviewDescription')}</p>
      {settings && !settings.configured && <p className="error-message" role="alert">{t('aiConfigurationError')}</p>}
      {settings && !settings.worker_enabled && <p className="error-message" role="alert">{t('aiDisabled')}</p>}
      {error && <p className="error-message" role="alert">{errorMessage(error)}</p>}
      {actionError && <p className="error-message" role="alert">{errorMessage(actionError)}</p>}
      {run?.analysis_error && <p className="error-message" role="alert">{t('aiEnqueueError', { reason: run.analysis_error })}</p>}
      {!run && <p className="empty-state">{t('aiChooseRun')}</p>}
      {run && !data && !error && <p role="status">{t('loadingTitle')}</p>}
      {run && data && <>
        <AnalysisProgress summary={data.summary} saved={run.saved} />
        {data.summary.total < run.saved && <p className="field-hint">{t('aiBatchCoverage', {
          total: data.summary.total, saved: run.saved,
        })}</p>}
      </>}
      {run && <div className="analysis-actions">
        <div className="configuration-actions">
          <button className={`button ${data?.summary.total ? 'secondary' : 'primary'}`}
            disabled={busy || !settings?.configured || captureRunning || !run.saved || data?.summary.stop_requested}
            onClick={() => { setLimit(20); setConfirm(true) }}>{t('aiAnalyzeBatch')}</button>
          <button className="button secondary"
            disabled={busy || !settings?.configured || captureRunning || !run.saved || data?.summary.stop_requested}
            onClick={() => setTargeted(true)}>{t('aiTargeted')}</button>
          {data && (data.summary.stop_requested || data.summary.queued > 0 || data.summary.analyzing > 0 || captureRunning) &&
            <button className="button secondary" disabled={busy || (data.summary.stop_requested && !settings?.configured)}
              onClick={() => { void mutate(() => setAnalysisStopped(id, !data.summary.stop_requested)) }}>
              {t(data.summary.stop_requested ? 'aiResume' : 'aiStop')}
            </button>}
          {Boolean(data?.summary.total) && <button className="button primary" onClick={() => setView(true)}>{t('aiResults')}</button>}
          {Boolean(data?.summary.failed) && <button className="button secondary" disabled={busy || !settings?.configured}
            onClick={() => { void mutate(() => retryAnalysis(id)) }}>{t('aiRetry')}</button>}
        </div>
        {Boolean(data?.summary.total) && <a className="text-button" href={reportUrl} download>{t('aiDownload')}</a>}
      </div>}
      <p className="field-hint">{t('aiConsent')}</p>
      <details className="report-help analysis-automation">
        <summary>{t('aiAutomationSettings')}
          {settings && <span className="count-badge">{t(settings.auto_analyze ? 'aiAutoOn' : 'aiAutoOff')}</span>}
        </summary>
        <div className="report-help-content">
          <label className="report-option"><input type="checkbox" checked={settings?.auto_analyze ?? false}
            aria-describedby="analysis-auto-hint"
            disabled={busy || !settings || (!settings.configured && !settings.auto_analyze)}
            onChange={event => {
              const checked = event.target.checked
              setAutoSaved(false)
              void mutate(async () => { setSettings(await setAutoAnalysis(checked)); setAutoSaved(true) })
            }} /><span>{t('aiAuto')}</span></label>
          <p id="analysis-auto-hint">{t('aiAutoScope')}</p>
          {autoSaved && <p role="status">{t('aiSettingsSaved')}</p>}
        </div>
      </details>
      <details className="report-help"><summary>{t('aiHowItWorks')}</summary>
        <div className="report-help-content"><p>{t('aiHint')}</p><p>{t('aiWorkerHint')}</p></div>
      </details>
    </div>
    {confirm && <Dialog title={t('aiAnalyzeBatch')} subtitle={t('aiConsent')} onClose={() => setConfirm(false)}>
      <div className="dialog-body" id="dialog-description">
        <p>{t('aiPilotHint')}</p>
        <label>{t('aiScope')}<select value={limit === 20 ? '20' : 'all'}
          onChange={event => setLimit(event.target.value === '20' ? 20 : null)}>
          <option value="20">{t('aiPilot')}</option><option value="all">{t('aiAll')}</option>
        </select></label>
        <button className="button primary" disabled={busy} onClick={() => {
          setConfirm(false); void mutate(() => startBatchAnalysis(id, limit))
        }}>{t('aiStart')}</button>
      </div>
    </Dialog>}
    {targeted && <TargetedAnalysisDialog id={id} onClose={() => setTargeted(false)} onQueued={() => {
      setTargeted(false); setRefresh(value => value + 1)
    }} />}
    {view && <Dialog wide title={t('aiResults')} subtitle={id} onClose={() => {
      setView(false); setSearch(''); setPage(1); setReviewError(null)
    }}>
      <div className="dialog-body" id="dialog-description">
        {error && <p className="error-message" role="alert">{errorMessage(error)}</p>}
        {actionError && <p className="error-message" role="alert">{errorMessage(actionError)}</p>}
        <div className="configuration-actions">
          <button className="text-button" onClick={() => {
            setRefresh(value => value + 1); setSearchRefresh(value => value + 1)
          }}>{t('refresh')}</button>
          <a className="text-button" href={reportUrl} download>{t('aiDownload')}</a>
        </div>
        {data && run && <AnalysisProgress summary={data.summary} saved={run.saved} />}
        <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
        <div className="filter-bar report-filters"><label>{t('result')} <select value={status} onChange={event => {
          const value = event.target.value
          if (value === '' || value === 'queued' || value === 'analyzing' || value === 'completed' || value === 'failed' || value === 'stopped') {
            setStatus(value); setPage(1)
          }
        }}>
          <option value="">{t('batchReportAllResults')}</option>
          {(['queued', 'analyzing', 'completed', 'failed', 'stopped'] as const).map(value =>
            <option key={value} value={value}>{t(analysisStatusKeys[value])}</option>)}
        </select></label><label>{t('reportSearch')}<input type="search" value={search} maxLength={100}
          placeholder={t('reportSearchPlaceholder')} onChange={event => {
            const value = event.target.value
            if (!search.trim() && value.trim()) { setSearchData(null); setSearchError(null) }
            setSearch(value); setPage(1)
          }} /></label></div>
        {searching && searchError && <p className="error-message" role="alert">{errorMessage(searchError)}{' '}
          <button className="text-button" onClick={() => {
            setSearchError(null); setSearchRefresh(value => value + 1)
          }}>{t('tryAgain')}</button></p>}
        {searching && !searchError && (!searchData || waitingForShops) && <p role="status">{t('loadingTitle')}</p>}
        <div className="table-container"><table>
          <thead><tr><th scope="col">{t('shopCode')}</th><th scope="col">{t('reportShopDetails')}</th><th scope="col">{t('region')}</th><th scope="col">{t('cameraChannel')}</th>
            <th scope="col">{t('result')}</th><th scope="col">{t('reportDetails')}</th><th scope="col">{t('actions')}</th></tr></thead>
          <tbody>{rows?.map(item => <tr key={item.id}>
            <td>{item.shop_code}</td><ReportShopCell shops={shopDetails.shops} code={item.shop_code} region={item.region} />
            <td>{t(regionKeys[item.region])}</td><td>{reportCameraName(item.channel, item.record?.camera_name)}</td><td>{t(analysisStatusKeys[item.status])}
              {item.record && <span className="cell-subtitle">{t(outcomeKeys[item.record.outcome])}</span>}</td>
            <td>{item.message}
              {item.local_signal && <span className="cell-subtitle">
                {t(item.local_signal.status === 'flagged' ? 'signalLocalBlank' : 'signalLocalInconclusive')}
              </span>}
              {item.timestamp_fallback && <span className="cell-subtitle">
                {item.timestamp_fallback.state === 'readable'
                  ? t('aiTimestampFallbackReading', { reading: item.timestamp_fallback.reading ?? '—' })
                  : t(item.timestamp_fallback.state === 'unavailable'
                    ? 'timestampOcrUnavailable' : 'timestampOcrUnreadable')}
                {item.timestamp_fallback.difference_seconds !== null && ` ${t('aiTimestampFallbackDifference', {
                  seconds: item.timestamp_fallback.difference_seconds,
                })}`}
              </span>}
              {item.retry_at && <span className="cell-subtitle">{t('aiRetryAt', { time: formatDate(item.retry_at, true) })}</span>}
            </td><td><ReportSnapshotLink id={id} itemId={item.id} />
              {item.status === 'failed' && !item.local_signal &&
                <button className="text-button" disabled={busy} onClick={() => {
                  void mutate(() => checkFailedSignal(id, item.id))
                }}>{t('signalLocalAction')}</button>}
              {item.status === 'failed' && (!item.timestamp_fallback || item.timestamp_fallback.state === 'unavailable') &&
                <button className="text-button" disabled={busy} onClick={() => {
                  void mutate(() => readFailedTimestamp(id, item.id))
                }}>{t('aiTimestampFallbackAction')}</button>}
              {item.record && <button className="text-button" disabled={busy} onClick={() => {
                void reviewRecord(item.id)
              }}>{t('review')}</button>}
              {reviewError?.id === item.id && <p className="error-message" role="alert">
                {reviewError.error instanceof ApiError && reviewError.error.code === 'notFoundError'
                  ? t('aiRecordMissing') : errorMessage(reviewError.error)}
              </p>}</td>
          </tr>)}</tbody>
        </table>{rows && !rows.length && <p className="empty-state">{t('batchReportNoResults')}</p>}</div>
        <footer className="table-footer"><span>{(!searching || filtered) && t('recordCount', { count: total })}</span>
          <div className="pagination">
            <button className="icon-button" disabled={currentPage === 1} aria-label={t('previousPage')}
              onClick={() => setPage(currentPage - 1)}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
            <span>{t('pageOf', { page: currentPage, total: totalPages })}</span>
            <button className="icon-button" disabled={currentPage >= totalPages} aria-label={t('nextPage')}
              onClick={() => setPage(currentPage + 1)}><Icon name="chevron" size={16} /></button>
          </div>
        </footer>
      </div>
    </Dialog>}
  </section>
}
