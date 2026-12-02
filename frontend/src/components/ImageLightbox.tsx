import { useCallback, useEffect, useRef, useState, type PointerEvent } from 'react'
import { useLocale } from '../localization'

type Point = { x: number; y: number }
type View = { scale: number; rotation: number; translate: Point }
const clamp = (value: number) => Math.min(8, Math.max(0.25, value))
const initialView: View = { scale: 1, rotation: 0, translate: { x: 0, y: 0 } }

export function ImageLightbox({ src, alt, downloadName, onClose }: {
  src: string; alt: string; downloadName?: string; onClose: () => void
}) {
  const { t } = useLocale()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const imageRef = useRef<HTMLImageElement>(null)
  const pointers = useRef(new Map<number, Point>())
  const [view, setView] = useState<View>(initialView)
  const [failedSrc, setFailedSrc] = useState<string | null>(null)

  const fit = useCallback((rotation?: number) => {
    const image = imageRef.current
    const dialog = dialogRef.current
    if (!image || !dialog || !image.naturalWidth || !image.naturalHeight) return
    setView(current => {
      const angle = rotation ?? current.rotation
      const sideways = angle % 180 !== 0
      const width = sideways ? image.naturalHeight : image.naturalWidth
      const height = sideways ? image.naturalWidth : image.naturalHeight
      return { ...current, rotation: angle, scale: clamp(Math.min(dialog.clientWidth / width, dialog.clientHeight / height)),
        translate: { x: 0, y: 0 } }
    })
  }, [])
  const zoom = useCallback((factor: number, point: Point = { x: 0, y: 0 }) => {
    setView(current => {
      const scale = clamp(current.scale * factor)
      const ratio = scale / current.scale
      return { ...current, scale, translate: {
        x: point.x - (point.x - current.translate.x) * ratio,
        y: point.y - (point.y - current.translate.y) * ratio,
      } }
    })
  }, [])
  const relative = useCallback((x: number, y: number): Point => {
    const rect = dialogRef.current?.getBoundingClientRect()
    return rect ? { x: x - rect.left - rect.width / 2, y: y - rect.top - rect.height / 2 } : { x: 0, y: 0 }
  }, [])
  useEffect(() => {
    const dialog = dialogRef.current
    dialog?.showModal()
    return () => dialog?.close()
  }, [])
  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog) return
    const wheel = (event: WheelEvent) => {
      event.preventDefault()
      zoom(Math.exp(-event.deltaY * 0.002), relative(event.clientX, event.clientY))
    }
    dialog.addEventListener('wheel', wheel, { passive: false })
    return () => dialog.removeEventListener('wheel', wheel)
  }, [relative, zoom])

  function move(event: PointerEvent<HTMLDivElement>) {
    const previous = pointers.current.get(event.pointerId)
    if (!previous) return
    const before = [...pointers.current.values()]
    pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY })
    const after = [...pointers.current.values()]
    if (after.length === 1) {
      setView(current => ({ ...current, translate: {
        x: current.translate.x + event.clientX - previous.x, y: current.translate.y + event.clientY - previous.y,
      } }))
    } else if (after.length === 2) {
      const distance = (points: Point[]) => Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y)
      const oldCenter = relative((before[0].x + before[1].x) / 2, (before[0].y + before[1].y) / 2)
      const newCenter = relative((after[0].x + after[1].x) / 2, (after[0].y + after[1].y) / 2)
      const oldDistance = distance(before)
      if (!oldDistance) return
      setView(current => {
        const scale = clamp(current.scale * distance(after) / oldDistance)
        const ratio = scale / current.scale
        return { ...current, scale, translate: {
          x: newCenter.x - (oldCenter.x - current.translate.x) * ratio,
          y: newCenter.y - (oldCenter.y - current.translate.y) * ratio,
        } }
      })
    }
  }
  function actualSize() { setView(current => ({ ...current, scale: 1, translate: { x: 0, y: 0 } })) }
  return <dialog ref={dialogRef} className="image-lightbox" aria-label={alt}
    onCancel={event => { event.preventDefault(); event.stopPropagation(); onClose() }}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); onClose() }
      else if (event.key === '+' || event.key === '=') { event.preventDefault(); zoom(1.25) }
      else if (event.key === '-') { event.preventDefault(); zoom(1 / 1.25) }
      else if (event.key === '0') { event.preventDefault(); actualSize() }
    }}>
    <div className="image-lightbox-stage"
      onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); pointers.current.set(event.pointerId, { x: event.clientX, y: event.clientY }) }}
      onPointerMove={move}
      onPointerUp={event => pointers.current.delete(event.pointerId)}
      onPointerCancel={event => pointers.current.delete(event.pointerId)}
      onDoubleClick={() => { if (Math.abs(view.scale - 1) < 0.001) fit(); else actualSize() }}>
      <img ref={imageRef} src={src} alt={alt} draggable={false} onLoad={() => fit(0)} onError={() => setFailedSrc(src)}
        style={{ transform: `translate(${view.translate.x}px, ${view.translate.y}px) scale(${view.scale}) rotate(${view.rotation}deg)` }} />
    </div>
    {failedSrc === src && <p className="image-lightbox-error" role="alert">{t('evidenceError')}</p>}
    <p className="image-lightbox-hint">{t('imageZoomHint')}</p>
    <div className="image-lightbox-toolbar">
      <button type="button" aria-label={t('imageZoomOut')} title={t('imageZoomOut')} onClick={() => zoom(1 / 1.25)}>−</button>
      <span>{Math.round(view.scale * 100)}%</span>
      <button type="button" aria-label={t('imageZoomIn')} title={t('imageZoomIn')} onClick={() => zoom(1.25)}>+</button>
      <button type="button" aria-label={t('imageActualSize')} title={t('imageActualSize')} onClick={actualSize}>100%</button>
      <button type="button" aria-label={t('imageFit')} title={t('imageFit')} onClick={() => fit()}>↔</button>
      <button type="button" aria-label={t('imageRotateLeft')} title={t('imageRotateLeft')}
        onClick={() => setView(current => ({ ...current, rotation: (current.rotation + 270) % 360 }))}>↶</button>
      <button type="button" aria-label={t('imageRotateRight')} title={t('imageRotateRight')}
        onClick={() => setView(current => ({ ...current, rotation: (current.rotation + 90) % 360 }))}>↷</button>
      <a href={src} download={downloadName ?? ''} aria-label={t('reportEvidence')} title={t('reportEvidence')}>↓</a>
      <button type="button" aria-label={t('closeDialog')} title={t('closeDialog')} onClick={onClose}>×</button>
    </div>
  </dialog>
}
