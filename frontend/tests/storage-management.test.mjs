import assert from 'node:assert/strict'
import test from 'node:test'
import { fetchStorageCapacity, fetchStorageStatus } from '../src/api.ts'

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
    response = { ...capacity, archive_bytes: 9, batch_bytes: 3, manual_bytes: 2, other_bytes: 4, file_count: 3 }
    assert.equal((await fetchStorageStatus(signal)).archive_bytes, 9)
    assert.equal(url, '/api/storage')
    await fetchStorageStatus(signal, true)
    assert.equal(url, '/api/storage?refresh=true')
    response = { ...capacity, status: 'unknown' }
    await assert.rejects(fetchStorageCapacity(signal), error => error.code === 'responseError')
    response = { ...capacity, archive_bytes: -1, batch_bytes: 3, manual_bytes: 2, other_bytes: 4, file_count: 3 }
    await assert.rejects(fetchStorageStatus(signal), error => error.code === 'responseError')
  } finally {
    globalThis.fetch = oldFetch
  }
})
