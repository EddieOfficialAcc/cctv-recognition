import { useEffect, useState } from 'react'
import { fetchSnapshotBatchReport, inspectionStatusKeys, regionKeys, type SnapshotBatchReport } from '../api'
import { useLocale } from '../localization'
import { Dialog } from './Dialog'
import { Icon } from './Icon'
import { matchesReportSearch, reportCameraName, useReportShops } from '../reportShops'
import { ReportShopCell, ReportShopNotice, ReportSnapshotLink } from './ReportShopDetails'

export function SnapshotBatchReportDetails({ report }: { report: SnapshotBatchReport }) {
  const { t, formatDate } = useLocale()
  const [status, setStatus] = useState('')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const shopDetails = useReportShops(true)
  const waitingForShops = Boolean(search.trim() && !/^\d+$/.test(search.trim()) && shopDetails.loading)
  const filtered = report.items.filter(item => (!status || item.status === status) &&
    matchesReportSearch(item, shopDetails.shops, search))
  const totalPages = Math.max(1, Math.ceil(filtered.length / 20))
  const currentPage = Math.min(page, totalPages)
  const rows = filtered.slice((currentPage - 1) * 20, currentPage * 20)
  const count = (value: string) => report.items.filter(item => item.status === value).length
  return <>
    <div className="snapshot-report-summary">
      <div className="snapshot-report-overview">
        <strong>{t(inspectionStatusKeys[report.status] ?? 'runUnknown')}</strong>
        <span>{t('reportCounts', {
          total: report.items.length, completed: count('completed'), failed: count('failed'),
          skipped: count('skipped'), interrupted: count('interrupted'),
        })}</span>
        {count('stopped') > 0 && <span>{t('captureStoppedCount', { count: count('stopped') })}</span>}
      </div>
      <div className="snapshot-report-metadata">
        <p>{t('captureSaved', { count: report.items.filter(item => item.has_evidence).length })}</p>
        <p>{t('batchReportStarted', { time: formatDate(report.started_at, true) })}</p>
        <p>{t('batchReportFinished', { time: formatDate(report.finished_at, true) })}</p>
      </div>
      {report.error && <p className="error-message" role="alert">{t('batchFailureDetail', { reason: report.error })}</p>}
      {report.analysis_error && <p className="error-message" role="alert">{t('aiEnqueueError', { reason: report.analysis_error })}</p>}
    </div>
    <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
    <div className="filter-bar report-filters"><label>{t('result')} <select value={status} onChange={event => {
      setStatus(event.target.value); setPage(1)
    }}>
      <option value="">{t('batchReportAllResults')}</option>
      {['completed', 'failed', 'skipped', 'interrupted', 'stopped', 'pending', 'capturing', 'captured'].map(value =>
        <option key={value} value={value}>{t(inspectionStatusKeys[value] ?? 'runUnknown')}</option>)}
    </select></label><label>{t('reportSearch')}<input type="search" value={search} maxLength={100}
      placeholder={t('reportSearchPlaceholder')} onChange={event => { setSearch(event.target.value); setPage(1) }} /></label></div>
    <div className="table-container">
      <table><caption className="sr-only">{t('batchViewReport')}</caption>
        <thead><tr><th scope="col">{t('shopCode')}</th><th scope="col">{t('reportShopDetails')}</th><th scope="col">{t('region')}</th>
          <th scope="col">{t('cameraChannel')}</th><th scope="col">{t('result')}</th>
          <th scope="col">{t('captureTime')}</th><th scope="col">{t('reportDetails')}</th><th scope="col">{t('snapshotPreview')}</th></tr></thead>
        <tbody>{rows.map(item => <tr key={item.id}>
          <td>{item.shop_code}</td><ReportShopCell shops={shopDetails.shops} code={item.shop_code} region={item.region} />
          <td>{item.region === 'Hong Kong' || item.region === 'Macau' ?
            t(regionKeys[item.region]) : item.region}</td>
          <td>{reportCameraName(item.channel, item.camera_name)}</td>
          <td>{t(inspectionStatusKeys[item.status] ?? 'runUnknown')}</td>
          <td>{formatDate(item.captured_at, true)}</td><td>{item.message}</td>
          <td>{item.has_evidence && <ReportSnapshotLink id={report.id} itemId={item.id} manual />}</td>
        </tr>)}</tbody>
      </table>
      {waitingForShops ? <p role="status">{t('loadingTitle')}</p> :
        !rows.length && <p className="empty-state">{t('batchReportNoResults')}</p>}
    </div>
    <footer className="table-footer"><span>{!waitingForShops && t('recordCount', { count: filtered.length })}</span>
      <div className="pagination">
        <button className="icon-button" disabled={currentPage === 1} aria-label={t('previousPage')}
          onClick={() => setPage(currentPage - 1)}>
          <Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} />
        </button>
        <span>{t('pageOf', { page: currentPage, total: totalPages })}</span>
        <button className="icon-button" disabled={currentPage >= totalPages} aria-label={t('nextPage')}
          onClick={() => setPage(currentPage + 1)}><Icon name="chevron" size={16} /></button>
      </div>
    </footer>
  </>
}

export function SnapshotBatchReportDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const { t, errorMessage } = useLocale()
  const [report, setReport] = useState<SnapshotBatchReport | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    void fetchSnapshotBatchReport(id, controller.signal).then(result => {
      if (controller.signal.aborted) return
      setReport(result); setLoading(false)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Snapshot batch report failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause))); setLoading(false)
    })
    return () => controller.abort()
  }, [id, refresh])

  return <Dialog wide className="snapshot-report-dialog" title={t('batchViewReport')} subtitle={id} onClose={onClose}>
    <div className="dialog-body" id="dialog-description">
      <p className="field-hint">{t('batchReportViewHint')}</p>
      <div className="configuration-actions">
        <button className="button secondary" disabled={loading} onClick={() => {
          setLoading(true); setError(null); setRefresh(value => value + 1)
        }}><Icon name="refresh" size={16} />{t('refresh')}</button>
        <a className="text-button" href={`/api/snapshot-batches/${encodeURIComponent(id)}/report`}
          download={`snapshot-batch-${id}.json`}>{t('batchDownloadReport')}</a>
      </div>
      {loading ? <p role="status">{t('loadingTitle')}</p> : error ?
        <p className="error-message" role="alert">{errorMessage(error)}</p> :
        report && <SnapshotBatchReportDetails key={`${id}:${refresh}`} report={report} />}
    </div>
  </Dialog>
}
