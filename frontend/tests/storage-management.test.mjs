import assert from 'node:assert/strict'
import test from 'node:test'
import { deleteCleanupBatch, fetchCleanupBatches, fetchStorageCapacity, fetchStorageHistory, fetchStorageStatus } from '../src/api.ts'
import { storagePlot } from '../src/storageChart.ts'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('batch cleanup API validates metadata and reports active captures', async () => {
  const oldFetch = globalThis.fetch
  const batch = { id: 'batch', run_date: '2026-12-01', status: 'completed', started_at: null, finished_at: null,
    total: 1, completed: 1, failed: 0, skipped: 0, interrupted: 0, saved: 1, size_bytes: 20 }
  const calls = []
  try {
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(options?.method === 'DELETE' ? { deleted: 1 } :
        { items: [batch], page: 1, page_size: 20, total: 1 })
    }
    const result = await fetchCleanupBatches(1, new AbortController().signal)
    assert.deepEqual(result.items, [batch])
    await deleteCleanupBatch('batch')
    assert.equal(calls[0].url, '/api/storage/batches?page=1&page_size=20')
    assert.equal(calls[1].url, '/api/storage/batches/batch')
    assert.equal(calls[1].options.method, 'DELETE')
    globalThis.fetch = async () => Response.json({
      detail: 'Stop or finish the active capture before deleting all records.',
    }, { status: 409 })
    await assert.rejects(deleteCleanupBatch('batch'), { code: 'deleteCaptureActive' })
    globalThis.fetch = async () => Response.json({ items: [{ ...batch, size_bytes: -1 }], page: 1, page_size: 20, total: 1 })
    await assert.rejects(fetchCleanupBatches(1, new AbortController().signal), { code: 'responseError' })
  } finally { globalThis.fetch = oldFetch }
})

test('cleanup controls are visible only to superusers in each locale', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { StorageManagement } = await server.ssrLoadModule('/src/components/StorageManagement.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, heading] of [
      ['en', 'Cleanup and batch management'], ['zh-Hant', '清理及批次管理'], ['zh-Hans', '清理及批次管理'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const render = is_superuser => renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(StorageManagement, { user: { username: 'test', is_superuser }, onReports() {}, onRecords() {} })))
      assert.ok(render(true).includes(heading))
      assert.ok(!render(false).includes(heading))
      assert.match(render(false), /class="records-panel storage-history-panel"/)
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('storage API validates capacity and archive responses', async () => {
  const oldFetch = globalThis.fetch
  try {
    const capacity = { total_bytes: 2000, free_bytes: 200, reserve_bytes: 100, warning_bytes: 200, status: 'warning' }
    let response = capacity
    let url
    globalThis.fetch = async input => { url = input; return new Response(JSON.stringify(response), {
      status: 200, headers: { 'content-type': 'application/json' },
    }) }
    const signal = new AbortController().signal
    assert.deepEqual(await fetchStorageCapacity(signal), capacity)
    response = { ...capacity, archive_bytes: 9, batch_bytes: 3, manual_bytes: 2, other_bytes: 4, file_count: 3, snapshot_count: 2 }
    assert.equal((await fetchStorageStatus(signal)).archive_bytes, 9)
    assert.equal(url, '/api/storage')
    await fetchStorageStatus(signal, true)
    assert.equal(url, '/api/storage?refresh=true')
    response = { ...capacity, status: 'unknown' }
    await assert.rejects(fetchStorageCapacity(signal), error => error.code === 'responseError')
    response = { ...capacity, archive_bytes: -1, batch_bytes: 3, manual_bytes: 2, other_bytes: 4, file_count: 3, snapshot_count: 2 }
    await assert.rejects(fetchStorageStatus(signal), error => error.code === 'responseError')
  } finally {
    globalThis.fetch = oldFetch
  }
})

test('storage history validates ordered timestamped inventory samples and range requests', async () => {
  const oldFetch = globalThis.fetch
  const sample = {
    total_bytes: 2000, free_bytes: 200, reserve_bytes: 100, warning_bytes: 200, status: 'warning',
    archive_bytes: 9, batch_bytes: 3, manual_bytes: 2, other_bytes: 4, file_count: 3,
    snapshot_count: 2, sampled_at: '2026-12-07T04:10:00Z',
  }
  let response = { samples: [sample] }
  let url
  try {
    globalThis.fetch = async input => {
      url = input
      return new Response(JSON.stringify(response), { headers: { 'content-type': 'application/json' } })
    }
    const signal = new AbortController().signal
    assert.deepEqual((await fetchStorageHistory(signal, 168)).samples, [sample])
    assert.equal(url, '/api/storage/history?hours=168')
    for (const samples of [
      [{ ...sample, sampled_at: 'invalid' }],
      [{ ...sample, snapshot_count: -1 }],
      [sample, sample],
      [sample, { ...sample, sampled_at: '2026-12-07T04:09:00Z' }],
      Array(242).fill(sample),
    ]) {
      response = { samples }
      await assert.rejects(fetchStorageHistory(signal), error => error.code === 'responseError')
    }
    response = { samples: [] }
    assert.deepEqual((await fetchStorageHistory(signal)).samples, [])
  } finally { globalThis.fetch = oldFetch }
})

test('archive requests time out explicitly and preserve caller cancellation', async () => {
  const oldFetch = globalThis.fetch
  const oldTimeout = AbortSignal.timeout
  let timeout
  try {
    AbortSignal.timeout = milliseconds => {
      assert.equal(milliseconds, 60_000)
      timeout = new AbortController()
      return timeout.signal
    }
    globalThis.fetch = async (_url, { signal }) => new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), { once: true })
    })
    const caller = new AbortController()
    const expired = fetchStorageStatus(caller.signal)
    timeout.abort(new DOMException('Timed out', 'TimeoutError'))
    await assert.rejects(expired, { code: 'storageStatusError' })
    const cancelled = fetchStorageStatus(caller.signal)
    caller.abort()
    await assert.rejects(cancelled, { name: 'AbortError' })
  } finally {
    globalThis.fetch = oldFetch
    AbortSignal.timeout = oldTimeout
  }
})

test('chart connects sparse observations at their actual times', () => {
  const samples = [
    { sampled_at: '2026-12-07T04:00:00Z', snapshot_count: 0 },
    { sampled_at: '2026-12-07T04:01:00Z', snapshot_count: 10 },
    { sampled_at: '2026-12-07T04:10:00Z', snapshot_count: 4 },
  ]
  const plot = storagePlot(samples, 'snapshot_count', 1)
  assert.equal(plot.paths.length, 1)
  assert.equal((plot.paths[0].match(/L/g) ?? []).length, 2)
  assert.equal(plot.points[2].x, 690)
  assert.ok(plot.points[1].y < plot.points[2].y)
  assert.ok(Math.abs((plot.points[2].x - plot.points[1].x) / (plot.points[1].x - plot.points[0].x) - 9) < 1e-8)
  for (const value of [0, 42]) {
    const single = storagePlot([{ sampled_at: samples[0].sampled_at, snapshot_count: value }], 'snapshot_count', 24)
    assert.ok(Number.isFinite(single.points[0].y))
    assert.ok(single.maximum > single.minimum)
    assert.doesNotMatch(single.paths[0], /L/)
  }
})

test('storage charts and archive details render readable localized information', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { StorageBreakdown } = await server.ssrLoadModule('/src/components/StorageManagement.tsx')
    const { StorageHistoryChart } = await server.ssrLoadModule('/src/components/StorageHistoryChart.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    const data = { total_bytes: 4096, free_bytes: 2000, reserve_bytes: 100, warning_bytes: 200,
      status: 'healthy', archive_bytes: 1200, batch_bytes: 900, manual_bytes: 200, other_bytes: 100,
      file_count: 12, snapshot_count: 8 }
    const samples = [
      { ...data, sampled_at: '2026-12-07T04:00:00Z' },
      { ...data, sampled_at: '2026-12-07T12:00:00Z', snapshot_count: 9 },
      { ...data, sampled_at: '2026-12-08T03:00:00Z', snapshot_count: 10 },
    ]
    for (const [language, files, hint] of [
      ['en', 'Files counted', 'Lines connect recorded samples'],
      ['zh-Hant', '已計算檔案', '線條連接已記錄的取樣'],
      ['zh-Hans', '已计算文件', '线条连接已记录的采样'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const render = element => renderToStaticMarkup(React.createElement(Provider, null, element))
      const details = render(React.createElement(StorageBreakdown, { data, onReports() {}, onRecords() {} }))
      assert.match(details, /<dl class="storage-breakdown-grid">/)
      assert.equal((details.match(/<dt>/g) ?? []).length, 5)
      assert.ok(details.includes(files))
      assert.match(details, /<dd>12<\/dd>/)
      assert.match(details, /class="storage-breakdown-notes"/)
      const chart = render(React.createElement(StorageHistoryChart, { samples, hours: 24 }))
      assert.equal((chart.match(/class="storage-line"[^>]* d="M[^"]*L[^"]*L/g) ?? []).length, 3)
      assert.ok(chart.includes(hint))
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})
