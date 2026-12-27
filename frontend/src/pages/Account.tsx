import { useState } from 'react'
import type { FormEvent } from 'react'
import type { User } from '../api'
import { ApiError, ROLE_NAMES, changeOwnPassword } from '../api'
import Breadcrumb from '../components/Breadcrumb'

export default function Account({ me }: { me: User }) {
  const [current, setCurrent] = useState('')
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [done, setDone] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setDone(false)
    if (password !== again) return setErrors({ again: 'The two new passwords are not the same.' })
    setErrors({})
    try {
      await changeOwnPassword(current, password)
      setCurrent('')
      setPassword('')
      setAgain('')
      setDone(true)
    } catch (reason) {
      const found = reason instanceof ApiError ? reason.errors : []
      setErrors(Object.fromEntries(found.map((item) => [item.field, item.message])))
    }
  }

  const fields = [
    ['current', 'Current password', current, setCurrent, 'current-password'],
    ['password', 'New password', password, setPassword, 'new-password'],
    ['again', 'New password again', again, setAgain, 'new-password'],
  ] as const

  return (
    <>
      <Breadcrumb trail={[{ label: 'My account' }]} />
      <div className="card max-w-xl p-5">
        <dl className="mb-6 grid grid-cols-[7rem_1fr] gap-y-2 text-sm">
          <dt className="text-slate-500">Name</dt><dd className="text-slate-900">{me.name}</dd>
          <dt className="text-slate-500">Email</dt><dd className="text-slate-900">{me.email}</dd>
          <dt className="text-slate-500">Role</dt><dd className="text-slate-900">{ROLE_NAMES[me.role]}</dd>
        </dl>
        <form onSubmit={submit} noValidate>
          <h2 className="mb-4 text-base font-semibold text-slate-900">Change password</h2>
          {fields.map(([key, label, value, set, complete]) => (
            <div key={key} className="mb-4">
              <label className="label" htmlFor={`own-${key}`}>{label}</label>
              <input id={`own-${key}`} className="field" type="password" autoComplete={complete} required value={value} onChange={(event) => set(event.target.value)} />
              {errors[key] && <p role="alert" className="mt-1 text-xs text-red-700">{errors[key]}</p>}
            </div>
          ))}
          <p className="mb-4 text-xs text-slate-500">At least 10 characters.</p>
          {done && <p role="status" className="mb-4 rounded-lg bg-indigo-50 p-3 text-sm text-indigo-700">Your password is changed.</p>}
          <button type="submit" className="btn btn-primary">Change password</button>
        </form>
      </div>
    </>
  )
}
