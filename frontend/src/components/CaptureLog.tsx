import { useEffect, useState } from 'react'
import {
  fetchInspectionItems, inspectionStatusKeys as statusKeys, regionKeys, setSnapshotChannelExcluded,
  captureStatusKeys, captureIssueKeys, isCaptureIssue,
  type CaptureItemFilters, type InspectionItem, type InspectionItemPage,
} from '../api'
import { useLocale } from '../localization'
import { reportCameraName, shopKey, type ShopDetails } from '../reportShops'
import { Icon } from './Icon'

export function CaptureLogRow({ item, shop, status, exclusionBusy, onToggle }: {
  item: InspectionItem
  shop?: ShopDetails
  status: string
  exclusionBusy: boolean
  onToggle: (item: InspectionItem) => void
}) {
  const { t, formatDate } = useLocale()
  const issue = item.capture_issue ?? 'unknown'
  const http = issue === 'endpoint' && /^Recorder returned HTTP (400|404)(?: for the configured channel)?\.$/.exec(item.message)
  const category = http ? http[1] === '400' ? 'captureIssueHttp400' : 'captureIssueHttp404' :
    item.message === 'RTSP stream could not be opened.' && (issue === 'rtsp' || issue === 'unknown') ?
      'captureIssueRtspOpen' : captureIssueKeys[issue]
  const coverage = item.coverage_method === 'recorder_titles' ? 'coverageTitles' :
    item.coverage_method === 'count_fallback' ? 'coverageFallback' :
    item.coverage_method === 'configured_count' ? 'coverageConfiguredCount' :
    item.coverage_method === 'channel_audit' ? 'coverageChannelAudit' :
    item.coverage_method === 'discovered_channel' ? 'coverageDiscoveredChannel' :
    item.coverage_method === 'excluded' ? 'coverageExcluded' :
    item.coverage_method === 'none' ? 'coverageNone' : null
  const brand = shop?.brand === 'DAHAU' ? 'Dahua' : shop?.brand === 'HIKVISION' ? 'Hikvision' : shop?.brand
  return <tr>
    <td>{shop?.name || '—'}</td>
    <td>{item.shop_code}</td>
    <td>{item.region === 'Hong Kong' || item.region === 'Macau' ? t(regionKeys[item.region]) : item.region}</td>
    <td>{item.channel}</td>
    <td>{reportCameraName(item.channel, item.camera_name)}</td>
    <td>{item.recorder_index ?? '—'}</td>
    <td>{brand || '—'}</td>
    <td>{t(category)}</td>
    <td className="capture-reason">{item.message || t('captureNoDetails')}</td>
    <td>{t(item.capture_status ? captureStatusKeys[item.capture_status] : statusKeys[item.status] ?? 'runUnknown')}</td>
    <td>{item.capture_source === 'rtsp' ? 'RTSP' : item.capture_source === 'snapshot_api' ?
      t('captureSourceApi') : t('captureNotRecorded')}</td>
    <td>{item.capture_stream === 'main' ? t('captureStreamMain') : item.capture_stream === 'sub' ?
      t('captureStreamSub') : t('captureNotRecorded')}</td>
    <td>{coverage ? t(coverage) : item.coverage_method || t('captureNotRecorded')}
      {coverage && <span className="cell-subtitle">{item.coverage_method}</span>}</td>
    <td className="capture-item-id">{item.id}</td>
    <td>{t(item.has_evidence ? 'captureHealthSeparateReview' : 'captureHealthUnknown')}</td>
    <td>{formatDate(item.captured_at, true)}</td>
    <td>{item.can_exclude && <button className="text-button" disabled={exclusionBusy || status === 'running'}
      onClick={() => onToggle(item)}>{t(item.excluded ? 'batchEnableChannel' : 'batchSkipChannel')}</button>}</td>
  </tr>
}

export function CaptureLog({ batchId, status, revision, filters, onFiltersChange, search = '', shops }: {
  batchId: string
  status: string
  revision: string
  filters: CaptureItemFilters
  onFiltersChange: (filters: CaptureItemFilters) => void
  search?: string
  shops: Map<string, ShopDetails>
}) {
  const { t, errorMessage } = useLocale()
  const [page, setPage] = useState(1)
  const [items, setItems] = useState<InspectionItemPage | null>(null)
  const [itemsError, setItemsError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [exclusionBusy, setExclusionBusy] = useState<string | null>(null)
  const [exclusionError, setExclusionError] = useState<Error | null>(null)
  const [exclusionSaved, setExclusionSaved] = useState(false)

  useEffect(() => {
    const controller = new AbortController()
    void fetchInspectionItems(batchId, page, controller.signal, filters, search).then(result => {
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
  }, [batchId, page, filters, refresh, revision, search])

  useEffect(() => {
    if (status !== 'running') return
    const timer = setInterval(() => setRefresh(value => value + 1), 10000)
    return () => clearInterval(timer)
  }, [status])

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

  const filtered = Boolean(search.trim() || filters.status || filters.brand || filters.issue)
  const totalPages = items ? Math.max(1, Math.ceil(items.total / items.page_size)) : 1
  return <div className="report-help-content">
    <p>{t('comparisonCaptureLogHint')}</p>
    <p className="field-hint">{t('captureHealthSeparation')}</p>
    <p className="field-hint">{t('captureFailureInterpretation')}</p>
    <p className="field-hint">{t('captureCurrentConfigHint')}</p>
    <div className="filter-bar capture-log-filters">
      <label>{t('result')}<select value={filters.status}
        onChange={event => onFiltersChange({ ...filters, status: event.target.value })}>
        <option value="issues">{t('captureIssues')}</option>
        <option value="">{t('captureAllResults')}</option>
        {['failed', 'skipped', 'completed', 'pending', 'capturing', 'captured', 'stopped', 'interrupted'].map(value =>
          <option key={value} value={value}>{t(statusKeys[value] ?? 'runUnknown')}</option>)}
      </select></label>
      <label>{t('captureIssue')}<select value={filters.issue ?? ''} onChange={event => {
        const issue = event.target.value
        if (issue === '' || isCaptureIssue(issue)) onFiltersChange({ ...filters, issue })
      }}>
        <option value="">{t('captureAllIssues')}</option>
        {Object.entries(captureIssueKeys).map(([value, key]) =>
          <option key={value} value={value}>{t(key)}</option>)}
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
    <p className="field-hint">{t('captureTableScrollHint')}</p>
    <div className="table-container" role="region" aria-label={t('batchCaptureLog')} tabIndex={0}>
      <table className="capture-log-table"><thead><tr>
        {(['captureShopNameCurrent', 'captureShopNumber', 'region', 'captureChannel', 'captureCameraName',
          'captureRecorderIndex', 'captureBrandCurrent', 'captureFailureCategory', 'captureRecordedReason',
          'captureLogStatus', 'captureSource', 'captureStream', 'captureCoverageMethod', 'captureItemId',
          'captureCameraHealth', 'captureTime', 'actions'] as const).map(key => <th key={key} scope="col">{t(key)}</th>)}
      </tr></thead>
        <tbody>{items?.items.map(item => <CaptureLogRow key={item.id} item={item}
          shop={shops.get(shopKey(item.shop_code, item.region))} status={status}
          exclusionBusy={exclusionBusy !== null} onToggle={entry => { void toggleExclusion(entry) }} />)}</tbody>
      </table>
      {!items && !itemsError && <div className="empty-state" role="status">{t('loadingTitle')}</div>}
      {items?.total === 0 && <div className="empty-state" role="status">{t('captureNoMatches')}</div>}
    </div>
    <footer className="table-footer"><div>
      <span>{items ? t(filtered ? 'captureFilteredRecordCount' : 'recordCount', { count: items.total }) : ''}</span>
      {filtered && <span className="cell-subtitle">{t('captureFilteredCountHint')}</span>}
    </div>
      <div className="pagination">
        <button className="icon-button" disabled={!items || page === 1} aria-label={t('previousPage')}
          onClick={() => { setItems(null); setPage(value => value - 1) }}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
        <span>{t('pageOf', { page, total: totalPages })}</span>
        <button className="icon-button" disabled={!items || page >= totalPages} aria-label={t('nextPage')}
          onClick={() => { setItems(null); setPage(value => value + 1) }}><Icon name="chevron" size={16} /></button>
      </div></footer>
  </div>
}
