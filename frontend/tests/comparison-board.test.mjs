import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'
import { mergeComparisonItems } from '../src/comparisonPaging.ts'

test('pagination merges without mutating or duplicating items', () => {
  const first = [{ id: 'a' }, { id: 'b' }]
  assert.deepEqual(mergeComparisonItems(first, [{ id: 'b' }, { id: 'c' }, { id: 'c' }]),
    [{ id: 'a' }, { id: 'b' }, { id: 'c' }])
  assert.equal(first.length, 2)
})

test('support ticket submission includes the CSRF request header', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const originalFetch = globalThis.fetch
  try {
    const { createSupportTicket } = await server.ssrLoadModule('/src/api.ts')
    let request
    globalThis.fetch = async (url, options) => {
      request = { url, options }
      return new Response(JSON.stringify({ created: true }), { headers: { 'Content-Type': 'application/json' } })
    }
    await createSupportTicket('record-id', {
      name: 'CCTV無訊號', description: 'No signal', department: 'PRJ', related_departments: [],
    })
    assert.equal(request.url, '/api/support-tickets/record-id')
    assert.equal(request.options.headers['X-Requested-With'], 'XMLHttpRequest')
    globalThis.fetch = async () => new Response(JSON.stringify({
      detail: 'Support ticket was created, but its status could not be saved. Do not retry submission.',
    }), { status: 503, headers: { 'Content-Type': 'application/json' } })
    await assert.rejects(createSupportTicket('record-id', {
      name: 'CCTV無訊號', description: 'No signal', department: 'PRJ', related_departments: [],
    }), error => error.code === 'ticketStatusSaveError')
  } finally {
    globalThis.fetch = originalFetch
    await server.close()
  }
})

test('ticket suggestions require an identifiable problem and dialog exposes editable fields', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { SupportTicketDialog } = await server.ssrLoadModule('/src/components/SupportTicketDialog.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    globalThis.localStorage = { getItem: () => 'en' }
    function Provider({ children }) {
      return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
    }
    const item = { id: 'id', shop_code: '002', channel: 4, camera_name: 'Entrance', captured_at: null,
      analyzer_version: 'other', checks: [{ category: 'signal', status: 'flagged', explanation: 'black screen' }] }
    const render = value => renderToStaticMarkup(React.createElement(Provider, null,
      React.createElement(SupportTicketDialog, { item: value, onClose() {} })))
    const html = render(item)
    assert.match(html, /002 \/ CH04/)
    assert.match(html, /black screen/)
    assert.match(html, /value="CCTV畫面黑屏" selected=""/)
    assert.match(html, /value="PRJ" selected=""/)
    assert.match(html, /Related departments \(optional\)/)
    assert.ok(html.includes('The current snapshot will be attached.'))
    const pair = render({ ...item, has_previous: true })
    assert.ok(pair.includes('Both the previous and latest snapshots will be attached.'))
    for (const [reason, expected] of [
      ['畫面閃爍', 'CCTV畫面閃爍'], ['no signal', 'CCTV無訊號'], ['scene changed', ''],
      ['no signal and black screen', ''], ['No evidence of flickering', ''],
    ]) {
      const result = render({ ...item, checks: [{ ...item.checks[0], explanation: reason }] })
      assert.ok(result.includes(`value="${expected}" selected=""`), reason)
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('comparison capture log starts with failed results and localized guidance', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { CaptureLog } = await server.ssrLoadModule('/src/components/CaptureLog.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, hint, health, blocked, scope] of [
      ['en', 'A capture failure does not prove a camera is absent.', 'Camera health', 'Not attempted after authentication failure',
        'Record count reflects the current search and capture filters.'],
      ['zh-Hant', '擷取失敗並不代表攝影機不存在。', '攝影機健康狀態', '因先前驗證失敗而未嘗試',
        '紀錄數量按目前搜尋及擷取篩選條件計算。'],
      ['zh-Hans', '抓取失败并不代表摄像头不存在。', '摄像机健康状态', '因先前身份验证失败而未尝试',
        '记录数量按当前搜索及抓取筛选条件计算。'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(CaptureLog, {
        batchId: 'batch-1', status: 'completed', revision: '',
        filters: { status: 'failed', brand: '' }, onFiltersChange() {}, shops: new Map(),
      })))
      assert.match(html, /<option value="failed" selected="">/)
      assert.ok(html.includes(hint))
      assert.ok(html.includes(health))
      assert.ok(html.includes(blocked))
      assert.ok(html.includes(scope))
      assert.doesNotMatch(html, /AI retry uses saved images/)
      const unfiltered = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(CaptureLog, {
        batchId: 'batch-1', status: 'completed', revision: '',
        filters: { status: '', brand: '' }, onFiltersChange() {}, shops: new Map(),
      })))
      assert.ok(!unfiltered.includes(scope))
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('capture log uses workbook columns and preserves recorded channel details', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { CaptureLog, CaptureLogRow } = await server.ssrLoadModule('/src/components/CaptureLog.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    globalThis.localStorage = { getItem: () => 'en' }
    function Provider({ children }) {
      return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
    }
    const render = element => renderToStaticMarkup(React.createElement(Provider, null, element))
    const html = render(React.createElement(CaptureLog, {
      batchId: 'batch-1', status: 'completed', revision: '', shops: new Map(),
      filters: { status: 'failed', brand: '' }, onFiltersChange() {},
    }))
    const headers = [...html.matchAll(/<th scope="col">([^<]+)<\/th>/g)].map(match => match[1])
    assert.deepEqual(headers, [
      'Shop name (current)', 'Shop number', 'Region', 'Channel', 'Camera name', 'Recorder index',
      'Brand (current)', 'Failure category', 'Recorded failure reason', 'Capture status', 'Capture source',
      'RTSP stream', 'Coverage method', 'Item ID', 'Camera health', 'Capture time', 'Actions',
    ])
    const item = {
      id: 'item-1', shop_code: '030', region: 'Hong Kong', channel: 1, camera_name: 'Channel 1',
      recorder_index: 9, status: 'failed', capture_status: 'unavailable', capture_issue: 'rtsp',
      message: 'RTSP stream could not be opened.', capture_source: 'rtsp', capture_stream: 'main',
      coverage_method: 'configured_count', has_evidence: false, captured_at: null, can_exclude: true,
    }
    const row = value => render(React.createElement('table', null, React.createElement('tbody', null,
      React.createElement(CaptureLogRow, { item: value, shop: { name: 'Central', brand: 'HIKVISION' },
        status: 'completed', exclusionBusy: false, onToggle() {} }))))
    const rtsp = row(item)
    for (const text of ['Central', '030', 'Channel 1', 'Hikvision', 'RTSP stream could not be opened.',
      'RTSP stream could not be opened', 'RTSP', 'Main', 'configured_count', 'item-1', 'Unknown — no saved snapshot']) {
      assert.ok(rtsp.includes(text), text)
    }
    const http = row({ ...item, capture_issue: 'endpoint', capture_source: 'snapshot_api', capture_stream: null,
      message: 'Recorder returned HTTP 404 for the configured channel.' })
    assert.ok(http.includes('Snapshot API / channel: HTTP 404'))
    assert.ok(http.includes('Recorder returned HTTP 404 for the configured channel.'))
    assert.ok(row({ ...item, capture_issue: 'endpoint', message: 'Recorder returned HTTP 400.' })
      .includes('Snapshot API / channel: HTTP 400'))
    const blocked = row({ ...item, capture_issue: 'authentication_blocked', capture_status: 'not_attempted',
      capture_source: null, capture_stream: null,
      message: 'Not attempted: recorder authentication failed on a previous channel.' })
    assert.ok(blocked.includes('Not attempted after authentication failure'))
    assert.ok(blocked.includes('Not recorded'))
    assert.ok(blocked.includes('Not attempted'))
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('cards, filters, and lightbox render localized accessible controls', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { ComparisonCard, ComparisonFilterBar, ComparisonShopGroups, ComparisonTagFilters } = await server.ssrLoadModule('/src/components/ComparisonBoard.tsx')
    const { ComparisonSummary } = await server.ssrLoadModule('/src/components/ComparisonSummary.tsx')
    const { ImageLightbox } = await server.ssrLoadModule('/src/components/ImageLightbox.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const { isComparisonBoard } = await server.ssrLoadModule('/src/api.ts')
    const { shopKey } = await server.ssrLoadModule('/src/reportShops.ts')
    const item = {
      id: 'id', shop_code: 'S', region: 'Hong Kong', channel: 1, camera_name: 'Camera',
      captured_at: null, previous_captured_at: null, has_previous: false, outcome: 'flagged',
      ticket_created: false,
      analyzer_version: 'vision-llm-v2', signal: 'flagged', scene: 'pass', timestamp: 'pass',
      checks: [
        { category: 'signal', status: 'flagged', explanation: JSON.stringify({ en: 'Black feed', zh_hant: '黑畫面', zh_hans: '黑画面' }) },
        { category: 'scene', status: 'pass', explanation: '' },
        { category: 'timestamp', status: 'pass', explanation: '' },
      ],
    }
    for (const [language, reason, label] of [['en', 'Black feed', 'Signal'], ['zh-Hant', '黑畫面', '訊號'], ['zh-Hans', '黑画面', '信号']]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const render = element => renderToStaticMarkup(React.createElement(Provider, null, element))
      const card = render(React.createElement(ComparisonCard, { item, onOpen() {} }))
      assert.ok(card.includes(reason))
      assert.ok(card.includes(label))
      assert.doesNotMatch(card, /mini-check/)
      const actionable = render(React.createElement(ComparisonCard, { item, onOpen() {}, onTicket() {} }))
      assert.ok(actionable.includes({ en: 'Create support ticket', 'zh-Hant': '建立營運熱線', 'zh-Hans': '创建营运热线' }[language]))
      const handled = render(React.createElement(ComparisonCard, {
        item: { ...item, ticket_created: true }, onOpen() {}, onTicket() {},
      }))
      assert.ok(handled.includes(`>${{ en: 'Handled', 'zh-Hant': '已處理', 'zh-Hans': '已处理' }[language]}</span>`))
      assert.match(handled, /badge ticket-handled/)
      assert.ok(handled.includes(reason))
      const noIssues = { en: 'No issues flagged', 'zh-Hant': '未發現異常', 'zh-Hans': '未发现异常' }[language]
      const unassessed = { en: 'Not assessed', 'zh-Hant': '尚未評估', 'zh-Hans': '尚未评估' }[language]
      const noBaseline = { en: 'No previous capture', 'zh-Hant': '無上次快照', 'zh-Hans': '无上次快照' }[language]
      const normal = { ...item, has_previous: true, outcome: 'needs_review',
        signal: 'pass', scene: 'pass', timestamp: 'pass',
        checks: item.checks.map(check => ({ ...check, status: 'pass', explanation: '' })) }
      assert.ok(!render(React.createElement(ComparisonCard, { item: normal, onOpen() {}, onTicket() {} }))
        .includes({ en: 'Create support ticket', 'zh-Hant': '建立營運熱線', 'zh-Hans': '创建营运热线' }[language]))
      for (const [result, badge] of [
        [normal, noIssues],
        [{ ...normal, has_previous: false }, noBaseline],
        [{ ...normal, signal: 'not_assessed', checks: normal.checks.map(check =>
          check.category === 'signal' ? { ...check, status: 'not_assessed' } : check) }, unassessed],
      ]) {
        const html = render(React.createElement(ComparisonCard, { item: result, onOpen() {} }))
        assert.ok(html.includes(`>${badge}</span>`))
        assert.doesNotMatch(html, />Changed<|>有變化<|>有变化</)
      }
      const old = { ...item, analyzer_version: 'vision-llm-v1', checks: [
        { category: 'timestamp', status: 'flagged', explanation: 'Camera timestamp differs from the supplied capture time by approximately 300 seconds.' },
        { category: 'signal', status: 'pass', explanation: '' },
        { category: 'scene', status: 'pass', explanation: '' },
      ] }
      const oldCard = render(React.createElement(ComparisonCard, { item: old, onOpen() {} }))
      assert.ok(oldCard.includes({ en: 'approximately 300 seconds', 'zh-Hant': '相差約 300 秒', 'zh-Hans': '相差约 300 秒' }[language]))
      const filters = render(React.createElement(ComparisonTagFilters, { selected: ['scene'], onChange() {} }))
      assert.equal((filters.match(/aria-pressed="true"/g) ?? []).length, 1)
      assert.equal((filters.match(/aria-pressed="false"/g) ?? []).length, 2)
      const bar = render(React.createElement(ComparisonFilterBar, {
        showCaptureLog: true, failed: 773, filter: 'changed', tags: ['scene'], search: '070',
        onCapture() {}, onView() {}, onTags() {}, onSearch() {}, onRefresh() {},
      }))
      assert.ok(bar.includes(label))
      assert.ok(bar.includes({
        en: 'Batch capture failures (773)', 'zh-Hant': '整批擷取失敗（773）', 'zh-Hans': '整批抓取失败（773）',
      }[language]))
      assert.ok(bar.includes({
        en: 'Show all failed channels in this batch and clear search and capture filters.',
        'zh-Hant': '清除搜尋及擷取篩選條件，顯示此批次所有失敗通道。',
        'zh-Hans': '清除搜索及抓取筛选条件，显示此批次所有失败通道。',
      }[language]))
      assert.match(bar, /value="070"/)
      assert.equal((bar.match(/<button/g) ?? []).length, 8)
      assert.match(bar, /<input[^>]*placeholder=/)
      assert.equal((bar.match(/aria-pressed="true"/g) ?? []).length, 1)
      const lightbox = render(React.createElement(ImageLightbox, { src: '/evidence', alt: 'Camera evidence', onClose() {} }))
      assert.match(lightbox, /alt="Camera evidence"/)
      assert.equal((lightbox.match(/<button/g) ?? []).length, 7)
      assert.match(lightbox, /download=""/)
    }
    globalThis.localStorage = { getItem: () => 'en' }
    function Provider({ children }) {
      return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
    }
    const loaded = mergeComparisonItems(
      [item, { ...item, id: 'other', shop_code: 'T' }],
      [{ ...item, id: 'later', channel: 2 }, { ...item, id: 'channel3', channel: 3 },
        { ...item, id: 'channel10', channel: 10 }, { ...item, id: 'channel11', channel: 11 },
        { ...item, id: 'macau', region: 'Macau' }],
    )
    const groups = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(ComparisonShopGroups, {
      items: loaded, shops: new Map([[shopKey('S', 'Hong Kong'), { name: 'Shop S', company: 'Company' }]]), onOpen() {},
    })))
    const sections = [...groups.matchAll(/<section class="snapshot-shop">([\s\S]*?)<\/section>/g)].map(match => match[1])
    assert.equal(sections.length, 3)
    assert.match(sections[0], /S · Shop S/)
    assert.match(sections[0], /Hong Kong · Company/)
    assert.equal((sections[0].match(/class="compare-card"/g) ?? []).length, 5)
    assert.deepEqual([...sections[0].matchAll(/<span>S \/ (\d+)<\/span>/g)].map(match => Number(match[1])),
      [1, 2, 3, 10, 11])
    assert.match(sections[1], /T · —/)
    assert.match(sections[2], /Macau/)
    assert.equal((groups.match(/class="compare-card"/g) ?? []).length, 7)
    const board = {
      batch: null, counts: Object.fromEntries(['total', 'analyzed', 'flagged', 'changed', 'not_assessed', 'no_baseline', 'analyzing', 'queued', 'analysis_failed', 'stopped'].map(key => [key, 0])),
      items: [item], total: 1, page: 1, page_size: 30, generated_at: '2026-12-01T00:00:00Z',
    }
    assert.equal(isComparisonBoard(board), true)
    assert.equal(isComparisonBoard({ ...board, items: [{ ...item, ticket_created: 'true' }] }), false)
    assert.equal(isComparisonBoard({ ...board, items: [{ ...item, checks: [item.checks[0], item.checks[0], item.checks[2]] }] }), false)
    assert.equal(isComparisonBoard({ ...board, items: [{ ...item, checks: [{ ...item.checks[0], status: ['flagged'] }, ...item.checks.slice(1)] }] }), false)
    assert.equal(isComparisonBoard({ ...board, items: [{ ...item, analyzer_version: null }] }), false)
    const summary = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(ComparisonSummary, {
      board: { ...board, batch: { status: 'completed', started_at: board.generated_at },
        counts: { ...board.counts, analyzed: 1, flagged: 1 }, items: [], total: 0 },
      failed: false, onOpenBoard() {}, onOpenBatch() {}, onOpenCapture() {},
    })))
    assert.match(summary, /No assessed scene changes\./)
    assert.doesNotMatch(summary, /All compared cameras look unchanged/)
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})
