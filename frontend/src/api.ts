import type { MessageKey } from './messages'

export type CheckStatus = 'pass' | 'flagged' | 'not_assessed'
export type Outcome = 'flagged' | 'needs_review'
export type Region = 'Hong Kong' | 'Macau'

export type ErrorCode = 'storageCapacityError' | 'storageStatusError' | 'usersForbidden' | 'usersSelfChange' | 'visionConflict' | 'rulesConflictError' | 'rulesValidationError' | 'rulesStorageError' | 'scheduleConflictError' | 'scheduleValidationError' | 'aiConfigurationError' | 'aiStorageError' | 'batchStorageError' | 'batchExclusionAmbiguous' | 'batchAlreadyRunning' | 'batchNoRecorders' | 'batchNoCaptureChannels' | 'batchStopConflict' | 'snapshotConfigurationError' | 'requestError' | 'storageError' | 'analysisError' | 'validationError' | 'notFoundError' |
  'responseError' | 'fileTypeError' | 'fileSizeError' | 'imageCorruptError' | 'resolutionError' | 'animatedError' | 'deleteCaptureActive' | 'snapshotSourceMismatch' |
  'channelStorageError' | 'channelScanConflictError' | 'channelScanNoChannelsError' | 'ticketStatusSaveError'

export class ApiError extends Error {
  readonly code: ErrorCode

  constructor(code: ErrorCode, message: string) {
    super(message)
    this.name = 'ApiError'
    this.code = code
  }
}

export interface RecognitionCheck {
  category: 'signal' | 'timestamp' | 'scene'
  status: CheckStatus
  explanation: string
}

export interface ModelReview {
  provider: 'primary' | 'secondary'
  model: string
  checks: RecognitionCheck[]
  error: 'unavailable' | null
}

export interface VerificationEvidence {
  policy: 'intersection-v1'
  reviews: ModelReview[]
}

export interface RecognitionRecord {
  id: string
  shop_code: string
  camera_name: string
  region: Region
  filename: string
  uploaded_at: string
  captured_at: string | null
  width: number
  height: number
  outcome: Outcome
  analyzer_version: string
  checks: RecognitionCheck[]
  batch_id?: string | null
  schedule_name?: string | null
}

export interface Comparison {
  captured_at: string
}

export interface RecognitionPage {
  records: RecognitionRecord[]
  total: number
  page: number
  page_size: number
  summary: { total: number; flagged: number; needs_review: number }
}

export interface StorageCapacity {
  total_bytes: number
  free_bytes: number
  reserve_bytes: number
  warning_bytes: number
  status: 'healthy' | 'warning' | 'critical'
}

export interface StorageStatus extends StorageCapacity {
  archive_bytes: number
  batch_bytes: number
  manual_bytes: number
  other_bytes: number
  file_count: number
  snapshot_count: number
}

export interface StorageSample extends StorageStatus {
  sampled_at: string
}

export interface StorageHistory {
  samples: StorageSample[]
}

export interface CleanupBatch extends InspectionRun {
  id: string
  size_bytes: number
}

export interface CleanupBatchPage {
  items: CleanupBatch[]
  total: number
  page: number
  page_size: number
}

export interface CameraConfiguration {
  shop_code: string | null
  shop_name: string | null
  company: string | null
  region: string | null
  brand: string | null
  internal_ip: string | null
  port: number | null
  cam_qty: number | null
  credentials_complete: boolean
}

export interface CameraConfigurationPage {
  rows: CameraConfiguration[]
  total: number
  page: number
  page_size: number
}

export interface OperationalBranchesStatus {
  configured: boolean
  last_success_at: string | null
  shop_count: number
  last_error: string | null
}

export type OperationalShopStatus = 'active' | 'closed'

export interface OperationalShopPage {
  items: { code: string; name: string }[]
  total: number
  page: number
  page_size: number
}

export interface BrandProgress {
  brand: Exclude<CameraBrandFilter, ''> | 'UNKNOWN'
  total: number
  completed: number
  failed: number
  skipped: number
  interrupted: number
  stopped: number
  saved: number
}

export interface InspectionRun {
  id?: string
  error?: string
  analysis_error?: string
  schedule_name?: string
  run_date: string
  status: string
  started_at: string | null
  finished_at: string | null
  total: number
  completed: number
  failed: number
  skipped: number
  interrupted: number
  saved: number
  stopped?: number
  capture_brands?: Array<Exclude<CameraBrandFilter, ''>>
  stop_requested?: Array<Exclude<CameraBrandFilter, ''>>
  brand_progress?: BrandProgress[]
  channel_audit_max?: number | null
}

export interface InspectionItem {
  id: string
  recorder_index?: number
  shop_code: string
  channel: number
  camera_name: string
  region: string
  status: string
  capture_status?: CaptureStatus
  capture_issue?: CaptureIssue
  capture_source?: 'snapshot_api' | 'rtsp' | null
  capture_stream?: 'main' | 'sub' | null
  coverage_method: string
  message: string
  captured_at: string | null
  has_evidence: boolean
  has_record: boolean
  excluded?: boolean
  can_exclude?: boolean
}

export interface InspectionItemPage {
  items: InspectionItem[]
  total: number
  page: number
  page_size: number
}

export interface SnapshotBatchReport {
  id: string
  status: string
  started_at: string
  finished_at: string | null
  error?: string
  analysis_error?: string
  items: InspectionItem[]
}

export interface BatchLibraryPage {
  items: InspectionRun[]
  total: number
  page: number
  page_size: number
  schedules: string[]
}

export interface SnapshotGalleryPage extends InspectionItemPage {
  jobs: Array<Pick<AnalysisItem, 'id' | 'status' | 'record' | 'message' | 'retry_at'>>
  summary: AnalysisSummary
  saved: number
  shops: number
  unsaved: number
}

export interface ComparisonBoardCounts {
  total: number
  analyzed: number
  flagged: number
  changed: number
  not_assessed: number
  no_baseline: number
  analyzing: number
  queued: number
  analysis_failed: number
  stopped: number
}

export interface ComparisonBoardBatch {
  id: string
  started_at: string
  finished_at: string | null
  status: 'running' | 'completed' | 'interrupted' | 'stopped'
  schedule_name: string
  total: number
  saved: number
  failed: number
}

export interface ComparisonBoardItem {
  id: string
  shop_code: string
  region: Region
  channel: number
  camera_name: string
  captured_at: string | null
  previous_captured_at: string | null
  has_previous: boolean
  signal: CheckStatus
  scene: CheckStatus
  timestamp: CheckStatus
  outcome: Outcome
  ticket_created: boolean
  analyzer_version: string
  checks: RecognitionCheck[]
}

export type SupportTicketName = 'CCTV無訊號' | 'CCTV畫面閃爍' | 'CCTV畫面黑屏'
export type SupportDepartment = 'PRJ' | 'ITD' | 'LPD'

export function createSupportTicket(id: string, ticket: {
  name: SupportTicketName; description: string; department: SupportDepartment; related_departments: SupportDepartment[]
}) {
  return request(`/api/support-tickets/${encodeURIComponent(id)}`,
    (value): value is { created: true } => isObject(value) && value.created === true,
    { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify(ticket) })
}

export interface ComparisonBoard {
  batch: ComparisonBoardBatch | null
  counts: ComparisonBoardCounts
  items: ComparisonBoardItem[]
  total: number
  page: number
  page_size: number
  generated_at: string
}

export function isComparisonBoard(value: unknown): value is ComparisonBoard {
  if (!isObject(value) || !isObject(value.counts) || !Array.isArray(value.items)) return false
  const counts = value.counts
  const countKeys = ['total', 'analyzed', 'flagged', 'changed', 'not_assessed', 'no_baseline', 'analyzing', 'queued', 'analysis_failed', 'stopped']
  if (!countKeys.every(key => typeof counts[key] === 'number')) return false
  if (!['total', 'page', 'page_size'].every(key => typeof value[key] === 'number') || !isDate(value.generated_at)) return false
  if (value.batch !== null) {
    const batch = value.batch
    if (!isObject(batch) || typeof batch.id !== 'string' ||
      !isDate(batch.started_at) || (batch.finished_at !== null && !isDate(batch.finished_at)) ||
      !['running', 'completed', 'interrupted', 'stopped'].includes(String(batch.status)) ||
      typeof batch.schedule_name !== 'string' ||
      ['total', 'saved', 'failed'].some(key => typeof batch[key] !== 'number')) return false
  }
  return value.items.every(item => isObject(item) &&
    ['id', 'shop_code', 'camera_name', 'analyzer_version'].every(key => typeof item[key] === 'string') &&
    isChecks(item.checks) &&
    (item.region === 'Hong Kong' || item.region === 'Macau') &&
    typeof item.channel === 'number' && typeof item.has_previous === 'boolean' && typeof item.ticket_created === 'boolean' &&
    (item.captured_at === null || isDate(item.captured_at)) &&
    (item.previous_captured_at === null || isDate(item.previous_captured_at)) &&
    ['pass', 'flagged', 'not_assessed'].includes(String(item.signal)) &&
    ['pass', 'flagged', 'not_assessed'].includes(String(item.scene)) &&
    ['pass', 'flagged', 'not_assessed'].includes(String(item.timestamp)) &&
    (item.outcome === 'flagged' || item.outcome === 'needs_review'))
}

export function fetchComparisonBoard(params: URLSearchParams, signal: AbortSignal) {
  return request(`/api/comparison-board?${params}`, isComparisonBoard,
    { signal, cache: 'no-store' })
}

export const inspectionStatusKeys: Record<string, MessageKey> = {
  running: 'runRunning', completed: 'runCompleted', interrupted: 'runInterrupted', missed: 'runMissed',
  pending: 'runPending', captured: 'runCaptured', failed: 'runFailed', skipped: 'runSkipped',
  capturing: 'runCapturing', stopped: 'runStopped',
}

export const captureStatusKeys = {
  saved: 'captureOutcomeSaved', unavailable: 'captureOutcomeUnavailable', not_attempted: 'captureOutcomeNotAttempted',
  pending: 'runPending', capturing: 'runCapturing', stopped: 'runStopped', interrupted: 'runInterrupted',
  unknown: 'runUnknown',
} as const satisfies Record<string, MessageKey>

export type CaptureStatus = keyof typeof captureStatusKeys

export const captureIssueKeys = {
  none: 'captureIssueNone', network: 'captureIssueNetwork', authentication: 'captureIssueAuthentication',
  authentication_blocked: 'captureIssueAuthenticationBlocked', endpoint: 'captureIssueEndpoint',
  request: 'captureIssueRequest', invalid_image: 'captureIssueInvalidImage', storage: 'captureIssueStorage',
  configuration: 'captureIssueConfiguration', excluded: 'captureIssueExcluded',
  branch_ineligible: 'captureIssueBranchIneligible',
  rtsp: 'captureIssueRtsp', unknown: 'captureIssueUnknown',
} as const satisfies Record<string, MessageKey>

export type CaptureIssue = keyof typeof captureIssueKeys

export function isCaptureIssue(value: unknown): value is CaptureIssue {
  return typeof value === 'string' && Object.hasOwn(captureIssueKeys, value)
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

function isChecks(value: unknown): value is RecognitionCheck[] {
  return Array.isArray(value) && value.length === 3 &&
    ['signal', 'timestamp', 'scene'].every(category => value.filter(check =>
      isObject(check) && check.category === category &&
      typeof check.status === 'string' &&
      ['pass', 'flagged', 'not_assessed'].includes(String(check.status)) &&
      typeof check.explanation === 'string',
    ).length === 1)
}

function isRecord(value: unknown): value is RecognitionRecord {
  return isObject(value) &&
    ['id', 'shop_code', 'camera_name', 'filename', 'uploaded_at', 'analyzer_version']
      .every(key => typeof value[key] === 'string') &&
    (value.region === 'Hong Kong' || value.region === 'Macau') &&
    (value.outcome === 'flagged' || value.outcome === 'needs_review') &&
    (value.captured_at === null || typeof value.captured_at === 'string') &&
    (value.batch_id === undefined || value.batch_id === null || typeof value.batch_id === 'string') &&
    (value.schedule_name === undefined || value.schedule_name === null || typeof value.schedule_name === 'string') &&
    typeof value.width === 'number' && typeof value.height === 'number' &&
    isChecks(value.checks)
}

function isPage(value: unknown): value is RecognitionPage {
  return isObject(value) && Array.isArray(value.records) && value.records.every(isRecord) &&
    ['total', 'page', 'page_size'].every(key => typeof value[key] === 'number') &&
    isObject(value.summary) && ['total', 'flagged', 'needs_review']
      .every(key => isObject(value.summary) && typeof value.summary[key] === 'number')
}

function isCameraConfigurationPage(value: unknown): value is CameraConfigurationPage {
  return isObject(value) && ['total', 'page', 'page_size'].every(key => typeof value[key] === 'number') &&
    Array.isArray(value.rows) && value.rows.every(row =>
      isObject(row) && ['shop_code', 'shop_name', 'company', 'region', 'brand', 'internal_ip']
        .every(key => row[key] === null || typeof row[key] === 'string') &&
      ['port', 'cam_qty'].every(key => row[key] === null || typeof row[key] === 'number') &&
      typeof row.credentials_complete === 'boolean',
    )
}

function isOperationalBranchesStatus(value: unknown): value is OperationalBranchesStatus {
  return isObject(value) && typeof value.configured === 'boolean' &&
    (value.last_success_at === null || isDate(value.last_success_at)) &&
    typeof value.shop_count === 'number' && Number.isSafeInteger(value.shop_count) && value.shop_count >= 0 &&
    (value.last_error === null || typeof value.last_error === 'string')
}

function isOperationalShopPage(value: unknown): value is OperationalShopPage {
  return isObject(value) &&
    typeof value.total === 'number' && Number.isSafeInteger(value.total) && value.total >= 0 &&
    typeof value.page === 'number' && Number.isSafeInteger(value.page) && value.page >= 1 &&
    typeof value.page_size === 'number' && Number.isSafeInteger(value.page_size) &&
    value.page_size >= 1 && value.page_size <= 100 &&
    Array.isArray(value.items) && value.items.length <= value.page_size && value.items.length <= value.total &&
    value.items.every(item => isObject(item) && typeof item.code === 'string' && typeof item.name === 'string')
}

function isInspectionRun(value: unknown): value is InspectionRun {
  return isObject(value) && typeof value.run_date === 'string' && typeof value.status === 'string' &&
    (value.error === undefined || typeof value.error === 'string') &&
    (value.schedule_name === undefined || typeof value.schedule_name === 'string') &&
    ['started_at', 'finished_at'].every(key => value[key] === null || typeof value[key] === 'string') &&
    ['total', 'completed', 'failed', 'skipped', 'interrupted', 'saved'].every(key => typeof value[key] === 'number')
}

function isSnapshotBatch(value: unknown): value is InspectionRun & { id: string } {
  return isInspectionRun(value) && typeof value.id === 'string' &&
    (value.stopped === undefined || typeof value.stopped === 'number') &&
    (value.channel_audit_max === undefined || value.channel_audit_max === null ||
      (typeof value.channel_audit_max === 'number' && Number.isInteger(value.channel_audit_max) &&
        value.channel_audit_max >= 1 && value.channel_audit_max <= 256)) &&
    (value.brand_progress === undefined || (Array.isArray(value.brand_progress) && value.brand_progress.every(group =>
      isObject(group) && ['DAHAU', 'HIKVISION', 'UNKNOWN'].includes(String(group.brand)) &&
      ['total', 'completed', 'failed', 'skipped', 'interrupted', 'stopped', 'saved']
        .every(key => typeof group[key] === 'number')))) &&
    ['capture_brands', 'stop_requested'].every(key => {
      const brands = value[key as 'capture_brands' | 'stop_requested']
      return brands === undefined || (Array.isArray(brands) && brands.every(brand => brand === 'DAHAU' || brand === 'HIKVISION'))
    })
}

function isInspectionItem(value: unknown): value is InspectionItem {
  return isObject(value) && ['id', 'shop_code', 'camera_name', 'region', 'status', 'coverage_method', 'message']
    .every(key => typeof value[key] === 'string') &&
    typeof value.channel === 'number' && (value.recorder_index === undefined ||
      (typeof value.recorder_index === 'number' && Number.isInteger(value.recorder_index) && value.recorder_index > 0)) &&
    (value.captured_at === null || typeof value.captured_at === 'string') &&
    typeof value.has_evidence === 'boolean' && typeof value.has_record === 'boolean' &&
    (value.capture_status === undefined || (typeof value.capture_status === 'string' &&
      Object.hasOwn(captureStatusKeys, value.capture_status))) &&
    (value.capture_issue === undefined || isCaptureIssue(value.capture_issue)) &&
    (value.capture_source === undefined || value.capture_source === null ||
      value.capture_source === 'snapshot_api' || value.capture_source === 'rtsp') &&
    (value.capture_stream === undefined || value.capture_stream === null ||
      value.capture_stream === 'main' || value.capture_stream === 'sub') &&
    ['excluded', 'can_exclude'].every(key => value[key] === undefined || typeof value[key] === 'boolean')
}

function isInspectionItemPage(value: unknown): value is InspectionItemPage {
  return isObject(value) && ['total', 'page', 'page_size'].every(key => typeof value[key] === 'number') &&
    Array.isArray(value.items) && value.items.every(isInspectionItem)
}

function isSnapshotBatchReport(value: unknown): value is SnapshotBatchReport {
  return isObject(value) && ['id', 'status', 'started_at'].every(key => typeof value[key] === 'string') &&
    (value.finished_at === null || typeof value.finished_at === 'string') &&
    (value.error === undefined || typeof value.error === 'string') &&
    Array.isArray(value.items) && value.items.every(isInspectionItem)
}

async function request<T>(
  url: string, validate: (value: unknown) => value is T, options?: RequestInit,
): Promise<T> {
  const response = await fetch(url, options)
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event('cctv-session-expired'))
    let message = `Request failed (HTTP ${response.status}). Please try again.`
    if (response.headers.get('content-type')?.includes('application/json')) {
      const body: unknown = await response.json()
      if (isObject(body) && typeof body.detail === 'string') message = body.detail
      else if (response.status === 422) message = 'Check the screenshot and required fields, then try again.'
    }
    let code: ErrorCode = response.status === 503 ? 'storageError' :
      response.status === 502 ? 'analysisError' :
      response.status === 404 ? 'notFoundError' :
      response.status === 413 ? 'fileSizeError' :
      response.status === 422 ? 'validationError' : 'requestError'
    if (message === 'Manual snapshot capture is not configured.') code = 'snapshotConfigurationError'
    if (message === 'Snapshot capture stopped: storage is below the free-space reserve.') code = 'storageCapacityError'
    if (url.startsWith('/api/storage') && response.status === 503) code = 'storageStatusError'
    if (url.startsWith('/api/users')) {
      if (response.status === 403) code = 'usersForbidden'
      if (response.status === 409) code = 'usersSelfChange'
    }
    if (message === 'Vision analysis is not configured.') code = 'aiConfigurationError'
    if (message === 'Support ticket was created, but its status could not be saved. Do not retry submission.') code = 'ticketStatusSaveError'
    if (message === 'AI review storage or configuration unavailable.') code = 'aiStorageError'
    if (message === 'Snapshot batch storage unavailable.') code = 'batchStorageError'
    if (message === 'A manual snapshot batch is already running.') code = 'batchAlreadyRunning'
    if (url.startsWith('/api/camera-channels')) {
      if (response.status === 503) code = 'channelStorageError'
      if (message === 'A channel scan is already running.') code = 'channelScanConflictError'
      if (message === 'No existing channels are configured for scanning.') code = 'channelScanNoChannelsError'
    }
    if (message === 'Stop or finish the active capture before deleting all records.') code = 'deleteCaptureActive'
    if (message === 'No DAHAU recorders are configured for batch capture.') code = 'batchNoRecorders'
    if (message === 'No supported recorders are configured for batch capture.') code = 'batchNoRecorders'
    if (message === 'No recorders match the selected brand for batch capture.') code = 'batchNoRecorders'
    if (message === 'No eligible channels are available for limited capture.') code = 'batchNoCaptureChannels'
    if (message === 'This brand has no capture in progress.') code = 'batchStopConflict'
    if (message === 'A unique current recorder configuration is required to exclude this channel.') code = 'batchExclusionAmbiguous'
    if (url.startsWith('/api/review-schedules')) {
      if (response.status === 409) code = 'scheduleConflictError'
      if (response.status === 422) code = 'scheduleValidationError'
    }
    if (url === '/api/checking-rules') {
      if (response.status === 409) code = 'rulesConflictError'
      if (response.status === 422) code = 'rulesValidationError'
      if (response.status === 503) code = 'rulesStorageError'
    }
    if (url === '/api/vision-config' && response.status === 409) code = 'visionConflict'
    if (response.status === 422) {
      if (message.includes('supported') && code === 'validationError') code = 'fileTypeError'
      else if (message.includes('10 MB')) code = 'fileSizeError'
      else if (message.includes('corrupt')) code = 'imageCorruptError'
      else if (message.includes('20 megapixels')) code = 'resolutionError'
      else if (message.includes('animated')) code = 'animatedError'
    }
    throw new ApiError(code, message)
  }
  const body: unknown = await response.json()
  if (!validate(body)) throw new ApiError('responseError', 'The server returned an unexpected recognition response.')
  return body
}

export function fetchRecords(params: URLSearchParams, signal: AbortSignal) {
  return request(`/api/recognitions?${params}`, isPage, { signal })
}

function isStorageCapacity(value: unknown): value is StorageCapacity {
  return isObject(value) && ['total_bytes', 'free_bytes', 'reserve_bytes', 'warning_bytes'].every(key =>
      typeof value[key] === 'number' && Number.isSafeInteger(value[key]) && value[key] >= 0) &&
    (value.status === 'healthy' || value.status === 'warning' || value.status === 'critical')
}

export function fetchStorageCapacity(signal: AbortSignal) {
  return request('/api/storage/capacity', isStorageCapacity, { signal })
}

function isStorageStatus(value: unknown): value is StorageStatus {
  return isStorageCapacity(value) && isObject(value) &&
    ['archive_bytes', 'batch_bytes', 'manual_bytes', 'other_bytes', 'file_count', 'snapshot_count'].every(key =>
      typeof value[key] === 'number' && Number.isSafeInteger(value[key]) && value[key] >= 0)
}

export async function fetchStorageStatus(signal: AbortSignal, refresh = false) {
  const timeout = AbortSignal.timeout(60_000)
  try {
    return await request(refresh ? '/api/storage?refresh=true' : '/api/storage', isStorageStatus, {
      signal: AbortSignal.any([signal, timeout]), cache: 'no-store',
    })
  } catch (cause) {
    if (timeout.aborted && !signal.aborted) {
      throw new ApiError('storageStatusError', 'Storage status timed out. Check backend logs and archive access.')
    }
    throw cause
  }
}

export function fetchStorageHistory(signal: AbortSignal, hours = 24) {
  return request(`/api/storage/history?hours=${hours}`,
    (value): value is StorageHistory => isObject(value) && Array.isArray(value.samples) && value.samples.length <= 241 &&
      value.samples.every((sample, index, samples) => isStorageStatus(sample) && isObject(sample) && isDate(sample.sampled_at) &&
        (index === 0 || Date.parse(sample.sampled_at) > Date.parse(samples[index - 1].sampled_at))),
    { signal, cache: 'no-store' })
}

export function fetchCleanupBatches(page: number, signal: AbortSignal) {
  return request(`/api/storage/batches?page=${page}&page_size=20`,
    (value): value is CleanupBatchPage => isObject(value) &&
      ['total', 'page', 'page_size'].every(key => typeof value[key] === 'number' && Number.isInteger(value[key])) &&
      typeof value.total === 'number' && value.total >= 0 &&
      typeof value.page === 'number' && value.page >= 1 && typeof value.page_size === 'number' && value.page_size >= 1 &&
      Array.isArray(value.items) && value.items.every(item => isSnapshotBatch(item) &&
        isObject(item) && typeof item.size_bytes === 'number' && Number.isSafeInteger(item.size_bytes) && item.size_bytes >= 0),
    { signal, cache: 'no-store' })
}

export function deleteCleanupBatch(id: string) {
  return request(`/api/storage/batches/${encodeURIComponent(id)}`,
    (value): value is { deleted: number } => isObject(value) &&
      typeof value.deleted === 'number' && Number.isInteger(value.deleted) && value.deleted >= 0,
    { method: 'DELETE', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
}

export function deleteRecords(id?: string) {
  return request(`/api/recognitions${id ? `/${encodeURIComponent(id)}` : ''}`,
    (value): value is { deleted: number } => isObject(value) &&
      typeof value.deleted === 'number' && Number.isInteger(value.deleted) && value.deleted >= 0,
    { method: 'DELETE', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
}

export const timestampPositions = ['upper-right', 'upper-left', 'lower-right', 'lower-left'] as const
export type TimestampPosition = typeof timestampPositions[number]
export interface RuleValues {
  signal_instructions: string
  scene_instructions: string
  timestamp_position: TimestampPosition
  timestamp_drift_seconds: number
}
export interface CheckingRules extends RuleValues {
  revision: number
  updated_at: string | null
}
export interface RulesPage {
  rules: CheckingRules
  defaults: RuleValues
}

function isRuleValues(value: unknown): value is RuleValues {
  return isObject(value) &&
    ['signal_instructions', 'scene_instructions'].every(key =>
      typeof value[key] === 'string' && value[key].trim().length > 0 && value[key].length <= 1500) &&
    timestampPositions.some(position => position === value.timestamp_position) &&
    typeof value.timestamp_drift_seconds === 'number' && Number.isInteger(value.timestamp_drift_seconds) &&
    value.timestamp_drift_seconds >= 1 && value.timestamp_drift_seconds <= 86400
}

function isRulesPage(value: unknown): value is RulesPage {
  return isObject(value) && isRuleValues(value.defaults) && isObject(value.rules) && isRuleValues(value.rules) &&
    'revision' in value.rules && typeof value.rules.revision === 'number' &&
    Number.isInteger(value.rules.revision) && value.rules.revision >= 0 &&
    'updated_at' in value.rules && (value.rules.updated_at === null ||
      typeof value.rules.updated_at === 'string' && Number.isFinite(Date.parse(value.rules.updated_at)))
}

export function fetchCheckingRules(signal: AbortSignal) {
  return request('/api/checking-rules', isRulesPage, { signal, cache: 'no-store' })
}

export function saveCheckingRules(values: RuleValues, revision: number) {
  return request('/api/checking-rules', isRulesPage, {
    method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({ ...values, revision }),
  })
}

export interface VisionConfig {
  endpoint: string
  deployment: string
  configured: boolean
  revision: number
  dual_verification: boolean
  secondary: VisionConnection | null
}

export interface VisionConnection {
  endpoint: string
  deployment: string
  configured: boolean
}

function isVisionConnection(value: unknown): value is VisionConnection {
  return isObject(value) && typeof value.endpoint === 'string' && typeof value.deployment === 'string' &&
    typeof value.configured === 'boolean'
}

function isVisionConfig(value: unknown): value is VisionConfig {
  return isVisionConnection(value) && isObject(value) &&
    typeof value.dual_verification === 'boolean' && (value.secondary === null || isVisionConnection(value.secondary)) &&
    Number.isInteger(value.revision) && Number(value.revision) >= 0
}

export function fetchVisionConfig(signal: AbortSignal) {
  return request('/api/vision-config', isVisionConfig, { signal, cache: 'no-store' })
}

export interface EmailAlerts {
  recipients: string[]
  mandatory: string
  configured: boolean
  pending: number
  failed: number
}

export function fetchEmailAlerts(signal?: AbortSignal) {
  return request('/api/email-alerts', (value): value is EmailAlerts =>
    isObject(value) && Array.isArray(value.recipients) && value.recipients.every(item => typeof item === 'string') &&
    typeof value.mandatory === 'string' && typeof value.configured === 'boolean' &&
    Number.isInteger(value.pending) && Number.isInteger(value.failed),
  { signal, cache: 'no-store' })
}

export function changeEmailRecipient(address: string, remove: boolean) {
  return request(remove ? `/api/email-alerts/recipients?address=${encodeURIComponent(address)}` : '/api/email-alerts/recipients',
    (value): value is { ok: true } => isObject(value) && value.ok === true, {
      method: remove ? 'DELETE' : 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      ...(remove ? {} : { body: JSON.stringify({ address }) }),
    })
}

interface VisionConnectionUpdate {
  endpoint: string
  deployment: string
  api_key: string | null
}

export function saveVisionConfig(values: VisionConnectionUpdate & {
  revision: number; dual_verification: boolean; secondary: VisionConnectionUpdate | null
}) {
  return request('/api/vision-config', isVisionConfig, {
    method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify(values),
  })
}

export function fetchVerification(recordId: string, signal: AbortSignal) {
  return request(`/api/recognitions/${encodeURIComponent(recordId)}/verification`, (value): value is VerificationEvidence =>
    isObject(value) && value.policy === 'intersection-v1' && Array.isArray(value.reviews) &&
    value.reviews.length === 2 && ['primary', 'secondary'].every(provider =>
      Array.isArray(value.reviews) && value.reviews.filter(review =>
        isObject(review) && review.provider === provider && typeof review.model === 'string' &&
        ((review.error === null && isChecks(review.checks)) ||
         (review.error === 'unavailable' && Array.isArray(review.checks) && review.checks.length === 0)),
      ).length === 1,
    ), { signal, cache: 'no-store' })
}

export type CameraBrandFilter = '' | 'DAHAU' | 'HIKVISION'
export type CameraCompanyFilter = '' | 'BestMart360' | 'FoodVilla'

export function fetchOperationalBranches(signal?: AbortSignal) {
  return request('/api/operational-branches', isOperationalBranchesStatus, { signal, cache: 'no-store' })
}

export function refreshOperationalBranches() {
  return request('/api/operational-branches/refresh', isOperationalBranchesStatus,
    { method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' } })
}

export function fetchOperationalShops(
  status: OperationalShopStatus, page: number, search: string, signal?: AbortSignal, pageSize = 20,
) {
  const params = new URLSearchParams({ status, page: String(page), page_size: String(pageSize) })
  if (search.trim()) params.set('search', search.trim())
  return request(`/api/operational-branches/shops?${params}`, isOperationalShopPage, { signal, cache: 'no-store' })
}

export function fetchCameraConfiguration(
  page: number, signal: AbortSignal, brand: CameraBrandFilter, region: '' | Region, company: CameraCompanyFilter,
  pageSize = 20,
) {
  const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  if (brand) params.set('brand', brand)
  if (region) params.set('region', region)
  if (company) params.set('company', company)
  return request(`/api/camera-configuration?${params}`, isCameraConfigurationPage, { signal, cache: 'no-store' })
}

export interface SnapshotRecorder {
  shop: string
  region: string
  name: string | null
  channels: number
}

export function fetchSnapshotRecorders(signal: AbortSignal) {
  return request('/api/camera-configuration/snapshot-recorders', (value): value is SnapshotRecorder[] =>
    Array.isArray(value) && value.every(row => isObject(row) && typeof row.shop === 'string' &&
      typeof row.region === 'string' && (row.name === null || typeof row.name === 'string') &&
      typeof row.channels === 'number' && Number.isInteger(row.channels) && row.channels >= 1 && row.channels <= 256),
    { signal, cache: 'no-store' })
}

export type CaptureSource = 'snapshot_api' | 'rtsp'
export type CaptureStream = 'main' | 'sub'

export interface CameraSnapshot {
  image: Blob
  source: CaptureSource
  stream: CaptureStream | null
}

export async function captureCameraSnapshot(
  shop_code: string, region: string, channel: number,
  options: { capture_source?: CaptureSource; capture_stream?: CaptureStream } = {},
): Promise<CameraSnapshot> {
  const response = await fetch('/api/camera-configuration/snapshot', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({ shop_code, region, channel, ...options }),
  })
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event('cctv-session-expired'))
    if (response.headers.get('content-type')?.includes('application/json')) {
      const body: unknown = await response.json()
      if (isObject(body) && body.detail === 'Manual snapshot capture is not configured.') {
        throw new ApiError('snapshotConfigurationError', body.detail)
      }
    }
    throw new Error(`Manual snapshot failed (HTTP ${response.status}).`)
  }
  const image = await response.blob()
  if (image.type !== 'image/jpeg' || !image.size) throw new Error('Empty or invalid snapshot response.')
  const source = response.headers.get('X-Capture-Source')
  const stream = response.headers.get('X-Capture-Stream')
  const httpFallback = source === 'rtsp' && response.headers.get('X-Capture-Fallback') === 'http_connection'
  if ((source !== 'snapshot_api' && source !== 'rtsp') ||
    (source === 'rtsp' && stream !== 'main' && stream !== 'sub') ||
    (options.capture_source !== undefined && source !== options.capture_source &&
      !(options.capture_source === 'snapshot_api' && httpFallback)) ||
    (options.capture_stream !== undefined && stream !== options.capture_stream)) {
    throw new ApiError('snapshotSourceMismatch', 'The backend did not confirm the requested capture source and stream.')
  }
  return { image, source, stream: source === 'rtsp' && (stream === 'main' || stream === 'sub') ? stream : null }
}

export function startSnapshotBatch(recheckSkipped = false, brand: CameraBrandFilter = '', captureLimit?: number) {
  const params = new URLSearchParams({ recheck_skipped: String(recheckSkipped) })
  if (brand) params.set('brand', brand)
  if (captureLimit !== undefined) params.set('capture_limit', String(captureLimit))
  return request(`/api/snapshot-batches?${params}`, isSnapshotBatch, {
    method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
}

export const channelStatusKeys = {
  available: 'channelAvailable', not_found: 'channelNotFound',
  unverified: 'channelUnverified', unchecked: 'channelUnchecked',
} as const satisfies Record<string, MessageKey>

export interface ManagedChannel {
  recorder_key: string | null
  shop_code: string
  region: string
  brand: string
  channel: number
  configured_count: number | null
  status: keyof typeof channelStatusKeys
  message: string
  checked_at: string | null
  excluded: boolean
  exclusion_reason: string | null
}

export interface ChannelPage {
  items: ManagedChannel[]
  total: number
  page: number
  page_size: number
}

export interface ChannelScan {
  status: 'idle' | 'running' | 'completed' | 'failed' | 'interrupted'
  total: number
  checked: number
  available: number
  not_found: number
  unverified: number
  started_at: string | null
  finished_at: string | null
  message: string
}

function isChannelScan(value: unknown): value is ChannelScan {
  return isObject(value) &&
    ['idle', 'running', 'completed', 'failed', 'interrupted'].includes(String(value.status)) &&
    ['total', 'checked', 'available', 'not_found', 'unverified'].every(key =>
      typeof value[key] === 'number' && Number.isInteger(value[key]) && value[key] >= 0) &&
    (value.started_at === null || isDate(value.started_at)) &&
    (value.finished_at === null || isDate(value.finished_at)) && typeof value.message === 'string'
}

export function fetchChannelScan(signal?: AbortSignal) {
  return request('/api/camera-channels/scan', isChannelScan, { signal, cache: 'no-store' })
}

export function startChannelScan() {
  return request('/api/camera-channels/scan', isChannelScan, {
    method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
}

export function fetchChannels(params: URLSearchParams, signal?: AbortSignal) {
  return request(`/api/camera-channels?${params}`, (value): value is ChannelPage =>
    isObject(value) && typeof value.total === 'number' && typeof value.page === 'number' &&
    typeof value.page_size === 'number' && Array.isArray(value.items) && value.items.every(item =>
      isObject(item) && (item.recorder_key === null || typeof item.recorder_key === 'string') &&
      typeof item.shop_code === 'string' && typeof item.region === 'string' && typeof item.brand === 'string' &&
      typeof item.channel === 'number' && (item.configured_count === null || typeof item.configured_count === 'number') &&
      typeof item.status === 'string' && Object.hasOwn(channelStatusKeys, item.status) &&
      typeof item.message === 'string' && (item.checked_at === null || typeof item.checked_at === 'string') &&
      typeof item.excluded === 'boolean' && (item.exclusion_reason === null || typeof item.exclusion_reason === 'string')),
    { signal, cache: 'no-store' })
}

export function setManagedChannelExclusion(key: string, channel: number, skip: boolean) {
  return request(`/api/camera-channels/${encodeURIComponent(key)}/${channel}`,
    (value): value is { skip: boolean } => isObject(value) && typeof value.skip === 'boolean',
    { method: 'PATCH', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ skip }) })
}

export function stopSnapshotBatchBrand(id: string, brand: Exclude<CameraBrandFilter, ''>) {
  return request(`/api/snapshot-batches/${encodeURIComponent(id)}/stop/${brand}`, isSnapshotBatch, {
    method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
}

export type AnalysisStatus = 'queued' | 'analyzing' | 'completed' | 'failed' | 'stopped'
export const analysisStatusKeys = {
  queued: 'aiQueued', analyzing: 'aiAnalyzing', completed: 'runCompleted', failed: 'runFailed', stopped: 'runStopped',
} as const satisfies Record<AnalysisStatus, MessageKey>

export interface AnalysisSettings {
  configured: boolean
  auto_analyze: boolean
  worker_online: boolean
  worker_enabled: boolean
  concurrency: number
}

export interface AnalysisSummary {
  total: number
  queued: number
  analyzing: number
  completed: number
  failed: number
  stopped: number
  flagged: number
  worker_online: boolean
  auto_analyze: boolean
  stop_requested: boolean
}

export interface AnalysisItem {
  id: string
  shop_code: string
  region: Region
  channel: number
  status: AnalysisStatus
  attempts: number
  message: string
  retry_at: string | null
  record: RecognitionRecord | null
}

export interface AnalysisPage {
  items: AnalysisItem[]
  summary: AnalysisSummary
  total: number
  page: number
  page_size: number
}

function isAnalysisSettings(value: unknown): value is AnalysisSettings {
  return isObject(value) && ['configured', 'auto_analyze', 'worker_online', 'worker_enabled']
    .every(key => typeof value[key] === 'boolean') && typeof value.concurrency === 'number'
}

function isAnalysisSummary(value: unknown): value is AnalysisSummary {
  return isObject(value) && ['total', 'queued', 'analyzing', 'completed', 'failed', 'stopped', 'flagged']
    .every(key => typeof value[key] === 'number') &&
    ['worker_online', 'auto_analyze', 'stop_requested'].every(key => typeof value[key] === 'boolean')
}

function isAnalysisPage(value: unknown): value is AnalysisPage {
  return isObject(value) && ['total', 'page', 'page_size'].every(key => typeof value[key] === 'number') &&
    isAnalysisSummary(value.summary) &&
    Array.isArray(value.items) && value.items.every(item => isObject(item) &&
      ['id', 'shop_code', 'message'].every(key => typeof item[key] === 'string') &&
      (item.region === 'Hong Kong' || item.region === 'Macau') &&
      typeof item.channel === 'number' && typeof item.attempts === 'number' &&
      ['queued', 'analyzing', 'completed', 'failed', 'stopped'].includes(String(item.status)) &&
      (item.retry_at === null || typeof item.retry_at === 'string') &&
      (item.record === null || isRecord(item.record)) &&
      (item.status !== 'completed' || isRecord(item.record)))
}

export const analysisSource = (id: string) =>
  `/api/snapshot-analysis/batch/${encodeURIComponent(id)}`

export function fetchAnalysisSettings(signal: AbortSignal) {
  return request('/api/snapshot-analysis/settings', isAnalysisSettings, { signal, cache: 'no-store' })
}

export interface ReviewScheduleInput {
  name: string
  enabled: boolean
  cron: string
  skip_holidays: boolean
}

export interface ReviewSchedule extends ReviewScheduleInput {
  id: string
  revision: number
  next_run: string | null
  managed: boolean
}

export interface ReviewOccurrence {
  id: string
  schedule_id: string
  schedule_name: string
  scheduled_at: string
  finished_at: string | null
  batch_id: string
  status: 'running' | 'completed' | 'interrupted' | 'failed' | 'skipped' | 'missed' | 'stopped'
  message: string
  has_report: boolean
}

export interface ReviewSchedulePage {
  schedules: ReviewSchedule[]
  history: ReviewOccurrence[]
  scheduler_online: boolean
  timezone: 'Asia/Hong_Kong'
}

function isDate(value: unknown): value is string {
  return typeof value === 'string' && Number.isFinite(Date.parse(value))
}

function isReviewSchedule(value: unknown): value is ReviewSchedule {
  return isObject(value) && ['id', 'name', 'cron'].every(key => typeof value[key] === 'string') &&
    typeof value.enabled === 'boolean' && typeof value.skip_holidays === 'boolean' &&
    typeof value.managed === 'boolean' &&
    typeof value.revision === 'number' && Number.isInteger(value.revision) && value.revision >= 1 &&
    (value.next_run === null || isDate(value.next_run)) && (!value.enabled || isDate(value.next_run))
}

function isReviewSchedulePage(value: unknown): value is ReviewSchedulePage {
  return isObject(value) && typeof value.scheduler_online === 'boolean' && value.timezone === 'Asia/Hong_Kong' &&
    Array.isArray(value.schedules) && value.schedules.every(isReviewSchedule) &&
    Array.isArray(value.history) && value.history.every(row => isObject(row) &&
      ['id', 'schedule_id', 'schedule_name', 'batch_id', 'message'].every(key => typeof row[key] === 'string') &&
      typeof row.has_report === 'boolean' && isDate(row.scheduled_at) &&
      (row.finished_at === null || isDate(row.finished_at)) &&
      ['running', 'completed', 'interrupted', 'failed', 'skipped', 'missed', 'stopped'].includes(String(row.status)))
}

const scheduleHeaders = { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' }

export function fetchReviewSchedules(signal: AbortSignal) {
  return request('/api/review-schedules', isReviewSchedulePage, { signal, cache: 'no-store' })
}

export function saveReviewSchedule(selection: ReviewScheduleInput, existing?: ReviewSchedule) {
  const body = { name: selection.name, enabled: selection.enabled, cron: selection.cron,
    skip_holidays: selection.skip_holidays, ...(existing ? { revision: existing.revision } : {}) }
  return request(`/api/review-schedules${existing ? `/${encodeURIComponent(existing.id)}` : ''}`, isReviewSchedule, {
    method: existing ? 'PUT' : 'POST', headers: scheduleHeaders, body: JSON.stringify(body),
  })
}

export function previewReviewSchedule(selection: ReviewScheduleInput) {
  return request('/api/review-schedules/preview', (value): value is { next_runs: string[] } =>
    isObject(value) && Array.isArray(value.next_runs) && value.next_runs.length === 3 && value.next_runs.every(isDate), {
    method: 'POST', headers: scheduleHeaders, body: JSON.stringify(selection),
  })
}

export function deleteReviewSchedule(schedule: ReviewSchedule) {
  return request(`/api/review-schedules/${encodeURIComponent(schedule.id)}?revision=${schedule.revision}`,
    (value): value is { deleted: true } => isObject(value) && value.deleted === true, {
      method: 'DELETE', headers: scheduleHeaders,
    })
}

export function restoreDefaultSchedule() {
  return request('/api/review-schedules/default-policy', isReviewSchedule, {
    method: 'POST', headers: scheduleHeaders, body: '{}',
  })
}

export function setAutoAnalysis(auto_analyze: boolean) {
  return request('/api/snapshot-analysis/settings', isAnalysisSettings, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({ auto_analyze }),
  })
}

export function fetchAnalysis(id: string, page: number, status: AnalysisStatus | '',
  signal: AbortSignal) {
  const params = new URLSearchParams({ page: String(page), page_size: '20' })
  if (status) params.set('status', status)
  return request(`${analysisSource(id)}?${params}`, isAnalysisPage, { signal, cache: 'no-store' })
}

export function fetchAnalysisReport(id: string, signal: AbortSignal) {
  return request(`${analysisSource(id)}/report`, (value): value is AnalysisPage =>
    isAnalysisPage(value) && value.page === 1 && value.items.length === value.total,
  { signal, cache: 'no-store' })
}

export function startBatchAnalysis(id: string, selection: 20 | null | { item_ids: string[] }) {
  return request(`/api/snapshot-batches/${encodeURIComponent(id)}/analysis`, isAnalysisPage, {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify(selection !== null && typeof selection === 'object' ? selection : { limit: selection }),
  })
}

export function retryAnalysis(id: string, itemId?: string) {
  const path = itemId === undefined ? '/retry' : `/items/${encodeURIComponent(itemId)}/retry`
  return request(`${analysisSource(id)}${path}`, isAnalysisPage, {
    method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
}

export function setAnalysisStopped(id: string, stopped: boolean) {
  return request(`${analysisSource(id)}/${stopped ? 'stop' : 'resume'}`, isAnalysisPage, {
    method: 'POST', headers: { 'X-Requested-With': 'XMLHttpRequest' },
  })
}

export function fetchSnapshotBatchReport(id: string, signal: AbortSignal) {
  return request(`/api/snapshot-batches/${encodeURIComponent(id)}/report`,
    (value): value is SnapshotBatchReport => isSnapshotBatchReport(value) && value.id === id,
    { signal, cache: 'no-store' })
}

export function fetchBatchLibrary(page: number, filters: {
  source: string; schedule: string; status: string; from: string; to: string
}, signal: AbortSignal) {
  const params = new URLSearchParams({ page: String(page), page_size: '6' })
  for (const [key, value] of Object.entries(filters)) {
    if (value) params.set(key === 'from' ? 'from_date' : key === 'to' ? 'to_date' : key, value)
  }
  return request(`/api/snapshot-batches/library?${params}`, (value): value is BatchLibraryPage =>
    isObject(value) && ['total', 'page', 'page_size'].every(key => typeof value[key] === 'number') &&
    Array.isArray(value.items) && value.items.every(isSnapshotBatch) &&
    Array.isArray(value.schedules) && value.schedules.every(name => typeof name === 'string'),
  { signal, cache: 'no-store' })
}

export function fetchSnapshotBatch(id: string, signal: AbortSignal) {
  return request(`/api/snapshot-batches/${encodeURIComponent(id)}`, isSnapshotBatch, { signal, cache: 'no-store' })
}

export function fetchSnapshotGallery(id: string, page: number, search: string, status: string,
  signal: AbortSignal, saved = true) {
  const params = new URLSearchParams({ page: String(page), page_size: '24', saved: String(saved) })
  if (search.trim()) params.set('search', search.trim())
  if (status) params.set('status', status)
  return request(`/api/snapshot-batches/${encodeURIComponent(id)}/gallery?${params}`,
    (value): value is SnapshotGalleryPage => isInspectionItemPage(value) &&
      isObject(value) && ['saved', 'shops', 'unsaved'].every(key => typeof value[key] === 'number') &&
      isAnalysisSummary(value.summary) && Array.isArray(value.jobs) && value.jobs.every(job =>
        isObject(job) && typeof job.id === 'string' && typeof job.status === 'string' &&
        ['queued', 'analyzing', 'completed', 'failed', 'stopped'].includes(job.status) &&
        typeof job.message === 'string' && (job.retry_at === null || typeof job.retry_at === 'string') &&
        (job.record === null || isRecord(job.record))),
    { signal, cache: 'no-store' })
}

export function setSnapshotChannelExcluded(batch: string, item: string, skip: boolean) {
  return request(`/api/snapshot-batches/${encodeURIComponent(batch)}/items/${encodeURIComponent(item)}/exclusion`,
    (value): value is { skip: boolean } => isObject(value) && typeof value.skip === 'boolean', {
      method: 'PATCH', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
      body: JSON.stringify({ skip }),
    })
}

export function fetchInspectionRuns(signal: AbortSignal) {
  return request('/api/snapshot-batches', (value): value is InspectionRun[] =>
    Array.isArray(value) && value.every(isSnapshotBatch), { signal, cache: 'no-store' })
}

export interface CaptureItemFilters {
  status: string
  brand: CameraBrandFilter | 'UNKNOWN'
  issue?: CaptureIssue | ''
}

export function fetchInspectionItems(id: string, page: number, signal: AbortSignal, filters?: CaptureItemFilters, search = '') {
  const params = new URLSearchParams({ page: String(page), page_size: '20' })
  if (filters?.status) params.set('status', filters.status)
  if (filters?.brand) params.set('brand', filters.brand)
  if (filters?.issue) params.set('issue', filters.issue)
  if (search.trim()) params.set('search', search.trim())
  return request(`/api/snapshot-batches/${encodeURIComponent(id)}/items?${params}`, isInspectionItemPage,
    { signal, cache: 'no-store' })
}

export function fetchRecord(id: string) {
  return request(`/api/recognitions/${encodeURIComponent(id)}`, isRecord)
}

export function evidenceUrl(id: string) {
  return `/api/recognitions/${id}/evidence`
}

export function comparisonEvidenceUrl(id: string) {
  return `/api/recognitions/${encodeURIComponent(id)}/comparison/evidence`
}

export function fetchComparison(id: string, signal: AbortSignal) {
  return request(`/api/recognitions/${encodeURIComponent(id)}/comparison`, (value): value is Comparison =>
    isObject(value) && typeof value.captured_at === 'string' &&
    Number.isFinite(Date.parse(value.captured_at)), { signal, cache: 'no-store' })
}

export function burstFrameUrl(id: string, index: number) {
  return `/api/recognitions/${id}/burst/${index}`
}

export function fetchBurstInfo(id: string, signal: AbortSignal) {
  return request(`/api/recognitions/${id}/burst`, (value): value is { frame_count: number; duration_seconds: number } =>
    isObject(value) && typeof value.frame_count === 'number' && Number.isInteger(value.frame_count) &&
    value.frame_count >= 6 && value.frame_count <= 10 && typeof value.duration_seconds === 'number' &&
    value.duration_seconds >= 1.5 && value.duration_seconds <= 2, { signal })
}

export interface SessionUser {
  username: string
  is_superuser: boolean
}

export interface UserAccount extends SessionUser {
  id: string
  is_active: boolean
}

function isSessionUser(value: unknown): value is SessionUser {
  return isObject(value) && typeof value.username === 'string' && typeof value.is_superuser === 'boolean'
}

function isUserAccount(value: unknown): value is UserAccount {
  return isSessionUser(value) && 'id' in value && typeof value.id === 'string' &&
    'is_active' in value && typeof value.is_active === 'boolean'
}

export function fetchUsers(signal: AbortSignal) {
  return request('/api/users', (value): value is UserAccount[] =>
    Array.isArray(value) && value.every(isUserAccount), { signal, cache: 'no-store' })
}

export function saveUserPermissions(user: UserAccount) {
  return request(`/api/users/${encodeURIComponent(user.id)}`, isUserAccount, {
    method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: JSON.stringify({ is_active: user.is_active, is_superuser: user.is_superuser }),
  })
}

type LoginBody = { username: string; password: string; remember_me?: boolean }

export function authRequest(path: 'session', body?: undefined, signal?: AbortSignal): Promise<SessionUser>
export function authRequest(path: 'signup', body: { username: string; password: string }, signal?: AbortSignal): Promise<void>
export function authRequest(path: 'login' | 'logout', body?: LoginBody, signal?: AbortSignal): Promise<void>
export async function authRequest(path: 'login' | 'signup' | 'session' | 'logout', body?: LoginBody, signal?: AbortSignal): Promise<SessionUser | void> {
  const response = await fetch(`/api/auth/${path}`, {
    method: path === 'session' ? 'GET' : 'POST',
    headers: path === 'session' ? undefined : { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
    body: body ? JSON.stringify(body) : undefined,
    signal,
  })
  if (!response.ok) throw new AuthError(response.status)
  const value: unknown = await response.json()
  if (!isObject(value) || (path === 'logout' ? value.status !== 'ok' : typeof value.username !== 'string')) {
    throw new AuthError(0)
  }
  if (path === 'session') {
    if (!isSessionUser(value)) throw new AuthError(0)
    return value
  }
}

export class AuthError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`Authentication request failed (HTTP ${status}).`)
    this.status = status
  }
}

export const outcomeKeys = {
  flagged: 'issueFlagged', needs_review: 'needsVerification',
} as const satisfies Record<Outcome, string>
export const checkKeys = {
  pass: 'noPattern', flagged: 'flagged', not_assessed: 'notAssessed',
} as const satisfies Record<CheckStatus, string>
export const regionKeys = {
  'Hong Kong': 'hongKong', Macau: 'macau',
} as const satisfies Record<Region, string>
export const categoryKeys = {
  signal: 'signalShort', timestamp: 'timeShort', scene: 'sceneShort',
} as const satisfies Record<RecognitionCheck['category'], string>
export const categoryTitleKeys = {
  signal: 'signalTitle', timestamp: 'timestampTitle', scene: 'sceneTitle',
} as const satisfies Record<RecognitionCheck['category'], string>
