import assert from 'node:assert/strict'
import test from 'node:test'
import { fetchStorageCapacity, fetchStorageHistory, fetchStorageStatus } from '../src/api.ts'
import { storagePlot } from '../src/storageChart.ts'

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

test('chart positions reflect actual time, retain changes and break across missing observations', () => {
  const samples = [
    { sampled_at: '2026-12-07T04:00:00Z', snapshot_count: 0 },
    { sampled_at: '2026-12-07T04:01:00Z', snapshot_count: 10 },
    { sampled_at: '2026-12-07T04:10:00Z', snapshot_count: 4 },
  ]
  const plot = storagePlot(samples, 'snapshot_count', 1)
  assert.equal(plot.paths.length, 2)
  assert.equal(plot.points[2].x, 690)
  assert.ok(plot.points[1].y < plot.points[2].y)
  assert.ok(Math.abs((plot.points[2].x - plot.points[1].x) / (plot.points[1].x - plot.points[0].x) - 9) < 1e-8)
  for (const value of [0, 42]) {
    const single = storagePlot([{ sampled_at: samples[0].sampled_at, snapshot_count: value }], 'snapshot_count', 24)
    assert.ok(Number.isFinite(single.points[0].y))
    assert.ok(single.maximum > single.minimum)
  }
})
