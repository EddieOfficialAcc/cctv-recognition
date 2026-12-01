import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('record drawer localizes new timestamp details and preserves old explanations', async () => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  try {
    const { RecordDrawer } = await server.ssrLoadModule('/src/components/RecordDrawer.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const oldStorage = globalThis.localStorage
    globalThis.localStorage = { getItem: () => 'zh-Hant' }
    try {
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const base = {
        id: '00000000-0000-0000-0000-000000000001', camera_name: 'CH01', shop_code: 'SHOP',
        region: 'Hong Kong', filename: 'camera.jpg', width: 100, height: 100,
        uploaded_at: '2026-11-24T02:30:00Z', captured_at: '2026-11-24T02:30:00Z',
        outcome: 'flagged', review_status: 'new', review_note: '', reviewed_at: null, reviewed_by: null,
      }
      function render(analyzer_version, explanation, metadata = {}) {
        const record = { ...base, ...metadata, analyzer_version, checks: [{ category: 'timestamp', status: 'flagged', explanation }] }
        return renderToStaticMarkup(React.createElement(Provider, null,
          React.createElement(RecordDrawer, { record, shopDetails: { shops: new Map([[JSON.stringify(['SHOP', 'Hong Kong']),
            { name: 'Central', company: null }]]), error: null, retry() {} }, onClose() {}, onSaved() {} })))
      }
      const current = render('vision-llm-v2', JSON.stringify({
        state: 'readable', reading: '2026-11-24 10:25:00',
        difference_seconds: -300, threshold_seconds: 180, reason: 'outside',
      }))
      assert.match(current, /攝影機時間超出允許偏差/)
      assert.match(current, /2026-11-24 10:25:00/)
      assert.match(current, /-300 秒/)
      assert.match(current, /180 秒/)
      assert.match(current, /<dt>時間戳<\/dt>/)
      assert.doesNotMatch(current, /右上角|左上角/)
      assert.doesNotMatch(current, /LLM 時間比較/)
      const readable = render('vision-llm-v2', JSON.stringify({
        state: 'readable', reading: '2026-11-24 11:30:01',
        difference_seconds: 3601, threshold_seconds: 180, reason: 'readable',
      }))
      assert.match(readable, /已讀取清晰的時間戳/)
      assert.match(readable, /3601 秒/)
      const compared = render('vision-llm-v2', JSON.stringify({
        state: 'readable', reading: '2026-11-24 10:25:00',
        difference_seconds: -300, threshold_seconds: 180, reason: 'outside', model_comparison: 'outside',
      }))
      assert.match(compared, /<dt>LLM 時間比較<\/dt><dd>超出允許偏差<\/dd>/)
      const disagreement = render('vision-llm-v2', JSON.stringify({
        state: 'readable', reading: '2026-11-24 10:25:00', difference_seconds: -300,
        threshold_seconds: 180, reason: 'comparison_disagreement', model_comparison: 'within',
      }))
      assert.match(disagreement, /LLM 的比較結果與經驗證的時間差不一致/)
      assert.match(disagreement, /<dt>LLM 時間比較<\/dt><dd>在允許偏差範圍內<\/dd>/)
      const missing = render('vision-llm-v2', JSON.stringify({
        state: 'missing', reading: null, difference_seconds: null, threshold_seconds: 180, reason: 'missing',
      }), { shop_code: '', camera_name: '' })
      assert.match(missing, /AI 在檢查範圍內未找到時間戳/)
      assert.match(missing, /未提供/)
      assert.doesNotMatch(missing, /基準畫面|批准此截圖為基準畫面|載入目前基準畫面/)
      const old = render('vision-llm-v1', 'Camera timestamp differs from the supplied capture time by approximately 300 seconds.')
      assert.match(old, /攝影機時間與提供的擷取時間相差約 300 秒/)
      assert.doesNotMatch(old, /AI 讀數/)
      const attributed = render('vision-llm-v1', 'signal', {
        review_status: 'acknowledged', reviewed_by: 'admin', reviewed_at: '2026-12-01T01:00:00Z',
      })
      assert.match(attributed, /最後儲存者：admin/)
      assert.match(attributed, /覆核歷史/)
      const legacy = render('vision-llm-v1', 'signal', {
        review_status: 'acknowledged', reviewed_at: '2026-12-01T01:00:00Z',
      })
      assert.match(legacy, /未記錄覆核者（舊有覆核）/)
      assert.doesNotMatch(legacy, /最後儲存者：admin/)
      const daily = render('vision-llm-daily-v1', JSON.stringify({
        state: 'readable', reading: '2026-11-24 10:25:00',
        difference_seconds: -300, threshold_seconds: 180, reason: 'outside',
      }))
      assert.match(daily, /攝影機時間超出允許偏差/)
      assert.match(daily, /目前擷取影像/)
      assert.match(daily, /正在載入上一次比較影像/)
      assert.doesNotMatch(daily, /基準畫面|載入目前基準畫面/)
      assert.doesNotMatch(old, /上一次比較影像/)
      const dual = render('vision-llm-daily-dual-v1', JSON.stringify({
        verification: 'intersection-v1', reason: 'timestamp_disagreement',
      }))
      assert.match(dual, /兩個模型讀取的時間戳不同/)
      assert.match(dual, /正在載入獨立模型結果/)
      assert.match(dual, /目前擷取影像/)
      assert.doesNotMatch(old, /基準畫面|載入目前基準畫面/)
      const identifier = 'AC7B2208-B967-45A4-93B4-0D776A484753'
      const automatic = render('vision-llm-daily-v1', '{}', {
        camera_name: `Channel 15 [${identifier}]`, filename: 'channel-015.jpeg',
      })

      assert.match(automatic, /Central \/ SHOP \/ 香港/)
      assert.match(automatic, /<h2 id="dialog-title">通道 15<\/h2>/)
      assert.match(automatic, new RegExp(`<details[^>]*><summary>攝影機技術識別碼<\\/summary><span>${identifier}<\\/span><\\/details>`))
      const manual = render('vision-llm-v2', '{}', { camera_name: `Channel 15 [${identifier}]`, filename: 'channel-015.jpeg' })
      assert.match(manual, new RegExp(`<h2 id="dialog-title">Channel 15 \\[${identifier}\\]<\\/h2>`))
    } finally {
      if (oldStorage === undefined) delete globalThis.localStorage
      else globalThis.localStorage = oldStorage
    }
  } finally {
    await server.close()
  }
})

test('dual findings validate both providers and show their original readings and errors', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  const oldStorage = globalThis.localStorage
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const { VerificationResultsView } = await server.ssrLoadModule('/src/components/RecordDrawer.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const checks = reading => [
      { category: 'signal', status: 'flagged', explanation: JSON.stringify({ en: 'Black feed.', zh_hant: '黑畫面。', zh_hans: '黑画面。' }) },
      { category: 'timestamp', status: 'pass', explanation: JSON.stringify({
        state: 'readable', reading, difference_seconds: 0, threshold_seconds: 180, reason: 'within', model_comparison: 'within',
      }) },
      { category: 'scene', status: 'not_assessed', explanation: 'Previous snapshot unavailable. Camera movement was not assessed.' },
    ]
    const evidence = {
      policy: 'intersection-v1', reviews: [
        { provider: 'primary', model: 'first-model', error: null, checks: checks('2026-11-30 15:51:05') },
        { provider: 'secondary', model: 'second-model', error: null, checks: checks('2026-11-30 15:51:06') },
      ],
    }
    let call
    globalThis.fetch = async (url, options) => { call = { url, options }; return Response.json(evidence) }
    const signal = new AbortController().signal
    assert.deepEqual(await api.fetchVerification('record/1', signal), evidence)
    assert.equal(call.url, '/api/recognitions/record%2F1/verification')
    assert.equal(call.options.cache, 'no-store')
    assert.equal(call.options.signal, signal)
    for (const [language, heading, warning, apiError] of [
      ['en', 'Independent model findings', 'Black feed.', 'This model API failed'],
      ['zh-Hant', '獨立模型結果', '黑畫面。', '此模型 API 失敗'],
      ['zh-Hans', '独立模型结果', '黑画面。', '此模型 API 失败'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const render = value => renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(VerificationResultsView, { record: { captured_at: '2026-11-30T07:51:05Z' }, evidence: value })))
      const html = render(evidence)
      assert.ok(html.includes(heading))
      assert.ok(html.includes(warning))
      assert.match(html, /first-model/)
      assert.match(html, /second-model/)
      assert.match(html, /2026-11-30 15:51:05/)
      assert.match(html, /2026-11-30 15:51:06/)
      assert.ok(render({ ...evidence, reviews: [evidence.reviews[0], {
        provider: 'secondary', model: 'second-model', error: 'unavailable', checks: [],
      }] }).includes(apiError))
    }
    for (const invalid of [
      { ...evidence, reviews: [evidence.reviews[0], evidence.reviews[0]] },
      { ...evidence, reviews: [{ ...evidence.reviews[0], checks: [] }, evidence.reviews[1]] },
      { ...evidence, policy: 'unknown' },
    ]) {
      globalThis.fetch = async () => Response.json(invalid)
      await assert.rejects(api.fetchVerification('id', signal), { code: 'responseError' })
    }
  } finally {
    globalThis.fetch = oldFetch
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('daily comparison API validates metadata and distinguishes missing from errors', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const signal = new AbortController().signal
    let call
    globalThis.fetch = async (url, options) => {
      call = { url, options }
      return Response.json({ captured_at: '2026-11-23T02:30:45Z' })
    }
    assert.deepEqual(await api.fetchComparison('record/1', signal), { captured_at: '2026-11-23T02:30:45Z' })
    assert.equal(call.url, '/api/recognitions/record%2F1/comparison')
    assert.equal(call.options.signal, signal)
    assert.equal(call.options.cache, 'no-store')
    assert.equal(api.comparisonEvidenceUrl('record/1'), '/api/recognitions/record%2F1/comparison/evidence')
    for (const captured_at of [null, '', 'not-a-date']) {
      globalThis.fetch = async () => Response.json({ captured_at })
      await assert.rejects(api.fetchComparison('id', signal), { code: 'responseError' })
    }
    for (const [status, code] of [[404, 'notFoundError'], [500, 'requestError']]) {
      globalThis.fetch = async () => new Response(null, { status })
      await assert.rejects(api.fetchComparison('id', signal), { code })
    }
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('daily comparison states and explanations are localized in all languages', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { DailyComparisonView } = await server.ssrLoadModule('/src/components/DailyComparison.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, heading, unavailable, error, scene] of [
      ['en', 'Previous comparison', 'No previous comparison', 'could not be loaded', 'Previous snapshot unavailable'],
      ['zh-Hant', '上一次比較影像', '此紀錄沒有可用的上一次比較影像', '無法載入上一次比較資料', '沒有上一次的快照'],
      ['zh-Hans', '上一次比较图像', '此记录没有可用的上一次比较图像', '无法加载上一次比较信息', '没有上一次的快照'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      let locale
      function Provider({ children }) {
        locale = useLanguageState()
        return React.createElement(LocaleContext.Provider, { value: locale }, children)
      }
      const render = state => renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(DailyComparisonView, { recordId: 'abc', state })))
      assert.ok(render({ status: 'loading' }).includes(heading))
      assert.ok(render({ status: 'unavailable' }).includes(unavailable))
      assert.ok(render({ status: 'error' }).includes(error))
      const available = render({ status: 'available', comparison: { captured_at: '2026-11-23T02:30:45Z' } })
      assert.match(available, /\/api\/recognitions\/abc\/comparison\/evidence/)
      assert.match(available, /10:30:45/)
      const record = { analyzer_version: 'vision-llm-daily-v1' }
      assert.ok(locale.checkExplanation(record, {
        category: 'scene', explanation: 'Previous snapshot unavailable. Camera movement was not assessed.',
      }).includes(scene))
      assert.ok(locale.checkExplanation(record, {
        category: 'scene', explanation: 'Previous-day snapshot unavailable. Camera movement was not assessed.',
      }).includes({ en: 'Previous-day', 'zh-Hant': '前一天', 'zh-Hans': '前一天' }[language]))
      const localized = JSON.stringify({ en: 'English', zh_hant: '繁體', zh_hans: '简体' })
      assert.equal(locale.checkExplanation(record, { category: 'scene', explanation: localized }),
        { en: 'English', 'zh-Hant': '繁體', 'zh-Hans': '简体' }[language])
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('only recognized automatic camera identifiers are separated from the display label', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  try {
    const { generatedCamera, cameraLabel } = await server.ssrLoadModule('/src/recordCamera.ts')
    const { translate } = await server.ssrLoadModule('/src/messages.ts')
    const t = (key, params) => translate('en', key, params)
    const identifier = 'AC7B2208-B967-45A4-93B4-0D776A484753'
    const record = { analyzer_version: 'vision-llm-daily-v1', camera_name: `Channel 15 [${identifier}]`, filename: 'channel-015.jpeg' }
    assert.deepEqual(generatedCamera(record), { channel: 15, identifier })
    assert.equal(cameraLabel(record, t), 'Channel 15')
    for (const other of [
      { ...record, analyzer_version: 'vision-llm-v2' },
      { ...record, filename: 'channel-016.jpeg' },
      { ...record, camera_name: 'Entrance [custom]' },
    ]) {
      assert.equal(generatedCamera(other), null)
      assert.equal(cameraLabel(other, t), other.camera_name)
    }
    assert.equal(cameraLabel({ ...record, camera_name: '' }, t), 'Not provided')
  } finally {
    await server.close()
  }
})

test('review saves leave identity to the server and validate paginated history', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const record = {
      id: 'record-id', shop_code: 'SHOP', camera_name: 'CH01', region: 'Hong Kong', filename: 'camera.jpg',
      uploaded_at: '2026-12-01T01:00:00Z', captured_at: null, width: 100, height: 100,
      outcome: 'flagged', review_status: 'acknowledged', review_note: 'Checked',
      reviewed_at: '2026-12-01T01:01:00Z', reviewed_by: 'operator', analyzer_version: 'vision-llm-v1',
      checks: ['signal', 'timestamp', 'scene'].map(category => ({ category, status: 'flagged', explanation: 'test' })),
    }
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/recognitions/record-id/review')
      assert.equal(options.method, 'PATCH')
      assert.equal(options.headers['X-Requested-With'], 'XMLHttpRequest')
      assert.deepEqual(JSON.parse(options.body), { status: 'acknowledged', note: 'Checked' })
      return Response.json(record)
    }
    assert.equal((await api.saveReview('record-id', 'acknowledged', 'Checked')).reviewed_by, 'operator')
    const entry = {
      id: 'event-id', reviewed_by: 'operator', saved_at: '2026-12-01T01:01:00Z',
      review_status: 'acknowledged', review_note: 'Checked',
    }
    const history = { entries: [entry], page: 2, page_size: 20, total: 21 }
    const signal = new AbortController().signal
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/recognitions/record%2F1/review-history?page=2&page_size=20')
      assert.equal(options.signal, signal)
      assert.equal(options.cache, 'no-store')
      return Response.json(history)
    }
    assert.deepEqual(await api.fetchReviewHistory('record/1', 2, signal), history)
    for (const invalid of [
      { ...entry, reviewed_by: null }, { ...entry, saved_at: 'bad-date' },
      { ...entry, review_status: 'not-a-status' },
    ]) {
      globalThis.fetch = async () => Response.json({ ...history, entries: [invalid] })
      await assert.rejects(api.fetchReviewHistory('id', 1, signal), { code: 'responseError' })
    }
    globalThis.fetch = async () => Response.json({ detail: 'Storage unavailable' }, { status: 503 })
    await assert.rejects(api.fetchReviewHistory('id', 1, signal), { code: 'storageError' })
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('review history preserves user text, displays Hong Kong times and localizes history states', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { ReviewHistoryView } = await server.ssrLoadModule('/src/components/ReviewHistory.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, heading, reset, empty, error] of [
      ['en', 'Review history', 'Unreviewed', 'No tracked review changes yet.', 'Could not load review history'],
      ['zh-Hant', '覆核歷史', '尚未覆核', '尚無已追蹤的覆核變更。', '無法載入覆核歷史'],
      ['zh-Hans', '复核历史', '尚未复核', '暂无已追踪的复核变更。', '无法加载复核历史'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      function render(state) {
        return renderToStaticMarkup(React.createElement(Provider, null,
          React.createElement(ReviewHistoryView, { state, onRetry() {}, onPage() {} })))
      }
      const history = {
        entries: [{
          id: 'event', reviewed_by: 'operator.name', saved_at: '2026-12-01T01:02:03Z',
          review_status: 'new', review_note: 'Original note <script>alert(1)</script>\n原始备注',
        }],
        total: 21, page: 1, page_size: 20,
      }
      const html = render({ status: 'available', history })
      assert.ok(html.includes(heading))
      assert.ok(html.includes(reset))
      assert.match(html, /operator\.name/)
      assert.match(html, /09:02:03/)
      assert.match(html, /dateTime="2026-12-01T01:02:03Z"/)
      assert.ok(html.includes('Original note &lt;script&gt;alert(1)&lt;/script&gt;\n原始备注'))
      assert.doesNotMatch(html, /<script>/)
      assert.ok(render({ status: 'available', history: { ...history, entries: [], total: 0 } }).includes(empty))
      assert.ok(render({ status: 'error' }).includes(error))
      assert.match(render({ status: 'loading' }), /role="status"/)
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})
