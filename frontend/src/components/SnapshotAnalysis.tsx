import { useEffect, useState } from 'react'
import {
  analysisSource, fetchAnalysis, fetchAnalysisSettings,
  retryAnalysis, setAnalysisStopped, setAutoAnalysis, startBatchAnalysis,
  type AnalysisPage, type AnalysisSettings, type InspectionRun,
} from '../api'
import { useLocale } from '../localization'
import { Dialog } from './Dialog'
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

export function SnapshotAnalysis({ run, onViewSnapshots }: {
  run?: InspectionRun; onViewSnapshots: () => void
}) {
  const { t, errorMessage } = useLocale()
  const id = run?.id ?? ''
  const [settings, setSettings] = useState<AnalysisSettings | null>(null)
  const [data, setData] = useState<AnalysisPage | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [actionError, setActionError] = useState<Error | null>(null)
  const [busy, setBusy] = useState(false)
  const [autoSaved, setAutoSaved] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [confirm, setConfirm] = useState(false)
  const [targeted, setTargeted] = useState(false)
  const [limit, setLimit] = useState<20 | null>(20)
  const captureRunning = run?.status === 'running'

  useEffect(() => {
    const controller = new AbortController()
    void Promise.all([
      fetchAnalysisSettings(controller.signal),
      id ? fetchAnalysis(id, 1, '', controller.signal) : Promise.resolve(null),
    ]).then(([nextSettings, result]) => {
      if (controller.signal.aborted) return
      setSettings(nextSettings); setData(result); setError(null)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Snapshot AI review failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [id, refresh])

  useEffect(() => {
    if (error || (!captureRunning && !data?.summary.queued && !data?.summary.analyzing)) return
    const timer = setInterval(() => setRefresh(value => value + 1), 2000)
    return () => clearInterval(timer)
  }, [captureRunning, data, error])

  async function mutate(action: () => Promise<unknown>) {
    setBusy(true); setActionError(null)
    try {
      await action()
    } catch (cause) {
      console.error('Snapshot AI review action failed:', cause)
      setActionError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setBusy(false); setRefresh(value => value + 1)
    }
  }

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
          {Boolean(data?.summary.total) && <button className="button primary" onClick={onViewSnapshots}>{t('batchOpenSnapshots')}</button>}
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
  </section>
}
