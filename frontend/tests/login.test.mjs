import assert from 'node:assert/strict'
import test from 'node:test'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'

test('login offers an opt-in remembered session in every language with password-manager autofill', async () => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  const oldStorage = globalThis.localStorage
  try {
    const { LoginScreen } = await server.ssrLoadModule('/src/components/LoginScreen.tsx')
    const { LocaleContext, useLanguageState } = await server.ssrLoadModule('/src/localization.ts')
    for (const [language, label, signupLabel] of [
      ['en', 'Remember me for 30 days', 'Create account'],
      ['zh-Hant', '記住我 30 天', '建立帳戶'],
      ['zh-Hans', '记住我 30 天', '创建账户'],
    ]) {
      globalThis.localStorage = { getItem: () => language }
      function Provider({ children }) {
        return React.createElement(LocaleContext.Provider, { value: useLanguageState() }, children)
      }
      const html = renderToStaticMarkup(React.createElement(Provider, null,
        React.createElement(LoginScreen, { onLogin() {}, sessionError: false })))
      assert.ok(html.includes(label))
      assert.ok(html.includes(signupLabel))
      assert.match(html, /BEST MART <span class="brand-accent">360°<\/span>/)
      assert.ok(html.includes('RetailVision ·'))
      assert.match(html, /type="checkbox"[^>]*aria-describedby="remember-me-hint"/)
      assert.doesNotMatch(html, /type="checkbox"[^>]*checked/)
      assert.match(html, /autoComplete="current-password"/)
    }
  } finally {
    if (oldStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = oldStorage
    await server.close()
  }
})

test('signup sends credentials without privileges and surfaces registration failures', async () => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { authRequest, AuthError } = await server.ssrLoadModule('/src/api.ts')
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/auth/signup')
      assert.equal(options.method, 'POST')
      assert.equal(options.headers['X-Requested-With'], 'XMLHttpRequest')
      assert.deepEqual(JSON.parse(options.body), { username: 'operator@bestmart360.com', password: 'correct password' })
      return Response.json({ username: 'operator@bestmart360.com' }, { status: 201 })
    }
    await authRequest('signup', { username: 'operator@bestmart360.com', password: 'correct password' })
    for (const status of [403, 409, 422, 429, 503]) {
      globalThis.fetch = async () => new Response(null, { status })
      await assert.rejects(authRequest('signup', { username: 'operator@bestmart360.com', password: 'correct password' }),
        error => error instanceof AuthError && error.status === status)
    }
    globalThis.fetch = async () => Response.json({ status: 'ok' }, { status: 201 })
    await assert.rejects(authRequest('signup', { username: 'operator@bestmart360.com', password: 'correct password' }),
      error => error instanceof AuthError && error.status === 0)
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})

test('login API sends the selected remember-me value and keeps authentication errors explicit', async () => {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { authRequest, AuthError } = await server.ssrLoadModule('/src/api.ts')
    for (const remember_me of [false, true]) {
      globalThis.fetch = async (url, options) => {
        assert.equal(url, '/api/auth/login')
        assert.equal(options.method, 'POST')
        assert.equal(options.headers['X-Requested-With'], 'XMLHttpRequest')
        assert.deepEqual(JSON.parse(options.body), { username: 'operator', password: 'test-password', remember_me })
        return Response.json({ username: 'operator' })
      }
      await authRequest('login', { username: 'operator', password: 'test-password', remember_me })
    }
    globalThis.fetch = async () => Response.json({ username: 'operator', is_superuser: false })
    assert.deepEqual(await authRequest('session'), { username: 'operator', is_superuser: false })
    globalThis.fetch = async () => Response.json({ username: 'operator' })
    await assert.rejects(authRequest('session'), error => error instanceof AuthError && error.status === 0)
    globalThis.fetch = async () => new Response(null, { status: 401 })
    await assert.rejects(authRequest('login', { username: 'operator', password: 'wrong', remember_me: true }),
      error => error instanceof AuthError && error.status === 401)
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})
