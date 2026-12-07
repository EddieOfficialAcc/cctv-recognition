import { useEffect, useState } from 'react'
import { fetchStorageHistory, fetchStorageStatus, type StorageHistory, type StorageStatus } from '../api'
import { useLocale } from '../localization'
import { formatStorageBytes } from '../storageChart'
import { Icon } from './Icon'
import { StorageHistoryChart } from './StorageHistoryChart'

export function StorageManagement({ onReports, onRecords }: { onReports: () => void; onRecords: () => void }) {
  const { t, language, errorMessage, formatDate } = useLocale()
  const [data, setData] = useState<StorageStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [updatedAt, setUpdatedAt] = useState<string | null>(null)
  const [history, setHistory] = useState<StorageHistory | null>(null)
  const [historyError, setHistoryError] = useState<Error | null>(null)
  const [historyLoading, setHistoryLoading] = useState(true)
  const [hours, setHours] = useState(24)
  const [eventError, setEventError] = useState(false)

  useEffect(() => {
    const events = new EventSource('/api/storage/events')
    const completed = () => { setRefresh(value => value + 1); setEventError(false) }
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
    let pending = false
    async function load(force: boolean) {
      if (pending) return
      pending = true
      try {
        const result = await fetchStorageStatus(controller.signal, force)
        if (!controller.signal.aborted) {
          setData(result); setError(null); setUpdatedAt(new Date().toISOString())
        }
      } catch (cause) {
        if (!controller.signal.aborted) {
          console.error('Storage status failed to load:', cause)
          setError(cause instanceof Error ? cause : new Error(String(cause)))
        }
      } finally {
        pending = false
        if (!controller.signal.aborted) setLoading(false)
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

  const bytes = (value: number) => formatStorageBytes(value, language)
  const statusKey = { healthy: 'storageHealthy', warning: 'storageWarning', critical: 'storageCritical' } as const
  function resetHistory() { setHistory(null); setHistoryLoading(true); setHistoryError(null) }
  function reload() { setLoading(true); setError(null); resetHistory(); setRefresh(value => value + 1) }

  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('operations')}</p>
      <h1>{t('storageManagement')}</h1><p className="page-description">{t('storageDescription')}</p></div>
      <button className="button secondary" onClick={reload} disabled={loading}><Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    {error && <div className="error-message" role="alert">{errorMessage(error)} {data && t('storageStale')} <button className="text-button" onClick={reload}>{t('tryAgain')}</button></div>}
    {eventError && <div className="error-message" role="alert">{t('storageEventsError')}</div>}
    {loading && !data ? <div className="empty-state" role="status"><span className="spinner large" /><p>{t('storageLoading')}</p></div> :
      data && <>
        <p className="storage-history-note">{t('storageUpdated', { time: formatDate(updatedAt, true) })}</p>
        <div className="coverage-banner" role={data.status === 'critical' ? 'alert' : 'status'}>
          <Icon name={data.status === 'healthy' ? 'info' : 'alert'} size={21} />
          <div><strong>{t(statusKey[data.status])}</strong><p>{t(data.status === 'healthy' ? 'storageHealthyHint' : data.status === 'warning' ? 'storageWarningHint' : 'storageCriticalHint')}</p></div>
        </div>
        <section className="stats-grid" aria-label={t('storageManagement')}>
          {([
            ['storageFree', bytes(data.free_bytes), 'storageFreeHint'],
            ['storageTotal', bytes(data.total_bytes), 'storageTotalHint'],
            ['storageArchive', bytes(data.archive_bytes), 'storageArchiveHint'],
            ['storageReserve', bytes(data.reserve_bytes), 'storageReserveHint'],
          ] as const).map(([label, value, hint]) => <div className="stat-card" key={label}>
            <span className="stat-top">{t(label)}</span><strong className="stat-value">{value}</strong><span className="stat-detail">{t(hint)}</span>
          </div>)}
        </section>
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
        <section className="records-panel rules-card">
          <div className="panel-heading"><h2>{t('storageBreakdown')}</h2></div>
          <div className="rules-card-body">
            <p>{t('storageBatches')}: <strong>{bytes(data.batch_bytes)}</strong></p>
            <p>{t('storageManual')}: <strong>{bytes(data.manual_bytes)}</strong></p>
            <p>{t('storageOther')}: <strong>{bytes(data.other_bytes)}</strong></p>
            <p>{t('storageFiles', { count: data.file_count.toLocaleString(language) })}</p>
            <p>{t('storageSnapshots')}: <strong>{data.snapshot_count.toLocaleString(language)}</strong></p>
            <p>{t('storageWarningThreshold', { size: bytes(data.warning_bytes) })}</p>
            <p>{t('storageCacheHint')}</p>
            <p>{t('storageScope')}</p>
            <p>{t('storageNoCleanup')}</p>
            <div className="configuration-actions">
              <button className="button secondary" onClick={onReports}>{t('inspectionReports')}</button>
              <button className="button secondary" onClick={onRecords}>{t('recognitionRecords')}</button>
            </div>
          </div>
        </section>
      </>}
  </>
}
