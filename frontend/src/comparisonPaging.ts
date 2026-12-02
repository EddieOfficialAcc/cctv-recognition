export function mergeComparisonItems<T extends { id: string }>(current: T[], next: T[]): T[] {
  const ids = new Set(current.map(item => item.id))
  const merged = [...current]
  for (const item of next) {
    if (!ids.has(item.id)) {
      ids.add(item.id)
      merged.push(item)
    }
  }
  return merged
}
