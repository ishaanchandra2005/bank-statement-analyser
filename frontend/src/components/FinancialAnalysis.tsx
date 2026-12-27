import { useState } from 'react'
import type { CategoryPeriod, MonthAnalysis } from '../api'
import { formatMoney, formatShort } from '../api'

const COLORS = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2']
const REST = '#94a3b8'
const FLOW = [
  { key: 'incomeAmount', name: 'Income', color: '#008a17' },
  { key: 'expensesAmount', name: 'Expense', color: '#ee7fac' },
  { key: 'savingAmount', name: 'Savings', color: '#f2a600' },
] as const

const monthName = (month: string) =>
  new Date(`${month}-01T00:00:00`).toLocaleDateString('en-GB', { month: 'short', year: 'numeric' })

interface Props {
  income: CategoryPeriod[]
  expenses: CategoryPeriod[]
  months: MonthAnalysis[]
  nameOf: (code: string) => string
}

export default function FinancialAnalysis({ income, expenses, months, nameOf }: Props) {
  return (
    <section>
      <h2 className="mb-3 text-lg font-semibold">Financial Analysis</h2>
      <div className="grid gap-5 grid-cols-[minmax(0,1fr)] lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <Position income={income} expenses={expenses} nameOf={nameOf} />
        <CashPosition months={months} />
      </div>
    </section>
  )
}

function Choice({ options, value, onChange }: { options: string[]; value: string; onChange: (value: string) => void }) {
  return (
    <div className="flex justify-end gap-1 text-sm">
      {options.map((option) => (
        <button key={option} type="button" aria-pressed={option === value} onClick={() => onChange(option)}
          className={`cursor-pointer rounded-lg px-3 py-1.5 font-medium transition ${option === value ? 'bg-indigo-600 text-white' : 'text-slate-600 hover:bg-slate-100'}`}>
          {option}
        </button>
      ))}
    </div>
  )
}

/** Categories added up by main group; the smallest groups share one slice. */
function grouped(rows: CategoryPeriod[], nameOf: (code: string) => string) {
  const totals = new Map<string, number>()
  for (const row of rows) {
    const name = nameOf(row.code).split(' - ')[0]
    totals.set(name, (totals.get(name) ?? 0) + Math.abs(row.amount.total))
  }
  const sorted = [...totals].sort((a, b) => b[1] - a[1])
  const shown = sorted.slice(0, COLORS.length).map(([name, amount], index) => ({ name, amount, color: COLORS[index] }))
  const rest = sorted.slice(COLORS.length)
  if (rest.length) shown.push({ name: rest.map(([name]) => name).join(', '), amount: rest.reduce((sum, [, amount]) => sum + amount, 0), color: REST })
  return shown
}

function Position({ income, expenses, nameOf }: Omit<Props, 'months'>) {
  const [side, setSide] = useState('Expense')
  const slices = grouped(side === 'Income' ? income : expenses, nameOf)
  const total = slices.reduce((sum, slice) => sum + slice.amount, 0)
  const length = 2 * Math.PI * 70
  let start = 0
  return (
    <div className="card p-4">
      <h3 className="font-semibold">Financial Position</h3>
      <Choice options={['Income', 'Expense']} value={side} onChange={setSide} />
      <svg viewBox="0 0 200 200" className="mx-auto my-4 w-60" role="img" aria-label={`${side} by category`}>
        {slices.map((slice) => {
          const part = total ? (slice.amount / total) * length : 0
          const gap = part > 4 ? 2 : 0
          const offset = -start
          start += part
          return (
            <circle key={slice.name} cx="100" cy="100" r="70" fill="none" stroke={slice.color} strokeWidth="24"
              strokeDasharray={`${part - gap} ${length - part + gap}`} strokeDashoffset={offset} transform="rotate(-90 100 100)">
              <title>{`${slice.name}: ${formatMoney(slice.amount)} (${((100 * slice.amount) / total).toFixed(1)}%)`}</title>
            </circle>
          )
        })}
        <text x="100" y="96" textAnchor="middle" fontSize="10">{side === 'Income' ? 'INCOME' : 'EXPENSES'}</text>
        <text x="100" y="111" textAnchor="middle" fontSize="10" fontWeight="600">{formatMoney(total)}</text>
      </svg>
      <ul className="space-y-1 text-xs">
        {slices.map((slice) => (
          <li key={slice.name} className="flex items-start gap-2">
            <span className="mt-0.5 h-3 w-3 shrink-0 rounded-sm" style={{ background: slice.color }} />
            <span className="flex-1">{slice.name}</span>
            <span className="tabular-nums">{formatMoney(slice.amount)}</span>
          </li>
        ))}
      </ul>
      {slices.length === 0 && <p className="text-center text-sm text-slate-500">No Data Available</p>}
    </div>
  )
}

function niceStep(range: number) {
  const rough = range / 4 || 1
  const power = 10 ** Math.floor(Math.log10(rough))
  return power * ([1, 2, 5, 10].find((times) => times * power >= rough) ?? 10)
}

function CashPosition({ months }: { months: MonthAnalysis[] }) {
  const [view, setView] = useState('Cash Flow')
  const series =
    view === 'Cash Flow'
      ? FLOW.map(({ key, name, color }) => ({ name, color, of: (month: MonthAnalysis) => (key === 'expensesAmount' ? -month[key] : month[key]) }))
      : [{ name: 'Average balance', color: COLORS[0], of: (month: MonthAnalysis) => month.balance.averageBalanceAmount }]
  const values = months.flatMap((month) => series.map(({ of }) => of(month)))
  const step = niceStep(Math.max(0, ...values) - Math.min(0, ...values))
  const high = Math.ceil(Math.max(0, ...values) / step) * step || step
  const low = Math.floor(Math.min(0, ...values) / step) * step
  const y = (value: number) => 20 + (220 * (high - value)) / (high - low)
  const ticks = Array.from({ length: Math.round((high - low) / step) + 1 }, (_, index) => low + index * step)
  const slot = 520 / months.length
  const bar = Math.min(12, (slot * 0.7) / series.length)
  return (
    <div className="card p-4">
      <h3 className="font-semibold">Cash Position</h3>
      <Choice options={['Cash Flow', 'Balance']} value={view} onChange={setView} />
      {series.length > 1 && (
        <ul className="mt-3 flex justify-end gap-4 text-xs">
          {series.map(({ name, color }) => (
            <li key={name} className="flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full" style={{ background: color }} />
              {name}
            </li>
          ))}
        </ul>
      )}
      <svg viewBox="0 0 600 275" className="mt-3 w-full" role="img" aria-label={`${view} by month`}>
        {months.map((month, index) => index % 2 === 0 && <rect key={month.month} x={60 + index * slot} y="20" width={slot} height="220" fill="#f4f5f7" />)}
        {ticks.map((tick) => (
          <g key={tick}>
            <line x1="60" x2="580" y1={y(tick)} y2={y(tick)} stroke={tick === 0 ? '#94a3b8' : '#e2e8f0'} />
            <text x="54" y={y(tick) + 3} textAnchor="end" fontSize="10" fill="#475569">{formatShort(tick)}</text>
          </g>
        ))}
        {months.map((month, index) => {
          const middle = 60 + (index + 0.5) * slot
          return (
            <g key={month.month}>
              {series.map(({ name, color, of }, at) => {
                const value = of(month)
                return (
                  <rect key={name} x={middle + (at - series.length / 2) * (bar + 2)} y={Math.min(y(value), y(0))} width={bar}
                    height={Math.max(1, Math.abs(y(value) - y(0)))} rx="2" fill={color} />
                )
              })}
              <text x={middle} y="258" textAnchor="middle" fontSize={months.length > 9 ? 8 : 10} fill="#475569">{monthName(month.month)}</text>
              <rect x={60 + index * slot} y="20" width={slot} height="220" fill="transparent">
                <title>{[monthName(month.month), ...series.map(({ name, of }) => `${name}: ${formatMoney(of(month))}`)].join('\n')}</title>
              </rect>
            </g>
          )
        })}
      </svg>
    </div>
  )
}
