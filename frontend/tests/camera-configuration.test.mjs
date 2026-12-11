import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('operational branch API validates status and sends refresh with CSRF header', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const calls = []
    let response = { configured: true, last_success_at: null, shop_count: 0, last_error: null }
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(response)
    }
    const signal = new AbortController().signal
    assert.deepEqual(await api.fetchOperationalBranches(signal), response)
    response = { configured: true, last_success_at: '2026-12-11T00:00:00Z', shop_count: 42, last_error: 'Failed' }
    assert.deepEqual(await api.refreshOperationalBranches(), response)
    assert.equal(calls[0].url, '/api/operational-branches')
    assert.equal(calls[0].options.signal, signal)
    assert.equal(calls[0].options.cache, 'no-store')
    assert.equal(calls[1].url, '/api/operational-branches/refresh')
    assert.equal(calls[1].options.method, 'POST')
    assert.equal(calls[1].options.headers['X-Requested-With'], 'XMLHttpRequest')
    for (const invalid of [
      { ...response, last_success_at: 'invalid' },
      { ...response, shop_count: -1 },
      { ...response, last_error: undefined },
    ]) {
      response = invalid
      await assert.rejects(api.fetchOperationalBranches(signal), error => error.code === 'responseError')
    }
    globalThis.fetch = async () => Response.json({ detail: 'Unavailable' }, { status: 503 })
    await assert.rejects(api.refreshOperationalBranches(), error => error.code === 'storageError')
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('camera configuration shows localized branch sync controls and schedule', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { CameraConfiguration } = await server.ssrLoadModule('/src/components/CameraConfiguration.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, title, button, schedule] of [
      ['en', 'Operational branch sync', 'Refresh branches', 'excluding Hong Kong public holidays'],
      ['zh-Hant', '營運分店同步', '更新分店', '香港公眾假期除外'],
      ['zh-Hans', '运营分店同步', '更新分店', '香港公众假期除外'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(CameraConfiguration)))
      for (const text of [title, button, schedule, '08:00']) assert.ok(html.includes(text))
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('camera configuration sends combined filters and omits empty filters', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const api = await server.ssrLoadModule('/src/api.ts')
    const calls = []
    globalThis.fetch = async url => {
      calls.push(url)
      return Response.json({ rows: [], total: 0, page: 1, page_size: 20 })
    }
    const signal = new AbortController().signal
    await api.fetchCameraConfiguration(2, signal, 'DAHAU', 'Macau', 'BestMart360')
    await api.fetchCameraConfiguration(1, signal, '', '', '')
    assert.equal(calls[0], '/api/camera-configuration?page=2&page_size=20&brand=DAHAU&region=Macau&company=BestMart360')
    assert.equal(calls[1], '/api/camera-configuration?page=1&page_size=20')
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('camera configuration exposes localized region and company filters', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { CameraConfiguration } = await server.ssrLoadModule('/src/components/CameraConfiguration.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, regionLabel, companyLabel] of [
      ['en', 'Filter by region', 'Filter by company'],
      ['zh-Hant', '按地區篩選', '按公司篩選'],
      ['zh-Hans', '按地区筛选', '按公司筛选'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(CameraConfiguration)))
      assert.ok(html.includes(regionLabel))
      assert.ok(html.includes(companyLabel))
      for (const value of ['Hong Kong', 'Macau', 'BestMart360', 'FoodVilla']) {
        assert.ok(html.includes(`value="${value}"`))
      }
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('manual capture sends the selected transport and verifies backend source evidence', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { captureCameraSnapshot } = await server.ssrLoadModule('/src/api.ts')
    const calls = []
    let source = 'rtsp'
    let stream = 'sub'
    globalThis.fetch = async (url, options) => {
      calls.push({ url, ...options, body: JSON.parse(options.body) })
      return new Response(new Blob(['jpeg'], { type: 'image/jpeg' }), {
        headers: { 'X-Capture-Source': source, 'X-Capture-Stream': stream },
      })
    }
    const result = await captureCameraSnapshot('001', 'Hong Kong', 2, { capture_source: 'rtsp', capture_stream: 'sub' })
    assert.deepEqual(calls[0].body, {
      shop_code: '001', region: 'Hong Kong', channel: 2, capture_source: 'rtsp', capture_stream: 'sub',
    })
    assert.equal(calls[0].headers['X-Requested-With'], 'XMLHttpRequest')
    assert.equal(result.source, 'rtsp')
    assert.equal(result.stream, 'sub')
    assert.equal(result.image.type, 'image/jpeg')

    source = 'snapshot_api'; stream = 'snapshot_api'
    await assert.rejects(captureCameraSnapshot('001', 'Hong Kong', 2, { capture_source: 'rtsp' }),
      error => error.code === 'snapshotSourceMismatch')
    const defaultResult = await captureCameraSnapshot('001', 'Hong Kong', 2)
    assert.equal(defaultResult.source, 'snapshot_api')
    assert.equal(defaultResult.stream, null)
    assert.deepEqual(calls.at(-1).body, { shop_code: '001', region: 'Hong Kong', channel: 2 })

    source = 'rtsp'; stream = 'main'
    await assert.rejects(captureCameraSnapshot('001', 'Hong Kong', 2, { capture_source: 'rtsp', capture_stream: 'sub' }),
      error => error.code === 'snapshotSourceMismatch')
    source = ''; stream = ''
    await assert.rejects(captureCameraSnapshot('001', 'Hong Kong', 2),
      error => error.code === 'snapshotSourceMismatch')
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('manual capture exposes localized RTSP selection without changing the default', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { ManualSnapshot } = await server.ssrLoadModule('/src/components/ManualSnapshot.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, method, rtsp] of [
      ['en', 'Capture method', 'RTSP live stream'],
      ['zh-Hant', '擷取方式', 'RTSP 即時串流'],
      ['zh-Hans', '抓取方式', 'RTSP 实时流'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(ManualSnapshot, {
        recorder: { shop: '001', region: 'Hong Kong', name: 'Shop', channels: 2 }, onClose() {},
      })))
      assert.ok(html.includes(method))
      assert.ok(html.includes(`<option value="rtsp">${rtsp}</option>`))
      assert.ok(html.includes('<option value="" selected="">'))
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('manual HTTP capture accepts RTSP only with explicit connection-fallback evidence', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { captureCameraSnapshot } = await server.ssrLoadModule('/src/api.ts')
    let fallback = ''
    let stream = 'main'
    globalThis.fetch = async () => new Response(new Blob(['jpeg'], { type: 'image/jpeg' }), {
      headers: { 'X-Capture-Source': 'rtsp', 'X-Capture-Stream': stream, 'X-Capture-Fallback': fallback },
    })
    const options = { capture_source: 'snapshot_api' }
    await assert.rejects(captureCameraSnapshot('001', 'Hong Kong', 2, options),
      error => error.code === 'snapshotSourceMismatch')
    fallback = 'http_connection'
    const result = await captureCameraSnapshot('001', 'Hong Kong', 2, options)
    assert.equal(result.source, 'rtsp')
    assert.equal(result.stream, 'main')
    stream = 'sub'
    assert.equal((await captureCameraSnapshot('001', 'Hong Kong', 2, options)).stream, 'sub')
    await assert.rejects(captureCameraSnapshot('001', 'Hong Kong', 2, { capture_source: 'rtsp', capture_stream: 'main' }),
      error => error.code === 'snapshotSourceMismatch')
    stream = 'invalid'
    await assert.rejects(captureCameraSnapshot('001', 'Hong Kong', 2, options),
      error => error.code === 'snapshotSourceMismatch')
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})
