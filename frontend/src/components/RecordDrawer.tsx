import { useEffect, useState } from 'react'
import {
  categoryTitleKeys, checkKeys, fetchBurstInfo, fetchVerification, outcomeKeys, regionKeys,
  type RecognitionRecord, type VerificationEvidence,
} from '../api'
import { Dialog } from './Dialog'
import { DailyComparison } from './DailyComparison'
import { EvidenceImage } from './EvidenceImage'
import { Icon } from './Icon'
import { useLocale } from '../localization'
import { parseTimestampDetails, type TimestampDetails } from '../timestamp'
import type { MessageKey } from '../messages'
import { shopKey, type useReportShops } from '../reportShops'
import { cameraLabel, generatedCamera } from '../recordCamera'
import { ReportShopNotice } from './ReportShopDetails'

const checkIcons = { signal: 'camera', timestamp: 'clock', scene: 'image' } as const
const timestampStates: Record<TimestampDetails['state'], MessageKey> = {
  readable: 'timestampStateReadable', missing: 'timestampStateMissing',
  unreadable: 'timestampStateUnreadable', ambiguous: 'timestampStateAmbiguous',
}
const timestampReasons: Record<TimestampDetails['reason'], MessageKey> = {
  missing: 'timestampReasonMissing', unreadable: 'timestampReasonUnreadable',
  ambiguous: 'timestampReasonAmbiguous', invalid: 'timestampReasonInvalid',
  capture_missing: 'timestampReasonCaptureMissing', boundary: 'timestampReasonBoundary',
  outside: 'timestampReasonOutside', within: 'timestampReasonWithin',
  comparison_disagreement: 'timestampReasonComparisonDisagreement', readable: 'timestampReasonReadable',
}
const timestampComparisons = {
  within: 'timestampModelWithin', outside: 'timestampModelOutside', not_assessed: 'timestampModelNotAssessed',
} as const

function TimestampResult({ explanation, capturedAt }: { explanation: string; capturedAt: string | null }) {
  const { t, formatDate } = useLocale()
  const details = parseTimestampDetails(explanation)
  return details ? <>
    <p>{t(details.source && details.reason !== 'readable' ? 'timestampOcrFailed' : timestampReasons[details.reason])}</p>
    <dl className="timestamp-details">
      <div><dt>{t('timestampOverlay')}</dt><dd>{t(details.source && details.reason !== 'readable'
        ? 'timestampOcrFailed' : timestampStates[details.state])}</dd></div>
      <div><dt>{t('timestampReading')}</dt><dd>{details.reading ?? t('notProvided')}</dd></div>
      {details.source && <div><dt>{t('timestampSource')}</dt>
        <dd>{t(details.source === 'ocr' ? 'timestampSourceOcr' : 'timestampSourceVision')}</dd></div>}
      {details.ocr_confidence !== undefined && <div><dt>{t('timestampOcrConfidence')}</dt>
        <dd>{(details.ocr_confidence * 100).toFixed(1)}%</dd></div>}
      <div><dt>{t('timestampReference')}</dt><dd>{formatDate(capturedAt, true)}</dd></div>
      <div><dt>{t('timestampDifference')}</dt><dd>{details.difference_seconds === null
        ? t('notProvided')
        : t('timestampDifferenceValue', { seconds: `${details.difference_seconds >= 0 ? '+' : ''}${details.difference_seconds}` })}</dd></div>
      <div><dt>{t('timestampThreshold')}</dt><dd>{t('timestampSeconds', { seconds: details.threshold_seconds })}</dd></div>
      {details.model_comparison && !(details.source && details.model_comparison === 'not_assessed') && <div><dt>{t('timestampModelComparison')}</dt>
        <dd>{t(timestampComparisons[details.model_comparison])}</dd></div>}
    </dl>
  </> : <p>{t('timestampDetailsUnavailable')}</p>
}

export function VerificationResultsView({ record, evidence }: {
  record: RecognitionRecord; evidence: VerificationEvidence
}) {
  const { t, checkExplanation } = useLocale()
  return <section className="verification-results">
    <h3>{t('verificationTitle')}</h3>
    {evidence.reviews.map(review => <section className="check-card verification-model" key={review.provider}>
      <h4>{t(review.provider === 'primary' ? 'verificationPrimary' : 'verificationSecondary')}: {review.model}</h4>
      {review.error ? <p className="error-message" role="alert">{t('verificationApiError')}</p> :
        review.checks.map(check => <div className="verification-check" key={check.category}>
          <div className="check-card-heading"><strong>{t(categoryTitleKeys[check.category])}</strong>
            <span className={`badge check-${check.status}`}>{t(checkKeys[check.status])}</span></div>
          {check.category === 'timestamp'
            ? <TimestampResult explanation={check.explanation} capturedAt={record.captured_at} />
            : <p>{checkExplanation({ ...record, analyzer_version: 'vision-llm-v2' }, check)}</p>}
        </div>)}
    </section>)}
  </section>
}

function VerificationResults({ record }: { record: RecognitionRecord }) {
  const { t } = useLocale()
  const [evidence, setEvidence] = useState<VerificationEvidence | null>(null)
  const [error, setError] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    void fetchVerification(record.id, controller.signal).then(setEvidence).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Independent model findings could not be loaded:', cause)
      setError(true)
    })
    return () => controller.abort()
  }, [record.id])
  if (error) return <p className="error-message" role="alert">{t('verificationEvidenceError')}</p>
  return evidence ? <VerificationResultsView record={record} evidence={evidence} /> :
    <p role="status">{t('verificationLoading')}</p>
}

export function RecordDrawer({ record, shopDetails, onClose }: {
  record: RecognitionRecord; shopDetails: ReturnType<typeof useReportShops>
  onClose: () => void
}) {
  const { t, formatDate, errorMessage, checkExplanation } = useLocale()
  const [burst, setBurst] = useState<{ frame_count: number; duration_seconds: number } | null>(null)
  const [burstError, setBurstError] = useState<Error | null>(null)
  const [frameIndex, setFrameIndex] = useState(0)
  const isDaily = ['vision-llm-daily-v1', 'vision-llm-daily-dual-v1'].includes(record.analyzer_version)
  const isDual = ['vision-llm-dual-v1', 'vision-llm-daily-dual-v1'].includes(record.analyzer_version)
  const generated = generatedCamera(record)
  const camera = cameraLabel(record, t)
  const shop = shopDetails.shops.get(shopKey(record.shop_code, record.region))?.name || '—'

  useEffect(() => {
    if (!['burst-statistics-v1', 'vision-llm-burst-v1', 'vision-llm-burst-v2'].includes(record.analyzer_version)) return
    const controller = new AbortController()
    fetchBurstInfo(record.id, controller.signal).then(setBurst).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Burst evidence could not be loaded:', cause)
      setBurstError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [record.id, record.analyzer_version])

  return <Dialog title={camera} subtitle={`${shop} / ${record.shop_code || t('notProvided')} / ${t(regionKeys[record.region])}`}
    drawer onClose={onClose}>
    <div className="dialog-body drawer-body">
      <div className="record-heading">
        <span className={`badge ${record.outcome}`}>{t(outcomeKeys[record.outcome])}</span>
      </div>
      <p id="dialog-description" className="muted">{t(isDaily ? 'dailyReviewDescription' : 'reviewDescription')}</p>
      <ReportShopNotice error={shopDetails.error} retry={shopDetails.retry} />
      {isDaily && <div className="section-heading"><h3>{t('currentCaptureTitle')}</h3></div>}
      <EvidenceImage id={record.id} frameIndex={frameIndex} zoomable
        alt={t(isDaily ? 'currentCaptureAlt' : 'evidenceAlt', { camera })} />
      <div className="evidence-caption"><span title={record.filename}>{record.filename}</span><span>{record.width} × {record.height}</span></div>
      {burst && <div>
        <p className="field-hint">{t('burstReviewHint', { count: burst.frame_count, seconds: burst.duration_seconds })}</p>
        <label>{t('burstFrame')}
          <select value={frameIndex} onChange={event => setFrameIndex(Number(event.target.value))}>
            {Array.from({ length: burst.frame_count }, (_, index) =>
              <option key={index} value={index}>{t('burstFrameNumber', { number: index + 1 })}</option>)}
          </select>
        </label>
      </div>}
      {burstError && <div className="error-message" role="alert">{errorMessage(burstError)}</div>}
      <dl className="metadata-grid">
        <div><dt>{t('uploadedTime')}</dt><dd>{formatDate(record.uploaded_at)}</dd></div>
        <div><dt>{t('capturedTime')}</dt><dd>{formatDate(record.captured_at)}</dd></div>
      </dl>
      {isDaily && <DailyComparison key={record.id} recordId={record.id} />}
      <div className="section-heading"><h3>{t('recognitionResults')}</h3><span className="muted small">{t('coreChecks')}</span></div>
      <div className="check-list">{record.checks.map(check => {
        const isTimestampV2 = check.category === 'timestamp' &&
          (['vision-llm-v2', 'vision-llm-burst-v2', 'vision-llm-daily-v1'].includes(record.analyzer_version) ||
            !!parseTimestampDetails(check.explanation)?.source)
        return <section className="check-card" key={check.category}>
          <div className="check-card-heading"><Icon name={checkIcons[check.category]} size={18} />
            <h4>{t(categoryTitleKeys[check.category])}</h4>
            <span className={`badge check-${check.status}`}>{t(checkKeys[check.status])}</span>
          </div>
          {isTimestampV2 ? <TimestampResult explanation={check.explanation} capturedAt={record.captured_at} /> :
            <p>{checkExplanation(record, check)}</p>}
        </section>
      })}</div>
      {isDual && <VerificationResults key={record.id} record={record} />}
      <p className="analyzer-label">{t('analyzerDisclaimer', { version: record.analyzer_version })}</p>
      {generated && <details className="record-id"><summary>{t('technicalCameraIdentifier')}</summary><span>{generated.identifier}</span></details>}
      <div className="record-id">{t('recordId')} <span>{record.id}</span></div>
    </div>
  </Dialog>
}
