import { useEffect, useState } from 'react'
import { fetchReviewHistory, reviewKeys, type ReviewHistoryPage } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

export type ReviewHistoryState =
  | { status: 'loading' }
  | { status: 'error' }
  | { status: 'available'; history: ReviewHistoryPage }

export function ReviewHistoryView({ state, onRetry, onPage }: {
  state: ReviewHistoryState; onRetry: () => void; onPage: (page: number) => void
}) {
  const { t, formatDate } = useLocale()
  const history = state.status === 'available' ? state.history : null
  const pages = history ? Math.max(1, Math.ceil(history.total / history.page_size)) : 1
  return <section className="review-form review-history" aria-label={t('reviewHistoryTitle')}>
    <div className="section-heading"><h3>{t('reviewHistoryTitle')}</h3><Icon name="clock" size={18} /></div>
    <p className="field-hint">{t('reviewHistoryLegacyHint')}</p>
    {state.status === 'loading' && <p className="field-hint" role="status">{t('reviewHistoryLoading')}</p>}
    {state.status === 'error' && <div className="error-message" role="alert">{t('reviewHistoryLoadError')}
      <button className="text-button" onClick={onRetry}>{t('tryAgain')}</button></div>}
    {history && (history.entries.length ? <ol className="review-history-list">
      {history.entries.map(entry => <li key={entry.id}>
        <div className="review-history-heading"><strong>{entry.reviewed_by}</strong>
          <span className={`review-status review-${entry.review_status}`}>{t(reviewKeys[entry.review_status])}</span></div>
        <time className="field-hint" dateTime={entry.saved_at}>{formatDate(entry.saved_at, true)}</time>
        {entry.review_note && <p className="review-history-note">{entry.review_note}</p>}
      </li>)}
    </ol> : <p className="field-hint">{t('reviewHistoryEmpty')}</p>)}
    {history && pages > 1 && <div className="pagination">
      <button className="icon-button" aria-label={t('previousPage')} disabled={history.page <= 1}
        onClick={() => onPage(history.page - 1)}><Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} /></button>
      <span>{t('pageOf', { page: history.page, total: pages })}</span>
      <button className="icon-button" aria-label={t('nextPage')} disabled={history.page >= pages}
        onClick={() => onPage(history.page + 1)}><Icon name="chevron" size={16} /></button>
    </div>}
  </section>
}

export function ReviewHistory({ recordId }: { recordId: string }) {
  const [state, setState] = useState<ReviewHistoryState>({ status: 'loading' })
  const [page, setPage] = useState(1)
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    void fetchReviewHistory(recordId, page, controller.signal).then(history => {
      if (!controller.signal.aborted) setState({ status: 'available', history })
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Review history could not be loaded:', cause)
      setState({ status: 'error' })
    })
    return () => controller.abort()
  }, [recordId, page, refresh])
  return <ReviewHistoryView state={state} onRetry={() => {
    setState({ status: 'loading' }); setRefresh(value => value + 1)
  }} onPage={value => { setState({ status: 'loading' }); setPage(value) }} />
}
