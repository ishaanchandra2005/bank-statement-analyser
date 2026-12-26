import { Link, NavLink, Route, Routes } from 'react-router-dom'
import NewRequest from './pages/NewRequest'
import RequestDetail from './pages/RequestDetail'
import RequestList from './pages/RequestList'

export default function App() {
  return (
    <div className="flex min-h-screen">
      <aside className="w-52 shrink-0 bg-indigo-950 text-indigo-100">
        <Link to="/" className="block px-5 py-4 text-lg font-semibold text-white">
          StatementLens
        </Link>
        <nav className="px-2 text-sm">
          <NavLink
            to="/"
            className={({ isActive }) =>
              `block rounded px-3 py-2 ${isActive ? 'bg-indigo-800 text-white' : 'hover:bg-indigo-900'}`
            }
          >
            Statement Analytics
          </NavLink>
        </nav>
      </aside>
      <main className="min-w-0 flex-1 overflow-x-auto p-6">
        <Routes>
          <Route path="/" element={<RequestList />} />
          <Route path="/new" element={<NewRequest />} />
          <Route path="/requests/:runId" element={<RequestDetail />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </div>
  )
}
