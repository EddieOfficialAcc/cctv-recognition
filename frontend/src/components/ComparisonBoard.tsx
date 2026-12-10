import { useCallback, useEffect, useRef, useState } from 'react'
import {
  comparisonEvidenceUrl, fetchComparisonBoard, fetchRecord, regionKeys,
  type CaptureItemFilters, type ComparisonBoard as Board, type ComparisonBoardItem, type RecognitionCheck,
} from '../api'
import { mergeComparisonItems } from '../comparisonPaging'
import { useLocale } from '../localization'
import { groupByShop, useReportShops, type ShopDetails } from '../reportShops'
import { EvidenceImage } from './EvidenceImage'
import { Icon } from './Icon'
import { RecordDrawer } from './RecordDrawer'
import { CaptureLog } from './CaptureLog'
import { ReportShopNotice } from './ReportShopDetails'
import { SupportTicketDialog } from './SupportTicketDialog'

type Category = RecognitionCheck['category']
const categories = ['signal', 'scene', 'timestamp'] as const
const categoryKeys = {
  signal: 'comparisonBadgeSignal', scene: 'comparisonBadgeScene', timestamp: 'comparisonBadgeTimestamp',
} as const

export function ComparisonTagFilters({ selected, onChange }: {
  selected: Category[]; onChange: (selected: Category[]) => void
}) {
  const { t } = useLocale()
  return <div className="compare-tag-filters">
    {categories.map(category => <button key={category} type="button"
      className={`button ${selected.includes(category) ? 'primary' : 'secondary'} compact`}
      aria-pressed={selected.includes(category)}
      onClick={() => onChange(selected.includes(category) ? selected.filter(value => value !== category) : [...selected, category])}>
      {t(categoryKeys[category])}
    </button>)}
    {selected.length > 0 && <button type="button" className="text-button" onClick={() => onChange([])}>{t('reset')}</button>}
  </div>
}

export function ComparisonFilterBar({ showCaptureLog, failed, filter, tags, search, onCapture, onView, onTags, onSearch, onRefresh }: {
  showCaptureLog: boolean; failed: number; filter: 'changed' | 'flagged' | 'all'; tags: Category[]; search: string
  onCapture: () => void; onView: (value: 'changed' | 'flagged' | 'all') => void
  onTags: (value: Category[]) => void; onSearch: (value: string) => void; onRefresh: () => void
}) {
  const { t } = useLocale()
  return <div className="compare-filters">
    <button className={`button ${showCaptureLog ? 'primary' : 'secondary'} compact`}
      aria-pressed={showCaptureLog} title={t('comparisonCaptureFailuresHint')}
      onClick={onCapture}>{t('comparisonCaptureFailures', { count: failed })}</button>
    {(['changed', 'flagged', 'all'] as const).map(value => <button key={value}
      className={`button ${!showCaptureLog && filter === value ? 'primary' : 'secondary'} compact`}
      aria-pressed={!showCaptureLog && filter === value} onClick={() => onView(value)}>
      {t(value === 'changed' ? 'comparisonFilterChanged' : value === 'flagged' ? 'comparisonFilterFlagged' : 'comparisonFilterAll')}
    </button>)}
    <ComparisonTagFilters selected={showCaptureLog ? [] : tags} onChange={onTags} />
    <label className="search-field"><Icon name="search" size={17} /><input
      value={search} maxLength={100} placeholder={t('comparisonSearchPlaceholder')}
      onChange={event => onSearch(event.target.value)} /></label>
    <button className="icon-button" aria-label={t('refresh')} onClick={onRefresh}><Icon name="refresh" size={16} /></button>
  </div>
}

export function ComparisonCard({ item, shop, onOpen, onTicket }: {
  item: ComparisonBoardItem; shop?: string | null; onOpen: (id: string) => void; onTicket?: (item: ComparisonBoardItem) => void
}) {
  const { t, checkExplanation } = useLocale()
  const days = item.has_previous && item.previous_captured_at && item.captured_at
    ? Math.max(0, Math.round((Date.parse(item.captured_at) - Date.parse(item.previous_captured_at)) / 86400000)) : null
  const flagged = item.checks.filter(check => check.status === 'flagged')
  const notAssessed = item.checks.some(check => check.status === 'not_assessed')
  const statusKey = item.ticket_created ? 'ticketHandled' : flagged.length ? 'issuesFlagged' : !item.has_previous ? 'comparisonNoBaseline' :
    notAssessed ? 'notAssessed' : 'comparisonNoIssues'
  const reasons = flagged.length ? flagged.map(check => {
    const translated = checkExplanation({ analyzer_version: item.analyzer_version, captured_at: item.captured_at },
      check, 'comparisonReasonUnavailable')
    return `${t(categoryKeys[check.category])} · ${translated}`
  }) : [t(!item.has_previous ? 'comparisonReasonNoBaseline' :
    notAssessed ? 'comparisonReasonNotAssessed' : 'comparisonReasonNoIssues')]
  return <article className="compare-card">
    <header className="compare-meta">
      <div><strong>{shop || item.shop_code}</strong><span>{item.shop_code} / {item.channel}</span></div>
      <span className={`badge ${item.ticket_created ? 'ticket-handled' : item.outcome === 'flagged' ? 'flagged' : 'needs_review'}`}
        title={item.ticket_created ? t('ticketHandledHint') : undefined}>
        {t(statusKey)}
      </span>
    </header>
    <p className="compare-camera-name" title={item.camera_name}>{item.camera_name.replace(/\s*\[[^\]]+\]\s*$/, '')}</p>
    {days !== null && <p className="compare-gap">{t('comparisonGap', { days })}</p>}
    <div className="compare-pair">
      <figure className="compare-figure"><figcaption>{t('comparisonPreviousCapture')}</figcaption>
        {item.has_previous ? <EvidenceImage src={comparisonEvidenceUrl(item.id)} alt={t('comparisonPreviousCapture')} thumbnail /> :
          <div className="compare-placeholder">{t('comparisonNoBaseline')}</div>}
      </figure>
      <figure className="compare-figure"><figcaption>{t('comparisonCurrentCapture')}</figcaption>
        <EvidenceImage id={item.id} alt={t('comparisonCurrentCapture')} thumbnail /></figure>
    </div>
    <p className="compare-reasons" title={reasons.join('\n')}>{reasons.map((reason, index) =>
      <span key={index}>{reason}</span>)}</p>
    <button className="row-action" onClick={() => onOpen(item.id)}>{t('comparisonOpenRecord')}<Icon name="chevron" size={14} /></button>
    {flagged.length > 0 && onTicket && <button className="row-action" onClick={() => onTicket(item)}>{t('ticketCreate')}</button>}
  </article>
}

export function ComparisonShopGroups({ items, shops, onOpen, onTicket }: {
  items: ComparisonBoardItem[]; shops: Map<string, ShopDetails>; onOpen: (id: string) => void; onTicket?: (item: ComparisonBoardItem) => void
}) {
  const { t } = useLocale()
  return <div className="compare-shops">{groupByShop(items).map(([key, group]) => {
    const first = group[0]
    const details = shops.get(key)
    return <section key={key} className="snapshot-shop">
      <h3>{first.shop_code} · {details?.name || '—'} <span className="field-hint">
        {t(regionKeys[first.region])}{details?.company && ` · ${details.company}`}</span></h3>
      <div className="compare-grid">{group.map(item => <ComparisonCard key={item.id} item={item}
        shop={details?.name} onOpen={onOpen} onTicket={onTicket} />)}</div>
    </section>
  })}</div>
}

export function ComparisonBoard({ onOpenReports, onOpenRecord, initialCapture = null }: {
  onOpenReports: (batchId?: string) => void; onOpenRecord: (id: string) => void
  initialCapture?: { batchId: string; filters: CaptureItemFilters } | null
}) {
  const { t, formatDate, errorMessage } = useLocale()
  const shopDetails = useReportShops(true)
  const [board, setBoard] = useState<Board | null>(null)
  const [loadingInitial, setLoadingInitial] = useState(true)
  const [error, setError] = useState<Error | null>(null)
  const [moreError, setMoreError] = useState<Error | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const [polling, setPolling] = useState(false)
  const [newResults, setNewResults] = useState(false)
  const [filter, setFilter] = useState<'changed' | 'flagged' | 'all'>('changed')
  const [showCaptureLog, setShowCaptureLog] = useState(initialCapture !== null)
  const [captureFilters, setCaptureFilters] = useState<CaptureItemFilters>(
    initialCapture?.filters ?? { status: 'failed', brand: '' },
  )
  const [captureVersion, setCaptureVersion] = useState(0)
  const [tags, setTags] = useState<Category[]>([])
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [drawerId, setDrawerId] = useState<string | null>(null)
  const [ticketItem, setTicketItem] = useState<ComparisonBoardItem | null>(null)
  const [drawerRecord, setDrawerRecord] = useState<Awaited<ReturnType<typeof fetchRecord>> | null>(null)
  const [gridMinHeight, setGridMinHeight] = useState(0)
  const gridRef = useRef<HTMLDivElement>(null)
  const sentinelRef = useRef<HTMLDivElement>(null)
  const boardRef = useRef<Board | null>(null)
  const requestRef = useRef<AbortController | null>(null)
  const sequenceRef = useRef(0)

  const invalidate = useCallback(() => {
    sequenceRef.current += 1
    requestRef.current?.abort()
    requestRef.current = null
  }, [])
  const reset = useCallback((scroll: boolean) => {
    const grid = gridRef.current
    // Keep the document tall enough to avoid scroll clamping while filtering, even with no matches.
    setGridMinHeight(!scroll && grid ? Math.max(0, window.innerHeight - grid.getBoundingClientRect().top) : 0)
    invalidate()
    boardRef.current = null
    setBoard(previous => previous ? { ...previous, items: [], total: 0, page: 1 } : null)
    setLoadingInitial(true)
    setError(null)
    setMoreError(null)
    setLoadingMore(false)
    setPolling(false)
    setNewResults(false)
    if (scroll) gridRef.current?.scrollIntoView({ block: 'start' })
  }, [invalidate])
  const paramsFor = useCallback((page: number) => {
    const params = new URLSearchParams({ filter, page: String(page), page_size: '30', search: debouncedSearch })
    if (initialCapture) params.set('batch_id', initialCapture.batchId)
    tags.forEach(category => params.append('checks', `${category}:flagged`))
    return params
  }, [filter, debouncedSearch, tags, initialCapture])

  const load = useCallback(async (mode: 'initial' | 'more' | 'poll') => {
    if (requestRef.current) return
    const current = boardRef.current
    if (mode !== 'initial' && !current) return
    const page = mode === 'more' && current ? current.page + 1 : 1
    const controller = new AbortController()
    requestRef.current = controller
    const sequence = ++sequenceRef.current
    try {
      const params = paramsFor(page)
      if (mode === 'more' && current?.batch) params.set('batch_id', current.batch.id)
      const result = await fetchComparisonBoard(params, controller.signal)
      if (controller.signal.aborted || sequence !== sequenceRef.current) return
      if (mode === 'poll' && current && current.page > 1) {
        const fingerprint = (value: Board) => JSON.stringify([value.batch, value.counts, value.total, value.items.slice(0, value.page_size)])
        if (fingerprint(current) !== fingerprint(result)) setNewResults(true)
      } else if (mode === 'more' && current && result.batch?.id !== current.batch?.id) {
        setNewResults(true)
        setMoreError(new Error('The comparison batch changed.'))
      } else if (mode === 'more' && current && result.items.length === 0 && current.items.length < result.total) {
        setNewResults(true)
        setMoreError(new Error('The comparison results changed while loading.'))
      } else {
        const next = mode === 'more' && current
          ? { ...result, items: mergeComparisonItems(current.items, result.items) } : result
        boardRef.current = next
        setBoard(next)
        setError(null)
        if (mode === 'initial') setLoadingInitial(false)
      }
    } catch (cause) {
      if (!controller.signal.aborted && sequence === sequenceRef.current) {
        const failure = cause instanceof Error ? cause : new Error(String(cause))
        if (mode === 'more') setMoreError(failure)
        else if (mode === 'initial') { setError(failure); setLoadingInitial(false) }
        else console.error('Comparison board refresh failed:', failure)
      }
    } finally {
      if (sequence === sequenceRef.current) {
        requestRef.current = null
        if (mode === 'more') setLoadingMore(false)
        if (mode === 'poll') setPolling(false)
      }
    }
  }, [paramsFor])
  const loadMore = useCallback(() => {
    if (requestRef.current || !boardRef.current) return
    setLoadingMore(true)
    setMoreError(null)
    void load('more')
  }, [load])

  useEffect(() => {
    const timer = setTimeout(() => {
      if (search !== debouncedSearch) { reset(false); setDebouncedSearch(search) }
    }, 250)
    return () => clearTimeout(timer)
  }, [search, debouncedSearch, reset])
  useEffect(() => {
    void load('initial')
    return invalidate
  }, [load, refresh, invalidate])
  useEffect(() => {
    if (!board) return
    const polling = board.batch?.status === 'running' || board.counts.analyzing + board.counts.queued > 0
    const timer = setInterval(() => {
      if (!requestRef.current && boardRef.current) { setPolling(true); void load('poll') }
    }, polling ? 10000 : 60000)
    return () => clearInterval(timer)
  }, [board, load])
  useEffect(() => {
    const sentinel = sentinelRef.current
    if (showCaptureLog || !sentinel || !board || loadingInitial || board.items.length >= board.total || loadingMore || polling || moreError || error ||
        typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) loadMore()
    }, { rootMargin: '400px 0px' })
    observer.observe(sentinel)
    return () => observer.disconnect()
  }, [board, loadingInitial, loadingMore, polling, moreError, error, loadMore, showCaptureLog])

  function reload(scroll: boolean) { reset(scroll); setRefresh(value => value + 1) }
  function ticketCreated(id: string) {
    const current = boardRef.current
    if (!current) return
    invalidate()
    setLoadingMore(false)
    setPolling(false)
    const next = { ...current, items: current.items.map(item => item.id === id ? { ...item, ticket_created: true } : item) }
    boardRef.current = next
    setBoard(next)
  }
  async function openRecord(id: string) {
    onOpenRecord(id)
    setDrawerId(id)
    try { setDrawerRecord(await fetchRecord(id)) } catch (cause) {
      setDrawerRecord(null)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    }
  }
  return <div className="compare-panel">
    <div className="page-heading">
      <div><p className="eyebrow">{t('comparisonBoard')}</p><h1>{t('comparisonBoard')}</h1>
        <p className="page-description">{t('comparisonBoardDescription')}</p></div>
      {board?.batch && <button className="button secondary" onClick={() => onOpenReports(board.batch?.id)}>
        {t('comparisonOpenBatch')}<Icon name="chevron" size={15} /></button>}
    </div>
    {error ? <div className="error-message" role="alert">{errorMessage(error)}</div> : !board ? null :
      board.batch === null ? <div className="empty-state"><span className="empty-icon"><Icon name="camera" size={28} /></span>
        <h2>{t('comparisonNoBatch')}</h2><p>{t('comparisonNoBatchHint')}</p>
        <button className="button primary" onClick={() => onOpenReports(undefined)}>{t('comparisonStartCapture')}</button></div> :
        <>
          <div className="compare-batch-summary">
            <div><span>{t(initialCapture ? 'comparisonSelected' : 'comparisonLatest')}</span><strong>{formatDate(board.batch.started_at, true)}</strong></div>
            <div><span>{t('comparisonFilterAll')}</span><strong>{board.counts.total}</strong></div>
            <div><span>{t('issuesFlagged')}</span><strong>{board.counts.flagged}</strong></div>
            <div><span>{t('comparisonFilterChanged')}</span><strong>{board.counts.changed}</strong></div>
          </div>
          <ComparisonFilterBar showCaptureLog={showCaptureLog} failed={board.batch.failed}
            filter={filter} tags={tags} search={search}
            onCapture={() => {
              setSearch('')
              if (debouncedSearch) { reset(false); setDebouncedSearch('') }
              setCaptureFilters({ status: 'failed', brand: '' }); setCaptureVersion(value => value + 1); setShowCaptureLog(true)
            }}
            onView={value => { setShowCaptureLog(false); if (filter !== value) { reset(false); setFilter(value) } }}
            onTags={value => { setShowCaptureLog(false); reset(false); setTags(value) }}
            onSearch={setSearch} onRefresh={() => reload(false)} />
          {newResults && <div className="compare-new-results" role="status">{t('comparisonNewResults')}
            <button className="button secondary compact" onClick={() => reload(true)}>{t('comparisonReload')}</button></div>}
          {showCaptureLog ? <section className="capture-log comparison-capture-log" aria-label={t('batchCaptureLog')}>
            <h2>{t('batchCaptureLog')}</h2>
            <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
            <CaptureLog key={`${board.batch.id}:${captureFilters.status}:${captureFilters.brand}:${captureFilters.issue ?? ''}:${debouncedSearch}:${captureVersion}`}
              batchId={board.batch.id} status={board.batch.status}
              revision={`${board.batch.status}:${board.batch.failed}:${board.batch.saved}:${board.batch.total}:${refresh}`}
              filters={captureFilters} onFiltersChange={setCaptureFilters} search={debouncedSearch} shops={shopDetails.shops} />
          </section> : <>
          <div ref={gridRef} className="compare-grid-anchor" aria-busy={loadingInitial}
            style={gridMinHeight ? { minHeight: gridMinHeight } : undefined}>
            {loadingInitial ? null : board.items.length === 0 ? <div className="empty-state"><h2>{t('comparisonEmptyFiltered')}</h2>
              {tags.length > 0 && <button className="button secondary" onClick={() => { reset(false); setTags([]) }}>{t('reset')}</button>}</div> :
              <ComparisonShopGroups items={board.items} shops={shopDetails.shops} onOpen={id => void openRecord(id)} onTicket={setTicketItem} />}
            <div ref={sentinelRef} className="compare-sentinel">
              {moreError && <div className="error-message" role="alert">{t('comparisonLoadMoreError')}{' '}
                <button className="text-button" onClick={loadMore}>{t('tryAgain')}</button></div>}
            </div>
          </div>
          {!loadingInitial && <footer className="compare-pager">
            <span>{board.items.length >= board.total ? t('comparisonAllLoaded') : t('comparisonShownOf', { shown: board.items.length, total: board.total })}</span>
            {board.items.length < board.total && <button className="button secondary compact" disabled={loadingMore || polling}
              onClick={loadMore}>{loadingMore ? <span role="status">{t('comparisonLoadingMore')}</span> : t('comparisonLoadMore')}</button>}
          </footer>}
          </>}
        </>}
    {drawerRecord && drawerId && <RecordDrawer record={drawerRecord} shopDetails={shopDetails}
      onClose={() => { setDrawerId(null); setDrawerRecord(null) }} />}
    {ticketItem && <SupportTicketDialog item={ticketItem} onClose={() => setTicketItem(null)} onCreated={ticketCreated} />}
  </div>
}
