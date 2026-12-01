import { useEffect, useState } from 'react'
import {
  checkKeys, comparisonEvidenceUrl, fetchComparisonBoard, fetchRecord,
  type ComparisonBoard as Board, type ComparisonBoardItem,
} from '../api'
import { useLocale } from '../localization'
import { shopKey, useReportShops } from '../reportShops'
import { EvidenceImage } from './EvidenceImage'
import { Icon } from './Icon'
import { RecordDrawer } from './RecordDrawer'

export function ComparisonBoard({ onOpenReports, onOpenRecord }: {
  onOpenReports: (batchId?: string) => void
  onOpenRecord: (id: string) => void
}) {
  const { t, formatDate, errorMessage } = useLocale()
  const shopDetails = useReportShops(true)
  const [board, setBoard] = useState<Board | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [filter, setFilter] = useState<'changed' | 'flagged' | 'all'>('changed')
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  const [drawerId, setDrawerId] = useState<string | null>(null)
  const [drawerRecord, setDrawerRecord] = useState<Awaited<ReturnType<typeof fetchRecord>> | null>(null)

  useEffect(() => {
    const timer = setTimeout(() => { setDebouncedSearch(search); setPage(1) }, 250)
    return () => clearTimeout(timer)
  }, [search])

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    const load = async () => {
      const params = new URLSearchParams({ filter, page: String(page), page_size: '30', search: debouncedSearch })
      try {
        const result = await fetchComparisonBoard(params, controller.signal)
        if (!controller.signal.aborted) {
          setBoard(result); setError(null)
          const polling = result.batch?.status === 'running' ||
            result.counts.analyzing + result.counts.queued > 0
          timer = setTimeout(() => setRefresh(value => value + 1), polling ? 10000 : 60000)
        }
      } catch (cause) {
        if (!controller.signal.aborted) setError(cause instanceof Error ? cause : new Error(String(cause)))
      }
    }
    void load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [filter, debouncedSearch, page, refresh])

  async function openRecord(id: string) {
    onOpenRecord(id)
    setDrawerId(id)
    try { setDrawerRecord(await fetchRecord(id)) } catch (cause) {
      setDrawerRecord(null)
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    }
  }

  function gap(item: ComparisonBoardItem) {
    if (!item.has_previous || !item.previous_captured_at || !item.captured_at) return null
    return Math.max(0, Math.round((Date.parse(item.captured_at) - Date.parse(item.previous_captured_at)) / 86400000))
  }

  const totalPages = board ? Math.max(1, Math.ceil(board.total / board.page_size)) : 1
  return <div className="compare-panel">
    <div className="page-heading">
      <div><p className="eyebrow">{t('comparisonBoard')}</p><h1>{t('comparisonBoard')}</h1>
        <p className="page-description">{t('comparisonBoardDescription')}</p></div>
      {board?.batch && <button className="button secondary" onClick={() => onOpenReports(board.batch?.id)}>
        {t('comparisonOpenBatch')}<Icon name="chevron" size={15} />
      </button>}
    </div>
    {error ? <div className="error-message" role="alert">{errorMessage(error)}</div> : !board ? null :
      board.batch === null ? <div className="empty-state"><span className="empty-icon"><Icon name="camera" size={28} /></span>
        <h2>{t('comparisonNoBatch')}</h2><p>{t('comparisonNoBatchHint')}</p>
        <button className="button primary" onClick={() => onOpenReports(undefined)}>{t('comparisonStartCapture')}</button></div> :
        <>
          <div className="compare-batch-summary">
            <div>
              <span>{t('comparisonLatest')}</span>
              <strong>{board.batch.started_at ? formatDate(board.batch.started_at, true) : t('notProvided')}</strong>
            </div>
            <div><span>{t('comparisonFilterAll')}</span><strong>{board.counts.total}</strong></div>
            <div><span>{t('issuesFlagged')}</span><strong>{board.counts.flagged}</strong></div>
            <div><span>{t('comparisonFilterChanged')}</span><strong>{board.counts.not_assessed + board.counts.no_baseline}</strong></div>
          </div>
          <div className="compare-filters">
            {(['changed', 'flagged', 'all'] as const).map(value => <button key={value}
              className={`button ${filter === value ? 'primary' : 'secondary'} compact`}
              onClick={() => { setFilter(value); setPage(1) }}>{t(value === 'changed' ? 'comparisonFilterChanged' :
                value === 'flagged' ? 'comparisonFilterFlagged' : 'comparisonFilterAll')}</button>)}
            <label className="search-field"><Icon name="search" size={17} /><input
              value={search} maxLength={100} placeholder={t('comparisonSearchPlaceholder')}
              onChange={event => setSearch(event.target.value)} /></label>
            <button className="icon-button" aria-label={t('refresh')} onClick={() => setRefresh(value => value + 1)}>
              <Icon name="refresh" size={16} />
            </button>
          </div>
          {board.items.length === 0 ? <div className="empty-state"><h2>{t('comparisonEmptyFiltered')}</h2></div> :
            <div className="compare-grid">{board.items.map(item => {
              const shop = shopDetails.shops.get(shopKey(item.shop_code, item.region))?.name
              const days = gap(item)
              return <article className="compare-card" key={item.id}>
                <header className="compare-meta">
                  <div><strong>{shop || item.shop_code}</strong><span>{item.shop_code} / {item.channel}</span></div>
                  <span className={`badge ${item.outcome === 'flagged' ? 'flagged' : 'needs_review'}`}>
                    {t(item.outcome === 'flagged' ? 'issuesFlagged' : 'comparisonFilterChanged')}
                  </span>
                </header>
                <p className="compare-camera-name" title={item.camera_name}>
                  {item.camera_name.replace(/\s*\[[^\]]+\]\s*$/, '')}
                </p>
                {days !== null && <p className="compare-gap">{t('comparisonGap', { days })}</p>}
                <div className="compare-pair">
                  <figure className="compare-figure"><figcaption>{t('comparisonPreviousCapture')}</figcaption>
                    {item.has_previous ? <EvidenceImage src={comparisonEvidenceUrl(item.id)} alt={t('comparisonPreviousCapture')} thumbnail /> :
                      <div className="compare-placeholder">{t('comparisonNoBaseline')}</div>}
                  </figure>
                  <figure className="compare-figure"><figcaption>{t('comparisonCurrentCapture')}</figcaption>
                    <EvidenceImage id={item.id} alt={t('comparisonCurrentCapture')} thumbnail /></figure>
                </div>
                <div className="compare-badges">
                  {(['signal', 'scene', 'timestamp'] as const).map(category => {
                    const status = item[category]
                    const key = category === 'signal' ? 'comparisonBadgeSignal' :
                      category === 'scene' ? 'comparisonBadgeScene' : 'comparisonBadgeTimestamp'
                    return <span key={category} className={`mini-check check-${status}`}><strong>{t(key)}</strong><span>{t(checkKeys[status])}</span></span>
                  })}
                </div>
                <button className="row-action" onClick={() => void openRecord(item.id)}>{t('comparisonOpenRecord')}<Icon name="chevron" size={14} /></button>
              </article>
            })}</div>}
          <footer className="compare-pager">
            <span>{t('comparisonPageInfo', { page: board.page, total: totalPages })}</span>
            <div><button className="icon-button" disabled={page === 1} onClick={() => setPage(page - 1)}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
              <button className="icon-button" disabled={page >= totalPages} onClick={() => setPage(page + 1)}><Icon name="chevron" size={16} /></button></div>
          </footer>
        </>}
    {drawerRecord && drawerId && <RecordDrawer record={drawerRecord} shopDetails={shopDetails}
      onClose={() => { setDrawerId(null); setDrawerRecord(null); setRefresh(value => value + 1) }} />}
  </div>
}
