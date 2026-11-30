import { useEffect, useState } from 'react'
import {
  analysisStatusKeys, fetchAnalysisReport, fetchRecord, fetchSnapshotBatchReport, inspectionStatusKeys,
  outcomeKeys, regionKeys, reviewKeys, type AnalysisPage, type InspectionItem,
  type InspectionRun, type RecognitionRecord, type SnapshotBatchReport,
} from '../api'
import { useLocale } from '../localization'
import { reportCameraName, shopKey, useReportShops } from '../reportShops'
import { filterBatchSnapshots, groupBatchSnapshots } from '../batchBrowsing'
import { Dialog } from './Dialog'
import { EvidenceImage } from './EvidenceImage'
import { ReportShopNotice } from './ReportShopDetails'
import { TargetedAnalysisDialog } from './TargetedAnalysisDialog'

const snapshotUrl = (id: string, itemId: string) =>
  `/api/snapshot-batches/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}/evidence`

export function BatchSnapshotGallery({ run, onSelect }: {
  run: InspectionRun & { id: string }; onSelect: (record: RecognitionRecord) => void
}) {
  const { t, formatDate, errorMessage } = useLocale()
  const [report, setReport] = useState<SnapshotBatchReport | null>(null)
  const [analysis, setAnalysis] = useState<AnalysisPage | null>(null)
  const [reportError, setReportError] = useState<Error | null>(null)
  const [analysisError, setAnalysisError] = useState<Error | null>(null)
  const [recordError, setRecordError] = useState<Error | null>(null)
  const [reviewBusy, setReviewBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [view, setView] = useState<'grid' | 'table'>('grid')
  const [page, setPage] = useState(1)
  const [previewId, setPreviewId] = useState<string | null>(null)
  const [targeted, setTargeted] = useState(false)
  const shopDetails = useReportShops(true)

  useEffect(() => {
    const controller = new AbortController()
    void fetchSnapshotBatchReport(run.id, controller.signal).then(result => {
      if (!controller.signal.aborted) { setReport(result); setReportError(null) }
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Batch snapshot gallery failed to load:', cause)
      setReportError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    void fetchAnalysisReport(run.id, true, controller.signal).then(result => {
      if (!controller.signal.aborted) { setAnalysis(result); setAnalysisError(null) }
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Batch snapshot statuses failed to load:', cause)
      setAnalysisError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [run.id, refresh])

  useEffect(() => {
    if (reportError || analysisError || (run.status !== 'running' && !analysis?.summary.queued && !analysis?.summary.analyzing)) return
    const timer = setTimeout(() => setRefresh(value => value + 1), 5000)
    return () => clearTimeout(timer)
  }, [run.status, analysis, reportError, analysisError, refresh])

  const jobs = new Map(analysis?.items.map(item => [item.id, item]))
  const waiting = !report || (Boolean(search.trim()) && shopDetails.loading) ||
    (Boolean(status) && (!analysis || Boolean(analysisError)))
  const filtered = filterBatchSnapshots(report?.items ?? [], jobs, shopDetails.shops, search, status)
  const totalPages = Math.max(1, Math.ceil(filtered.length / 24))
  const currentPage = Math.min(page, totalPages)
  const rows = filtered.slice((currentPage - 1) * 24, currentPage * 24)
  const previewIndex = filtered.findIndex(item => item.id === previewId)
  const preview = filtered[previewIndex]
  const unsaved = report?.items.filter(item => !item.has_evidence) ?? []

  async function review(item: InspectionItem) {
    const record = jobs.get(item.id)?.record
    if (!record) return
    setReviewBusy(true); setRecordError(null)
    try {
      const current = await fetchRecord(record.id)
      setPreviewId(null); onSelect(current)
    } catch (cause) {
      console.error('Batch snapshot recognition failed to load:', cause)
      setRecordError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally { setReviewBusy(false) }
  }

  function badges(item: InspectionItem) {
    const job = jobs.get(item.id)
    return <div className="snapshot-badges">
      <span className="badge">{t('batchCaptureState', { status: t(inspectionStatusKeys[item.status] ?? 'runUnknown') })}</span>
      <span>{analysisError ? t('batchAnalysisUnavailable') : !analysis ? t('loadingTitle') :
        t('batchAiState', { status: job ? t(analysisStatusKeys[job.status]) : t('aiNotQueued') })}</span>
      {!analysisError && job?.record && <>
        <span className={`badge ${job.record.outcome}`}>{t(outcomeKeys[job.record.outcome])}</span>
        <span>{t(reviewKeys[job.record.review_status])}</span>
      </>}
    </div>
  }

  return <section className="records-panel batch-gallery" aria-label={t('batchSnapshots')}>
    <div className="panel-heading"><div><h2>{t('batchSnapshots')}</h2>
      <p className="field-hint">{t('batchSnapshotCounts', {
        shops: groupBatchSnapshots(report?.items.filter(item => item.has_evidence) ?? []).length,
        saved: report?.items.filter(item => item.has_evidence).length ?? run.saved,
      })}</p></div>
      <div className="configuration-actions">
        <button className="text-button" onClick={() => setRefresh(value => value + 1)}>{t('refresh')}</button>
        <button className="button secondary" disabled={run.status === 'running' || !run.saved || analysis?.summary.stop_requested}
          onClick={() => setTargeted(true)}>{t('aiTargeted')}</button>
      </div>
    </div>
    <div className="batch-gallery-body">
      <p className="field-hint">{t('batchGalleryHint')}</p>
      <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
      {reportError && <p className="error-message" role="alert">{errorMessage(reportError)}</p>}
      {analysisError && <p className="error-message" role="alert">{t('batchAnalysisUnavailable')} {errorMessage(analysisError)}</p>}
      {recordError && <p className="error-message" role="alert">{errorMessage(recordError)}</p>}
      {analysis && !analysisError && <p className="field-hint">{t('aiCounts', {
        queued: analysis.summary.queued, analyzing: analysis.summary.analyzing, completed: analysis.summary.completed,
        failed: analysis.summary.failed, stopped: analysis.summary.stopped, flagged: analysis.summary.flagged,
      })}</p>}
      <div className="filter-bar batch-gallery-filters">
        <label>{t('aiTargetSearch')}<input type="search" value={search} maxLength={100}
          placeholder={t('aiTargetSearchPlaceholder')} onChange={event => { setSearch(event.target.value); setPage(1) }} /></label>
        <label>{t('result')}<select value={status} onChange={event => { setStatus(event.target.value); setPage(1) }}>
          <option value="">{t('batchReportAllResults')}</option>
          <option value="flagged">{t('issueFlagged')}</option><option value="unreviewed">{t('unreviewed')}</option>
          <option value="not_analyzed">{t('aiNotQueued')}</option>
          {(['queued', 'analyzing', 'completed', 'failed', 'stopped'] as const).map(value =>
            <option key={value} value={value}>{t(analysisStatusKeys[value])}</option>)}
        </select></label>
        <div className="configuration-actions" role="group" aria-label={t('batchSnapshotView')}>
          <button className="button secondary" aria-pressed={view === 'grid'} onClick={() => setView('grid')}>{t('batchGrid')}</button>
          <button className="button secondary" aria-pressed={view === 'table'} onClick={() => setView('table')}>{t('batchTable')}</button>
        </div>
      </div>
      {waiting && !reportError && !(status && analysisError) && <p role="status">{t('loadingTitle')}</p>}
      {!waiting && !reportError && !rows.length && <p className="empty-state">{t('batchReportNoResults')}</p>}
      {!waiting && !reportError && (view === 'grid' ? groupBatchSnapshots(rows).map(([key, group]) => {
        const first = group[0]
        const details = shopDetails.shops.get(key)
        return <section key={key} className="snapshot-shop">
          <h3>{first.shop_code} · {details?.name || '—'} <span className="field-hint">
            {first.region === 'Hong Kong' || first.region === 'Macau' ? t(regionKeys[first.region]) : first.region}
            {details?.company && ` · ${details.company}`}</span></h3>
          <div className="snapshot-grid">{group.map(item => <article className="snapshot-card" key={item.id}>
            <button className="snapshot-image-button" onClick={() => { setPreviewId(item.id); setRecordError(null) }}
              aria-label={t('batchPreviewCamera', { shop: item.shop_code, camera: reportCameraName(item.channel, item.camera_name) })}>
              <EvidenceImage thumbnail key={item.id} src={snapshotUrl(run.id, item.id)}
                alt={t('evidenceAlt', { camera: `${item.shop_code} · ${item.camera_name}` })} />
            </button>
            <div className="snapshot-card-body"><strong>{reportCameraName(item.channel, item.camera_name)}</strong>
              <p className="field-hint">{t('aiChannelNumber', { number: item.channel })}
                {item.recorder_index !== undefined && ` · ${t('aiRecorder', { number: item.recorder_index })}`}</p>
              <p className="field-hint">{formatDate(item.captured_at, true)}</p>{badges(item)}
              {jobs.get(item.id)?.record && <button className="text-button" disabled={reviewBusy}
                onClick={() => { void review(item) }}>{t('review')}</button>}
            </div>
          </article>)}</div>
        </section>
      }) : <div className="table-container"><table>
        <thead><tr>{(['shopCode', 'reportShopDetails', 'cameraChannel', 'captureTime', 'result', 'actions'] as const)
          .map(key => <th scope="col" key={key}>{t(key)}</th>)}</tr></thead>
        <tbody>{rows.map(item => <tr key={item.id}><td>{item.shop_code}<span className="cell-subtitle">
          {item.region === 'Hong Kong' || item.region === 'Macau' ? t(regionKeys[item.region]) : item.region}</span></td>
          <td>{shopDetails.shops.get(shopKey(item.shop_code, item.region))?.name || '—'}</td>
          <td>{reportCameraName(item.channel, item.camera_name)}</td><td>{formatDate(item.captured_at, true)}</td>
          <td>{badges(item)}</td><td><button className="text-button" onClick={() => setPreviewId(item.id)}>{t('snapshotPreview')}</button>
            {jobs.get(item.id)?.record && <button className="text-button" disabled={reviewBusy}
              onClick={() => { void review(item) }}>{t('review')}</button>}</td></tr>)}</tbody>
      </table></div>)}
      {Boolean(unsaved.length) && <details className="report-help batch-unsaved"><summary>{t('batchUnsaved', { count: unsaved.length })}</summary>
        <div className="table-container"><table><thead><tr><th scope="col">{t('shopCode')}</th>
          <th scope="col">{t('cameraChannel')}</th><th scope="col">{t('result')}</th><th scope="col">{t('reportDetails')}</th></tr></thead>
          <tbody>{unsaved.map(item => <tr key={item.id}><td>{item.shop_code}<span className="cell-subtitle">
            {item.region === 'Hong Kong' || item.region === 'Macau' ? t(regionKeys[item.region]) : item.region}</span></td>
            <td>{reportCameraName(item.channel, item.camera_name)}
              {item.recorder_index !== undefined && <span className="cell-subtitle">{t('aiRecorder', { number: item.recorder_index })}</span>}</td>
            <td>{t(inspectionStatusKeys[item.status] ?? 'runUnknown')}</td><td>{item.message}</td></tr>)}</tbody>
        </table></div>
      </details>}
    </div>
    <footer className="table-footer"><span>{!waiting && t('recordCount', { count: filtered.length })}</span>
      <div className="pagination">
        <button className="text-button" disabled={waiting || currentPage === 1} onClick={() => setPage(currentPage - 1)}>{t('previousPage')}</button>
        <span>{t('pageOf', { page: currentPage, total: totalPages })}</span>
        <button className="text-button" disabled={waiting || currentPage === totalPages} onClick={() => setPage(currentPage + 1)}>{t('nextPage')}</button>
      </div>
    </footer>
    {preview && <Dialog wide className="batch-preview" title={t('snapshotPreview')} subtitle={`${preview.shop_code} · ${preview.camera_name}`} onClose={() => setPreviewId(null)}>
      <div className="dialog-body" id="dialog-description">
        <EvidenceImage key={preview.id} src={snapshotUrl(run.id, preview.id)} alt={t('evidenceAlt', { camera: preview.camera_name })} />
        <p>{formatDate(preview.captured_at, true)} · {preview.region === 'Hong Kong' || preview.region === 'Macau' ?
          t(regionKeys[preview.region]) : preview.region} · {t('aiChannelNumber', { number: preview.channel })}
          {preview.recorder_index !== undefined && ` · ${t('aiRecorder', { number: preview.recorder_index })}`}</p>{badges(preview)}
        {recordError && <p className="error-message" role="alert">{errorMessage(recordError)}</p>}
        <div className="configuration-actions">
          <button className="button secondary" disabled={previewIndex <= 0} onClick={() => setPreviewId(filtered[previewIndex - 1].id)}>{t('batchPreviousImage')}</button>
          <span>{previewIndex + 1} / {filtered.length}</span>
          <button className="button secondary" disabled={previewIndex >= filtered.length - 1} onClick={() => setPreviewId(filtered[previewIndex + 1].id)}>{t('batchNextImage')}</button>
          <a className="text-button" href={snapshotUrl(run.id, preview.id)} download={`snapshot-${preview.id}.jpeg`}>{t('reportEvidence')}</a>
          {jobs.get(preview.id)?.record && <button className="button primary" disabled={reviewBusy}
            onClick={() => { void review(preview) }}>{t('review')}</button>}
        </div>
      </div>
    </Dialog>}
    {targeted && <TargetedAnalysisDialog id={run.id} onClose={() => setTargeted(false)}
      onQueued={() => { setTargeted(false); setRefresh(value => value + 1) }} />}
  </section>
}
