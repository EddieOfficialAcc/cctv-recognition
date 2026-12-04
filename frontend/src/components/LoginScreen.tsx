import { useState } from 'react'
import { authRequest, AuthError, type SessionUser } from '../api'
import { useLocale } from '../localization'
import { isLanguage, type MessageKey } from '../messages'
import { Icon } from './Icon'
import { Brand } from './Brand'

export function LoginScreen({ onLogin, sessionError }: { onLogin: (user: SessionUser) => void; sessionError: boolean }) {
  const { language, setLanguage, storageError, t } = useLocale()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [signup, setSignup] = useState(false)
  const [confirmation, setConfirmation] = useState('')
  const [registered, setRegistered] = useState(false)
  const [rememberMe, setRememberMe] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<MessageKey | null>(null)
  const [initialError, setInitialError] = useState(sessionError)

  return <div className="login-page">
    <header className="login-header">
      <div className="brand"><Brand /></div>
      <label className="language-selector"><span>{t('language')}</span>
        <select value={language} onChange={event => {
          if (isLanguage(event.target.value)) setLanguage(event.target.value)
        }}>
          <option value="en" lang="en">English</option>
          <option value="zh-Hant" lang="zh-Hant">繁體中文</option>
          <option value="zh-Hans" lang="zh-Hans">简体中文</option>
        </select>
      </label>
    </header>
    <main className="login-main">
      <div className="login-card">
        <div className="login-symbol"><Icon name="shield" size={25} /></div>
        <p className="eyebrow">{t('operationsWorkspace')}</p>
        <h1>{t(signup ? 'signupTitle' : 'loginTitle')}</h1>
        <p className="login-description">{t(signup ? 'signupDescription' : 'loginDescription')}</p>
        {registered && <p className="login-description" role="status">{t('signupSuccess')}</p>}
        {storageError && <div className="error-message" role="alert">{t('languageStorageError')}</div>}
        {(error || initialError) && <div className="error-message" role="alert">
          {t(error ?? 'loginServiceError')}
        </div>}
        <form className="login-form" onSubmit={event => {
          event.preventDefault()
          if (pending) return
          if (signup && password !== confirmation) {
            setError('signupMismatch')
            return
          }
          setPending(true); setError(null); setInitialError(false)
          if (signup) {
            void authRequest('signup', { username: username.trim(), password }).then(() => {
              setUsername(username.trim().toLowerCase())
              setPassword(''); setConfirmation(''); setSignup(false); setRegistered(true)
            }).catch(cause => {
              if (!(cause instanceof AuthError && [403, 409, 422, 429].includes(cause.status))) console.error('Signup request failed:', cause)
              setError(cause instanceof AuthError && cause.status === 409 ? 'signupUnavailable'
                : cause instanceof AuthError && cause.status === 422 ? 'signupValidation'
                  : cause instanceof AuthError && cause.status === 403 ? 'signupDisabled'
                    : cause instanceof AuthError && cause.status === 429 ? 'authRateLimited' : 'loginServiceError')
            }).finally(() => setPending(false))
            return
          }
          void authRequest('login', { username, password, remember_me: rememberMe }).then(() => authRequest('session')).then(profile => {
            setPassword(''); onLogin(profile)
          }).catch(cause => {
            if (!(cause instanceof AuthError && [401, 429].includes(cause.status))) console.error('Login request failed:', cause)
            setError(cause instanceof AuthError && cause.status === 401 ? 'loginInvalid'
              : cause instanceof AuthError && cause.status === 429 ? 'authRateLimited' : 'loginServiceError')
          }).finally(() => setPending(false))
        }}>
          <label>{t('loginUsername')}
            <input type={signup ? 'email' : 'text'} autoComplete="username" value={username} maxLength={64} required disabled={pending}
              placeholder={signup ? 'name@bestmart360.com' : undefined}
              pattern={signup ? '[a-zA-Z0-9._\\-]{1,48}@[bB][eE][sS][tT][mM][aA][rR][tT]360\\.[cC][oO][mM]' : undefined}
              aria-describedby={signup ? 'signup-hint' : undefined}
              onChange={event => setUsername(event.target.value)} />
          </label>
          <label>{t('loginPassword')}
            <input type="password" autoComplete={signup ? 'new-password' : 'current-password'} value={password}
              minLength={signup ? 12 : undefined} maxLength={256} required disabled={pending}
              aria-describedby={signup ? 'signup-hint' : undefined}
              onChange={event => setPassword(event.target.value)} />
          </label>
          {signup && <>
            <label>{t('signupConfirmPassword')}
              <input type="password" autoComplete="new-password" value={confirmation} minLength={12}
                maxLength={256} required disabled={pending} onChange={event => setConfirmation(event.target.value)} />
            </label>
            <p className="login-remember-hint" id="signup-hint">{t('signupValidation')}</p>
          </>}
          {!signup && <div>
            <label className="login-remember">
              <input type="checkbox" checked={rememberMe} disabled={pending} aria-describedby="remember-me-hint"
                onChange={event => setRememberMe(event.target.checked)} />
              {t('loginRememberMe')}
            </label>
            <p className="login-remember-hint" id="remember-me-hint">{t('loginRememberMeHint')}</p>
          </div>}
          <button type="submit" className="button primary" disabled={pending}>
            {t(signup ? pending ? 'signupCreating' : 'signupCreate' : pending ? 'loginSigningIn' : 'loginSignIn')}
          </button>
          <button type="button" className="button" disabled={pending} onClick={() => {
            setSignup(!signup); setPassword(''); setConfirmation(''); setError(null)
            setInitialError(false); setRegistered(false)
          }}>{t(signup ? 'signupBackToLogin' : 'signupCreate')}</button>
        </form>
      </div>
    </main>
    <footer className="login-footer">{t('internalOperations')} · {t('regions')}</footer>
  </div>
}
