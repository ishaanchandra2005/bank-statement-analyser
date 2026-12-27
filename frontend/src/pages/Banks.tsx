import { useEffect, useMemo, useState } from 'react'
import type { BankSupport } from '../api'
import { getBanks } from '../api'
import Breadcrumb from '../components/Breadcrumb'

const LEVELS: Record<string, { label: string; colours: string; meaning: string }> = {
  VERIFIED: { label: 'Fully read', colours: 'bg-indigo-100 text-indigo-600', meaning: 'Every statement we tested was read and its balances added up.' },
  PARTIAL: { label: 'Mostly read', colours: 'bg-[#fcefd3] text-[#93590a]', meaning: 'Read, but some statements had balances that did not add up.' },
  FAILING: { label: 'Not reliable', colours: 'bg-[#fbe6e3] text-[#b3261e]', meaning: 'Read, but no tested statement added up.' },
  UNTESTED: { label: 'Not tested', colours: 'bg-neutral-200/70 text-neutral-700', meaning: 'The bank is recognised by name, but we hold no statement of it to test with.' },
}
const ORDER = ['VERIFIED', 'PARTIAL', 'FAILING', 'UNTESTED']
const SHORT = new Set(['ICICI', 'HDFC', 'IDFC', 'IDBI', 'DBS', 'DCB', 'UCO', 'CSB', 'ESAF', 'AU', 'A.P.'])
const title = (name: string) =>
  name
    .split(' ')
    .map((word) => (SHORT.has(word) ? word : word === 'OF' ? 'of' : word.toLowerCase().replace(/(^|[.(-])[a-z]/g, (letter) => letter.toUpperCase())))
    .join(' ')

export default function Banks() {
  const [banks, setBanks] = useState<BankSupport[] | null>(null)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [level, setLevel] = useState('')

  useEffect(() => {
    getBanks().then(setBanks, (reason: Error) => setError(reason.message))
  }, [])

  const counts = useMemo(() => Object.fromEntries(ORDER.map((key) => [key, banks?.filter((bank) => bank.level === key).length ?? 0])), [banks])
  const shown = useMemo(
    () =>
      (banks ?? [])
        .filter((bank) => (!level || bank.level === level) && bank.name.toLowerCase().includes(search.trim().toLowerCase()))
        .sort((a, b) => ORDER.indexOf(a.level) - ORDER.indexOf(b.level) || b.tested - a.tested || a.name.localeCompare(b.name)),
    [banks, level, search],
  )

  return (
    <>
      <Breadcrumb trail={[{ label: 'Supported Banks' }]} />
      <p className="-mt-3 mb-6 max-w-3xl text-sm text-neutral-600">
        Banks whose PDF statements the analyzer can read. The counts come from running it on every statement we hold: a statement counts as verified when every running balance in it adds up.
      </p>

      <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-4">
        {ORDER.map((key) => (
          <button
            key={key}
            type="button"
            title={LEVELS[key].meaning}
            aria-pressed={level === key}
            onClick={() => setLevel(level === key ? '' : key)}
            className={`card cursor-pointer p-4 text-left transition hover:border-indigo-300 ${level === key ? 'ring-2 ring-indigo-500' : ''}`}
          >
            <div className="text-xs text-neutral-500">{LEVELS[key].label}</div>
            <div className="mt-1 text-2xl font-semibold tracking-tight text-neutral-900 tabular-nums">{counts[key]}</div>
          </button>
        ))}
      </div>

      <div className="card p-5">
        <input className="field mb-4 max-w-sm" type="search" placeholder="Search for a bank" aria-label="Search for a bank" value={search} onChange={(event) => setSearch(event.target.value)} />
        {error && <p className="mb-3 rounded-lg bg-red-50 p-3 text-sm text-red-700">{error}</p>}
        <table className="sticky-head w-full text-sm">
          <thead>
            <tr className="text-left uppercase">
              <th className="px-3 py-3">Bank</th>
              <th className="px-3 py-3">Status</th>
              <th className="px-3 py-3 text-right">Statements tested</th>
              <th className="px-3 py-3 text-right">Verified</th>
              <th className="px-3 py-3 text-right">Share</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((bank) => (
              <tr key={bank.name} className="border-b border-slate-100 last:border-0">
                <td className="px-3 py-3 font-medium text-neutral-900">{title(bank.name)}</td>
                <td className="px-3 py-3">
                  <span title={LEVELS[bank.level]?.meaning} className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold whitespace-nowrap before:h-1.5 before:w-1.5 before:rounded-full before:bg-current ${LEVELS[bank.level]?.colours}`}>
                    {LEVELS[bank.level]?.label ?? bank.level}
                  </span>
                </td>
                <td className="px-3 py-3 text-right tabular-nums">{bank.tested || '—'}</td>
                <td className="px-3 py-3 text-right tabular-nums">{bank.tested ? bank.verified : '—'}</td>
                <td className="px-3 py-3 text-right tabular-nums">{bank.tested ? `${Math.floor((100 * bank.verified) / bank.tested)}%` : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {banks && shown.length === 0 && <p className="py-10 text-center text-sm text-slate-500">No bank matches.</p>}
        {!banks && !error && <p className="py-10 text-center text-sm text-slate-500">Loading…</p>}
      </div>
    </>
  )
}
