import { useEffect, useState } from 'react'
import {
  fetchInspectionItems, inspectionStatusKeys as statusKeys, regionKeys, setSnapshotChannelExcluded,
  type CaptureItemFilters, type InspectionItem, type InspectionItemPage,
} from '../api'
import { useLocale } from '../localization'
import { reportCameraName } from '../reportShops'
import { Icon } from './Icon'

export function CaptureLog({ batchId, status, revision, active, filters, onFiltersChange, comparison = false }: {
  batchId: string
  status: string
  revision: string
  active: boolean
  filters: CaptureItemFilters
  onFiltersChange: (filters: CaptureItemFilters) => void
  comparison?: boolean
}) {
  const { t, formatDate, errorMessage } = useLocale()
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<InspectionItemPage | null>(null)
  const [itemsError, setItemsError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [exclusionBusy, setExclusionBusy] = useState<string | null>(null)
  const [exclusionError, setExclusionError] = useState<Error | null>(null)
  const [exclusionSaved, setExclusionSaved] = useState(false)

  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    void fetchInspectionItems(batchId, page, controller.signal, filters).then(result => {
      if (controller.signal.aborted) return
      const lastPage = Math.max(1, Math.ceil(result.total / result.page_size))
      if (page > lastPage) { setItems(null); setPage(lastPage); return }
      setItems(result); setItemsError(null)
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Inspection items failed to load:', cause)
      setItemsError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [active, batchId, page, filters, refresh, revision])

  useEffect(() => {
    if (!comparison || !active || status !== 'running') return
    const timer = setInterval(() => setRefresh(value => value + 1), 10000)
    return () => clearInterval(timer)
  }, [comparison, active, status])

  async function toggleExclusion(item: InspectionItem) {
    setExclusionBusy(item.id); setExclusionError(null); setExclusionSaved(false)
    try {
      const result = await setSnapshotChannelExcluded(batchId, item.id, !item.excluded)
      setItems(current => current ? { ...current, items: current.items.map(entry =>
        entry.id === item.id ? { ...entry, excluded: result.skip } : entry) } : current)
      setExclusionSaved(true)
    } catch (cause) {
      console.error('Channel exclusion update failed:', cause)
      setExclusionError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setExclusionBusy(null)
    }
  }

  const totalPages = items ? Math.max(1, Math.ceil(items.total / items.page_size)) : 1
  return <div className="report-help-content">
    <p>{t(comparison ? 'comparisonCaptureLogHint' : 'batchCaptureLogHint')}</p>
    {filters.status === 'failed' && <p className="field-hint">{t('captureFailureInterpretation')}</p>}
    <div className="filter-bar capture-log-filters">
      <label>{t('result')}<select value={filters.status}
        onChange={event => onFiltersChange({ ...filters, status: event.target.value })}>
        <option value="issues">{t('captureIssues')}</option>
        <option value="">{t('captureAllResults')}</option>
        {['failed', 'skipped', 'completed', 'pending', 'capturing', 'captured', 'stopped', 'interrupted'].map(value =>
          <option key={value} value={value}>{t(statusKeys[value] ?? 'runUnknown')}</option>)}
      </select></label>
      <label>{t('batchBrand')}<select value={filters.brand} onChange={event => {
        const brand = event.target.value
        if (brand === '' || brand === 'DAHAU' || brand === 'HIKVISION' || brand === 'UNKNOWN') {
          onFiltersChange({ ...filters, brand })
        }
      }}>
        <option value="">{t('captureAllBrands')}</option>
        <option value="DAHAU">Dahua</option><option value="HIKVISION">Hikvision</option>
        <option value="UNKNOWN">{t('captureBrandUnknown')}</option>
      </select></label>
    </div>
    {exclusionError && <div className="error-message" role="alert">{errorMessage(exclusionError)}</div>}
    {exclusionSaved && <p role="status">{t('batchExclusionSaved')}</p>}
    {itemsError && <div className="error-message" role="alert">{errorMessage(itemsError)}
      <button className="text-button" onClick={() => { setItemsError(null); setRefresh(value => value + 1) }}>{t('refresh')}</button>
    </div>}
    <div className="table-container">
      <table><thead><tr><th scope="col">{t('shopCode')}</th><th scope="col">{t('cameraChannel')}</th>
        <th scope="col">{t('result')}</th><th scope="col">{t('captureTime')}</th>
        <th scope="col">{t('captureReason')}</th><th scope="col">{t('actions')}</th></tr></thead>
        <tbody>{items?.items.map(item => <tr key={item.id}>
          <td>{item.shop_code}<span className="cell-subtitle">{item.region === 'Hong Kong' || item.region === 'Macau' ?
            t(regionKeys[item.region]) : item.region}</span></td>
          <td>{reportCameraName(item.channel, item.camera_name)}
            {item.recorder_index !== undefined && <span className="cell-subtitle">{t('captureRecorder', { index: item.recorder_index })}</span>}</td>
          <td>{t(statusKeys[item.status] ?? 'runUnknown')}</td><td>{formatDate(item.captured_at, true)}</td>
          <td className="capture-reason">{item.message || t('captureNoDetails')}
            <span className="cell-subtitle">{item.coverage_method === 'recorder_titles' ? t('coverageTitles') :
            item.coverage_method === 'count_fallback' ? t('coverageFallback') :
            item.coverage_method === 'configured_count' ? t('coverageConfiguredCount') :
            item.coverage_method === 'channel_audit' ? t('coverageChannelAudit') :
            item.coverage_method === 'discovered_channel' ? t('coverageDiscoveredChannel') :
            item.coverage_method === 'excluded' ? t('coverageExcluded') : t('coverageNone')}</span></td><td>
            {item.can_exclude && <button className="text-button" disabled={exclusionBusy !== null || status === 'running'}
              onClick={() => { void toggleExclusion(item) }}>{t(item.excluded ? 'batchEnableChannel' : 'batchSkipChannel')}</button>}
          </td>
        </tr>)}</tbody>
      </table>
      {!items && !itemsError && <div className="empty-state" role="status">{t('loadingTitle')}</div>}
      {items?.total === 0 && <div className="empty-state" role="status">{t('captureNoMatches')}</div>}
    </div>
    <footer className="table-footer"><span>{items ? t('recordCount', { count: items.total }) : ''}</span>
      <div className="pagination">
        <button className="icon-button" disabled={!items || page === 1} aria-label={t('previousPage')}
          onClick={() => { setItems(null); setPage(value => value - 1) }}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
        <span>{t('pageOf', { page, total: totalPages })}</span>
        <button className="icon-button" disabled={!items || page >= totalPages} aria-label={t('nextPage')}
          onClick={() => { setItems(null); setPage(value => value + 1) }}><Icon name="chevron" size={16} /></button>
      </div></footer>
  </div>
}
