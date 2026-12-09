import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('channel reachability scan uses its own endpoint and validates independent scan state', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const calls = []
    const scan = { status: 'running', total: 4, checked: 1, available: 1, not_found: 0, unverified: 0,
      started_at: '2026-12-08T08:00:00Z', finished_at: null, message: '' }
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(scan)
    }
    const signal = new AbortController().signal
    assert.deepEqual(await api.startChannelScan(), scan)
    assert.deepEqual(await api.fetchChannelScan(signal), scan)
    assert.ok(calls.every(call => call.url === '/api/camera-channels/scan'))
    assert.equal(calls[0].options.method, 'POST')
    assert.equal(calls[0].options.headers['X-Requested-With'], 'XMLHttpRequest')
    assert.equal(calls[1].options.signal, signal)
    assert.equal(calls[1].options.cache, 'no-store')
    for (const invalid of [{ status: 'capturing' }, { total: -1 }, { checked: '1' }, { started_at: 'bad' }]) {
      globalThis.fetch = async () => Response.json({ ...scan, ...invalid })
      await assert.rejects(api.fetchChannelScan(signal), { code: 'responseError' })
    }
    for (const [status, detail, code] of [
      [409, 'A channel scan is already running.', 'channelScanConflictError'],
      [422, 'No existing channels are configured for scanning.', 'channelScanNoChannelsError'],
      [503, 'Channel management storage or configuration unavailable.', 'channelStorageError'],
    ]) {
      globalThis.fetch = async () => Response.json({ detail }, { status })
      await assert.rejects(api.startChannelScan(), { code })
    }
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('failed capture log requests the selected batch and preserves its recorded reason', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { fetchInspectionItems } = await server.ssrLoadModule('/src/api.ts')
    const signal = new AbortController().signal
    const item = { id: 'item', recorder_index: 1, shop_code: '002', channel: 2, camera_name: 'Channel 2',
      region: 'Hong Kong', status: 'failed', coverage_method: 'configured_count',
      message: 'Recorder request failed or timed out.', captured_at: null, has_evidence: false, has_record: false }
    let requested
    globalThis.fetch = async (url, options) => {
      requested = { url, options }
      return Response.json({ items: [item], total: 1, page: 1, page_size: 20 })
    }
    const result = await fetchInspectionItems('batch-1', 1, signal, { status: 'failed', brand: '' })
    assert.equal(requested.url, '/api/snapshot-batches/batch-1/items?page=1&page_size=20&status=failed')
    assert.equal(requested.options.signal, signal)
    assert.equal(result.items[0].message, item.message)
    assert.equal(result.items[0].status, 'failed')
    await fetchInspectionItems('batch-1', 1, signal, { status: 'failed', brand: 'DAHAU' }, '  002  ')
    assert.equal(requested.url, '/api/snapshot-batches/batch-1/items?page=1&page_size=20&status=failed&brand=DAHAU&search=002')
    const classified = { ...item, capture_status: 'not_attempted', capture_issue: 'authentication_blocked',
      message: 'Not attempted: recorder authentication failed on a previous channel.' }
    globalThis.fetch = async (url, options) => {
      requested = { url, options }
      return Response.json({ items: [classified], total: 1, page: 1, page_size: 20 })
    }
    const blocked = await fetchInspectionItems('batch-1', 1, signal,
      { status: 'failed', brand: 'HIKVISION', issue: 'authentication_blocked' }, '002')
    assert.equal(requested.url, '/api/snapshot-batches/batch-1/items?page=1&page_size=20&status=failed&brand=HIKVISION&issue=authentication_blocked&search=002')
    assert.equal(blocked.items[0].capture_status, 'not_attempted')
    assert.equal(blocked.items[0].message, classified.message)
    const rtspItem = { ...item, id: 'rtsp', status: 'completed', has_evidence: true,
      capture_source: 'rtsp', capture_stream: 'sub' }
    globalThis.fetch = async () => Response.json({ items: [rtspItem], total: 1, page: 1, page_size: 20 })
    const rtsp = await fetchInspectionItems('batch-1', 1, signal)
    assert.equal(rtsp.items[0].capture_source, 'rtsp')
    assert.equal(rtsp.items[0].capture_stream, 'sub')
    for (const invalid of [
      { capture_status: 'offline' }, { capture_issue: 'healthy' }, { capture_issue: null },
      { capture_source: 'guessed' }, { capture_stream: 'third' },
    ]) {
      globalThis.fetch = async () => Response.json({
        items: [{ ...classified, ...invalid }], total: 1, page: 1, page_size: 20,
      })
      await assert.rejects(fetchInspectionItems('batch-1', 1, signal), { code: 'responseError' })
    }
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('batch library and gallery request bounded server pages and validate gallery status metadata', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const signal = new AbortController().signal
    const calls = []
    const summary = { total: 0, queued: 0, analyzing: 0, completed: 0, failed: 0, stopped: 0,
      flagged: 0, worker_online: false, auto_analyze: false, stop_requested: false }
    const gallery = { items: [], jobs: [], total: 4000, page: 2, page_size: 24,
      saved: 4000, shops: 30, unsaved: 100, summary }
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(url.includes('/library?')
        ? { items: [], total: 150, page: 2, page_size: 6, schedules: ['Weekly'] } : gallery)
    }
    const library = await api.fetchBatchLibrary(2, {
      source: 'scheduled', schedule: 'Weekly', status: 'completed', from: '2026-12-01', to: '2026-12-04',
    }, signal)
    assert.equal(library.total, 150)
    await api.fetchSnapshotGallery('batch', 2, ' Central ', 'flagged', signal)
    await api.fetchSnapshotGallery('batch', 3, '', '', signal, false)
    assert.equal(calls[0].url, '/api/snapshot-batches/library?page=2&page_size=6&source=scheduled&schedule=Weekly&status=completed&from_date=2026-12-01&to_date=2026-12-04')
    assert.equal(calls[1].url, '/api/snapshot-batches/batch/gallery?page=2&page_size=24&saved=true&search=Central&status=flagged')
    assert.equal(calls[2].url, '/api/snapshot-batches/batch/gallery?page=3&page_size=24&saved=false')
    for (const call of calls) {
      assert.equal(call.options.signal, signal)
      assert.equal(call.options.cache, 'no-store')
      assert.doesNotMatch(call.url, /\/report/)
    }
    globalThis.fetch = async () => Response.json({ ...gallery, summary: { ...summary, completed: '0' } })
    await assert.rejects(api.fetchSnapshotGallery('batch', 1, '', '', signal), { code: 'responseError' })
    const failed = { id: 'item', status: 'failed', record: null, message: 'Model unavailable', retry_at: null }
    globalThis.fetch = async () => Response.json({ ...gallery, jobs: [failed] })
    assert.deepEqual((await api.fetchSnapshotGallery('batch', 1, '', '', signal)).jobs, [failed])
    globalThis.fetch = async () => Response.json({ ...gallery, jobs: [{ ...failed, retry_at: 4 }] })
    await assert.rejects(api.fetchSnapshotGallery('batch', 1, '', '', signal), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ ...gallery, jobs: [{ id: 'item', status: 'unknown', record: null }] })
    await assert.rejects(api.fetchSnapshotGallery('batch', 1, '', '', signal), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ detail: 'Snapshot batch storage unavailable.' }, { status: 503 })
    await assert.rejects(api.fetchSnapshotGallery('batch', 1, '', '', signal), { code: 'batchStorageError' })
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('batch library renders without filter controls', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    globalThis.localStorage = { getItem: () => 'en' }
    const { BatchLibrary } = await server.ssrLoadModule('/src/components/BatchLibrary.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    function Provider({ children }) {
      return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
    }
    const html = renderToStaticMarkup(React.createElement(Provider, null,
      React.createElement(BatchLibrary, { revision: 0, active: true, onOpen() {} })))
    assert.doesNotMatch(html, /batch-filters|<select|type="date"/)
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('batch library combines sources, preserves occurrences and filters Hong Kong capture dates inclusively', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  try {
    const { filterBatchRuns } = await server.ssrLoadModule('/src/batchBrowsing.ts')
    const runs = [
      { id: 'manual', run_date: '2026-11-29', started_at: '2026-11-29T15:59:59Z', status: 'completed' },
      { id: 'scheduled-first', run_date: '2026-11-29', started_at: '2026-11-29T16:00:00Z', schedule_name: 'Morning', status: 'completed' },
      { id: 'scheduled-second', run_date: '2026-11-30', started_at: '2026-11-30T15:59:59Z', schedule_name: 'Morning', status: 'failed' },
      { id: 'next-day', run_date: '2026-11-30', started_at: '2026-11-30T16:00:00Z', schedule_name: 'Night', status: 'completed' },
    ]
    const ids = (...filters) => filterBatchRuns(runs, ...filters).map(run => run.id)
    assert.deepEqual(ids('', '', '', '', ''), ['next-day', 'scheduled-second', 'scheduled-first', 'manual'])
    assert.deepEqual(ids('manual', '', '', '', ''), ['manual'])
    assert.deepEqual(ids('scheduled', 'Morning', '', '2026-11-30', '2026-11-30'), ['scheduled-second', 'scheduled-first'])
    assert.deepEqual(ids('', '', 'failed', '', ''), ['scheduled-second'])
    assert.deepEqual(ids('', '', '', '2026-12-02', ''), [])
    assert.deepEqual(runs.map(run => run.id), ['manual', 'scheduled-first', 'scheduled-second', 'next-day'])
  } finally { await server.close() }
})

test('batch gallery keeps unanalyzed images and filters actual findings without mixing shops or capture failures', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  try {
    const { filterBatchSnapshots, groupBatchSnapshots } = await server.ssrLoadModule('/src/batchBrowsing.ts')
    const { shopKey } = await server.ssrLoadModule('/src/reportShops.ts')
    const base = { shop_code: '001', region: 'Hong Kong', channel: 1, camera_name: 'Entrance', has_evidence: true }
    const items = [
      { ...base, id: 'not-queued', channel: 2 },
      { ...base, id: 'flagged' },
      { ...base, id: 'macau', region: 'Macau' },
      { ...base, id: 'capture-failure', has_evidence: false },
      { ...base, id: 'analysis-failure', shop_code: '002' },
    ]
    const jobs = new Map([
      ['flagged', { status: 'completed', record: { outcome: 'flagged' } }],
      ['macau', { status: 'completed', record: { outcome: 'needs_review' } }],
      ['analysis-failure', { status: 'failed', record: null }],
    ])
    const shops = new Map([[shopKey('001', 'Hong Kong'), { name: 'Central', company: null }]])
    const filter = (search = '', status = '') => filterBatchSnapshots(items, jobs, shops, search, status)
    assert.deepEqual(filter().map(item => item.id), ['flagged', 'not-queued', 'macau', 'analysis-failure'])
    assert.deepEqual(filter('', 'not_analyzed').map(item => item.id), ['not-queued'])
    assert.deepEqual(filter('', 'flagged').map(item => item.id), ['flagged'])
    assert.deepEqual(filter('', 'failed').map(item => item.id), ['analysis-failure'])
    assert.deepEqual(filter('central').map(item => item.id), ['flagged', 'not-queued'])
    assert.deepEqual(filter('2').map(item => item.id), ['not-queued'])
    assert.equal(filter('001').length, 3)
    assert.deepEqual(groupBatchSnapshots(filter()).map(([key, group]) => [key, group.length]), [
      [shopKey('001', 'Hong Kong'), 2], [shopKey('001', 'Macau'), 1], [shopKey('002', 'Hong Kong'), 1],
    ])
    assert.equal(filterBatchSnapshots(items, new Map(), shops, '', '').length, 4)
  } finally { await server.close() }
})

test('report shop details use all configuration pages without guessing and link snapshots', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  const oldFetch = globalThis.fetch
  try {
    const { fetchReportShops, matchesReportSearch, matchesTargetSearch, reportCameraName, resolveReportShops, shopKey } =
      await server.ssrLoadModule('/src/reportShops.ts')
    const { ReportShopCell, ReportSnapshotLink } = await server.ssrLoadModule('/src/components/ReportShopDetails.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const row = { shop_code: '002', shop_name: 'Central', company: 'BestMart360', region: 'Hong Kong',
      brand: 'DAHAU', internal_ip: null, port: null, cam_qty: 1, credentials_complete: false }
    const rows = [row, { ...row }, { ...row, region: 'Macau', shop_name: 'Macau shop' },
      { ...row, shop_code: '003', shop_name: 'One' }, { ...row, shop_code: '003', shop_name: 'Other' },
      { ...row, shop_code: '004', company: null, brand: 'HIKVISION' }, { ...row, shop_code: '004' }]
    const shops = resolveReportShops(rows)
    assert.deepEqual(shops.get(shopKey('002', 'Hong Kong')), { name: 'Central', company: 'BestMart360', brand: 'DAHAU' })
    assert.equal(shops.get(shopKey('002', 'Macau')).name, 'Macau shop')
    assert.deepEqual(shops.get(shopKey('003', 'Hong Kong')), { name: null, company: 'BestMart360', brand: 'DAHAU' })
    assert.equal(shops.get(shopKey('004', 'Hong Kong')).company, null)
    assert.equal(shops.get(shopKey('004', 'Hong Kong')).brand, null)
    assert.equal(shops.get(shopKey('missing', 'Hong Kong')), undefined)
    const item = { shop_code: '002', region: 'Hong Kong', channel: 1 }
    assert.equal(matchesReportSearch(item, shops, ' entR '), true)
    assert.equal(matchesReportSearch(item, shops, '1'), true)
    assert.equal(matchesReportSearch({ ...item, channel: 10 }, shops, '1'), false)
    const numericName = new Map([[shopKey('002', 'Hong Kong'), { name: 'Shop 1', company: null }]])
    assert.equal(matchesReportSearch({ ...item, channel: 10 }, numericName, '1'), false)
    assert.equal(matchesReportSearch({ ...item, channel: 0 }, shops, '0'), false)
    assert.equal(matchesReportSearch({ ...item, region: 'Macau' }, shops, 'central'), false)
    assert.equal(matchesReportSearch({ ...item, shop_code: '003' }, shops, 'One'), false)
    assert.equal(matchesReportSearch(item, shops, '   '), true)
    const target = { ...item, camera_name: 'Entrance', recorder_index: 2 }
    assert.equal(matchesTargetSearch(target, shops, '002'), true)
    assert.equal(matchesTargetSearch(target, shops, 'cenTral'), true)
    assert.equal(matchesTargetSearch(target, shops, 'entrance'), true)
    assert.equal(matchesTargetSearch(target, shops, '1'), true)
    assert.equal(matchesTargetSearch(target, shops, '2'), false)
    assert.equal(matchesTargetSearch({ ...target, shop_code: '004' }, shops, '2'), false)
    assert.equal(matchesTargetSearch({ ...target, shop_code: '004', channel: 12, camera_name: 'Channel 12' }, shops, '1'), false)
    assert.equal(matchesTargetSearch(target, shops, 'recorder 2'), true)
    assert.equal(matchesTargetSearch({ ...target, recorder_index: 20 }, shops, 'recorder 2'), false)
    assert.equal(matchesTargetSearch(target, shops, '錄影機 2'), true)
    assert.equal(matchesTargetSearch(target, shops, '录像机2'), true)
    assert.equal(matchesTargetSearch(target, shops, 'missing'), false)
    assert.equal(reportCameraName(1, 'Channel 1'), 'Channel 1')
    assert.equal(reportCameraName(1, 'Channel 1 [recorder]'), 'Channel 1 [recorder]')
    assert.equal(reportCameraName(1, null), '1')
    assert.equal(reportCameraName(0, ''), '—')

    const calls = []
    globalThis.fetch = async (url) => {
      calls.push(url)
      const second = url.includes('page=2&')
      return Response.json({ total: 101, page: second ? 2 : 1, page_size: 100, rows: second ? [rows[2]] : [row] })
    }
    const signal = new AbortController().signal
    const fetched = await fetchReportShops(signal)
    assert.equal(fetched.get(shopKey('002', 'Macau')).name, 'Macau shop')
    assert.deepEqual(calls, ['/api/camera-configuration?page=1&page_size=100', '/api/camera-configuration?page=2&page_size=100'])
    globalThis.fetch = async () => Response.json({ detail: 'Unavailable' }, { status: 503 })
    await assert.rejects(fetchReportShops(signal))

    globalThis.localStorage = { getItem: () => 'en' }
    function Provider({ children }) {
      return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
    }
    const cell = renderToStaticMarkup(React.createElement(Provider, null,
      React.createElement(ReportShopCell, { shops, code: '002', region: 'Hong Kong' })))
    assert.match(cell, /Central/)
    assert.match(cell, /BestMart360/)
    const links = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(React.Fragment, null,
      React.createElement(ReportSnapshotLink, { id: 'batch', itemId: 'snapshot' }))))
    assert.match(links, /\/api\/snapshot-batches\/batch\/items\/snapshot\/evidence/)
  } finally {
    globalThis.fetch = oldFetch
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('automatic schedule page locales and revision-aware API contracts', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const { SnapshotWorker } = await server.ssrLoadModule('/src/components/SnapshotWorker.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, heading] of [
      ['en', 'Automatic AI checks'], ['zh-Hant', '自動 AI 檢查'], ['zh-Hans', '自动 AI 检查'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(SnapshotWorker, { onOpenReports() {} })))
      assert.ok(html.includes(heading))
      assert.match(html, /UTC\+08:00/)
      assert.match(html, /<details class="report-help"><summary>[^<]+<\/summary><div class="report-help-content"><p>/)
      assert.doesNotMatch(html, /SCHEDULED_INSPECTION_ENABLED/)
    }
    const input = { name: 'Weekly', enabled: false, cron: '30 9 * * 1', skip_holidays: true }
    const schedule = { ...input, id: 'schedule', revision: 3, next_run: null, managed: false }
    const dates = ['2026-11-30T01:30:00Z', '2026-12-07T01:30:00Z', '2026-12-14T01:30:00Z']
    const page = { schedules: [schedule], history: [], scheduler_online: false, timezone: 'Asia/Hong_Kong' }
    const calls = []
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(options?.method === 'DELETE' ? { deleted: true } :
        url.endsWith('/preview') ? { next_runs: dates } : options?.method ? schedule : page)
    }
    const signal = new AbortController().signal
    await api.fetchReviewSchedules(signal)
    await api.saveReviewSchedule(input)
    await api.saveReviewSchedule(schedule, schedule)
    await api.previewReviewSchedule(input)
    await api.deleteReviewSchedule(schedule)
    assert.equal(calls[0].options.cache, 'no-store')
    assert.equal(calls[0].options.signal, signal)
    assert.deepEqual(JSON.parse(calls[1].options.body), input)
    assert.equal(calls[1].options.method, 'POST')
    assert.equal(calls[2].url, '/api/review-schedules/schedule')
    assert.equal(calls[2].options.method, 'PUT')
    assert.deepEqual(JSON.parse(calls[2].options.body), { ...input, revision: 3 })
    assert.equal(calls[3].url, '/api/review-schedules/preview')
    assert.equal(calls[4].url, '/api/review-schedules/schedule?revision=3')
    for (const call of calls.slice(1)) assert.equal(call.options.headers['X-Requested-With'], 'XMLHttpRequest')
    globalThis.fetch = async () => Response.json({ ...schedule, enabled: true })
    await assert.rejects(api.saveReviewSchedule(input), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ next_runs: ['invalid date'] })
    await assert.rejects(api.previewReviewSchedule(input), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ ...page, timezone: 'UTC' })
    await assert.rejects(api.fetchReviewSchedules(signal), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ detail: 'Schedule changed.' }, { status: 409 })
    await assert.rejects(api.saveReviewSchedule(input, schedule), { code: 'scheduleConflictError' })
    globalThis.fetch = async () => Response.json({ detail: [] }, { status: 422 })
    await assert.rejects(api.previewReviewSchedule(input), { code: 'scheduleValidationError' })
  } finally {
    globalThis.fetch = oldFetch
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('AI review does not display partial queue coverage', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { SnapshotAnalysis } = await server.ssrLoadModule('/src/components/SnapshotAnalysis.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const summary = { total: 20, queued: 10, analyzing: 2, completed: 6, failed: 2, stopped: 0, flagged: 3,
      worker_online: true, auto_analyze: false, stop_requested: false }
    for (const language of ['en', 'zh-Hant', 'zh-Hans']) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(SnapshotAnalysis, {
          run: { id: 'batch', status: 'running', saved: 21 }, summary,
          onChanged() {}, onFilter() {}, onBusyChange() {},
        })))
      assert.match(html, /<progress max="20" value="8"/)
      assert.doesNotMatch(html, /This queue includes|此佇列包含|此队列包含/)
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('AI review progress, localization, queue API contracts and strict response validation', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const { AnalysisProgress, SnapshotAnalysis } = await server.ssrLoadModule('/src/components/SnapshotAnalysis.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const summary = { total: 20, queued: 10, analyzing: 2, completed: 6, failed: 2, stopped: 0, flagged: 3,
      worker_online: false, auto_analyze: false, stop_requested: false }
    for (const [language, heading, auto] of [
      ['en', 'Snapshot AI review', 'Automatically analyze all snapshots in future unlimited manual batches'],
      ['zh-Hant', '快照 AI 審查', '自動分析日後不限數量的手動批次的所有快照'],
      ['zh-Hans', '快照 AI 审查', '自动分析以后不限数量的手动批次的所有快照'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const progress = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(AnalysisProgress, { summary, saved: 1402 })))
      assert.match(progress, /<progress max="20" value="8"/)
      assert.match(progress, /1402/)
      assert.match(progress, /role="alert"/)
      assert.match(progress, /class="analysis-metrics"/)
      assert.match(progress, /<dd>6<\/dd>/)
      assert.match(progress, /<dd>2<\/dd>/)
      const controls = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(SnapshotAnalysis, { onChanged() {}, onFilter() {}, onBusyChange() {} })))
      assert.ok(controls.includes(heading))
      assert.ok(controls.includes(auto))
      assert.match(controls, /SNAPSHOT_ANALYSIS_CONCURRENCY/)
      assert.match(controls, /<details class="report-help analysis-automation">/)
      assert.match(controls, /aria-describedby="analysis-auto-hint"/)
      assert.doesNotMatch(controls, /<details[^>]*\sopen/)
      const batchControls = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(SnapshotAnalysis, {
          run: { id: 'batch', status: 'completed', saved: 20 }, summary,
          onChanged() {}, onFilter() {}, onBusyChange() {},
        })))
      assert.match(batchControls, /<progress max="20" value="8"/)
      assert.equal((batchControls.match(/class="analysis-filter"/g) ?? []).length, 6)
      const retryLabels = { en: 'Retry failed analyses', 'zh-Hant': '重試失敗的分析', 'zh-Hans': '重试失败的分析' }
      assert.ok(batchControls.includes(retryLabels[language]))
      assert.doesNotMatch(batchControls, /role="tab"|role="tabpanel"/)
    }
    const settings = { auto_analyze: false, configured: true, worker_enabled: true, worker_online: true, concurrency: 2 }
    const body = { summary, total: 20, page: 1, page_size: 20, items: [
      { id: 'item', shop_code: '001', region: 'Hong Kong', channel: 1, status: 'queued',
        attempts: 0, message: '', retry_at: null, record: null },
    ] }
    const calls = []
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(url.includes('/settings') ? settings : body)
    }
    const signal = new AbortController().signal
    await api.startBatchAnalysis('batch', 20)
    await api.startBatchAnalysis('batch', null)
    await api.retryAnalysis('batch')
    await api.setAutoAnalysis(true)
    await api.fetchAnalysis('batch', 2, 'failed', signal)
    assert.equal(calls[0].url, '/api/snapshot-batches/batch/analysis')
    assert.deepEqual(JSON.parse(calls[0].options.body), { limit: 20 })
    assert.deepEqual(JSON.parse(calls[1].options.body), { limit: null })
    assert.equal(calls[2].url, '/api/snapshot-analysis/batch/batch/retry')
    assert.deepEqual(JSON.parse(calls[3].options.body), { auto_analyze: true })
    assert.equal(calls[3].options.method, 'PATCH')
    for (const call of calls.slice(0, 4)) assert.equal(call.options.headers['X-Requested-With'], 'XMLHttpRequest')
    assert.equal(calls[4].url, '/api/snapshot-analysis/batch/batch?page=2&page_size=20&status=failed')
    assert.equal(calls[4].options.signal, signal)
    assert.equal(calls[4].options.cache, 'no-store')
    await api.setAnalysisStopped('batch', true)
    await api.setAnalysisStopped('batch', false)
    assert.equal(calls[5].url, '/api/snapshot-analysis/batch/batch/stop')
    assert.equal(calls[6].url, '/api/snapshot-analysis/batch/batch/resume')
    assert.equal(calls[5].options.headers['X-Requested-With'], 'XMLHttpRequest')
    await api.startBatchAnalysis('batch', { item_ids: ['first', 'second'] })
    assert.deepEqual(JSON.parse(calls[7].options.body), { item_ids: ['first', 'second'] })
    assert.equal(calls[7].options.headers['X-Requested-With'], 'XMLHttpRequest')
    await api.retryAnalysis('batch', 'failed-item')
    assert.equal(calls[8].url, '/api/snapshot-analysis/batch/batch/items/failed-item/retry')
    assert.equal(calls[8].options.method, 'POST')
    assert.equal(calls[8].options.headers['X-Requested-With'], 'XMLHttpRequest')
    assert.equal(calls[8].options.body, undefined)
    const completeReport = { ...body, total: 21, page_size: 21,
      items: Array.from({ length: 21 }, (_, index) => ({ ...body.items[0], id: String(index), channel: index + 1 })) }
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/snapshot-analysis/batch/batch/report')
      assert.equal(options.signal, signal)
      return Response.json(completeReport)
    }
    assert.equal((await api.fetchAnalysisReport('batch', signal)).items[20].channel, 21)
    globalThis.fetch = async () => Response.json({ ...completeReport, items: completeReport.items.slice(0, 20) })
    await assert.rejects(api.fetchAnalysisReport('batch', signal), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ ...body, items: [{ ...body.items[0], status: 'completed' }] })
    await assert.rejects(api.startBatchAnalysis('batch', 20), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ detail: 'Vision analysis is not configured.' }, { status: 503 })
    await assert.rejects(api.startBatchAnalysis('batch', 20), { code: 'aiConfigurationError' })
    globalThis.fetch = async () => Response.json({ detail: 'AI review storage or configuration unavailable.' }, { status: 503 })
    await assert.rejects(api.retryAnalysis('batch'), { code: 'aiStorageError' })
    globalThis.fetch = async () => Response.json({ detail: 'Only a failed AI review in this report can be retried.' }, { status: 409 })
    await assert.rejects(api.retryAnalysis('batch', 'already-queued-item'))
  } finally {
    globalThis.fetch = oldFetch
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('inspection reports keeps batch navigation without separate detail tabs in all locales', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  const oldFetch = globalThis.fetch
  try {
    const { InspectionReports, InspectionProgress } = await server.ssrLoadModule('/src/components/InspectionReports.tsx')
    const { SnapshotBatchReportDetails } = await server.ssrLoadModule('/src/components/SnapshotBatchReportDialog.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, capture, schedule, results] of [
      ['en', 'Start manual capture', 'Automatic AI checks', 'Review a check'],
      ['zh-Hant', '啟動手動擷取', '自動 AI 檢查', '查看檢查結果'],
      ['zh-Hans', '启动手动抓取', '自动 AI 检查', '查看检查结果'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionReports, { onSelect() {}, onSchedules() {}, initialBatch: 'test-batch' })))
      assert.ok(html.includes(capture))
      const oldRunTypeLabels = { en: 'Run type', 'zh-Hant': '執行類型', 'zh-Hans': '运行类型' }
      assert.ok(!html.includes(oldRunTypeLabels[language]))
      assert.match(html, /camera-snapshots\/batches/)
      assert.doesNotMatch(html, /role="tablist"|role="tabpanel"|inspection-tab-/)
      assert.doesNotMatch(html, /type="checkbox"/)
      const defaultView = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionReports, { onSelect() {}, onSchedules() {} })))
      const libraryLabels = { en: 'Batch library', 'zh-Hant': '批次列表', 'zh-Hans': '批次列表' }
      assert.ok(defaultView.includes(libraryLabels[language]))
      assert.doesNotMatch(defaultView, /role="tablist"/)
      const detailView = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionReports, { onSelect() {}, onSchedules() {}, initialBatch: 'test-batch' })))
      assert.doesNotMatch(detailView, /role="tablist"|role="tabpanel"|inspection-tab-/)
      assert.ok(!defaultView.includes(oldRunTypeLabels[language]))
      assert.doesNotMatch(defaultView, /class="records-panel report-selection"/)
      const backLabels = { en: 'Back to batches', 'zh-Hant': '返回批次列表', 'zh-Hans': '返回批次列表' }
      const heading = detailView.slice(0, detailView.indexOf('<section'))
      assert.match(heading, /<button class="button secondary" type="button">/)
      assert.ok(heading.includes(backLabels[language]), 'batch navigation remains available in the unified view')
      assert.ok(!defaultView.includes(backLabels[language]))
      assert.ok(defaultView.includes(capture), 'manual capture is available on the default view')
      assert.ok(defaultView.includes(schedule))
      assert.ok(defaultView.includes(results))
      const storageReminders = {
        en: 'Sharing a database does not share these files.',
        'zh-Hant': '共用資料庫不會共用這些檔案。',
        'zh-Hans': '共享数据库不会共享这些文件。',
      }
      assert.match(defaultView, /<p class="inspection-storage-reminder">[^<]*camera-snapshots\/batches/)
      assert.ok(defaultView.includes(storageReminders[language]))
      assert.match(defaultView, /Dahua/)
      assert.match(defaultView, /Hikvision/)
      const progress = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionProgress, {
          manual: true,
          onViewReport() {},
          run: {
            id: 'test-batch', run_date: '2026-11-26', status: 'interrupted',
            started_at: null, finished_at: null,
            total: 1616, completed: 0, failed: 27, skipped: 12, interrupted: 1577, saved: 0,
            error: 'Local archive/report operation failed (PermissionError, Windows error 32).',
          },
        })))
      assert.match(progress, /<progress max="1616" value="39"/)
      assert.match(progress, /role="alert"/)
      assert.ok(progress.includes('Windows error 32'))
      assert.doesNotMatch(progress, /snapshot-batches\/test-batch\/report/)
      const viewLabels = { en: 'View report', 'zh-Hant': '檢視報告', 'zh-Hans': '查看报告' }
      assert.ok(progress.includes(viewLabels[language]))
      assert.doesNotMatch(progress, /download=/)
      const failureLabels = { en: 'View failed channels (27)', 'zh-Hant': '查看失敗通道（27）', 'zh-Hans': '查看失败通道（27）' }
      const skipLabels = { en: 'View skipped channels (12)', 'zh-Hant': '查看已略過通道（12）', 'zh-Hans': '查看已跳过通道（12）' }
      assert.ok(progress.includes(failureLabels[language]))
      assert.ok(progress.includes(skipLabels[language]))
      const activeProgress = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionProgress, {
          manual: true, onStop() {}, run: {
            id: 'test-batch', run_date: '2026-11-26', status: 'running',
            started_at: null, finished_at: null, total: 2, completed: 0, failed: 0, skipped: 0,
            interrupted: 0, saved: 0, stopped: 0, capture_brands: ['DAHAU', 'HIKVISION'],
            stop_requested: ['DAHAU'],
          },
        })))
      assert.match(activeProgress, /disabled=""/)
      assert.match(activeProgress, /Dahua/)
      assert.match(activeProgress, /Hikvision/)
      const brandProgress = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionProgress, {
          manual: true, onStop() {}, run: {
            id: 'scheduled-batch', schedule_name: 'Scheduled', run_date: '2026-11-26', status: 'running',
            started_at: null, finished_at: null, total: 1439, completed: 124, failed: 52, skipped: 0,
            interrupted: 0, saved: 124, stopped: 1261, capture_brands: ['DAHAU', 'HIKVISION'],
            stop_requested: ['HIKVISION'], brand_progress: [
              { brand: 'DAHAU', total: 3, completed: 1, failed: 0, skipped: 0, interrupted: 0, stopped: 0, saved: 1 },
              { brand: 'HIKVISION', total: 1436, completed: 123, failed: 52, skipped: 0, interrupted: 0, stopped: 1261, saved: 123 },
            ],
          },
        })))
      assert.match(brandProgress, /<progress max="3" value="1"[^>]*Dahua/)
      assert.match(brandProgress, /<progress max="1436" value="175"[^>]*Hikvision/)
      assert.match(brandProgress, /1261/)
      assert.match(brandProgress, /disabled=""/)
      const unknownProgress = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(InspectionProgress, {
          manual: true, run: {
            id: 'old-batch', run_date: '2026-11-26', status: 'completed', started_at: null, finished_at: null,
            total: 2, completed: 1, failed: 1, skipped: 0, interrupted: 0, saved: 1,
            brand_progress: [{ brand: 'UNKNOWN', total: 2, completed: 1, failed: 1, skipped: 0, interrupted: 0, stopped: 0, saved: 1 }],
          },
        })))
      assert.match(unknownProgress, /<progress max="2" value="2"/)
      assert.doesNotMatch(unknownProgress, /Dahua|Hikvision/)
      const details = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(SnapshotBatchReportDetails, { report: {
          id: 'test-batch', status: 'completed', started_at: '2026-11-26T06:00:00Z',
          finished_at: '2026-11-26T06:01:00Z', items: [
            { id: 'success', shop_code: '172', region: 'Hong Kong', channel: 1, camera_name: 'Channel 1',
              status: 'completed', coverage_method: 'configured_count', message: '',
              captured_at: '2026-11-26T06:00:10Z', has_evidence: true, has_record: false },
            { id: 'failure', shop_code: '173', region: 'Hong Kong', channel: 2, camera_name: 'Channel 2',
              status: 'failed', coverage_method: 'configured_count', message: 'Recorder returned HTTP 404.',
              captured_at: null, has_evidence: false, has_record: false },
          ],
        } })))
      assert.match(details, /<td>172<\/td>/)
      assert.match(details, /<td>173<\/td>/)
      assert.match(details, /Recorder returned HTTP 404\./)
      assert.match(details, /\/api\/snapshot-batches\/test-batch\/items\/success\/evidence/)
      assert.doesNotMatch(details, /\/api\/snapshot-batches\/test-batch\/items\/failure\/evidence/)
      assert.match(details, /<td>Channel 1<\/td>/)
      assert.doesNotMatch(details, /1: Channel 1/)
      assert.match(details, /type="search"/)
      assert.match(details, /class="snapshot-report-overview"/)
      assert.match(details, /class="snapshot-report-metadata"/)
      assert.match(details, /option value="failed"/)
      assert.match(details, /option value="completed"/)
      assert.match(details, /option value="stopped"/)
    }
    const api = await server.ssrLoadModule('/src/api.ts')
    const calls = []
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(url.includes('/exclusion') ? { skip: true } : {
        id: 'new-batch', run_date: '2026-11-26', status: 'running', started_at: null, finished_at: null,
        total: 3, completed: 0, failed: 0, skipped: 0, interrupted: 0, saved: 0,
        brand_progress: [{ brand: 'DAHAU', total: 3, completed: 0, failed: 0, skipped: 0,
          interrupted: 0, stopped: 0, saved: 0 }],
      })

    }
    const started = await api.startSnapshotBatch(true)
    assert.equal(started.brand_progress[0].brand, 'DAHAU')
    await api.startSnapshotBatch(false, 'HIKVISION')
    await api.startSnapshotBatch(false, 'DAHAU')
    await api.setSnapshotChannelExcluded('previous-batch', 'channel-item', true)
    assert.equal(calls[0].url, '/api/snapshot-batches?recheck_skipped=true')
    assert.equal(calls[1].url, '/api/snapshot-batches?recheck_skipped=false&brand=HIKVISION')
    assert.equal(calls[2].url, '/api/snapshot-batches?recheck_skipped=false&brand=DAHAU')
    assert.equal(calls[3].url, '/api/snapshot-batches/previous-batch/items/channel-item/exclusion')
    assert.equal(calls[3].options.method, 'PATCH')
    assert.equal(calls[3].options.headers['X-Requested-With'], 'XMLHttpRequest')
    assert.deepEqual(JSON.parse(calls[3].options.body), { skip: true })
    await api.stopSnapshotBatchBrand('test-batch', 'HIKVISION')
    assert.equal(calls[4].url, '/api/snapshot-batches/test-batch/stop/HIKVISION')
    await api.startSnapshotBatch(false, 'DAHAU', 25)
    assert.equal(calls[5].url, '/api/snapshot-batches?recheck_skipped=false&brand=DAHAU&capture_limit=25')
    assert.equal(calls[5].options.headers['X-Requested-With'], 'XMLHttpRequest')
    const report = {
      id: 'test-batch', status: 'completed', started_at: '2026-11-26T06:00:00Z', finished_at: null, items: [],
    }
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(report)
    }
    const signal = new AbortController().signal
    assert.deepEqual(await api.fetchSnapshotBatchReport('test-batch', signal), report)
    assert.equal(calls[6].url, '/api/snapshot-batches/test-batch/report')
    assert.equal(calls[6].options.signal, signal)
    assert.equal(calls[6].options.cache, 'no-store')
    const itemCalls = []
    globalThis.fetch = async (url, options) => {
      itemCalls.push({ url, options })
      return Response.json({ items: [], total: 0, page: 1, page_size: 20 })
    }
    await api.fetchInspectionItems('test-batch', 2, signal, { status: 'issues', brand: 'HIKVISION' })
    await api.fetchInspectionItems('test-batch', 1, signal, { status: 'failed', brand: 'UNKNOWN' })
    await api.fetchInspectionItems('test-batch', 1, signal)
    assert.equal(itemCalls[0].url, '/api/snapshot-batches/test-batch/items?page=2&page_size=20&status=issues&brand=HIKVISION')
    assert.equal(itemCalls[1].url, '/api/snapshot-batches/test-batch/items?page=1&page_size=20&status=failed&brand=UNKNOWN')
    assert.equal(itemCalls[2].url, '/api/snapshot-batches/test-batch/items?page=1&page_size=20')
    assert.ok(itemCalls.every(call => call.options.signal === signal && call.options.cache === 'no-store'))
    globalThis.fetch = async () => Response.json({ ...report, id: 'wrong-batch' })
    await assert.rejects(api.fetchSnapshotBatchReport('test-batch', signal), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ ...report, items: [{ id: 'incomplete-channel' }] })
    await assert.rejects(api.fetchSnapshotBatchReport('test-batch', signal), { code: 'responseError' })
    globalThis.fetch = async () => Response.json({ detail: 'Storage unavailable.' }, { status: 503 })
    await assert.rejects(api.fetchSnapshotBatchReport('test-batch', signal), { code: 'storageError' })
    globalThis.fetch = async () => Response.json({ detail: 'Snapshot batch storage unavailable.' }, { status: 503 })
    await assert.rejects(api.fetchInspectionItems('test-batch', 1, signal), { code: 'batchStorageError' })
    globalThis.fetch = async () => Response.json({ detail: 'No supported recorders are configured for batch capture.' }, { status: 422 })
    await assert.rejects(api.startSnapshotBatch(false), { code: 'batchNoRecorders' })
    globalThis.fetch = async () => Response.json({ detail: 'No recorders match the selected brand for batch capture.' }, { status: 422 })
    await assert.rejects(api.startSnapshotBatch(false, 'HIKVISION'), { code: 'batchNoRecorders' })
    globalThis.fetch = async () => Response.json({ detail: 'No eligible channels are available for limited capture.' }, { status: 422 })
    await assert.rejects(api.startSnapshotBatch(false, '', 1), { code: 'batchNoCaptureChannels' })
    globalThis.fetch = async () => Response.json({ ...started, brand_progress: [{ ...started.brand_progress[0], saved: '1' }] })
    await assert.rejects(api.startSnapshotBatch(false), { code: 'responseError' })
  } finally {
    globalThis.fetch = oldFetch
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})
