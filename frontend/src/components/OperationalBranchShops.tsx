import { useEffect, useState } from 'react'
import { fetchOperationalShops, type OperationalShopPage, type OperationalShopStatus } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

export function OperationalBranchShops({ refreshKey }: { refreshKey: number }) {
  const { t } = useLocale()
  const [expanded, setExpanded] = useState(false)
  const [status, setStatus] = useState<OperationalShopStatus>('active')
  const [search, setSearch] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [retry, setRetry] = useState(0)
  const [result, setResult] = useState<{
    key: string
    data: OperationalShopPage
    counts: Record<OperationalShopStatus, number>
  } | null>(null)
  const [errorKey, setErrorKey] = useState<string | null>(null)
  const requestKey = JSON.stringify([status, page, query, refreshKey, retry])
  const error = errorKey === requestKey
  const loading = result?.key !== requestKey && !error

  useEffect(() => {
    if (!expanded) return
    const controller = new AbortController()
    const otherStatus = status === 'active' ? 'closed' : 'active'
    // The other tab only needs its filtered count, not a second full page.
    void Promise.all([
      fetchOperationalShops(status, page, query, controller.signal),
      fetchOperationalShops(otherStatus, 1, query, controller.signal, 1),
    ]).then(([data, other]) => {
      if (controller.signal.aborted) return
      const lastPage = Math.max(1, Math.ceil(data.total / data.page_size))
      if (page > lastPage) { setPage(lastPage); return }
      setResult({
        key: requestKey,
        data,
        counts: status === 'active' ? { active: data.total, closed: other.total } : { active: other.total, closed: data.total },
      })
    }).catch(() => {
      if (controller.signal.aborted) return
      setErrorKey(requestKey)
    })
    return () => controller.abort()
  }, [expanded, status, page, query, refreshKey, retry, requestKey])

  function invalidate() {
    setResult(null)
    setErrorKey(null)
  }

  const pages = result ? Math.max(1, Math.ceil(result.data.total / result.data.page_size)) : 1
  return <div className="branch-shops">
    <button className="button secondary" aria-expanded={expanded} aria-controls="branch-shops-content"
      onClick={() => { invalidate(); setExpanded(value => !value) }}>
      <Icon name="chevron" size={14} style={{ transform: expanded ? 'rotate(90deg)' : undefined }} />
      {t('branchShopsTitle')}
    </button>
    {expanded && <div id="branch-shops-content" className="branch-shops-content">
      <div className="branch-shops-toolbar">
        <div className="branch-shops-tabs" role="group" aria-label={t('branchShopsStatus')}>
          {(['active', 'closed'] as const).map(tab => <button key={tab} className="button secondary"
            aria-pressed={status === tab} onClick={() => {
              if (status === tab) return
              invalidate(); setStatus(tab); setPage(1)
            }}>
            {t(tab === 'active' ? 'branchShopsActive' : 'branchShopsClosed')}
            {result && !loading && !error ? ` (${result.counts[tab]})` : ''}
          </button>)}
        </div>
        <form className="branch-shops-search" onSubmit={event => {
          event.preventDefault()
          const next = search.trim()
          if (query === next) return
          invalidate(); setQuery(next); setPage(1)
        }}>
          <label className="sr-only" htmlFor="branch-shops-search">{t('branchShopsSearch')}</label>
          <input id="branch-shops-search" type="search" maxLength={100} value={search} placeholder={t('branchShopsSearch')}
            onChange={event => setSearch(event.target.value)} />
          <button className="button secondary" type="submit">{t('branchShopsSearchButton')}</button>
        </form>
      </div>
      <p className="branch-shops-hint">{t('branchShopsCountHint')}</p>
      <p className="branch-shops-hint">{t('branchShopsSyncHint')}</p>
      <div aria-busy={loading}>
        {loading ? <p role="status">{t('branchShopsLoading')}</p> : error ?
          <div className="error-message" role="alert">{t('branchShopsLoadError')}
            <button className="text-button" onClick={() => { invalidate(); setRetry(value => value + 1) }}>{t('tryAgain')}</button>
          </div> : result?.data.items.length ?
            <div className="table-container"><table>
              <caption className="sr-only">{t(status === 'active' ? 'branchShopsActive' : 'branchShopsClosed')}</caption>
              <thead><tr><th scope="col">{t('shopCode')}</th><th scope="col">{t('configurationShopName')}</th></tr></thead>
              <tbody>{result.data.items.map(shop => <tr key={shop.code}>
                <td>{shop.code}</td><td>{shop.name.trim() || shop.code}</td>
              </tr>)}</tbody>
            </table></div> : <p>{t('branchShopsEmpty')}</p>}
      </div>
      {result && !loading && !error && <footer className="table-footer">
        <span>{t('recordCount', { count: result.data.total })}</span>
        <div className="pagination">
          <button className="icon-button" aria-label={t('previousPage')} disabled={page === 1}
            onClick={() => { invalidate(); setPage(value => value - 1) }}>
            <Icon name="chevron" size={16} style={{ transform: 'rotate(180deg)' }} />
          </button>
          <span>{t('pageOf', { page, total: pages })}</span>
          <button className="icon-button" aria-label={t('nextPage')} disabled={page >= pages}
            onClick={() => { invalidate(); setPage(value => value + 1) }}><Icon name="chevron" size={16} /></button>
        </div>
      </footer>}
    </div>}
  </div>
}
