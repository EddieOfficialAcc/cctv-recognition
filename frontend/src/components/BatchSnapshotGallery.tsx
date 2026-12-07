import { useEffect, useRef, useState } from 'react'
import {
  analysisStatusKeys, fetchSnapshotGallery, fetchRecord, inspectionStatusKeys, retryAnalysis,
  outcomeKeys, regionKeys, type InspectionItem,
  type InspectionRun, type RecognitionRecord, type SnapshotGalleryPage,
} from '../api'
import { useLocale } from '../localization'
import { reportCameraName, shopKey, useReportShops } from '../reportShops'
import { groupBatchSnapshots } from '../batchBrowsing'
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
  const [data, setData] = useState<SnapshotGalleryPage | null>(null)
  const [settledKey, setSettledKey] = useState('')
  const [reportError, setReportError] = useState<Error | null>(null)
  const [recordError, setRecordError] = useState<Error | null>(null)
  const [reviewBusy, setReviewBusy] = useState(false)
  const [retrying, setRetrying] = useState<string | null>(null)
  const [retryError, setRetryError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [view, setView] = useState<'grid' | 'table'>('grid')
  const [page, setPage] = useState(1)
  const [preview, setPreview] = useState<InspectionItem | null>(null)
  const previewEdge = useRef<'first' | 'last' | null>(null)
  const [targeted, setTargeted] = useState(false)
  const shopDetails = useReportShops(true)
  const requestKey = JSON.stringify([run.id, page, search, status])
  const loading = settledKey !== requestKey

  useEffect(() => {
    const controller = new AbortController()
    const timer = setTimeout(() => {
      void fetchSnapshotGallery(run.id, page, search, status, controller.signal).then(result => {
        if (controller.signal.aborted) return
        const last = Math.max(1, Math.ceil(result.total / result.page_size))
        if (page > last) { setPage(last); return }
        setData(result); setReportError(null); setSettledKey(requestKey)
        if (previewEdge.current) {
          setPreview(result.items[previewEdge.current === 'first' ? 0 : result.items.length - 1] ?? null)
          previewEdge.current = null
        } else setPreview(current => current ? result.items.find(item => item.id === current.id) ?? null : null)
      }).catch(cause => {
        if (controller.signal.aborted) return
        console.error('Batch snapshot gallery failed to load:', cause)
        setReportError(cause instanceof Error ? cause : new Error(String(cause))); setSettledKey(requestKey)
      })
    }, search ? 250 : 0)
    return () => { controller.abort(); clearTimeout(timer) }
  }, [run.id, refresh, page, search, status, requestKey])

  useEffect(() => {
    if (loading || reportError || (run.status !== 'running' && !data?.summary.queued && !data?.summary.analyzing)) return
    const timer = setTimeout(() => setRefresh(value => value + 1), 5000)
    return () => clearTimeout(timer)
  }, [run.status, data, reportError, refresh, loading])

  const jobs = new Map(data?.jobs.map(item => [item.id, item]))
  const waiting = loading || !data
  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / 24))
  const currentPage = Math.min(page, totalPages)
  const rows = data?.items ?? []
  const previewIndex = rows.findIndex(item => item.id === preview?.id)
  const previewPosition = (page - 1) * 24 + previewIndex

  function showPreview(item: InspectionItem) {
    setPreview(item); setRecordError(null); setRetryError(null)
  }

  function movePreview(direction: -1 | 1) {
    const next = rows[previewIndex + direction]
    if (next) showPreview(next)
    else {
      setRecordError(null); setRetryError(null)
      previewEdge.current = direction === 1 ? 'first' : 'last'
      setPage(value => value + direction)
    }
  }

  async function review(item: InspectionItem) {
    const record = jobs.get(item.id)?.record
    if (!record) return
    setReviewBusy(true); setRecordError(null)
    try {
      const current = await fetchRecord(record.id)
      setPreview(null); onSelect(current)
    } catch (cause) {
      console.error('Batch snapshot recognition failed to load:', cause)
      setRecordError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally { setReviewBusy(false) }
  }

  async function retry(item: InspectionItem) {
    setRetrying(item.id); setRetryError(null)
    try {
      await retryAnalysis(run.id, item.id)
      setRefresh(value => value + 1)
    } catch (cause) {
      console.error('Snapshot AI retry failed:', cause)
      setRetryError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally { setRetrying(null) }
  }

  function badges(item: InspectionItem) {
    const job = jobs.get(item.id)
    return <div className="snapshot-badges">
      <span className="badge">{t('batchCaptureState', { status: t(inspectionStatusKeys[item.status] ?? 'runUnknown') })}</span>
      <span>{!data ? t('loadingTitle') :
        t('batchAiState', { status: job ? t(analysisStatusKeys[job.status]) : t('aiNotQueued') })}</span>
      {job?.record && <>
        <span className={`badge ${job.record.outcome}`}>{t(outcomeKeys[job.record.outcome])}</span>
      </>}
      {job?.message && <span>{job.message}</span>}
      {job?.retry_at && <span>{t('aiRetryAt', { time: formatDate(job.retry_at, true) })}</span>}
      {job?.status === 'failed' && <button className="text-button" disabled={retrying !== null || data?.summary.stop_requested}
        title={t('aiRetrySnapshotHint')} onClick={() => { void retry(item) }}>{t('aiRetrySnapshot')}</button>}
    </div>
  }

  return <section className="records-panel batch-gallery" aria-label={t('batchSnapshots')}>
    <div className="panel-heading"><div><h2>{t('batchSnapshots')}</h2>
      <p className="field-hint">{t('batchSnapshotCounts', {
        shops: data?.shops ?? 0,
        saved: data?.saved ?? run.saved,
      })}</p></div>
      <div className="configuration-actions">
        <button className="text-button" onClick={() => setRefresh(value => value + 1)}>{t('refresh')}</button>
        <button className="button secondary" disabled={run.status === 'running' || !run.saved || data?.summary.stop_requested}
          onClick={() => setTargeted(true)}>{t('aiTargeted')}</button>
      </div>
    </div>
    <div className="batch-gallery-body">
      <p className="field-hint">{t('batchGalleryHint')}</p>
      <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
      {reportError && !loading && <p className="error-message" role="alert">{errorMessage(reportError)}</p>}
      {recordError && <p className="error-message" role="alert">{errorMessage(recordError)}</p>}
      {retryError && <p className="error-message" role="alert">{errorMessage(retryError)}</p>}
      {data && !reportError && <p className="field-hint">{t('aiCounts', {
        queued: data.summary.queued, analyzing: data.summary.analyzing, completed: data.summary.completed,
        failed: data.summary.failed, stopped: data.summary.stopped, flagged: data.summary.flagged,
      })}</p>}
      <div className="filter-bar batch-gallery-filters">
        <label>{t('aiTargetSearch')}<input type="search" value={search} maxLength={100}
          placeholder={t('aiTargetSearchPlaceholder')} onChange={event => {
            setSearch(event.target.value); setPage(1); setPreview(null); setRecordError(null); setRetryError(null)
          }} /></label>
        <label>{t('result')}<select value={status} onChange={event => {
          setStatus(event.target.value); setPage(1); setPreview(null); setRecordError(null); setRetryError(null)
        }}>
          <option value="">{t('batchReportAllResults')}</option>
          <option value="flagged">{t('issueFlagged')}</option>
          <option value="not_analyzed">{t('aiNotQueued')}</option>
          {(['queued', 'analyzing', 'completed', 'failed', 'stopped'] as const).map(value =>
            <option key={value} value={value}>{t(analysisStatusKeys[value])}</option>)}
        </select></label>
        <div className="configuration-actions" role="group" aria-label={t('batchSnapshotView')}>
          <button className="button secondary" aria-pressed={view === 'grid'} onClick={() => setView('grid')}>{t('batchGrid')}</button>
          <button className="button secondary" aria-pressed={view === 'table'} onClick={() => setView('table')}>{t('batchTable')}</button>
        </div>
      </div>
      {loading && <p role="status">{t('loadingTitle')}</p>}
      {!waiting && !reportError && !rows.length && <p className="empty-state">{t('batchReportNoResults')}</p>}
      {!waiting && !reportError && (view === 'grid' ? groupBatchSnapshots(rows).map(([key, group]) => {
        const first = group[0]
        const details = shopDetails.shops.get(key)
        return <section key={key} className="snapshot-shop">
          <h3>{first.shop_code} · {details?.name || '—'} <span className="field-hint">
            {first.region === 'Hong Kong' || first.region === 'Macau' ? t(regionKeys[first.region]) : first.region}
            {details?.company && ` · ${details.company}`}</span></h3>
          <div className="snapshot-grid">{group.map(item => <article className="snapshot-card" key={item.id}>
            <button className="snapshot-image-button" onClick={() => showPreview(item)}
              aria-label={t('batchPreviewCamera', { shop: item.shop_code, camera: reportCameraName(item.channel, item.camera_name) })}>
              <EvidenceImage thumbnail key={item.id} src={snapshotUrl(run.id, item.id).replace(/evidence$/, 'thumbnail')}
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
          <td>{badges(item)}</td><td><button className="text-button" onClick={() => showPreview(item)}>{t('snapshotPreview')}</button>
            {jobs.get(item.id)?.record && <button className="text-button" disabled={reviewBusy}
              onClick={() => { void review(item) }}>{t('review')}</button>}</td></tr>)}</tbody>
      </table></div>)}
      {Boolean(data?.unsaved) && <UnsavedSnapshots id={run.id} count={data?.unsaved ?? 0} revision={refresh} />}
    </div>
    <footer className="table-footer"><span>{!waiting && t('recordCount', { count: data?.total ?? 0 })}</span>
      <div className="pagination">
        <button className="text-button" disabled={waiting || currentPage === 1} onClick={() => setPage(currentPage - 1)}>{t('previousPage')}</button>
        <span>{t('pageOf', { page: currentPage, total: totalPages })}</span>
        <button className="text-button" disabled={waiting || currentPage === totalPages} onClick={() => setPage(currentPage + 1)}>{t('nextPage')}</button>
      </div>
    </footer>
    {preview && <Dialog wide className="batch-preview" title={t('snapshotPreview')} subtitle={`${preview.shop_code} · ${preview.camera_name}`} onClose={() => {
      setPreview(null); setRecordError(null); setRetryError(null); previewEdge.current = null
    }}>
      <div className="dialog-body" id="dialog-description">
        <EvidenceImage key={preview.id} src={snapshotUrl(run.id, preview.id)} alt={t('evidenceAlt', { camera: preview.camera_name })} zoomable />
        <p>{formatDate(preview.captured_at, true)} · {preview.region === 'Hong Kong' || preview.region === 'Macau' ?
          t(regionKeys[preview.region]) : preview.region} · {t('aiChannelNumber', { number: preview.channel })}
          {preview.recorder_index !== undefined && ` · ${t('aiRecorder', { number: preview.recorder_index })}`}</p>{badges(preview)}
        {recordError && <p className="error-message" role="alert">{errorMessage(recordError)}</p>}
        {retryError && <p className="error-message" role="alert">{errorMessage(retryError)}</p>}
        <div className="configuration-actions">
          <button className="button secondary" disabled={waiting || previewIndex < 0 || previewPosition <= 0} onClick={() => movePreview(-1)}>{t('batchPreviousImage')}</button>
          <span>{!waiting && previewIndex >= 0 ? previewPosition + 1 : '—'} / {data?.total ?? 0}</span>
          <button className="button secondary" disabled={waiting || previewIndex < 0 || previewPosition >= (data?.total ?? 0) - 1} onClick={() => movePreview(1)}>{t('batchNextImage')}</button>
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

function UnsavedSnapshots({ id, count, revision }: { id: string; count: number; revision: number }) {
  const { t, errorMessage } = useLocale()
  const [open, setOpen] = useState(false)
  const [page, setPage] = useState(1)
  const [data, setData] = useState<SnapshotGalleryPage | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [settledKey, setSettledKey] = useState('')
  const requestKey = JSON.stringify([id, open, page])
  const loading = settledKey !== requestKey
  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    void fetchSnapshotGallery(id, page, '', '', controller.signal, false).then(result => {
      if (controller.signal.aborted) return
      const last = Math.max(1, Math.ceil(result.total / result.page_size))
      if (page > last) { setPage(last); return }
      setData(result); setError(null); setSettledKey(requestKey)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Snapshot capture issues failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause))); setSettledKey(requestKey)
    })
    return () => controller.abort()
  }, [id, open, page, revision, requestKey])
  const pages = Math.max(1, Math.ceil((data?.total ?? count) / 24))
  return <details className="report-help batch-unsaved" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{t('batchUnsaved', { count })}</summary>
    {error && !loading && <p className="error-message" role="alert">{errorMessage(error)}</p>}
    {loading && <p role="status">{t('loadingTitle')}</p>}
    {!loading && !error && <div className="table-container"><table><thead><tr><th scope="col">{t('shopCode')}</th>
      <th scope="col">{t('cameraChannel')}</th><th scope="col">{t('result')}</th><th scope="col">{t('reportDetails')}</th></tr></thead>
      <tbody>{data?.items.map(item => <tr key={item.id}><td>{item.shop_code}<span className="cell-subtitle">
        {item.region === 'Hong Kong' || item.region === 'Macau' ? t(regionKeys[item.region]) : item.region}</span></td>
        <td>{reportCameraName(item.channel, item.camera_name)}
          {item.recorder_index !== undefined && <span className="cell-subtitle">{t('aiRecorder', { number: item.recorder_index })}</span>}</td>
        <td>{t(inspectionStatusKeys[item.status] ?? 'runUnknown')}</td><td>{item.message}</td></tr>)}</tbody>
    </table></div>}
    <div className="pagination">
      <button className="text-button" disabled={loading || page === 1} onClick={() => setPage(value => value - 1)}>{t('previousPage')}</button>
      <span>{t('pageOf', { page, total: pages })}</span>
      <button className="text-button" disabled={loading || page >= pages} onClick={() => setPage(value => value + 1)}>{t('nextPage')}</button>
    </div>
  </details>
}
