export type TimestampDetails = {
  state: 'readable' | 'missing' | 'unreadable' | 'ambiguous'
  reading: string | null
  difference_seconds: number | null
  threshold_seconds: number
  reason: 'missing' | 'unreadable' | 'ambiguous' | 'invalid' | 'capture_missing' | 'boundary' | 'outside' | 'within' | 'comparison_disagreement' | 'readable'
  model_comparison?: 'within' | 'outside' | 'not_assessed'
  source?: 'ocr' | 'vision'
  ocr_engine?: string
  ocr_confidence?: number
  ocr_bbox?: [number, number, number, number]
}

export function parseTimestampDetails(explanation: string): TimestampDetails | null {
  let value: unknown
  try {
    value = JSON.parse(explanation)
  } catch {
    return null
  }
  if (typeof value !== 'object' || value === null ||
      !('state' in value) || !('reading' in value) || !('difference_seconds' in value) ||
      !('threshold_seconds' in value) || !('reason' in value)) return null
  const { state, reading, difference_seconds: difference, threshold_seconds: threshold, reason } = value
  if (state !== 'readable' && state !== 'missing' && state !== 'unreadable' && state !== 'ambiguous') return null
  if (!(reading === null || typeof reading === 'string') ||
      !(difference === null || (typeof difference === 'number' && Number.isSafeInteger(difference))) ||
      typeof threshold !== 'number' || !Number.isSafeInteger(threshold) || threshold < 1 ||
      (reason !== 'missing' && reason !== 'unreadable' && reason !== 'ambiguous' && reason !== 'invalid' &&
       reason !== 'capture_missing' && reason !== 'boundary' && reason !== 'outside' && reason !== 'within' &&
       reason !== 'comparison_disagreement' && reason !== 'readable')) return null
  const modelComparison = 'model_comparison' in value ? value.model_comparison : undefined
  if (modelComparison !== undefined && modelComparison !== 'within' && modelComparison !== 'outside' &&
    modelComparison !== 'not_assessed') return null
  const source = 'source' in value ? value.source : undefined
  if (source !== undefined && source !== 'ocr' && source !== 'vision') return null
  const engine = 'ocr_engine' in value ? value.ocr_engine : undefined
  const confidence = 'ocr_confidence' in value ? value.ocr_confidence : undefined
  const bbox = 'ocr_bbox' in value ? value.ocr_bbox : undefined
  if (source === 'ocr') {
    if (typeof engine !== 'string' || typeof confidence !== 'number' ||
        !Number.isFinite(confidence) || confidence < 0 || confidence > 1 ||
        !Array.isArray(bbox) || bbox.length !== 4 ||
        !bbox.every((item: unknown): item is number => typeof item === 'number' && Number.isSafeInteger(item))) return null
    return {
      state, reading, difference_seconds: difference, threshold_seconds: threshold, reason,
      ...(modelComparison === undefined ? {} : { model_comparison: modelComparison }),
      source, ocr_engine: engine, ocr_confidence: confidence, ocr_bbox: [bbox[0], bbox[1], bbox[2], bbox[3]],
    }
  }
  return {
    state, reading, difference_seconds: difference, threshold_seconds: threshold, reason,
    ...(modelComparison === undefined ? {} : { model_comparison: modelComparison }),
    ...(source === undefined ? {} : { source }),
  }
}
