import type { StorageSample } from './api'

export function formatStorageBytes(bytes: number, language: string) {
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB']
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1 }
  return `${new Intl.NumberFormat(language, { maximumFractionDigits: 2 }).format(value)} ${units[unit]}`
}

export type StorageMetric = 'free_bytes' | 'archive_bytes' | 'snapshot_count'

export function storagePlot(samples: StorageSample[], metric: StorageMetric, hours: number) {
  const values = samples.map(sample => sample[metric])
  const low = Math.min(...values)
  const high = Math.max(...values)
  const padding = Math.max((high - low) * .15, high * .001, 1)
  const minimum = Math.max(0, low - padding)
  const maximum = high + padding
  const end = Date.parse(samples[samples.length - 1].sampled_at)
  const start = end - hours * 3600_000
  const gap = Math.max(60, Math.ceil(hours * 60 / 240) * 60) * 2000
  const points = samples.map((sample, index) => ({
    x: 90 + (Date.parse(sample.sampled_at) - start) / (end - start) * 600,
    y: 150 - (sample[metric] - minimum) / (maximum - minimum) * 130,
    index,
  }))
  const paths: string[] = []
  for (const point of points) {
    const disconnected = point.index === 0 ||
      Date.parse(samples[point.index].sampled_at) - Date.parse(samples[point.index - 1].sampled_at) > gap
    if (disconnected) paths.push(`M${point.x},${point.y}`)
    else paths[paths.length - 1] += ` L${point.x},${point.y}`
  }
  return { points, paths, minimum, maximum, start, end }
}
