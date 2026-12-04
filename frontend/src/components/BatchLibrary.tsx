import { useEffect, useState } from 'react'
import { fetchAnalysis, fetchBatchLibrary, inspectionStatusKeys, type AnalysisSummary, type BatchLibraryPage, type InspectionRun } from '../api'
import { useLocale } from '../localization'

function BatchCard({ run, onOpen }: { run: InspectionRun; onOpen: (id: string) => void }) {
  const { t, formatDate, errorMessage } = useLocale()
  const [summary, setSummary] = useState<AnalysisSummary | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    if (!run.id) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    void fetchAnalysis(run.id, 1, '', controller.signal).then(result => {
      if (controller.signal.aborted) return
      setSummary(result.summary); setError(null)
      if (run.status === 'running' || result.summary.queued || result.summary.analyzing) {
        timer = setTimeout(() => setRefresh(value => value + 1), 5000)
      }
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Batch AI summary failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => { controller.abort(); if (timer) clearTimeout(timer) }
  }, [run.id, run.status, refresh])
  return <article className="batch-card">
    <div className="batch-card-heading"><span className="badge">{t(run.schedule_name ? 'batchSourceScheduled' : 'batchSourceManual')}</span>
      <span className="field-hint">{t(inspectionStatusKeys[run.status] ?? 'runUnknown')}</span></div>
    <h3>{run.schedule_name || t('monitoringOnDemand')}</h3>
    <p>{formatDate(run.started_at, true)}</p>
    <span className="field-hint">{run.id?.slice(0, 8)}</span>
    <p>{t('monitoringRunCounts', { saved: run.saved, failed: run.failed, skipped: run.skipped })}</p>
    <progress max={Math.max(1, run.total)} value={run.completed + run.failed + run.skipped}
      aria-label={t('captureProgressLabel')} />
    {summary && !error && <div className="batch-ai-summary">
      <p>{t('aiProgress', { done: summary.completed + summary.failed, total: summary.total, saved: run.saved })}</p>
      <p className="field-hint">{t('aiCounts', {
        queued: summary.queued, analyzing: summary.analyzing, completed: summary.completed,
        failed: summary.failed, stopped: summary.stopped, flagged: summary.flagged,
      })}</p>
    </div>}
    {!summary && !error && <p role="status">{t('loadingTitle')}</p>}
    {error && <p className="error-message" role="alert">{errorMessage(error)}{' '}
      <button className="text-button" onClick={() => setRefresh(value => value + 1)}>{t('tryAgain')}</button></p>}
    <button className="button primary" onClick={() => { if (run.id) onOpen(run.id) }}>{t('batchOpenSnapshots')}</button>
  </article>
}

export function BatchLibrary({ revision, active, onOpen }: {
  revision: number; active: boolean; onOpen: (id: string) => void
}) {
  const { t, errorMessage } = useLocale()
  const [source, setSource] = useState('')
  const [schedule, setSchedule] = useState('')
  const [status, setStatus] = useState('')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [page, setPage] = useState(1)
  const [data, setData] = useState<BatchLibraryPage | null>(null)
  const [settledKey, setSettledKey] = useState('')
  const [error, setError] = useState<Error | null>(null)
  const requestKey = JSON.stringify([page, source, schedule, status, from, to, active])
  const loading = settledKey !== requestKey
  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    void fetchBatchLibrary(page, { source, schedule, status, from, to }, controller.signal).then(result => {
      if (controller.signal.aborted) return
      const last = Math.max(1, Math.ceil(result.total / result.page_size))
      if (page > last) { setPage(last); return }
      setData(result); setError(null); setSettledKey(requestKey)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Batch library failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause))); setSettledKey(requestKey)
    })
    return () => controller.abort()
  }, [page, source, schedule, status, from, to, active, revision, requestKey])
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / 6))
  const currentPage = Math.min(page, pages)
  return <section className="records-panel batch-library" aria-label={t('batchLibrary')}>
    <div className="panel-heading"><h2>{t('batchLibrary')}</h2><span>{t('batchCount', { count: data?.total ?? 0 })}</span></div>
    <div className="filter-bar batch-filters">
      <label>{t('batchSource')}<select value={source} onChange={event => {
        setSource(event.target.value); setSchedule(''); setPage(1)
      }}><option value="">{t('batchSourceAll')}</option><option value="manual">{t('batchSourceManual')}</option>
        <option value="scheduled">{t('batchSourceScheduled')}</option></select></label>
      <label>{t('scheduleName')}<select value={schedule} disabled={source === 'manual'} onChange={event => {
        setSchedule(event.target.value); setPage(1)
      }}><option value="">{t('batchAllSchedules')}</option>
        {data?.schedules.map(name =>
          <option key={name} value={name}>{name}</option>)}</select></label>
      <label>{t('scheduleStatus')}<select value={status} onChange={event => {
        setStatus(event.target.value); setPage(1)
      }}><option value="">{t('batchReportAllResults')}</option>
        {['completed', 'interrupted', 'running', 'stopped'].map(value =>
          <option key={value} value={value}>{t(inspectionStatusKeys[value] ?? 'runUnknown')}</option>)}</select></label>
      <label>{t('batchDateFrom')}<input type="date" value={from} max={to || undefined} onChange={event => {
        setFrom(event.target.value); setPage(1)
      }} /></label>
      <label>{t('batchDateTo')}<input type="date" value={to} min={from || undefined} onChange={event => {
        setTo(event.target.value); setPage(1)
      }} /></label>
    </div>
    <p className="field-hint batch-library-hint">{t('batchLibraryHint')}</p>
    {loading && <p className="empty-state" role="status">{t('loadingTitle')}</p>}
    {error && !loading && <p className="error-message" role="alert">{errorMessage(error)}</p>}
    {!loading && !error && !data?.items.length && <p className="empty-state">{t('batchNoMatches')}</p>}
    <div className="batch-cards">{active && !loading && !error && data?.items.map(run =>
      <BatchCard key={run.id} run={run} onOpen={onOpen} />)}</div>
    <footer className="table-footer"><span>{t('batchCount', { count: data?.total ?? 0 })}</span>
      <div className="pagination">
        <button className="text-button" disabled={loading || currentPage === 1} onClick={() => setPage(currentPage - 1)}>{t('previousPage')}</button>
        <span>{t('pageOf', { page: currentPage, total: pages })}</span>
        <button className="text-button" disabled={loading || currentPage === pages} onClick={() => setPage(currentPage + 1)}>{t('nextPage')}</button>
      </div>
    </footer>
  </section>
}
