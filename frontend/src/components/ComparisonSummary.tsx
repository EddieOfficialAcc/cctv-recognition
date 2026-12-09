import type { ComparisonBoard } from '../api'
import { comparisonEvidenceUrl } from '../api'
import { useLocale } from '../localization'
import { EvidenceImage } from './EvidenceImage'
import { Icon } from './Icon'

export function ComparisonSummary({ board, failed, onOpenBoard, onOpenBatch, onOpenCapture }: {
  board: ComparisonBoard | null
  failed: boolean
  onOpenBoard: () => void
  onOpenBatch: (batchId?: string) => void
  onOpenCapture: () => void
}) {
  const { t, formatDate } = useLocale()
  const staleDays = board?.batch
    ? Math.floor((Date.parse(board.generated_at) - Date.parse(board.batch.started_at)) / 86400000)
    : 0
  const changed = board?.items.slice(0, 6) ?? []
  return <section className="compare-summary" aria-labelledby="comparison-summary-title">
    <div className="panel-heading">
      <div><p className="eyebrow">{t('comparisonBoard')}</p><h2 id="comparison-summary-title">{t('monitoringLatestResult')}</h2></div>
      {board?.batch && <button className="row-action" onClick={onOpenBoard}>{t('comparisonOpenBoard')}<Icon name="chevron" size={15} /></button>}
    </div>
    {failed ? <div className="error-message" role="alert">{t('comparisonBoardError')}</div> : !board?.batch ?
      <div className="compare-empty"><div><strong>{t('comparisonNoBatch')}</strong><p>{t('comparisonNoBatchHint')}</p></div>
        <button className="button secondary" onClick={onOpenCapture}>{t('comparisonStartCapture')}</button></div> :
      board.batch.status === 'running' ? <div className="empty-state"><span className="spinner" /><p>{t('comparisonRunning', { saved: board.batch.saved, total: board.batch.total })}</p></div> :
      board.counts.analyzing + board.counts.queued > 0 ? <div className="empty-state"><span className="spinner" /><p>{t('comparisonAnalyzing', { completed: board.counts.analyzed, total: board.counts.total })}</p></div> :
      board.counts.analyzed === 0 ? <div className="compare-empty"><div><strong>{t('comparisonNoResults')}</strong></div>
        <button className="button secondary" onClick={() => onOpenBatch(board.batch?.id)}>{t('comparisonOpenBatch')}</button></div> :
      <><div className="compare-strip">
        <span>{t('comparisonFreshness', { time: formatDate(board.batch.started_at, true) })}</span>
        {staleDays >= 7 && <span className="badge flagged">{t('comparisonStale', { days: staleDays })}</span>}
        <strong>{board.counts.flagged}</strong><span>Flagged</span>
        <strong>{board.counts.not_assessed}</strong><span>Not assessed</span>
        <strong>{board.counts.no_baseline}</strong><span>No baseline</span>
      </div>
      {board.counts.analyzed > 0 && board.counts.no_baseline === board.counts.analyzed ?
        <div className="compare-empty"><div><strong>{t('comparisonNoBaseline')}</strong><p>{t('comparisonNoBaselineHint')}</p></div></div> :
        board.counts.flagged === 0 && board.counts.not_assessed === 0 && board.counts.no_baseline === 0 ?
          <div className="empty-state"><strong>{t('comparisonAllNormal')}</strong></div> :
          changed.length === 0 ? <div className="empty-state"><strong>{t('comparisonNoSceneChanges')}</strong></div> :
          <div className="compare-grid">{changed.map(item => <article className="compare-card summary-card" key={item.id} onClick={onOpenBoard}>
            <div className="compare-pair">
              {item.has_previous ? <EvidenceImage src={comparisonEvidenceUrl(item.id)} alt={t('comparisonPreviousCapture')} thumbnail /> :
                <div className="compare-placeholder">{t('comparisonNoBaseline')}</div>}
              <EvidenceImage id={item.id} alt={t('comparisonCurrentCapture')} thumbnail />
            </div>
            <strong>{item.shop_code} / {item.channel}</strong>
          </article>)}</div>}
      </>}
  </section>
}
