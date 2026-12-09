import { useEffect, useRef, useState } from 'react'
import {
  deleteCleanupBatch, deleteRecords, fetchCleanupBatches, fetchStorageCapacity, fetchStorageHistory, fetchStorageStatus,
  inspectionStatusKeys, type CleanupBatch, type CleanupBatchPage, type SessionUser, type StorageCapacity, type StorageHistory, type StorageStatus,
} from '../api'
import { useLocale } from '../localization'
import { formatStorageBytes } from '../storageChart'
import { Icon } from './Icon'
import { StorageHistoryChart } from './StorageHistoryChart'
import { Dialog } from './Dialog'

export function StorageBreakdown({ data, onReports, onRecords }: {
  data: StorageStatus; onReports: () => void; onRecords: () => void
}) {
  const { t, language } = useLocale()
  const bytes = (value: number) => formatStorageBytes(value, language)
  const details = [
    ['storageBatches', bytes(data.batch_bytes)],
    ['storageManual', bytes(data.manual_bytes)],
    ['storageOther', bytes(data.other_bytes)],
    ['storageFileCount', data.file_count.toLocaleString(language)],
    ['storageSnapshots', data.snapshot_count.toLocaleString(language)],
  ] as const
  return <section className="records-panel rules-card">
    <div className="panel-heading"><h2>{t('storageBreakdown')}</h2></div>
    <div className="rules-card-body">
      <dl className="storage-breakdown-grid">
        {details.map(([label, value]) => <div key={label}>
          <dt>{t(label)}</dt><dd>{value}</dd>
        </div>)}
      </dl>
      <div className="storage-breakdown-notes">
        <p>{t('storageWarningThreshold', { size: bytes(data.warning_bytes) })}</p>
        <p>{t('storageCacheHint')}</p>
        <p>{t('storageScope')}</p>
        <p>{t('storageNoCleanup')}</p>
      </div>
      <div className="configuration-actions">
        <button className="button secondary" onClick={onReports}>{t('inspectionReports')}</button>
        <button className="button secondary" onClick={onRecords}>{t('recognitionRecords')}</button>
      </div>
    </div>
  </section>
}

export function StorageManagement({ user, onReports, onRecords }: {
  user: SessionUser; onReports: () => void; onRecords: () => void
}) {
  const { t, language, errorMessage, formatDate } = useLocale()
  const [data, setData] = useState<StorageStatus | null>(null)
  const [capacity, setCapacity] = useState<StorageCapacity | null>(null)
  const [capacityError, setCapacityError] = useState<Error | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  const statusPending = useRef(true)
  const refreshQueued = useRef(false)
  const [updatedAt, setUpdatedAt] = useState<string | null>(null)
  const [history, setHistory] = useState<StorageHistory | null>(null)
  const [historyError, setHistoryError] = useState<Error | null>(null)
  const [historyLoading, setHistoryLoading] = useState(true)
  const [hours, setHours] = useState(24)
  const [eventError, setEventError] = useState(false)
  const [batches, setBatches] = useState<CleanupBatchPage | null>(null)
  const [batchPage, setBatchPage] = useState(1)
  const [batchLoading, setBatchLoading] = useState(true)
  const [batchError, setBatchError] = useState<Error | null>(null)
  const [deleting, setDeleting] = useState<CleanupBatch | 'all' | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState<Error | null>(null)
  const [deleteNotice, setDeleteNotice] = useState(false)

  useEffect(() => {
    const events = new EventSource('/api/storage/events')
    const completed = () => {
      // Let an active archive scan finish before processing newer observations.
      if (statusPending.current) refreshQueued.current = true
      else {
        statusPending.current = true
        setRefresh(value => value + 1)
      }
      setEventError(false)
    }
    const failed = () => {
      console.error('Storage completion event stream unavailable.')
      setEventError(true)
    }
    events.addEventListener('snapshot-check-finished', completed)
    events.addEventListener('storage-error', failed)
    events.onerror = failed
    events.onopen = () => setEventError(false)
    return () => events.close()
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    statusPending.current = true
    void fetchStorageCapacity(controller.signal).then(result => {
      if (!controller.signal.aborted) { setCapacity(result); setCapacityError(null) }
    }).catch(cause => {
      if (!controller.signal.aborted) {
        console.error('Storage capacity failed to load:', cause)
        setCapacityError(cause instanceof Error ? cause : new Error(String(cause)))
      }
    })
    let pending = false
    async function load(force: boolean) {
      if (pending) return
      pending = true
      try {
        const result = await fetchStorageStatus(controller.signal, force)
        if (!controller.signal.aborted) {
          setData(result); setCapacity(result); setCapacityError(null); setError(null); setUpdatedAt(new Date().toISOString())
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          console.error('Storage status failed to load:', cause)
          setError(cause instanceof Error ? cause : new Error(String(cause)))
        }
      } finally {
        pending = false
        if (!controller.signal.aborted) {
          setLoading(false)
          statusPending.current = false
          if (refreshQueued.current) {
            refreshQueued.current = false
            statusPending.current = true
            setRefresh(value => value + 1)
          }
        }
      }
    }
    void load(refresh > 0)
    return () => controller.abort()
  }, [refresh])

  useEffect(() => {
    const controller = new AbortController()
    let pending = false
    async function load() {
      if (pending) return
      pending = true
      try {
        const result = await fetchStorageHistory(controller.signal, hours)
        if (!controller.signal.aborted) { setHistory(result); setHistoryError(null) }
      } catch (cause) {
        if (!controller.signal.aborted) {
          console.error('Storage history failed to load:', cause)
          setHistoryError(cause instanceof Error ? cause : new Error(String(cause)))
        }
      } finally {
        pending = false
        if (!controller.signal.aborted) setHistoryLoading(false)
      }
    }
    void load()
    return () => controller.abort()
  }, [refresh, hours])

  useEffect(() => {
    if (!user.is_superuser) return
    const controller = new AbortController()
    void fetchCleanupBatches(batchPage, controller.signal).then(result => {
      if (controller.signal.aborted) return
      const last = Math.max(1, Math.ceil(result.total / result.page_size))
      if (batchPage > last) { setBatchPage(last); return }
      setBatches(result); setBatchError(null); setBatchLoading(false)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Cleanup batch list failed to load:', cause)
      setBatchError(cause instanceof Error ? cause : new Error(String(cause))); setBatchLoading(false)
    })
    return () => controller.abort()
  }, [user.is_superuser, batchPage, refresh])

  const bytes = (value: number) => formatStorageBytes(value, language)
  const currentCapacity = capacity ?? data
  const statusKey = { healthy: 'storageHealthy', warning: 'storageWarning', critical: 'storageCritical' } as const
  function resetHistory() { setHistory(null); setHistoryLoading(true); setHistoryError(null) }
  function reload() { setLoading(true); setError(null); resetHistory(); setRefresh(value => value + 1) }

  async function confirmDelete() {
    if (!deleting || deleteBusy) return
    setDeleteBusy(true); setDeleteError(null)
    try {
      if (deleting === 'all') await deleteRecords()
      else await deleteCleanupBatch(deleting.id)
      setDeleting(null); setDeleteNotice(true); setBatchLoading(true); reload()
    } catch (cause) {
      console.error('Storage cleanup failed:', cause)
      setDeleteError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally { setDeleteBusy(false) }
  }

  const batchPages = Math.max(1, Math.ceil((batches?.total ?? 0) / (batches?.page_size ?? 20)))
  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('operations')}</p>
      <h1>{t('storageManagement')}</h1><p className="page-description">{t('storageDescription')}</p></div>
      <button className="button secondary" onClick={reload} disabled={loading}><Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    {error && <div className="error-message" role="alert">{errorMessage(error)} {data && t('storageStale')} <button className="text-button" onClick={reload}>{t('tryAgain')}</button></div>}
    {capacityError && !data && <div className="error-message" role="alert">{errorMessage(capacityError)}</div>}
    {eventError && <div className="error-message" role="alert">{t('storageEventsError')}</div>}
    {data && <p className="storage-history-note">{t('storageUpdated', { time: formatDate(updatedAt, true) })}</p>}
    {currentCapacity && <>
        <div className="coverage-banner" role={currentCapacity.status === 'critical' ? 'alert' : 'status'}>
          <Icon name={currentCapacity.status === 'healthy' ? 'info' : 'alert'} size={21} />
          <div><strong>{t(statusKey[currentCapacity.status])}</strong><p>{t(currentCapacity.status === 'healthy' ? 'storageHealthyHint' : currentCapacity.status === 'warning' ? 'storageWarningHint' : 'storageCriticalHint')}</p></div>
        </div>
        <section className="stats-grid" aria-label={t('storageManagement')}>
          {([
            ['storageFree', bytes(currentCapacity.free_bytes), 'storageFreeHint'],
            ['storageTotal', bytes(currentCapacity.total_bytes), 'storageTotalHint'],
            ['storageArchive', data ? bytes(data.archive_bytes) : t(error ? 'storageUnavailable' : 'storageLoading'), 'storageArchiveHint'],
            ['storageReserve', bytes(currentCapacity.reserve_bytes), 'storageReserveHint'],
          ] as const).map(([label, value, hint]) => <div className="stat-card" key={label}>
            <span className="stat-top">{t(label)}</span><strong className="stat-value">{value}</strong><span className="stat-detail">{t(hint)}</span>
          </div>)}
        </section>
    </>}
    {loading && !currentCapacity && <div className="empty-state" role="status"><span className="spinner large" /><p>{t('storageLoading')}</p></div>}
        <section className="records-panel storage-history-panel" aria-label={t('storageHistory')}>
          <div className="panel-heading"><h2>{t('storageHistory')}</h2>
            <label className="storage-period">{t('storagePeriod')}
              <select value={hours} onChange={event => { resetHistory(); setHours(Number(event.target.value)) }}>
                {([1, 24, 168, 720] as const).map(value => <option key={value} value={value}>
                  {t(({ 1: 'storageHour', 24: 'storageDay', 168: 'storageWeek', 720: 'storageMonth' } as const)[value])}
                </option>)}
              </select>
            </label>
          </div>
          <div className="storage-history-body">
            <p className="storage-history-note">{t('storageHistoryHint')}</p>
            {historyError && <div className="error-message" role="alert">{t('storageHistoryError')} {history && t('storageStale')}
              <button className="text-button" onClick={reload}>{t('tryAgain')}</button></div>}
            {historyLoading ? <p role="status">{t('storageLoading')}</p> :
              history && <StorageHistoryChart samples={history.samples} hours={hours} />}
          </div>
        </section>
    {data && <StorageBreakdown data={data} onReports={onReports} onRecords={onRecords} />}
    {user.is_superuser && <section className="records-panel" aria-label={t('storageCleanup')}>
      <div className="panel-heading"><h2>{t('storageCleanup')}</h2>
        <button className="button secondary compact danger" onClick={() => { setDeleteError(null); setDeleting('all') }}>
          {t('deleteAllRecordsBatches')}
        </button>
      </div>
      <div className="rules-card-body">
        <p>{t('storageCleanupHint')}</p>
        {deleteNotice && <p role="status">{t('storageCleanupSuccess')}</p>}
        {batchLoading && <p role="status">{t('loadingTitle')}</p>}
        {batchError && <p className="error-message" role="alert">{errorMessage(batchError)}{' '}
          <button className="text-button" onClick={() => { setBatchLoading(true); reload() }}>{t('tryAgain')}</button></p>}
        {!batchLoading && !batchError && batches && <div className="table-container"><table>
          <thead><tr><th scope="col">{t('batchRun')}</th><th scope="col">{t('scheduleStatus')}</th>
            <th scope="col">{t('storageSnapshots')}</th><th scope="col">{t('storageBatchSize')}</th><th scope="col">{t('actions')}</th></tr></thead>
          <tbody>{batches.items.map(batch => <tr key={batch.id}>
            <td>{batch.schedule_name || t('batchSourceManual')} · {formatDate(batch.started_at, true)}
              <span className="cell-subtitle">{batch.id}</span></td>
            <td>{t(inspectionStatusKeys[batch.status] ?? 'runUnknown')}</td><td>{batch.saved.toLocaleString(language)}</td>
            <td>{bytes(batch.size_bytes)}</td><td><button className="text-button" onClick={() => {
              setDeleteError(null); setDeleting(batch)
            }}>{t('storageDeleteBatch')}</button></td>
          </tr>)}</tbody>
        </table>{!batches.items.length && <p className="empty-state">{t('batchNoMatches')}</p>}</div>}
      </div>
      <footer className="table-footer"><span>{t('batchCount', { count: batches?.total ?? 0 })}</span>
        <div className="pagination"><button className="text-button" disabled={batchLoading || batchPage <= 1}
          onClick={() => { setBatchLoading(true); setBatchPage(batchPage - 1) }}>{t('previousPage')}</button>
          <span>{t('pageOf', { page: batchPage, total: batchPages })}</span>
          <button className="text-button" disabled={batchLoading || batchPage >= batchPages}
            onClick={() => { setBatchLoading(true); setBatchPage(batchPage + 1) }}>{t('nextPage')}</button></div>
      </footer>
    </section>}
    {user.is_superuser && deleting && <Dialog title={t(deleting === 'all' ? 'deleteAllRecordsBatches' : 'storageDeleteBatch')}
      subtitle={deleting === 'all' ? t('storageManagement') : `${deleting.schedule_name || t('batchSourceManual')} · ${deleting.id}`}
      busy={deleteBusy} onClose={() => setDeleting(null)}>
      <div className="dialog-body" id="dialog-description">
        <p>{t(deleting === 'all' ? 'deleteAllConfirm' : 'storageDeleteBatchConfirm')}</p>
        <p className="delete-warning">{t(deleting === 'all' ? 'deleteAllAnalysisScope' : 'storageDeleteBatchAnalysis')}</p>
        {deleteError && <p className="error-message" role="alert">{errorMessage(deleteError)}</p>}
      </div>
      <footer className="dialog-footer"><button className="button secondary" disabled={deleteBusy} onClick={() => setDeleting(null)}>{t('cancel')}</button>
        <button className="button primary" disabled={deleteBusy} onClick={() => { void confirmDelete() }}>
          {t(deleteBusy ? 'deletingRecords' : 'confirmDeleteRecords')}</button></footer>
    </Dialog>}
  </>
}
