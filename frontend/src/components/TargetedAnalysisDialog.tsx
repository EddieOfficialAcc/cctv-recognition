import { useEffect, useState } from 'react'
import {
  analysisStatusKeys, fetchAnalysisReport, fetchSnapshotBatchReport, regionKeys, startBatchAnalysis,
  type AnalysisPage, type SnapshotBatchReport,
} from '../api'
import { useLocale } from '../localization'
import { matchesTargetSearch, reportCameraName, useReportShops } from '../reportShops'
import { Dialog } from './Dialog'
import { Icon } from './Icon'
import { ReportShopCell, ReportShopNotice, ReportSnapshotLink } from './ReportShopDetails'

export function TargetedAnalysisDialog({ id, onClose, onQueued }: {
  id: string; onClose: () => void; onQueued: () => void
}) {
  const { t, errorMessage } = useLocale()
  const [report, setReport] = useState<SnapshotBatchReport | null>(null)
  const [analysis, setAnalysis] = useState<AnalysisPage | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [actionError, setActionError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  const shopDetails = useReportShops(true)

  useEffect(() => {
    const controller = new AbortController()
    void Promise.all([
      fetchSnapshotBatchReport(id, controller.signal), fetchAnalysisReport(id, true, controller.signal),
    ]).then(([nextReport, nextAnalysis]) => {
      if (!controller.signal.aborted) {
        setReport(nextReport); setAnalysis(nextAnalysis); setError(null)
      }
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Snapshot selection failed to load:', cause)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [id, refresh])

  const statuses = new Map(analysis?.items.map(item => [item.id, item.status]))
  const waitingForShops = Boolean(search.trim() && shopDetails.loading)
  const filtered = report?.items.filter(item => item.has_evidence &&
    matchesTargetSearch(item, shopDetails.shops, search)) ?? []
  const selectable = filtered.filter(item => !statuses.has(item.id))
  const totalPages = Math.max(1, Math.ceil(filtered.length / 20))
  const currentPage = Math.min(page, totalPages)
  const rows = filtered.slice((currentPage - 1) * 20, currentPage * 20)

  async function submit() {
    setBusy(true); setActionError(null)
    try {
      await startBatchAnalysis(id, { item_ids: [...selected] })
      onQueued()
    } catch (cause) {
      console.error('Selected snapshot review could not be queued:', cause)
      setActionError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setBusy(false)
    }
  }

  return <Dialog wide className="snapshot-report-dialog" title={t('aiTargeted')} subtitle={id}
    onClose={onClose} busy={busy}>
    <div className="dialog-body" id="dialog-description">
      <p className="field-hint">{t('aiTargetedHint')}</p>
      <p className="field-hint">{t('aiConsent')}</p>
      <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
      {error && <p className="error-message" role="alert">{errorMessage(error)}{' '}
        <button className="text-button" onClick={() => { setError(null); setRefresh(value => value + 1) }}>
          {t('tryAgain')}
        </button></p>}
      {actionError && <p className="error-message" role="alert">{errorMessage(actionError)}</p>}
      {!error && (!report || !analysis) && <p role="status">{t('loadingTitle')}</p>}
      {report && analysis && !error && <>
        <div className="filter-bar report-filters">
          <label>{t('aiTargetSearch')}<input type="search" value={search} maxLength={100}
            placeholder={t('aiTargetSearchPlaceholder')} onChange={event => {
              setSearch(event.target.value); setPage(1)
            }} /></label>
        </div>
        <div className="configuration-actions">
          <button type="button" className="button secondary" disabled={busy || waitingForShops || !selectable.length}
            onClick={() => setSelected(current => new Set([...current, ...selectable.map(item => item.id)]))}>
            {t('aiSelectMatching')}
          </button>
          <button type="button" className="text-button" disabled={busy || !selected.size}
            onClick={() => setSelected(new Set())}>{t('aiClearSelection')}</button>
        </div>
        <div className="table-container"><table>
          <thead><tr><th scope="col">{t('aiSelect')}</th><th scope="col">{t('shopCode')}</th>
            <th scope="col">{t('reportShopDetails')}</th><th scope="col">{t('region')}</th>
            <th scope="col">{t('cameraChannel')}</th><th scope="col">{t('result')}</th>
            <th scope="col">{t('snapshotPreview')}</th></tr></thead>
          <tbody>{!waitingForShops && rows.map(item => {
            const status = statuses.get(item.id)
            return <tr key={item.id}>
              <td><input type="checkbox" checked={selected.has(item.id)} disabled={busy || Boolean(status)}
                aria-label={t('aiSelectItem', { shop: item.shop_code, camera: reportCameraName(item.channel, item.camera_name),
                  region: item.region, channel: item.channel, recorder: item.recorder_index ?? '—' })}
                onChange={event => {
                  const checked = event.target.checked
                  setSelected(current => {
                    const next = new Set(current)
                    if (checked) next.add(item.id); else next.delete(item.id)
                    return next
                  })
                }} /></td>
              <td>{item.shop_code}</td><ReportShopCell shops={shopDetails.shops} code={item.shop_code} region={item.region} />
              <td>{item.region === 'Hong Kong' || item.region === 'Macau' ? t(regionKeys[item.region]) : item.region}</td>
              <td>{reportCameraName(item.channel, item.camera_name)}
                <span className="cell-subtitle">{t('aiChannelNumber', { number: item.channel })}
                  {item.recorder_index !== undefined && ` · ${t('aiRecorder', { number: item.recorder_index })}`}</span></td>
              <td>{status ? t(analysisStatusKeys[status]) : t('aiNotQueued')}</td>
              <td><ReportSnapshotLink id={id} itemId={item.id} manual /></td>
            </tr>
          })}</tbody>
        </table>{waitingForShops ? <p role="status">{t('loadingTitle')}</p> :
          !rows.length && <p className="empty-state">{t('batchReportNoResults')}</p>}</div>
        <footer className="table-footer"><span>{!waitingForShops && t('recordCount', { count: filtered.length })}</span>
          <div className="pagination">
            <button type="button" className="icon-button" disabled={currentPage === 1} aria-label={t('previousPage')}
              onClick={() => setPage(currentPage - 1)}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
            <span>{t('pageOf', { page: currentPage, total: totalPages })}</span>
            <button type="button" className="icon-button" disabled={currentPage >= totalPages} aria-label={t('nextPage')}
              onClick={() => setPage(currentPage + 1)}><Icon name="chevron" size={16} /></button>
          </div>
        </footer>
      </>}
    </div>
    <footer className="dialog-footer targeted-analysis-footer">
      <span role="status">{t('aiSelectedCount', { count: selected.size })}</span>
      <button type="button" className="button primary" disabled={busy || !selected.size || Boolean(error)}
        onClick={() => { void submit() }}>{t('aiStart')}</button>
    </footer>
  </Dialog>
}
