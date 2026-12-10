import { useState } from 'react'
import { ApiError, createSupportTicket, type ComparisonBoardItem, type SupportDepartment, type SupportTicketName } from '../api'
import { useLocale } from '../localization'
import { Dialog } from './Dialog'

const departments = ['PRJ', 'ITD', 'LPD'] as const
const departmentKeys = { PRJ: 'ticketDepartmentPRJ', ITD: 'ticketDepartmentITD', LPD: 'ticketDepartmentLPD' } as const
const ticketNames = ['CCTV無訊號', 'CCTV畫面閃爍', 'CCTV畫面黑屏'] as const
const ticketKeys = {
  'CCTV無訊號': 'ticketNoSignal', 'CCTV畫面閃爍': 'ticketFlickering', 'CCTV畫面黑屏': 'ticketBlackScreen',
} as const

function suggestedTicketName(reasons: string[]): SupportTicketName | '' {
  const text = reasons.join(' ').toLowerCase()
  if (/\b(?:not|without|neither|cannot|can't|no evidence of)\b|沒有|没有|未見|未见|無閃爍|无闪烁/.test(text)) return ''
  const matches = [
    [/\bno signal\b|無訊號|无信号/, 'CCTV無訊號'],
    [/\bflicker(?:ing|s)?\b|閃爍|闪烁/, 'CCTV畫面閃爍'],
    [/\b(?:black (?:screen|feed|image)|(?:screen|feed|image) (?:is )?(?:fully |completely )?black)\b|黑屏|黑畫面|黑画面|全黑/, 'CCTV畫面黑屏'],
  ] as const
  const found = matches.filter(([pattern]) => pattern.test(text))
  return found.length === 1 ? found[0][1] : ''
}

export function SupportTicketDialog({ item, onClose, onCreated }: {
  item: ComparisonBoardItem; onClose: () => void; onCreated: (id: string) => void
}) {
  const { t, checkExplanation } = useLocale()
  const flagged = item.checks.filter(check => check.status === 'flagged')
  const reasons = flagged.map(check =>
    checkExplanation({ analyzer_version: item.analyzer_version, captured_at: item.captured_at }, check))
  const [name, setName] = useState<SupportTicketName | ''>(() => {
    const raw = flagged.filter(check => check.category === 'signal').flatMap(check => {
      try {
        const value: unknown = JSON.parse(check.explanation)
        if (typeof value !== 'object' || value === null) return []
        return Object.values(value).filter((entry): entry is string => typeof entry === 'string')
      } catch {
        return [check.explanation]
      }
    })
    return suggestedTicketName(raw)
  })
  const [description, setDescription] = useState(() =>
    `${item.shop_code} / CH${String(item.channel).padStart(2, '0')} · ${item.camera_name}\n${reasons.join('\n')}`)
  const [department, setDepartment] = useState<SupportDepartment>('PRJ')
  const [related, setRelated] = useState<SupportDepartment[]>([])
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<'unconfirmed' | 'status' | null>(null)
  const [created, setCreated] = useState(false)

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (!name || busy || created || failure === 'status') return
    setBusy(true); setFailure(null)
    try {
      await createSupportTicket(item.id, { name, description, department, related_departments: related })
      setCreated(true)
      onCreated(item.id)
    } catch (error) {
      console.error('Support ticket submission was not confirmed:', error)
      setFailure(error instanceof ApiError && error.code === 'ticketStatusSaveError' ? 'status' : 'unconfirmed')
    } finally {
      setBusy(false)
    }
  }

  return <Dialog title={t('ticketTitle')} subtitle={`${item.shop_code} / CH${item.channel}`}
    onClose={onClose} busy={busy}>
    <form className="dialog-body ticket-form" id="dialog-description" onSubmit={event => void submit(event)}>
      <p className="field-hint">{t(item.has_previous ? 'ticketPairHint' : 'ticketHint')}</p>
      <label>{t('ticketProblem')}<select required value={name} disabled={busy || created}
        onChange={event => setName(event.target.value as SupportTicketName | '')}>
        <option value="">{t('ticketSelect')}</option>
        {ticketNames.map(value => <option key={value} value={value}>{t(ticketKeys[value])}</option>)}
      </select></label>
      <label>{t('ticketDescription')}<textarea required maxLength={4000} value={description} disabled={busy || created}
        onChange={event => setDescription(event.target.value)} /></label>
      <label>{t('ticketResponsible')}<select value={department} disabled={busy || created}
        onChange={event => {
          const value = event.target.value as SupportDepartment
          setDepartment(value); setRelated(current => current.filter(entry => entry !== value))
        }}>
        {departments.map(value => <option key={value} value={value}>{t(departmentKeys[value])}</option>)}
      </select></label>
      <fieldset disabled={busy || created}><legend>{t('ticketRelated')}</legend>
        {departments.filter(value => value !== department).map(value => <label key={value} className="ticket-option">
          <input type="checkbox" checked={related.includes(value)} onChange={event =>
            setRelated(current => event.target.checked ? [...current, value] : current.filter(entry => entry !== value))} />
          {t(departmentKeys[value])}
        </label>)}
      </fieldset>
      {failure && <p className="error-message" role="alert">{t(failure === 'status' ? 'ticketStatusSaveError' : 'ticketUnconfirmed')}</p>}
      {created && <p role="status">{t('ticketCreated')}</p>}
      <button className="button primary" type="submit" disabled={!name || !description.trim() || busy || created || failure === 'status'}>
        {busy ? t('ticketSubmitting') : t('ticketCreate')}
      </button>
    </form>
  </Dialog>
}
