import type { AnalysisItem, InspectionItem, InspectionRun } from './api'
import { matchesTargetSearch, shopKey, type ShopDetails } from './reportShops'

export function filterBatchRuns(runs: InspectionRun[], source: string, schedule: string, status: string, from: string, to: string) {
  return runs.filter(run => {
    const date = run.started_at ? new Date(new Date(run.started_at).getTime() + 8 * 3600000).toISOString().slice(0, 10) : run.run_date
    return (!source || (source === 'scheduled' ? Boolean(run.schedule_name) : !run.schedule_name)) &&
      (!schedule || run.schedule_name === schedule) && (!status || run.status === status) &&
      (!from || date >= from) && (!to || date <= to)
  }).sort((a, b) => (b.started_at ?? b.run_date).localeCompare(a.started_at ?? a.run_date))
}

export function filterBatchSnapshots(items: InspectionItem[], analysis: Map<string, AnalysisItem>,
  shops: Map<string, ShopDetails>, search: string, status: string) {
  return items.filter(item => {
    if (!item.has_evidence || !matchesTargetSearch(item, shops, search)) return false
    const job = analysis.get(item.id)
    if (status === 'not_analyzed') return !job
    if (status === 'flagged') return job?.record?.outcome === 'flagged'
    if (status === 'unreviewed') return job?.record?.review_status === 'new'
    return !status || job?.status === status
  }).sort((a, b) => shopKey(a.shop_code, a.region).localeCompare(shopKey(b.shop_code, b.region)) ||
    (a.recorder_index ?? 0) - (b.recorder_index ?? 0) || a.channel - b.channel)
}

export function groupBatchSnapshots(items: InspectionItem[]) {
  const groups = new Map<string, InspectionItem[]>()
  for (const item of items) {
    const key = shopKey(item.shop_code, item.region)
    const group = groups.get(key)
    if (group) group.push(item)
    else groups.set(key, [item])
  }
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b))
}
