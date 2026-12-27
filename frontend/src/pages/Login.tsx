import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import type { User } from '../api'
import { ApiError, getCaptcha, signIn } from '../api'
import Logo from '../components/Logo'

const LABEL = 'mb-2 block text-[11px] font-semibold tracking-[0.2em] text-stone-400 uppercase'
const INPUT =
  'w-full border-0 border-b border-stone-600 bg-transparent px-0 py-2.5 text-base text-white outline-none transition placeholder:text-stone-600 focus:border-sun'

export default function Login({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [shown, setShown] = useState(false)
  const [captcha, setCaptcha] = useState<{ id: string; image: string } | null>(null)
  const [answer, setAnswer] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)

  const newCaptcha = useCallback(() => {
    setAnswer('')
    getCaptcha().then(setCaptcha, () => setErrors({ '': 'Cannot reach the Astra Analyzer server.' }))
  }, [])
  useEffect(newCaptcha, [newCaptcha])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setErrors({})
    try {
      onSignedIn(await signIn({ email, password, captchaId: captcha?.id ?? '', captchaAnswer: answer }))
    } catch (reason) {
      const found = reason instanceof ApiError ? reason.errors : [{ field: '', message: 'Could not sign in.' }]
      setErrors(Object.fromEntries(found.map((error) => [error.field, error.message])))
      newCaptcha() // each picture code works once
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="relative min-h-screen overflow-hidden bg-[#1a1513] text-white">
      {/* The picture: frontend/public/login.jpg. Without the file, the glow behind it shows. */}
      <div className="absolute inset-y-0 right-0 hidden w-[58%] lg:block" aria-hidden="true">
        <div className="absolute inset-0 bg-[radial-gradient(60%_55%_at_55%_45%,#5a4326_0%,#2a211c_55%,#1a1513_100%)]" />
        <Logo className="absolute top-1/2 left-1/2 h-[46vmin] w-[46vmin] -translate-x-1/2 -translate-y-1/2 opacity-15" />
        <img src="/login.jpg" alt="" className="absolute inset-0 h-full w-full object-cover" onError={(event) => (event.currentTarget.style.display = 'none')} />
        <div className="absolute inset-0 bg-[linear-gradient(90deg,#1a1513_0%,rgb(26_21_19/0.55)_22%,transparent_48%),linear-gradient(0deg,#1a1513_0%,transparent_22%)]" />
      </div>
      <div className="absolute inset-0 bg-[radial-gradient(40%_50%_at_38%_55%,rgb(120_88_48/0.28),transparent)]" aria-hidden="true" />

      <div className="relative mx-auto flex min-h-screen max-w-[1500px] flex-col px-8 py-10 sm:px-16 lg:px-[14%]">
        <div className="flex items-center gap-3">
          <Logo className="h-9 w-9" />
          <div>
            <div className="text-xl leading-none font-bold tracking-wide">ASTRA</div>
            <div className="mt-1 text-xs tracking-wide text-emerald-200/60">by Finvesco · Statement Analyzer</div>
          </div>
        </div>

        <div className="my-auto max-w-xl py-12">
          <div className="text-xs font-semibold tracking-[0.3em] text-sun uppercase">Clarity in every statement</div>
          <h1 className="mt-5 text-5xl leading-[1.08] font-bold tracking-tight sm:text-6xl">
            Every statement,
            <span className="block text-sun">read and explained.</span>
          </h1>

          <form onSubmit={submit} className="mt-12 max-w-[26rem] space-y-7" noValidate>
            <div>
              <label htmlFor="email" className={LABEL}>Work email</label>
              <input id="email" type="email" autoComplete="username" required autoFocus className={INPUT} value={email} onChange={(event) => setEmail(event.target.value)} />
            </div>
            <div>
              <label htmlFor="password" className={LABEL}>Password</label>
              <div className="relative">
                <input id="password" type={shown ? 'text' : 'password'} autoComplete="current-password" required className={`${INPUT} pr-10`} value={password} onChange={(event) => setPassword(event.target.value)} aria-describedby={errors.password ? 'password-error' : undefined} />
                <button type="button" onClick={() => setShown(!shown)} aria-label={shown ? 'Hide the password' : 'Show the password'} aria-pressed={shown} className="absolute top-1/2 right-0 -translate-y-1/2 cursor-pointer p-1.5 text-stone-500 hover:text-stone-200">
                  <svg viewBox="0 0 24 24" className="h-5 w-5 fill-none stroke-current" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M2 12s3.600-7 10-7 10 7 10 7-3.600 7-10 7-10-7-10-7Z" />
                    <circle cx="12" cy="12" r="3" />
                    {shown && <path d="m4 4 16 16" />}
                  </svg>
                </button>
              </div>
              {errors.password && <p id="password-error" role="alert" className="mt-2 text-sm text-[#ff9d8a]">{errors.password}</p>}
            </div>
            {captcha?.image && (
              <div>
                <label htmlFor="code" className={LABEL}>Type the code in the picture</label>
                <div className="flex items-center gap-3">
                  <img src={captcha.image} alt="Picture code" width={180} height={60} className="rounded-lg" />
                  <button type="button" onClick={newCaptcha} aria-label="Show another picture" title="Show another picture" className="cursor-pointer rounded-lg bg-white/10 p-3 text-stone-200 transition hover:bg-white/20">
                    <svg viewBox="0 0 24 24" className="h-4 w-4 fill-none stroke-current" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M20 11a8 8 0 0 0-14.900-3M4 4v4h4M4 13a8 8 0 0 0 14.900 3M20 20v-4h-4" />
                    </svg>
                  </button>
                </div>
                <input id="code" inputMode="text" autoComplete="off" autoCapitalize="characters" spellCheck={false} maxLength={5} required placeholder="5 letters or numbers" className={`${INPUT} mt-3 tracking-[0.3em] placeholder:tracking-[0.2em]`} value={answer} onChange={(event) => setAnswer(event.target.value)} aria-describedby={errors.captchaAnswer ? 'code-error' : undefined} />
                {errors.captchaAnswer && <p id="code-error" role="alert" className="mt-2 text-sm text-[#ff9d8a]">{errors.captchaAnswer}</p>}
              </div>
            )}
            {Object.entries(errors).filter(([field]) => field !== 'password' && field !== 'captchaAnswer').map(([field, message]) => (
              <p key={field} role="alert" className="text-sm text-[#ff9d8a]">{message}</p>
            ))}
            <button type="submit" disabled={busy} className="flex w-full cursor-pointer items-center justify-center gap-2 rounded-full bg-[#e8b54d] px-6 py-3.5 text-base font-semibold text-stone-900 transition hover:bg-[#f0c264] focus-visible:ring-3 focus-visible:ring-sun/40 focus-visible:outline-none disabled:cursor-wait disabled:opacity-60">
              {busy ? 'Signing in…' : 'Sign in'} <span aria-hidden="true">→</span>
            </button>
          </form>

          <p className="mt-7 flex max-w-[26rem] gap-2.5 text-sm leading-relaxed text-stone-400">
            <svg viewBox="0 0 24 24" className="mt-0.5 h-4 w-4 shrink-0 fill-none stroke-current" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
              <circle cx="12" cy="12" r="9" />
              <path d="M12 11v5M12 8h.010" />
            </svg>
            <span>Forgot your password? Ask the Super Admin to set a new one. After 5 wrong attempts the account is locked for 30 minutes.</span>
          </p>
        </div>

        <p className="text-sm text-stone-400">Used by <span className="text-stone-200">Finvesco Capital India Pvt. Ltd.</span></p>
      </div>
    </div>
  )
}
