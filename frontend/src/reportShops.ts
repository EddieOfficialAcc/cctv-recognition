import { useEffect, useState } from 'react'
import { fetchCameraConfiguration, type CameraConfiguration } from './api'

export type ShopDetails = { name: string | null; company: string | null; brand?: string | null }
export const shopKey = (code: string, region: string) => JSON.stringify([code.trim(), region.trim()])

export function groupByShop<T extends { shop_code: string; region: string }>(items: T[]) {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const key = shopKey(item.shop_code, item.region)
    const group = groups.get(key)
    if (group) group.push(item)
    else groups.set(key, [item])
  }
  return [...groups.entries()]
}

export function matchesReportSearch(item: { shop_code: string; region: string; channel: number },
  shops: Map<string, ShopDetails>, search: string) {
  const query = search.trim().toLocaleLowerCase()
  if (!query) return true
  if (/^\d+$/.test(query)) return item.channel > 0 && String(item.channel) === query
  const name = shops.get(shopKey(item.shop_code, item.region))?.name?.toLocaleLowerCase()
  return Boolean(name?.includes(query))
}

export function matchesTargetSearch(item: { shop_code: string; region: string; channel: number; camera_name: string; recorder_index?: number },
  shops: Map<string, ShopDetails>, search: string) {
  const query = search.trim().toLocaleLowerCase()
  if (!query) return true
  const name = shops.get(shopKey(item.shop_code, item.region))?.name?.toLocaleLowerCase()
  const numeric = /^\d+$/.test(query)
  const shop = item.shop_code.toLocaleLowerCase()
  if (numeric) return shop === query || (item.channel > 0 && String(item.channel) === query)
  const recorderQuery = query.replace(/\s+/g, '')
  return shop.includes(query) || Boolean(name?.includes(query)) ||
    item.camera_name.toLocaleLowerCase().includes(query) ||
    (item.recorder_index !== undefined &&
      [`recorder${item.recorder_index}`, `录像机${item.recorder_index}`, `錄影機${item.recorder_index}`]
        .some(value => /\d/.test(recorderQuery) ? value === recorderQuery : value.includes(recorderQuery)))
}

export function reportCameraName(channel: number, cameraName: string | null | undefined) {
  return cameraName?.trim() || (channel > 0 ? String(channel) : '—')
}

export function resolveReportShops(rows: CameraConfiguration[]): Map<string, ShopDetails> {
  const groups = new Map<string, CameraConfiguration[]>()
  for (const row of rows) {
    if (!row.shop_code?.trim() || !row.region?.trim()) continue
    const key = shopKey(row.shop_code, row.region)
    groups.set(key, [...(groups.get(key) ?? []), row])
  }
  const result = new Map<string, ShopDetails>()
  for (const [key, group] of groups) {
    const unique = (field: 'shop_name' | 'company' | 'brand') => {
      const values = new Set(group.map(row => row[field]?.trim() || null))
      return values.size === 1 ? [...values][0] : null
    }
    result.set(key, { name: unique('shop_name'), company: unique('company'), brand: unique('brand') })
  }
  return result
}

export async function fetchReportShops(signal: AbortSignal) {
  const first = await fetchCameraConfiguration(1, signal, '', '', '', 100)
  const pages = Math.ceil(first.total / first.page_size)
  const rest = await Promise.all(Array.from({ length: Math.max(0, pages - 1) }, (_, index) =>
    fetchCameraConfiguration(index + 2, signal, '', '', '', 100)))
  return resolveReportShops([first, ...rest].flatMap(page => page.rows))
}

export function useReportShops(enabled: boolean) {
  const [shops, setShops] = useState<Map<string, ShopDetails> | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [refresh, setRefresh] = useState(0)
  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    void fetchReportShops(controller.signal).then(result => {
      if (!controller.signal.aborted) {
        setShops(result)
        setError(null)
      }
    }).catch(cause => {
      if (controller.signal.aborted) return
      console.error('Report shop details failed to load:', cause)
      setShops(new Map())
      setError(cause instanceof Error ? cause : new Error(String(cause)))
    })
    return () => controller.abort()
  }, [enabled, refresh])
  return { shops: shops ?? new Map<string, ShopDetails>(), loading: shops === null && !error, error,
    retry: () => { setShops(null); setError(null); setRefresh(value => value + 1) } }
}
