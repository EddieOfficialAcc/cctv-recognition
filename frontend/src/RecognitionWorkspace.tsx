import { Component, lazy, Suspense, useEffect, useRef, useState, type ErrorInfo, type ReactNode } from 'react'
import {
  authRequest, categoryKeys, checkKeys, deleteRecords, fetchRecords, fetchStorageCapacity, regionKeys,
  type CaptureItemFilters, type RecognitionPage, type RecognitionRecord, type SessionUser, type StorageCapacity,
} from './api'
import { EvidenceImage } from './components/EvidenceImage'
import { Dialog } from './components/Dialog'
import { Icon } from './components/Icon'
import { RecordDrawer } from './components/RecordDrawer'
import { MonitoringOverview } from './components/MonitoringOverview'
import { Brand } from './components/Brand'
import { useLocale } from './localization'
import { isLanguage } from './messages'
import { shopKey, useReportShops } from './reportShops'
import { ReportShopNotice } from './components/ReportShopDetails'
import { cameraLabel } from './recordCamera'

const CameraConfiguration = lazy(() => import('./components/CameraConfiguration').then(module => ({ default: module.CameraConfiguration })))
const InspectionReports = lazy(() => import('./components/InspectionReports').then(module => ({ default: module.InspectionReports })))
const SnapshotWorker = lazy(() => import('./components/SnapshotWorker').then(module => ({ default: module.SnapshotWorker })))
const CheckingRules = lazy(() => import('./components/CheckingRules').then(module => ({ default: module.CheckingRules })))
const VisionConfiguration = lazy(() => import('./components/VisionConfiguration').then(module => ({ default: module.VisionConfiguration })))
const EmailAlerts = lazy(() => import('./components/EmailAlerts').then(module => ({ default: module.EmailAlerts })))
const UserManagement = lazy(() => import('./components/UserManagement').then(module => ({ default: module.UserManagement })))
const ComparisonBoard = lazy(() => import('./components/ComparisonBoard').then(module => ({ default: module.ComparisonBoard })))
const StorageManagement = lazy(() => import('./components/StorageManagement').then(module => ({ default: module.StorageManagement })))
const ChannelManagement = lazy(() => import('./components/ChannelManagement').then(module => ({ default: module.ChannelManagement })))

class PageErrorBoundary extends Component<{ children: ReactNode; message: string; reloadLabel: string }, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() { return { failed: true } }

  componentDidCatch(error: Error, info: ErrorInfo) { console.error('Page failed to load:', error, info) }

  render() {
    if (this.state.failed) return <div className="error-message" role="alert">
      {this.props.message} <button className="text-button" onClick={() => window.location.reload()}>{this.props.reloadLabel}</button>
    </div>
    return this.props.children
  }
}

const viewLabels = {
  overview: 'monitoringOverview', rules: 'checkingRules',
  records: 'recognitionRecords', configuration: 'cameraConfiguration',
  reports: 'inspectionReports', worker: 'snapshotWorker', vision: 'visionSettings', users: 'userManagement',
  compare: 'comparisonBoard', storage: 'storageManagement', channels: 'channelManagement',
  email: 'emailAlerts',
} as const

const superuserViews: readonly (keyof typeof viewLabels)[] = [
  'rules', 'configuration', 'channels', 'worker', 'storage', 'vision', 'email', 'users',
]

export function RecognitionWorkspace({ apiStatus, user, onLogout }: { apiStatus: string; user: SessionUser; onLogout: () => void }) {
  const { language, setLanguage, storageError, t, formatDate, errorMessage, checkExplanation } = useLocale()
  const [data, setData] = useState<RecognitionPage | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<Error | null>(null)
  const [search, setSearch] = useState('')
  const lastRequestedSearch = useRef('')
  const [outcome, setOutcome] = useState('')
  const [region, setRegion] = useState('')
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [selected, setSelected] = useState<RecognitionRecord | null>(null)
  const [deleting, setDeleting] = useState<RecognitionRecord | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState<Error | null>(null)
  const [deleteNotice, setDeleteNotice] = useState<number | null>(null)
  const [logoutError, setLogoutError] = useState(false)
  const [capacity, setCapacity] = useState<StorageCapacity | null>(null)
  const [capacityError, setCapacityError] = useState(false)
  const [view, setView] = useState<keyof typeof viewLabels>('overview')
  const [reportBatch, setReportBatch] = useState<string | undefined>()
  const [comparisonTarget, setComparisonTarget] = useState<{ batchId: string; filters: CaptureItemFilters } | null>(null)
  const [smallScreen, setSmallScreen] = useState(() => typeof window !== 'undefined' && window.matchMedia('(max-width: 640px)').matches)
  const [sidebarPreference, setSidebarPreference] = useState<boolean | null>(null)
  const sidebarVisible = sidebarPreference ?? !smallScreen
  const sidebarToggleRef = useRef<HTMLButtonElement>(null)
  const focusSidebarToggle = useRef(false)
  const hasFilters = Boolean(search || outcome || region)
  const activeView = !user.is_superuser && superuserViews.includes(view) ? 'overview' : view
  const shopDetails = useReportShops(activeView === 'records' || selected !== null)
  const pageTitle = t(viewLabels[activeView])

  function navigateTo(nextView: keyof typeof viewLabels) {
    if (!user.is_superuser && superuserViews.includes(nextView)) {
      setView('overview')
      return
    }
    setView(nextView)
  }

  useEffect(() => {
    document.title = `${pageTitle} | RetailVision`
  }, [pageTitle])

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    async function checkCapacity() {
      try {
        const result = await fetchStorageCapacity(controller.signal)
        if (!controller.signal.aborted) { setCapacity(result); setCapacityError(false) }
      } catch (cause) {
        if (!controller.signal.aborted) {
          console.error('Storage capacity check failed:', cause)
          setCapacity(null); setCapacityError(true)
        }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => { void checkCapacity() }, 60000)
      }
    }
    void checkCapacity()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [])

  function openReports(batch?: string) {
    setReportBatch(batch)
    navigateTo('reports')
  }

  function openCaptureLog(batchId: string, filters: CaptureItemFilters) {
    setComparisonTarget({ batchId, filters })
    navigateTo('compare')
  }

  useEffect(() => {
    if (focusSidebarToggle.current) {
      sidebarToggleRef.current?.focus()
      focusSidebarToggle.current = false
    }
  }, [sidebarVisible])

  useEffect(() => {
    const query = window.matchMedia('(max-width: 640px)')
    const update = () => setSmallScreen(query.matches)
    update()
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])

  useEffect(() => {
    if (activeView !== 'records') return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      lastRequestedSearch.current = search
      setLoading(true); setError(null)
      const params = new URLSearchParams({ page: String(page), page_size: '20', search })
      if (outcome) params.set('outcome', outcome)
      if (region) params.set('region', region)
      void fetchRecords(params, controller.signal).then(result => {
        if (!controller.signal.aborted) {
          const lastPage = Math.max(1, Math.ceil(result.total / result.page_size))
          if (page > lastPage) { setPage(lastPage); return }
          setData(result); setLoading(false)
        }
      }).catch(cause => {
        if (!controller.signal.aborted) {
          console.error('Recognition records failed to load:', cause)
          setError(cause instanceof Error ? cause : new Error(String(cause)))
          setLoading(false)
        }
      })
    }, search === lastRequestedSearch.current ? 0 : 250)
    return () => { clearTimeout(timer); controller.abort() }
  }, [activeView, page, search, outcome, region, refresh])

  function startLoading() {
    setLoading(true)
    setError(null)
  }

  function reload() {
    startLoading()
    setRefresh(value => value + 1)
  }

  function clearFilters() {
    startLoading()
    setSearch(''); setOutcome(''); setRegion(''); setPage(1)
  }

  function showFlaggedRecords() {
    if (search || outcome !== 'flagged' || region || page !== 1) {
      startLoading()
      setSearch(''); setOutcome('flagged'); setRegion(''); setPage(1)
    }
  }

  async function confirmDelete() {
    if (!deleting || deleteBusy) return
    setDeleteBusy(true); setDeleteError(null)
    try {
      const result = await deleteRecords(deleting.id)
      setDeleting(null); setDeleteNotice(result.deleted)
      if (selected?.id === deleting.id) setSelected(null)
      reload()
    } catch (cause) {
      console.error('Recognition deletion failed:', cause)
      setDeleteError(cause instanceof Error ? cause : new Error(String(cause)))
    } finally {
      setDeleteBusy(false)
    }
  }

  const stats = [
    { label: 'totalInspections', value: data?.summary.total, icon: 'file', tone: 'teal', detail: 'allScreenshots' },
    { label: 'issuesFlagged', value: data?.summary.flagged, icon: 'alert', tone: 'amber', detail: 'possibleBlank' },
  ] as const
  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.page_size)) : 1
  const sidebarToggle = <button ref={sidebarToggleRef} type="button" className="sidebar-toggle" aria-controls="sidebar" aria-expanded={sidebarVisible}
    aria-label={t(sidebarVisible ? 'hideSidebar' : 'showSidebar')} title={t(sidebarVisible ? 'hideSidebar' : 'showSidebar')}
    onClick={() => { focusSidebarToggle.current = true; setSidebarPreference(!sidebarVisible) }}>
    <Icon name="sidebar" size={19} />
  </button>

  return <div className={`app-shell${sidebarVisible ? '' : ' sidebar-hidden'}`}>
    <a className="skip-link" href="#main-content">{t('skipLink')}</a>
    <aside id="sidebar" className="sidebar" hidden={!sidebarVisible}>
      <a className="brand" href="/"><Brand /></a>
      <div className="workspace-label">{t('operationsWorkspace')}</div>
      <nav aria-label={t('mainNavigation')}>
        {([
          ['overview', 'grid'], ['compare', 'shield'], ['reports', 'file'], ['records', 'shield'],
          ['rules', 'sliders'], ['configuration', 'camera'], ['channels', 'camera'], ['worker', 'clock'], ['storage', 'image'], ['vision', 'sliders'], ['email', 'file'], ['users', 'shield'],
        ] as const).filter(([item]) => !superuserViews.includes(item) || user.is_superuser).map(([item, icon]) => <a key={item} className={`nav-item${activeView === item ? ' active' : ''}`} href="#main-content"
          aria-current={activeView === item ? 'page' : undefined} title={t(viewLabels[item])}
          onClick={() => {
            if (item === 'reports') setReportBatch(undefined)
            if (item === 'compare') setComparisonTarget(null)
            navigateTo(item)
            if (smallScreen) setSidebarPreference(false)
          }}>
          <Icon name={icon} size={19} /><span>{t(viewLabels[item])}</span>{activeView === item && <span className="nav-dot" />}
        </a>)}
      </nav>
      <div className="sidebar-scope">
        <p className="workspace-label">{t('currentWorkflow')}</p>
        <div><Icon name="clock" size={17} /><span>{t('monitoringAutomatic')}</span></div>
        <p>{t('monitoringSidebarHint')}</p>
      </div>
      <div className="sidebar-bottom"><Icon name="shield" size={18} /><div>{t('internalOperations')}<small>{t('regions')}</small></div>
        {sidebarVisible && sidebarToggle}
      </div>
    </aside>
    <div className={`workspace${activeView === 'records' ? ' records-workspace' : ''}`}>
      <header className="topbar">
        <div className="topbar-leading">
          {!sidebarVisible && sidebarToggle}
          <div className="breadcrumb"><span>{t('operations')}</span><Icon name="chevron" size={14} /><strong>{t(viewLabels[activeView])}</strong></div>
        </div>
        <div className="topbar-actions">
        <span className="signed-in-user" title={t('signedInAs', { username: user.username })}>
          <Icon name="shield" size={16} /><span>{user.username}</span>
        </span>
        <button className="text-button" onClick={() => {
          setLogoutError(false)
          void authRequest('logout').then(onLogout).catch(error => {
            if (error instanceof Error && 'status' in error && error.status === 401) { onLogout(); return }
            console.error('Logout failed:', error)
            setLogoutError(true)
          })
        }}>{t('loginSignOut')}</button>
        <label className="language-selector"><span>{t('language')}</span>
          <select value={language} onChange={event => {
            if (isLanguage(event.target.value)) setLanguage(event.target.value)
          }}>
            <option value="en" lang="en">English</option>
            <option value="zh-Hant" lang="zh-Hant">繁體中文</option>
            <option value="zh-Hans" lang="zh-Hans">简体中文</option>
          </select>
        </label>
        <div className="connection-status" role="status" title={t(apiStatus === 'connected' ? 'apiConnected' : apiStatus === 'unavailable' ? 'apiUnavailable' : 'apiChecking')}>
          <span className={`status-dot ${activeView !== 'records' ? apiStatus === 'unavailable' ? 'offline' : apiStatus === 'checking' ? 'checking' : '' : error ? 'offline' : loading ? 'checking' : ''}`} />
          {activeView !== 'records' ? t(apiStatus === 'connected' ? 'apiConnected' : apiStatus === 'unavailable' ? 'apiUnavailable' : 'apiChecking') :
            t(error ? 'storageUnavailable' : loading ? 'syncing' : 'databaseConnected')}
        </div>
        </div>
      </header>
      <main id="main-content" className={activeView === 'records' ? 'records-main' : undefined}>
        {logoutError && <div className="error-message language-warning" role="alert">{t('loginLogoutError')}</div>}
        {storageError && <div className="error-message language-warning" role="alert">{t('languageStorageError')}</div>}
        {(capacityError || (capacity && capacity.status !== 'healthy')) && <div className="coverage-banner" role="alert">
          <Icon name="alert" size={20} /><div><strong>{t(capacityError ? 'storageStatusError' : capacity?.status === 'critical' ? 'storageCritical' : 'storageWarning')}</strong>
            <p>{t(capacityError ? 'storageMonitoringError' : capacity?.status === 'critical' ? 'storageCriticalHint' : 'storageWarningHint')}</p>
            {user.is_superuser && activeView !== 'storage' && <button className="text-button" onClick={() => navigateTo('storage')}>{t('storageManagement')}</button>}</div>
        </div>}
        <PageErrorBoundary key={activeView} message={t('pageLoadError')} reloadLabel={t('reloadApp')}>
        <Suspense fallback={<div className="empty-state" role="status"><span className="spinner large" /><p>{t('loadingTitle')}</p></div>}>
        {activeView === 'overview' ? <MonitoringOverview canManageSchedules={user.is_superuser} canViewCameras={user.is_superuser}
          onSchedules={() => navigateTo('worker')} onReports={openReports}
          onManualCapture={() => openReports()}
          onCameras={() => navigateTo('configuration')} onRecords={() => navigateTo('records')}
          onOpenBoard={() => { setComparisonTarget(null); navigateTo('compare') }} /> :
          activeView === 'compare' ? <ComparisonBoard key={comparisonTarget?.batchId ?? 'latest'} initialCapture={comparisonTarget}
            onOpenReports={openReports} onOpenRecord={() => {}} /> :
          activeView === 'rules' && user.is_superuser ? <CheckingRules /> :
          activeView === 'vision' && user.is_superuser ? <VisionConfiguration /> :
          activeView === 'email' && user.is_superuser ? <EmailAlerts /> :
          activeView === 'users' && user.is_superuser ? <UserManagement currentUsername={user.username} /> :
          activeView === 'configuration' && user.is_superuser ? <CameraConfiguration /> :
          activeView === 'channels' && user.is_superuser ? <ChannelManagement /> :
          activeView === 'worker' && user.is_superuser ? <SnapshotWorker onOpenReports={openReports} /> :
          activeView === 'storage' && user.is_superuser ? <StorageManagement user={user} onReports={() => openReports()} onRecords={() => navigateTo('records')} /> :
          activeView === 'reports' ? <InspectionReports canManageSchedules={user.is_superuser} onSelect={setSelected} onSchedules={() => navigateTo('worker')}
            onOpenCaptureLog={openCaptureLog} initialBatch={reportBatch} /> : <>
        <div className="page-heading">
          <div><p className="eyebrow">{t('qualityAssurance')}</p><h1>{t('recognitionRecords')}</h1>
            <p className="page-description">{t('pageDescription')}</p>
          </div>
        </div>
        {deleteNotice !== null && <div className="notice success-notice" role="status"><Icon name="check" size={18} />
          <p>{t('recordsDeleted', { count: deleteNotice })}</p>
          <button className="icon-button" aria-label={t('dismissNotification')} onClick={() => setDeleteNotice(null)}><Icon name="close" size={16} /></button>
        </div>}
        <section className="stats-grid" aria-label={t('summary')}>
          {stats.map(stat => {
            const content = <>
              <span className="stat-top"><span>{t(stat.label)}</span><span className={`stat-icon ${stat.tone}`}><Icon name={stat.icon} size={19} /></span></span>
              <strong className="stat-value">{error || stat.value === undefined ? '—' : stat.value.toLocaleString(language)}</strong>
              <span className="stat-detail">{t(stat.detail)}</span>
            </>
            return stat.label === 'issuesFlagged' ?
              <button type="button" className="stat-card stat-card-action" key={stat.label} aria-label={t('showFlaggedRecords')}
                aria-pressed={outcome === 'flagged'} onClick={showFlaggedRecords}>{content}</button> :
              <div className="stat-card" key={stat.label}>{content}</div>
          })}
        </section>
        <div className="coverage-banner"><span className="coverage-icon"><Icon name="info" size={20} /></span>
          <div><strong>{t('coverageTitle')}</strong><p>{t('coverageDescription')}</p></div>
        </div>
        <section className="records-panel recognition-panel" aria-labelledby="records-title">
          <div className="panel-heading"><div className="section-heading"><h2 id="records-title">{t('history')}</h2>
            {data && !error && <span className="count-badge">{t('recordCount', { count: data.total.toLocaleString(language) })}</span>}</div>
            <div className="configuration-actions">
            <button className="button secondary compact" disabled={loading} onClick={reload}>
              <Icon name="refresh" size={15} />{t('refresh')}
            </button>
            </div>
          </div>
          <div className="record-shop-notice"><ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} /></div>
          <div className="filter-bar">
            <label className="search-field"><span className="sr-only">{t('searchRecords')}</span><Icon name="search" size={18} />
              <input placeholder={t('searchPlaceholder')} value={search} maxLength={100}
                onChange={event => { startLoading(); setSearch(event.target.value); setPage(1) }} />
            </label>
            <label><span className="sr-only">{t('filterRegion')}</span><select value={region} onChange={event => { startLoading(); setRegion(event.target.value); setPage(1) }}>
              <option value="">{t('allRegions')}</option><option value="Hong Kong">{t('hongKong')}</option><option value="Macau">{t('macau')}</option>
            </select></label>
            <label><span className="sr-only">{t('result')}</span><select value={outcome} onChange={event => { startLoading(); setOutcome(event.target.value); setPage(1) }}>
              <option value="">{t('allResults')}</option><option value="flagged">{t('issueFlagged')}</option>
              <option value="needs_review">{t('needsVerification')}</option>
            </select></label>
            {hasFilters && <button className="text-button" onClick={clearFilters}>{t('reset')}</button>}
          </div>
          <div className="table-container recognition-table" role="region" aria-labelledby="records-title" aria-busy={loading} tabIndex={0}>
            {loading ? <div className="empty-state" role="status"><span className="spinner large" /><h3>{t('loadingTitle')}</h3><p>{t('loadingDescription')}</p></div> :
              error ? <div className="empty-state error-state" role="alert"><span className="empty-icon"><Icon name="alert" size={28} /></span>
                <h3>{t('loadErrorTitle')}</h3><p>{errorMessage(error)}</p>
                <button className="button secondary" onClick={reload}><Icon name="refresh" size={16} />{t('tryAgain')}</button></div> :
                data?.records.length ? <table>
                  <caption className="sr-only">{t('tableCaption')}</caption>
                  <thead><tr><th scope="col">{t('cameraEvidence')}</th><th scope="col">{t('shopRegion')}</th><th scope="col">{t('captureTime')}</th>
                    <th scope="col">{t('recognitionChecks')}</th><th scope="col"><span className="sr-only">{t('actions')}</span></th></tr></thead>
                  <tbody>{data.records.map(record => {
                    const camera = cameraLabel(record, t)
                    const shop = shopDetails.shops.get(shopKey(record.shop_code, record.region))?.name || '—'
                    return <tr key={record.id}>
                    <td><div className="camera-cell"><EvidenceImage id={record.id} alt={t('screenshotAlt', { camera })} thumbnail />
                      <div><strong title={camera}>{camera}</strong><span title={record.filename}>{record.filename}</span></div></div></td>
                    <td><strong className="cell-title">{shop}</strong><span className="cell-subtitle">{record.shop_code || t('notProvided')} / {t(regionKeys[record.region])}</span></td>
                    <td><time className="date-cell" dateTime={record.captured_at ?? record.uploaded_at}>{formatDate(record.captured_at ?? record.uploaded_at)}</time>
                      {!record.captured_at && <span className="cell-subtitle">{t('captureTimeFallback')}</span>}
                      <span className="cell-subtitle">{record.width} × {record.height}</span></td>
                    <td><div className="table-checks">{record.checks.map(check =>
                      <span key={check.category} className={`mini-check check-${check.status}`} title={`${t(checkKeys[check.status])}: ${checkExplanation(record, check)}`}>
                        <span className="check-dot" />{t(categoryKeys[check.category])}
                        <span className="sr-only">: {t(checkKeys[check.status])}</span>
                      </span>)}</div></td>
                    <td><div className="record-actions"><button className="row-action" aria-label={t('reviewRecord', { shop: record.shop_code || t('notProvided'), camera })} onClick={() => setSelected(record)}>
                      {t('review')}<Icon name="chevron" size={15} /></button>
                      {record.batch_id && <button className="row-action" onClick={() => openReports(record.batch_id ?? undefined)}>{t('openSourceBatch')}</button>}
                      {user.is_superuser && <button className="row-action" aria-label={t('deleteRecordLabel', { shop: record.shop_code || t('notProvided'), camera })}
                        onClick={() => { setDeleteError(null); setDeleting(record) }}>{t('deleteRecord')}</button>}</div></td>
                  </tr>})}</tbody>
                </table> :
                  <div className="empty-state"><span className="empty-icon"><Icon name={hasFilters ? 'search' : 'image'} size={29} /></span>
                    <h3>{t(hasFilters ? 'noMatches' : 'emptyTitle')}</h3>
                    <p>{t(hasFilters ? 'noMatchesDescription' : 'emptyDescription')}</p>
                    {(hasFilters || user.is_superuser) && <button className="button primary" onClick={hasFilters ? clearFilters : () => navigateTo('worker')}>
                      {t(hasFilters ? 'resetFilters' : 'monitoringSetUp')}</button>
                    }
                  </div>}
          </div>
          <footer className="table-footer"><span>{loading ? t('updating') : error ? t('recordsUnavailable') :
            data && data.total > 0 ? t('showingRecords', { start: (page - 1) * 20 + 1, end: Math.min(page * 20, data.total), total: data.total }) : t('recordCount', { count: 0 })}</span>
            <div className="pagination"><button className="icon-button" aria-label={t('previousPage')} disabled={loading || !!error || page === 1}
              onClick={() => { startLoading(); setPage(value => value - 1) }}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
              <span>{t('pageOf', { page, total: totalPages })}</span><button className="icon-button" aria-label={t('nextPage')}
                disabled={loading || !!error || page >= totalPages} onClick={() => { startLoading(); setPage(value => value + 1) }}><Icon name="chevron" size={16} /></button></div>
          </footer>
        </section>
        <footer className="workspace-footer"><span><Icon name="shield" size={14} />{t('evidenceStored')}</span><span>{t('datesHkt')}</span></footer>
        </>}
        </Suspense>
        </PageErrorBoundary>
      </main>
    </div>
    {user.is_superuser && deleting && <Dialog title={t('deleteRecord')}
      subtitle={`${deleting.shop_code || t('notProvided')} / ${cameraLabel(deleting, t)}`}
      onClose={() => setDeleting(null)} busy={deleteBusy}>
      <div className="dialog-body" id="dialog-description">
        <p>{t('deleteRecordConfirm')}</p>
        <p className="delete-warning">{t('deleteRecordsScope')}</p>
        {deleteError && <p className="error-message" role="alert">{errorMessage(deleteError)}</p>}
      </div>
      <footer className="dialog-footer">
        <button className="button secondary" disabled={deleteBusy} onClick={() => setDeleting(null)}>{t('cancel')}</button>
        <button className="button primary" disabled={deleteBusy} onClick={() => void confirmDelete()}>{t(deleteBusy ? 'deletingRecords' : 'confirmDeleteRecords')}</button>
      </footer>
    </Dialog>}
    {selected && <RecordDrawer key={selected.id} record={selected} shopDetails={shopDetails} onClose={() => setSelected(null)} />}
  </div>
}
