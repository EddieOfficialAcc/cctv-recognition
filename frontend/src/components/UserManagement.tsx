import { useEffect, useState } from 'react'
import { ApiError, fetchUsers, saveUserPermissions, type UserAccount } from '../api'
import { useLocale } from '../localization'
import { Icon } from './Icon'

function UserRow({ user, self, busy, onSave }: {
  user: UserAccount; self: boolean; busy: boolean; onSave: (user: UserAccount) => void
}) {
  const { t } = useLocale()
  const [superuser, setSuperuser] = useState(user.is_superuser)
  const [active, setActive] = useState(user.is_active)
  return <tr>
    <th scope="row">{user.username}{self && <span className="cell-subtitle">{t('usersYou')}</span>}</th>
    <td><select aria-label={t('usersRoleFor', { username: user.username })} value={String(superuser)} disabled={self || busy}
      onChange={event => setSuperuser(event.target.value === 'true')}>
      <option value="false">{t('usersStandard')}</option><option value="true">{t('usersSuperuser')}</option>
    </select></td>
    <td><select aria-label={t('usersStatusFor', { username: user.username })} value={String(active)} disabled={self || busy}
      onChange={event => setActive(event.target.value === 'true')}>
      <option value="true">{t('usersActive')}</option><option value="false">{t('usersDisabled')}</option>
    </select></td>
    <td><button className="button secondary compact" disabled={self || busy || (superuser === user.is_superuser && active === user.is_active)}
      aria-label={t('usersSaveFor', { username: user.username })}
      onClick={() => onSave({ ...user, is_superuser: superuser, is_active: active })}>{t('usersSave')}</button></td>
  </tr>
}

export function UserManagement({ currentUsername }: { currentUsername: string }) {
  const { t } = useLocale()
  const [users, setUsers] = useState<UserAccount[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<'usersLoadError' | 'usersSaveError' | 'usersForbidden' | 'usersSelfChange' | null>(null)
  const [saved, setSaved] = useState(false)
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void fetchUsers(controller.signal).then(result => {
      if (!controller.signal.aborted) { setUsers(result); setLoading(false) }
    }).catch(cause => {
      if (!controller.signal.aborted) {
        console.error('Users could not be loaded:', cause)
        setError(cause instanceof ApiError && cause.code === 'usersForbidden' ? 'usersForbidden' : 'usersLoadError')
        setLoading(false)
      }
    })
    return () => controller.abort()
  }, [refresh])

  function reload() {
    setLoading(true); setError(null); setSaved(false); setRefresh(value => value + 1)
  }

  async function save(user: UserAccount) {
    if (busy) return
    setBusy(true); setError(null); setSaved(false)
    try {
      const updated = await saveUserPermissions(user)
      setUsers(previous => previous?.map(item => item.id === updated.id ? updated : item) ?? null)
      setSaved(true)
    } catch (cause) {
      console.error('User permissions could not be saved:', cause)
      setError(cause instanceof ApiError && (cause.code === 'usersForbidden' || cause.code === 'usersSelfChange')
        ? cause.code : 'usersSaveError')
    } finally {
      setBusy(false)
    }
  }

  return <>
    <div className="page-heading"><div><p className="eyebrow">{t('operationsWorkspace')}</p>
      <h1>{t('userManagement')}</h1><p className="page-description">{t('usersDescription')}</p></div>
      <button className="button secondary" onClick={reload} disabled={loading || busy}><Icon name="refresh" size={16} />{t('refresh')}</button>
    </div>
    <div className="coverage-banner"><Icon name="info" size={21} />
      <div><strong>{t('usersPermissionsTitle')}</strong><p>{t('usersPermissionsHint')}</p></div></div>
    {error && <div className="error-message rules-notice" role="alert">{t(error)}
      <button className="text-button" disabled={busy || loading} onClick={reload}>{t('tryAgain')}</button></div>}
    {saved && <p className="notice success-notice" role="status"><Icon name="check" size={18} />{t('usersSaved')}</p>}
    <section className="records-panel" aria-label={t('userManagement')}>
      {loading ? <div className="empty-state" role="status"><span className="spinner large" /><p>{t('usersLoading')}</p></div> :
        users && <div className="table-container user-table" role="region" aria-label={t('userManagement')} tabIndex={0} aria-busy={busy}>
          <table><thead><tr><th scope="col">{t('loginUsername')}</th><th scope="col">{t('usersRole')}</th>
            <th scope="col">{t('usersStatus')}</th><th scope="col">{t('actions')}</th></tr></thead>
            <tbody>{users.map(user => <UserRow key={`${user.id}-${user.is_active}-${user.is_superuser}-${refresh}`} user={user}
              self={user.username === currentUsername} busy={busy} onSave={value => { void save(value) }} />)}</tbody>
          </table>
        </div>}
    </section>
  </>
}
