import { useEffect, useState } from 'react'
import { Link, NavLink, Route, Routes } from 'react-router-dom'
import type { User } from './api'
import { ROLE_NAMES, SIGNED_OUT, getMe, signOut } from './api'
import Logo from './components/Logo'
import Account from './pages/Account'
import Banks from './pages/Banks'
import Login from './pages/Login'
import NewRequest from './pages/NewRequest'
import RequestDetail from './pages/RequestDetail'
import RequestList from './pages/RequestList'
import Users from './pages/Users'

export default function App() {
  // undefined: still asking the server who is signed in
  const [me, setMe] = useState<User | null | undefined>(undefined)

  useEffect(() => {
    getMe().then(setMe, () => setMe(null))
    const ended = () => setMe(null)
    window.addEventListener(SIGNED_OUT, ended)
    return () => window.removeEventListener(SIGNED_OUT, ended)
  }, [])

  if (me === undefined) return <div className="min-h-screen bg-[#1a1513]" />
  if (me === null) return <Login onSignedIn={setMe} />

  const pages = [
    ['/', 'Requests'],
    ['/banks', 'Supported Banks'],
    ...(me.role === 'SUPER_ADMIN' ? [['/users', 'Users']] : []),
  ]
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-10 bg-indigo-900 shadow-sm">
        <div className="mx-auto flex h-14 max-w-7xl items-center px-6">
          <Link to="/" className="flex items-center gap-2.5 text-white">
            <Logo />
            <span className="text-lg font-bold tracking-wide">ASTRA</span>
            <span className="text-sm text-indigo-200">Analyzer</span>
          </Link>
          <nav className="ml-10 flex gap-1 text-sm">
            {pages.map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                end
                className={({ isActive }) => `rounded-lg px-3 py-1.5 font-medium transition ${isActive ? 'bg-white/10 text-white' : 'text-indigo-200 hover:text-white'}`}
              >
                {label}
              </NavLink>
            ))}
          </nav>
          <div className="ml-auto flex items-center gap-3 text-sm">
            <Link to="/account" className="flex items-center gap-2 rounded-lg px-2 py-1 text-indigo-100 hover:text-white" title="My account">
              <span>{me.name}</span>
              <span className="rounded-full bg-sun/15 px-2 py-0.5 text-xs font-semibold text-sun">{ROLE_NAMES[me.role]}</span>
            </Link>
            <button type="button" className="cursor-pointer rounded-lg border border-white/20 px-3 py-1.5 font-medium text-indigo-100 transition hover:bg-white/10 hover:text-white" onClick={() => signOut().finally(() => setMe(null))}>
              Sign out
            </button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-6 py-8">
        <Routes>
          <Route path="/" element={<RequestList />} />
          <Route path="/new" element={<NewRequest />} />
          <Route path="/banks" element={<Banks />} />
          <Route path="/account" element={<Account me={me} />} />
          {me.role === 'SUPER_ADMIN' && <Route path="/users" element={<Users me={me} />} />}
          <Route path="/requests/:runId" element={<RequestDetail />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </div>
  )
}
