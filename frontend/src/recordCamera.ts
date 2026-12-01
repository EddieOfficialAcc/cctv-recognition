import type { RecognitionRecord } from './api'
import type { MessageKey } from './messages'

export function generatedCamera(record: RecognitionRecord) {
  if (!['vision-llm-daily-v1', 'vision-llm-daily-dual-v1'].includes(record.analyzer_version)) return null
  const match = /^Channel ([1-9]\d*) \[([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\]$/i.exec(record.camera_name)
  if (!match || record.filename !== `channel-${match[1].padStart(3, '0')}.jpeg`) return null
  return { channel: Number(match[1]), identifier: match[2] }
}

export function cameraLabel(record: RecognitionRecord, t: (key: MessageKey, parameters?: Record<string, string | number>) => string) {
  const generated = generatedCamera(record)
  return generated ? t('aiChannelNumber', { number: generated.channel }) : record.camera_name || t('notProvided')
}
