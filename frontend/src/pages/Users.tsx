import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import type { User } from '../api'
import { ApiError, ROLE_NAMES, changeUser, createAdmin, listUsers } from '../api'
import Breadcrumb from '../components/Breadcrumb'

const PILL = 'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold whitespace-nowrap before:h-1.5 before:w-1.5 before:rounded-full before:bg-current'
const CAN = [
  ['Upload statements and open reports', true, true],
  ['Download JSON and Excel', true, true],
  ['See the supported banks', true, true],
  ['Change their own password', true, true],
  ['Add an Admin', true, false],
  ["Set an Admin's password, deactivate or reactivate them", true, false],
] as const

function state(user: User) {
  if (!user.active) return { label: 'Deactivated', colours: 'bg-neutral-200/70 text-neutral-700' }
  if (user.locked) return { label: 'Locked', colours: 'bg-[#fcefd3] text-[#93590a]' }
  return { label: 'Active', colours: 'bg-indigo-100 text-indigo-600' }
}

export default function Users({ me }: { me: User }) {
  const [users, setUsers] = useState<User[]>([])
  const [error, setError] = useState('')
  const [adding, setAdding] = useState(false)
  const [form, setForm] = useState({ name: '', email: '', password: '' })
  const [formErrors, setFormErrors] = useState<Record<string, string>>({})
  const [passwordFor, setPasswordFor] = useState<User | null>(null)
  const [newPassword, setNewPassword] = useState('')
  const [notice, setNotice] = useState('')

  const load = () => listUsers().then(setUsers, (reason: Error) => setError(reason.message))
  useEffect(() => {
    load()
  }, [])

  async function add(event: FormEvent) {
    event.preventDefault()
    setFormErrors({})
    try {
      const user = await createAdmin(form)
      setForm({ name: '', email: '', password: '' })
      setAdding(false)
      setNotice(`${user.name} can now sign in. Give them the password yourself.`)
      load()
    } catch (reason) {
      const found = reason instanceof ApiError ? reason.errors : []
      setFormErrors(Object.fromEntries(found.map((item) => [item.field.split('.').pop() ?? '', item.message])))
    }
  }

  async function change(user: User, what: { active?: boolean; password?: string }, done: string) {
    setError('')
    try {
      await changeUser(user.id, what)
      setNotice(done)
      setPasswordFor(null)
      setNewPassword('')
      load()
    } catch (reason) {
      setError((reason as Error).message)
    }
  }

  return (
    <>
      <Breadcrumb
        trail={[{ label: 'Users' }]}
        action={!adding && <button type="button" className="btn btn-primary" onClick={() => setAdding(true)}>New admin</button>}
      />
      {notice && <p role="status" className="mb-4 rounded-lg bg-indigo-50 p-3 text-sm text-indigo-700">{notice}</p>}
      {error && <p role="alert" className="mb-4 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}

      {adding && (
        <form onSubmit={add} className="card mb-5 p-5" noValidate>
          <h2 className="mb-4 text-base font-semibold text-slate-900">New admin</h2>
          <div className="grid gap-4 md:grid-cols-3">
            {([['name', 'Name', 'text', 'name'], ['email', 'Work email', 'email', 'off'], ['password', 'First password', 'text', 'off']] as const).map(([key, label, type, complete]) => (
              <div key={key}>
                <label className="label" htmlFor={`new-${key}`}>{label}</label>
                <input id={`new-${key}`} className="field" type={type} autoComplete={complete} required value={form[key]} onChange={(event) => setForm({ ...form, [key]: event.target.value })} />
                {formErrors[key] && <p role="alert" className="mt-1 text-xs text-red-700">{formErrors[key]}</p>}
              </div>
            ))}
          </div>
          <p className="mt-3 text-xs text-slate-500">At least 10 characters. The new admin should change it after signing in.</p>
          {formErrors[''] && <p role="alert" className="mt-2 text-sm text-red-700">{formErrors['']}</p>}
          <div className="mt-4 flex gap-2">
            <button type="submit" className="btn btn-primary">Add admin</button>
            <button type="button" className="btn" onClick={() => setAdding(false)}>Cancel</button>
          </div>
        </form>
      )}

      <div className="card p-5">
        <table className="sticky-head w-full text-sm">
          <thead>
            <tr className="text-left uppercase">
              <th className="px-3 py-3">Name</th>
              <th className="px-3 py-3">Email</th>
              <th className="px-3 py-3">Role</th>
              <th className="px-3 py-3">Status</th>
              <th className="px-3 py-3">Last sign-in</th>
              <th className="px-3 py-3 text-right">Actions</th>
            </tr>
          </thead>
          <tbody>
            {users.map((user) => (
              <tr key={user.id} className="border-b border-slate-100 last:border-0">
                <td className="px-3 py-3 font-medium text-neutral-900">{user.name}{user.id === me.id && <span className="ml-2 text-xs font-normal text-slate-500">(you)</span>}</td>
                <td className="px-3 py-3">{user.email}</td>
                <td className="px-3 py-3">{ROLE_NAMES[user.role]}</td>
                <td className="px-3 py-3"><span className={`${PILL} ${state(user).colours}`}>{state(user).label}</span></td>
                <td className="px-3 py-3 text-slate-600">{user.lastLoginAt ? new Date(user.lastLoginAt).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : 'Never'}</td>
                <td className="px-3 py-3 text-right whitespace-nowrap">
                  {user.role === 'ADMIN' && (
                    <>
                      <button type="button" className="btn mr-2" onClick={() => { setPasswordFor(user); setNewPassword('') }}>Set password</button>
                      <button type="button" className="btn" onClick={() => change(user, { active: !user.active }, `${user.name} is ${user.active ? 'deactivated and signed out' : 'active again'}.`)}>
                        {user.active ? 'Deactivate' : 'Reactivate'}
                      </button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {passwordFor && (
          <form
            className="mt-4 flex flex-wrap items-end gap-3 rounded-lg bg-paper p-4"
            onSubmit={(event) => { event.preventDefault(); change(passwordFor, { password: newPassword }, `${passwordFor.name} has a new password, is unlocked and signed out everywhere.`) }}
          >
            <div>
              <label className="label" htmlFor="set-password">New password for {passwordFor.name}</label>
              <input id="set-password" className="field w-72" type="text" autoComplete="off" required minLength={10} value={newPassword} onChange={(event) => setNewPassword(event.target.value)} />
            </div>
            <button type="submit" className="btn btn-primary">Save</button>
            <button type="button" className="btn" onClick={() => setPasswordFor(null)}>Cancel</button>
          </form>
        )}
      </div>

      <div className="card mt-5 p-5">
        <h2 className="mb-3 text-base font-semibold text-slate-900">What each role can do</h2>
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left uppercase">
              <th className="px-3 py-3"> </th>
              <th className="px-3 py-3 text-center">Super Admin</th>
              <th className="px-3 py-3 text-center">Admin</th>
            </tr>
          </thead>
          <tbody>
            {CAN.map(([what, superAdmin, admin]) => (
              <tr key={what} className="border-b border-slate-100 last:border-0">
                <td className="px-3 py-2.5">{what}</td>
                <td className="px-3 py-2.5 text-center">{superAdmin ? 'Yes' : 'No'}</td>
                <td className="px-3 py-2.5 text-center">{admin ? 'Yes' : 'No'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="mt-3 text-xs text-slate-500">There is one Super Admin. It cannot be deactivated.</p>
      </div>
    </>
  )
}
