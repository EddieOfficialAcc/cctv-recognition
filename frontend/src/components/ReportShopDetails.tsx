import { useLocale } from '../localization'
import { shopKey, type ShopDetails } from '../reportShops'

export function ReportShopNotice({ error, retry }: { error: Error | null; retry: () => void }) {
  const { t, errorMessage } = useLocale()
  return <>
    <p className="field-hint">{t('reportShopCurrentHint')}</p>
    {error && <p className="error-message" role="alert">{t('reportShopLoadError')} {errorMessage(error)}{' '}
      <button className="text-button" onClick={retry}>{t('tryAgain')}</button></p>}
  </>
}

export function ReportShopCell({ shops, code, region }: {
  shops: Map<string, ShopDetails>; code: string; region: string
}) {
  const details = shops.get(shopKey(code, region))
  return <td>{details?.name || '—'}<span className="cell-subtitle">{details?.company || '—'}</span></td>
}

export function ReportSnapshotLink({ id, itemId }: { id: string; itemId: string }) {
  const { t } = useLocale()
  const url = `/api/snapshot-batches/${encodeURIComponent(id)}/items/${encodeURIComponent(itemId)}/evidence`
  return <a className="text-button" target="_blank" rel="noreferrer" href={url}>{t('snapshotPreview')}</a>
}
