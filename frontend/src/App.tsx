import { Link, Route, Routes } from 'react-router-dom'
import NewRequest from './pages/NewRequest'
import RequestDetail from './pages/RequestDetail'
import RequestList from './pages/RequestList'

export default function App() {
  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-10 bg-indigo-900 shadow-sm">
        <div className="mx-auto flex h-14 max-w-7xl items-center px-6">
          <Link to="/" className="flex items-center gap-2.5 text-white">
            <svg viewBox="0 0 24 24" aria-hidden="true" className="h-7 w-7 fill-none stroke-sun" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <circle cx="12" cy="12" r="6" />
              <path d="M12 2v1.5M12 20.500V22M2 12h1.500M20.500 12H22M4.900 4.900l1.100 1.100M18 18l1.100 1.100M4.900 19.100 6 18M18 6l1.100-1.100" />
              <path d="m9.800 14.500 2.200-5 2.200 5" />
            </svg>
            <span className="text-lg font-bold tracking-wide">ASTRA</span>
            <span className="text-sm text-indigo-200">Analyzer</span>
          </Link>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-6 py-8">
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
