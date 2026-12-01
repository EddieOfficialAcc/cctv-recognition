import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'

test('user management validates account responses and sends only editable permission fields', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  const oldFetch = globalThis.fetch
  try {
    const { fetchUsers, saveUserPermissions, ApiError } = await server.ssrLoadModule('/src/api.ts')
    const user = { id: 'user-id', username: 'operator', is_active: false, is_superuser: true }
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/users')
      assert.equal(options.cache, 'no-store')
      return Response.json([user])
    }
    assert.deepEqual(await fetchUsers(new AbortController().signal), [user])
    globalThis.fetch = async (url, options) => {
      assert.equal(url, '/api/users/user-id')
      assert.equal(options.method, 'PUT')
      assert.equal(options.headers['X-Requested-With'], 'XMLHttpRequest')
      assert.deepEqual(JSON.parse(options.body), { is_active: false, is_superuser: true })
      return Response.json(user)
    }
    assert.deepEqual(await saveUserPermissions(user), user)
    globalThis.fetch = async () => Response.json([{ ...user, is_superuser: 'true' }])
    await assert.rejects(fetchUsers(new AbortController().signal),
      error => error instanceof ApiError && error.code === 'responseError')
    globalThis.fetch = async () => Response.json({ detail: 'Superuser access required.' }, { status: 403 })
    await assert.rejects(saveUserPermissions(user), error => error instanceof ApiError && error.code === 'usersForbidden')
  } finally {
    globalThis.fetch = oldFetch
    await server.close()
  }
})
