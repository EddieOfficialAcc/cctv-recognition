import { useEffect, useState } from 'react'
import { fetchOperationalBranches, refreshOperationalBranches, type OperationalBranchesStatus } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'
import { OperationalBranchShops } from './OperationalBranchShops'

export function OperationalBranches() {
  const { t, formatDate } = useLocale()
  const [status, setStatus] = useState<OperationalBranchesStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<'load' | 'refresh' | null>(null)
  const [reload, setReload] = useState(0)
  const [shopsRefresh, setShopsRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchOperationalBranches(controller.signal).then(result => {
      if (!controller.signal.aborted) { setStatus(result); setError(null); setLoading(false) }
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Operational branch status failed to load:', cause)
      setError('load'); setLoading(false)
    })
    return () => controller.abort()
  }, [reload])

  async function refresh() {
    setBusy(true); setError(null)
    try {
      setStatus(await refreshOperationalBranches())
    } catch (cause) {
      console.error('Operational branch refresh failed:', cause)
      setError('refresh')
      try {
        setStatus(await fetchOperationalBranches())
      } catch (statusCause) {
        console.error('Operational branch status failed to reload:', statusCause)
      }
    } finally {
      setBusy(false)
      setShopsRefresh(value => value + 1)
    }
  }

  return <section className="records-panel operational-branches" aria-labelledby="operational-branches-title">
    <div className="panel-heading">
      <div><h2 id="operational-branches-title">{t('branchSyncTitle')}</h2>
        <p>{t('branchSyncSchedule')}</p></div>
      <button className="button secondary" disabled={loading || busy} onClick={() => { void refresh() }}>
        <Icon name="refresh" size={16} />{t(busy ? 'branchSyncRefreshing' : 'branchSyncRefresh')}
      </button>
    </div>
    <div className="operational-branches-body" aria-busy={loading || busy}>
      {loading && <p role="status">{t('branchSyncLoading')}</p>}
      {busy && <p role="status">{t('branchSyncRefreshing')}</p>}
      {status && <dl className="operational-branches-metrics">
        <div><dt>{t('branchSyncStatus')}</dt>
          <dd>{t(status.configured ? 'branchSyncConfigured' : 'branchSyncNotConfigured')}</dd></div>
        <div><dt>{t('branchSyncLastSuccess')}</dt>
          <dd>{status.last_success_at ? <time dateTime={status.last_success_at}>{formatDate(status.last_success_at, true)}</time> : t('branchSyncNever')}</dd></div>
        <div><dt>{t('branchSyncShopCount')}</dt><dd>{status.shop_count}</dd></div>
        {status.last_error && <div><dt>{t('branchSyncLastError')}</dt><dd>{status.last_error}</dd></div>}
      </dl>}
      {error && <div className="error-message" role="alert">
        {t(error === 'load' ? 'branchSyncLoadError' : 'branchSyncRefreshError')}
        {error === 'load' && <button className="text-button" disabled={busy} onClick={() => {
          setLoading(true); setError(null); setReload(value => value + 1)
        }}>{t('tryAgain')}</button>}
      </div>}
      <OperationalBranchShops refreshKey={shopsRefresh} />
    </div>
  </section>
}
