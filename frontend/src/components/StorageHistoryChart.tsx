import { useState } from 'react'
import type { StorageSample } from '../api'
import { useLocale } from '../localization'
import { formatStorageBytes, storagePlot, type StorageMetric } from '../storageChart'

export function StorageHistoryChart({ samples, hours }: { samples: StorageSample[]; hours: number }) {
  const { t, language, formatDate } = useLocale()
  const [selectedAt, setSelectedAt] = useState<string | null>(null)
  const selectedIndex = samples.findIndex(sample => sample.sampled_at === selectedAt)
  const selected = selectedIndex < 0 ? samples.length - 1 : selectedIndex
  if (!samples.length) return <p className="storage-history-note">{t('storageHistoryEmpty')}</p>
  const sample = samples[selected]
  const metrics = [
    ['free_bytes', 'storageFree', 'free'],
    ['archive_bytes', 'storageArchive', 'archive'],
    ['snapshot_count', 'storageSnapshots', 'snapshots'],
  ] as const
  function format(value: number, metric: StorageMetric) {
    return metric === 'snapshot_count' ? Math.round(value).toLocaleString(language) : formatStorageBytes(value, language)
  }
  return <>
    <div className="storage-chart-grid">
      {metrics.map(([metric, label, color]) => {
        const plot = storagePlot(samples, metric, hours)
        const point = plot.points[selected]
        return <figure className={`storage-chart storage-chart-${color}`} key={metric}>
          <figcaption><span>{t(label)}</span><strong>{format(sample[metric], metric)}</strong></figcaption>
          <svg viewBox="0 0 720 190" role="img" aria-label={t('storageChartLabel', { metric: t(label) })}
            onPointerMove={event => {
              const x = (event.clientX - event.currentTarget.getBoundingClientRect().left) /
                event.currentTarget.getBoundingClientRect().width * 720
              const nearest = plot.points.reduce((best, current) => Math.abs(current.x - x) < Math.abs(best.x - x) ? current : best)
              setSelectedAt(samples[nearest.index].sampled_at)
            }} onPointerLeave={() => setSelectedAt(null)}>
            {[0, .5, 1].map(fraction => <g key={fraction}>
              <line className="storage-gridline" x1="90" x2="690" y1={20 + fraction * 130} y2={20 + fraction * 130} />
              <text x="80" y={24 + fraction * 130} textAnchor="end">
                {format(plot.maximum - fraction * (plot.maximum - plot.minimum), metric)}
              </text>
            </g>)}
            {plot.paths.map((path, index) => <path className="storage-line" d={path} key={index} />)}
            {plot.points.map(p => <circle className="storage-point" cx={p.x} cy={p.y} r="2.5" key={p.index} />)}
            <line className="storage-selection" x1={point.x} x2={point.x} y1="20" y2="150" />
            <circle className="storage-point selected" cx={point.x} cy={point.y} r="5" />
            <text x="90" y="180">{formatDate(new Date(plot.start).toISOString())}</text>
            <text x="690" y="180" textAnchor="end">{formatDate(new Date(plot.end).toISOString())}</text>
          </svg>
        </figure>
      })}
    </div>
    <div className="storage-sample-control">
      <label htmlFor="storage-sample">{t('storageInspectSample')}</label>
      <input id="storage-sample" type="range" min="0" max={samples.length - 1} value={selected}
        onChange={event => setSelectedAt(samples[Number(event.target.value)].sampled_at)} />
      <output htmlFor="storage-sample">{formatDate(sample.sampled_at, true)}</output>
    </div>
    <p className="storage-history-note">{t('storageChartHint')}</p>
    {samples.length === 1 && <p className="storage-history-note">{t('storageHistoryStarting')}</p>}
  </>
}
