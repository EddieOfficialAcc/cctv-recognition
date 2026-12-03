import { useEffect, useState } from 'react'
import { fetchStorageStatus, type StorageStatus } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

function formatBytes(bytes: number, language: string) {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1 }
  return `${new Intl.NumberFormat(language, { maximumFractionDigits: 2 }).format(value)} ${units[unit]}`
}

export function StorageManagement({ onReports, onRecords }: { onReports: () => void; onRecords: () => void }) {
  const { t, language, errorMessage } = useLocale()
  const [data, setData] = useState<StorageStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchStorageStatus(controller.signal, refresh > 0).then(result => {
      if (!controller.signal.aborted) { setData(result); setError(null); setLoading(false) }
    }).catch(cause => {
      if (!controller.signal.aborted) {
        console.error('Storage status failed to load:', cause)
        setData(null); setError(cause instanceof Error ? cause : new Error(String(cause))); setLoading(false)
      }
    })
    return () => controller.abort()
  }, [refresh])

  const bytes = (value: number) => formatBytes(value, language)
  const statusKey = { healthy: 'storageHealthy', warning: 'storageWarning', critical: 'storageCritical' } as const
  function reload() { setLoading(true); setError(null); setRefresh(value => value + 1) }

  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('operations')}</p>
      <h1>{t('storageManagement')}</h1><p className="page-description">{t('storageDescription')}</p></div>
      <button className="button secondary" onClick={reload} disabled={loading}><Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    {loading ? <div className="empty-state" role="status"><span className="spinner large" /><p>{t('storageLoading')}</p></div> :
      error ? <div className="error-message" role="alert">{errorMessage(error)} <button className="text-button" onClick={reload}>{t('tryAgain')}</button></div> :
      data && <>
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
        <section className="records-panel rules-card">
          <div className="panel-heading"><h2>{t('storageBreakdown')}</h2></div>
          <div className="rules-card-body">
            <p>{t('storageBatches')}: <strong>{bytes(data.batch_bytes)}</strong></p>
            <p>{t('storageManual')}: <strong>{bytes(data.manual_bytes)}</strong></p>
            <p>{t('storageOther')}: <strong>{bytes(data.other_bytes)}</strong></p>
            <p>{t('storageFiles', { count: data.file_count.toLocaleString(language) })}</p>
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
