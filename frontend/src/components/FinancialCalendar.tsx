import { useState } from 'react'
import type { Transaction } from '../api'
import { formatMoney } from '../api'

const WEEKDAYS = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa']

interface Props {
  start: string
  end: string
  transactions: Transaction[]
  nameOf: (code: string) => string
}

export default function FinancialCalendar({ start, end, transactions, nameOf }: Props) {
  const [day, setDay] = useState(start)
  const [month, setMonth] = useState(start.slice(0, 7))
  const [year, number] = month.split('-').map(Number)
  const blanks = new Date(year, number - 1, 1).getDay()
  const count = new Date(year, number, 0).getDate()
  const active = new Set(transactions.map((txn) => txn.bookingDate))
  const rows = transactions.filter((txn) => txn.bookingDate === day)
  const move = (by: number) => {
    const next = new Date(year, number - 1 + by, 1)
    setMonth(`${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}`)
  }
  return (
    <section>
      <h2 className="mb-1 font-semibold">Financial Calendar</h2>
      <p className="mb-3 text-xs text-sky-700">Transactions are available from {start} to {end}</p>
      <div className="grid gap-5 grid-cols-[minmax(0,1fr)] lg:grid-cols-[18rem_minmax(0,1fr)]">
        <div className="card self-start p-4">
          <div className="mb-3 flex items-center justify-between text-sm font-medium">
            {new Date(year, number - 1, 1).toLocaleDateString('en-GB', { month: 'short', year: 'numeric' }).toUpperCase()}
            <span>
              <button type="button" className="btn px-2 py-0.5" aria-label="Previous month" disabled={month <= start.slice(0, 7)} onClick={() => move(-1)}>‹</button>{' '}
              <button type="button" className="btn px-2 py-0.5" aria-label="Next month" disabled={month >= end.slice(0, 7)} onClick={() => move(1)}>›</button>
            </span>
          </div>
          <div className="grid grid-cols-7 gap-1 text-center text-xs">
            {WEEKDAYS.map((name) => <span key={name} className="text-slate-500">{name}</span>)}
            {Array.from({ length: blanks }, (_, index) => <span key={`blank-${index}`} />)}
            {Array.from({ length: count }, (_, index) => {
              const date = `${month}-${String(index + 1).padStart(2, '0')}`
              return (
                <button key={date} type="button" disabled={date < start || date > end} aria-pressed={date === day} aria-label={date} onClick={() => setDay(date)}
                  className={`h-8 w-8 rounded-full disabled:text-slate-300 ${date === day ? 'bg-sky-700 text-white' : active.has(date) ? 'font-semibold hover:bg-slate-100' : 'text-slate-500 hover:bg-slate-100'}`}>
                  {index + 1}
                </button>
              )
            })}
          </div>
        </div>
        <div className="card max-h-96 overflow-auto p-4">
          <h3 className="mb-2 text-sm font-semibold">
            {new Date(`${day}T00:00:00`).toLocaleDateString('en-GB', { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}
          </h3>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 text-left text-xs text-slate-500 uppercase">
                <th className="px-2 py-2">Category</th>
                <th className="px-2 py-2">Description</th>
                <th className="px-2 py-2 text-right">Amount</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((txn) => (
                <tr key={txn.transactionId} className="border-b border-slate-100 align-top odd:bg-slate-50">
                  <td className="px-2 py-2">{nameOf(txn.category)}</td>
                  <td className="px-2 py-2 break-all">{txn.description}</td>
                  <td className="px-2 py-2 text-right whitespace-nowrap tabular-nums">{formatMoney(txn.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length === 0 && <p className="py-6 text-center text-sm text-slate-500">No transactions on this day</p>}
        </div>
      </div>
    </section>
  )
}
