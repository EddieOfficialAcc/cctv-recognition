import { useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { burstFrameUrl, evidenceUrl } from '../api'
import { Icon } from './Icon'
import { useLocale } from '../localization'
import { ImageLightbox } from './ImageLightbox'

export function EvidenceImage({ alt, thumbnail = false, zoomable = false, errorText, ...source }: {
  alt: string; thumbnail?: boolean; zoomable?: boolean; errorText?: string
} & ({ id: string; frameIndex?: number } | { src: string })) {
  const { t } = useLocale()
  const [failedSrc, setFailedSrc] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const src = 'src' in source ? source.src : source.frameIndex ? burstFrameUrl(source.id, source.frameIndex) : evidenceUrl(source.id)
  const image = <img src={src} alt={alt} loading={thumbnail ? 'lazy' : 'eager'} onError={() => setFailedSrc(src)} />
  return <div className={thumbnail ? 'evidence-thumbnail' : 'evidence-image'}>
    {failedSrc === src ? <span className="image-failure"><Icon name="image" />
      {!thumbnail && (errorText ?? t('evidenceError'))}</span> :
      zoomable && !thumbnail ? <button ref={trigger} type="button" className="image-zoom-trigger"
        aria-label={t('imageOpenZoom')} onClick={() => setOpen(true)}>{image}</button> : image}
    {open && createPortal(<ImageLightbox src={src} alt={alt}
      onClose={() => { setOpen(false); requestAnimationFrame(() => trigger.current?.focus()) }} />, document.body)}
  </div>
}
