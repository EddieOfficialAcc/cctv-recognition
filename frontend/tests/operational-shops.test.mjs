import assert from 'node:assert/strict'
import test from 'node:test'
import React, { act } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { Window } from 'happy-dom'
import { createServer } from 'vite'

test('shop API encodes filters and validates paginated shop responses', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { fetchOperationalShops } = await server.ssrLoadModule('/src/api.ts')
    const valid = { items: [{ code: '001', name: '' }], total: 1, page: 1, page_size: 20 }
    let response = valid
    const calls = []
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      return Response.json(response)
    }
    const signal = new AbortController().signal
    assert.deepEqual(await fetchOperationalShops('closed', 1, '  A&B 店  ', signal), valid)
    assert.equal(calls[0].url, '/api/operational-branches/shops?status=closed&page=1&page_size=20&search=A%26B+%E5%BA%97')
    assert.equal(calls[0].options.signal, signal)
    assert.equal(calls[0].options.cache, 'no-store')
    await fetchOperationalShops('active', 2, '  ', signal, 100)
    assert.equal(calls[1].url, '/api/operational-branches/shops?status=active&page=2&page_size=100')
    for (const invalid of [
      { ...valid, total: -1 }, { ...valid, total: 1.5 }, { ...valid, page: 0 },
      { ...valid, page: 1.5 }, { ...valid, page_size: 0 }, { ...valid, page_size: 101 },
      { ...valid, page_size: 1.5 }, { ...valid, items: null },
      { ...valid, items: [{ code: 1, name: '' }] }, { ...valid, items: [{ code: '001', name: null }] },
      { ...valid, total: 0 }, { ...valid, page_size: 1, items: [...valid.items, ...valid.items] },
    ]) {
      response = invalid
      await assert.rejects(fetchOperationalShops('active', 1, ''), error => error.code === 'responseError')
    }
    globalThis.fetch = async () => Response.json({ detail: 'Refresh required' }, { status: 503 })
    await assert.rejects(fetchOperationalShops('active', 1, ''), error => error.code === 'storageError')
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('shop list is localized and collapsed before any shop request', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { OperationalBranchShops } = await server.ssrLoadModule('/src/components/OperationalBranchShops.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, title] of [
      ['en', 'Operational and closed / inactive shops'],
      ['zh-Hant', '營運及已結業／非營運店舖'],
      ['zh-Hans', '运营及已结业／非运营店铺'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null, React.createElement(OperationalBranchShops, { refreshKey: 0 })))
      assert.ok(html.includes(title))
      assert.ok(html.includes('aria-expanded="false"'))
      assert.ok(!html.includes('<table'))
      assert.ok(!html.includes('<form'))
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('shop list loads on expand, searches, paginates, retries and refreshes the current tab', async () => {
  const window = new Window()
  const globals = ['window', 'document', 'navigator', 'HTMLElement', 'Event', 'MouseEvent', 'localStorage', 'IS_REACT_ACT_ENVIRONMENT']
  const saved = new Map(globals.map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  for (const key of globals) Object.defineProperty(globalThis, key, {
    configurable: true, writable: true, value: key === 'IS_REACT_ACT_ENVIRONMENT' ? true : key === 'window' ? window : window[key],
  })
  localStorage.setItem('cctv-inspection-language', 'en')
  const oldFetch = globalThis.fetch
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  let root
  const calls = []
  let unavailable = true
  let refreshed = false
  let shrink = false
  let hold = null
  let heldSignal
  try {
    const { createRoot } = await import('react-dom/client')
    const { OperationalBranches } = await server.ssrLoadModule('/src/components/OperationalBranches.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    globalThis.fetch = async (url, options) => {
      calls.push({ url, options })
      if (!url.includes('/shops?')) {
        if (url.endsWith('/refresh') && shrink) refreshed = true
        return Response.json({ configured: true, last_success_at: null, shop_count: 21, last_error: null })
      }
      const params = new URL(url, 'https://example.test').searchParams
      const status = params.get('status')
      const page = Number(params.get('page'))
      const pageSize = Number(params.get('page_size'))
      const query = params.get('search')
      if (hold && pageSize === 20) {
        heldSignal = options.signal
        await hold
      }
      if (unavailable) return Response.json({ detail: 'Refresh required' }, { status: 503 })
      const total = query === 'none' ? 0 : query ? 1 : status === 'active' ? refreshed ? 1 : 21 : refreshed ? 1 : 2
      const items = !total ? [] : status === 'active'
        ? [{ code: page === 2 ? '021' : '001', name: page === 2 ? 'Last shop' : '' }]
        : [{ code: '099', name: 'Inactive shop' }]
      return Response.json({ items, total, page, page_size: pageSize })
    }
    const host = document.createElement('div')
    document.body.append(host)
    root = createRoot(host)
    function Provider({ children }) {
      return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
    }
    const flush = async callback => {
      await act(async () => { callback?.(); await new Promise(resolve => setTimeout(resolve, 15)) })
    }
    const button = text => [...host.querySelectorAll('button')].find(item => item.textContent.includes(text))
    const shopCalls = () => calls.filter(call => call.url.includes('/shops?'))
    await flush(() => root.render(React.createElement(Provider, null, React.createElement(OperationalBranches))))
    assert.equal(shopCalls().length, 0)
    assert.ok(host.textContent.includes('Operational branch sync'))

    await flush(() => button('Operational and closed').click())
    assert.equal(shopCalls().length, 2)
    assert.ok(host.querySelector('[role="alert"]').textContent.includes('Refresh branches'))
    assert.ok(!host.textContent.includes('No shops match'))
    unavailable = false
    await flush(() => button('Refresh branches').click())
    assert.ok(button('Operational (21)'))
    assert.ok(button('Closed / inactive (2)'))
    assert.deepEqual([...host.querySelectorAll('tbody td')].map(cell => cell.textContent), ['001', '001'])
    assert.ok(host.textContent.includes('Shops missing from the API are not classified as closed / inactive.'))
    assert.ok(host.textContent.includes('Data is from the last successful sync.'))

    await flush(() => host.querySelector('[aria-label="Next page"]').click())
    assert.ok(host.textContent.includes('Last shop'))
    assert.ok(shopCalls().some(call => call.url.includes('status=active&page=2&page_size=20')))
    shrink = true
    await flush(() => button('Refresh branches').click())
    assert.ok(button('Operational (1)'))
    assert.ok(!host.textContent.includes('Last shop'))
    assert.ok(host.querySelector('[aria-label="Previous page"]').disabled)
    assert.ok(shopCalls().at(-2).url.includes('status=active&page=1&page_size=20'))
    await flush(() => button('Closed / inactive').click())
    assert.ok(host.textContent.includes('Inactive shop'))
    assert.ok(shopCalls().at(-2).url.includes('status=closed&page=1&page_size=20'))

    const input = host.querySelector('input[type="search"]')
    async function search(value) {
      await flush(() => {
        Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(input, value)
        input.dispatchEvent(new window.Event('input', { bubbles: true }))
      })
      await flush(() => host.querySelector('form').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true })))
    }
    await search('none')
    assert.ok(host.textContent.includes('No shops match'))
    assert.ok(host.textContent.includes('use Refresh branches if needed'))
    assert.equal(host.querySelector('tbody'), null)
    assert.ok(button('Closed / inactive (0)'))
    await search('')

    unavailable = true
    await flush(() => button('Refresh branches').click())
    assert.ok(host.querySelector('[role="alert"]').textContent.includes('not necessarily empty'))
    assert.ok(host.querySelector('[role="alert"]').textContent.includes('Refresh branches'))
    assert.ok(!host.textContent.includes('No shops match'))
    unavailable = false
    await flush(() => button('Try again').click())
    assert.ok(button('Closed / inactive (1)'))
    assert.equal(button('Closed / inactive').getAttribute('aria-pressed'), 'true')

    let release
    hold = new Promise(resolve => { release = resolve })
    await flush(() => button('Refresh branches').click())
    assert.ok(host.querySelector('[role="status"]').textContent.includes('Loading shops'))
    await flush(() => button('Operational and closed').click())
    assert.equal(heldSignal.aborted, true)
    hold = null
    await flush(release)
    const count = shopCalls().length
    await flush(() => button('Refresh branches').click())
    assert.equal(shopCalls().length, count)
    await flush(() => button('Operational and closed').click())
    assert.ok(host.textContent.includes('Inactive shop'))
  } finally {
    if (root) await act(async () => root.unmount())
    globalThis.fetch = oldFetch
    await server.close()
    await window.happyDOM.abort()
    for (const [key, descriptor] of saved) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor)
      else delete globalThis[key]
    }
  }
})
