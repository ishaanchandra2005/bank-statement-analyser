import { useState } from 'react'
import type { Recurring, Report, RiskTotals } from '../api'
import { formatMoney, formatShort } from '../api'
import FinancialAnalysis from './FinancialAnalysis'
import FinancialCalendar from './FinancialCalendar'
import Pagination from './Pagination'
import ScoreGauge from './ScoreGauge'

const PAGE_SIZE = 5
const SHOWN_RECURRING = 20
const GENERIC_WARNING = 0.2
const DARK = 'border-indigo-600 bg-indigo-600 text-white shadow-sm'

const short = (value: number) => (value ? `${value < 0 ? '-' : ''}₹${formatShort(Math.abs(value))}` : '--')
const plain = (value: number | undefined) => (value ? String(value) : '--')

export default function ReportView({ report }: { report: Report }) {
  const { base, risk, cashFlow } = report.output.analytics.consumer
  const { dataPeriod, kpi, connections } = base.subject
  const { periodAnalysis: period, insights } = cashFlow
  const { quality } = report
  const nameOf = (code: string) => report.categoryNames[code]?.trim() ?? code
  const transactions = report.output.categorizedTransactions.flatMap((account) => account.transactions)
  const warnings = [...quality.warnings]
  if (quality.genericShare > GENERIC_WARNING) {
    warnings.push(`${(quality.genericShare * 100).toFixed(1)}% of transactions did not say what they were for, so they are in a default category, mostly general transfers.`)
  }
  if (quality.proposedInstalments > 0) {
    warnings.push(`${quality.proposedInstalments} payments were assumed to be loan instalments because the same amount leaves regularly. Please confirm.`)
  }

  return (
    <>
      {warnings.length > 0 && (
        <ul className="list-disc rounded-lg border border-amber-200 bg-amber-50 py-3 pr-3 pl-8 text-sm text-amber-900">
          {warnings.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      )}

      <ScoreGauge score={report.score} />

      <section>
        <h2 className="mb-3 text-lg font-semibold">Summary</h2>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Tile name="Data Period" value={`${dataPeriod.startDate} to ${dataPeriod.endDate} (${dataPeriod.daysCount} days)`} small />
          <Tile name="Current Balance" value={short(kpi.balance.totalBalanceAmount)} hint={`Balance on ${dataPeriod.endDate}`} dark />
          <Tile name="Total Credit Amount" value={short(period.incomeAmount.total)} hint={formatMoney(period.incomeAmount.total)} />
          <Tile name="Total Debit Amount" value={short(period.expensesAmount.total)} hint={formatMoney(period.expensesAmount.total)} />
          <Tile name="Total Savings Amount" value={short(period.savingAmount.total)} hint="Credits minus debits" />
          <Tile name="Loan Disbursal Amount" value={short(quality.loanDisbursals)} hint="Loans received in the period" />
          <Tile name="Average Bank Balance" value={short(kpi.balance.averageBalanceAmount)} hint="Average of the daily closing balances" />
          <Tile name="Savings Ratio" value={plain(period.savingRatio)} hint="Savings divided by credits" />
          <Tile name="Income Expenses Ratio" value={plain(period.incomeExpensesRatio)} hint="Credits divided by debits. Above 1 means saving." />
          <Tile name="Saving Runway (months)" value={plain(insights.savingRunwayMonths)} hint="How long the balance lasts at the current monthly loss" />
          <Tile name="Expense Runway (months)" value={plain(insights.expensesRunwayMonths)} hint="Balance divided by the average monthly debits" />
          <Tile name="Months With Negative Savings" value={String(period.monthsWithNegativeSavingCount)} hint="Months in which debits were higher than credits" />
        </div>
      </section>

      <section>
        <h2 className="mb-3 text-lg font-semibold">Account-Wise Balance</h2>
        <div className="flex flex-wrap gap-3">
          {connections.flatMap((bank) =>
            bank.accounts.map((account) => (
              <div key={account.accountId} className="flex min-w-80 items-center justify-between gap-6 card px-4 py-3 text-sm font-semibold text-slate-900">
                <span>
                  {bank.connectionId}
                  <span className="block text-xs font-normal text-slate-500">{account.accountId}</span>
                </span>
                {formatMoney(account.kpi.balance.totalBalanceAmount)}
              </div>
            )),
          )}
          <div className={`flex min-w-80 items-center justify-between gap-6 rounded-xl border px-5 py-3 text-xl font-semibold ${DARK}`}>
            <span>Subtotal</span>
            {formatMoney(kpi.balance.totalBalanceAmount)}
          </div>
        </div>
      </section>

      <FinancialAnalysis income={period.incomeByCategory} expenses={period.expensesByCategory} months={cashFlow.monthlyAnalysis} nameOf={nameOf} />
      <FinancialCalendar start={dataPeriod.startDate} end={dataPeriod.endDate} transactions={transactions} nameOf={nameOf} />
      <Transactions report={report} nameOf={nameOf} />

      <RecurringList items={[...insights.recurringIncomes.data, ...insights.recurringExpenses.data]} nameOf={nameOf} />

      <section>
        <h2 className="mb-3 text-lg font-semibold">Risk Analysis</h2>
        <div className="space-y-3">
          <RiskGroup name="Indebtedness" ratio={['Indebtedness ratio', risk.indebtedness?.incomeRatio]} total={risk.indebtedness?.total}
            parts={[['Loan Installment', risk.indebtedness?.loanInstalment], ['Card Installment', risk.indebtedness?.creditCard]]} />
          <RiskGroup name="Cash" ratio={['Withdrawals to credits ratio', risk.cash?.withdrawal?.incomeRatio]}
            parts={[['Cash Withdrawal', risk.cash?.withdrawal], ['Cash Deposit', risk.cash?.deposit]]} />
          <RiskGroup name="Unsuccessful Direct Debit" parts={[['Charge Back', risk.unsuccessfulDirectDebit?.chargeBack]]} />
          {Object.keys(risk).length === 0 && <NoData />}
        </div>
      </section>
    </>
  )
}

const NoData = () => <p className="card py-6 text-center text-sm text-slate-500">No Data Available</p>

function Tile({ name, value, hint, dark, small }: { name: string; value: string; hint?: string; dark?: boolean; small?: boolean }) {
  return (
    <div className={`min-h-24 p-4 ${dark ? `rounded-xl border ${DARK}` : 'card text-slate-900'}`} title={hint}>
      <div className={`flex justify-between text-xs ${dark ? 'text-indigo-100' : 'text-slate-500'}`}>
        {name}
        {hint && <span aria-hidden="true">ⓘ</span>}
      </div>
      <div className={`mt-1.5 font-semibold tracking-tight tabular-nums ${small ? 'text-sm' : 'text-2xl'}`}>{value}</div>
    </div>
  )
}

function RecurringList({ items, nameOf }: { items: Recurring[]; nameOf: (code: string) => string }) {
  const [all, setAll] = useState(false)
  const largest = [...items].sort((a, b) => Math.abs(b.monthlyAverageAmount) - Math.abs(a.monthlyAverageAmount))
  const shown = new Set(all ? items : largest.slice(0, SHOWN_RECURRING))
  return (
    <section>
      <h2 className="mb-3 text-lg font-semibold">Recurring Transactions ({items.length})</h2>
      <div className="space-y-2">
        {items.filter((item) => shown.has(item)).map((item, index) => (
          <RecurringCard key={index} item={item} nameOf={nameOf} />
        ))}
        {items.length === 0 && <NoData />}
      </div>
      {items.length > SHOWN_RECURRING && (
        <button type="button" className="btn mt-3" onClick={() => setAll(!all)}>
          {all ? 'Show only the largest' : `Show all ${items.length}`}
        </button>
      )}
    </section>
  )
}

function RecurringCard({ item, nameOf }: { item: Recurring; nameOf: (code: string) => string }) {
  const credit = item.monthlyAverageAmount > 0
  return (
    <div className="card p-4">
      <h3 className="text-sm font-semibold">{nameOf(item.category)}</h3>
      <p className="mb-3 text-xs break-words text-slate-500">{item.descriptionSource}</p>
      <div className="grid grid-cols-3 text-xs text-slate-500">
        <div>
          <span className="block text-lg text-indigo-600">{item.matchedTransactionsCount}</span>
          No. of occurrences
        </div>
        <div>
          <span className="block text-lg text-indigo-600 tabular-nums">{formatMoney(item.monthlyAverageAmount)}</span>
          Average amount per month
        </div>
        <div className="text-right">
          <span className={`block text-base font-medium ${credit ? 'text-green-700' : 'text-red-700'}`}>{credit ? '↓ CREDIT' : '↑ DEBIT'}</span>
          Type
        </div>
      </div>
    </div>
  )
}

function Totals({ totals }: { totals: RiskTotals }) {
  return (
    <dl className="grid grid-cols-2 gap-3 text-xs md:grid-cols-4">
      <Fact name="Period total amount" value={formatMoney(totals.periodTotalTransactionsAmount)} />
      <Fact name="Period total count" value={String(totals.periodTotalTransactionsCount)} />
      <Fact name="Monthly average amount" value={formatMoney(totals.monthlyAverageTransactionsAmount)} />
      <Fact name="Monthly average transaction count" value={String(totals.monthlyAverageTransactionsCount)} />
    </dl>
  )
}

function Fact({ name, value }: { name: string; value: string }) {
  return (
    <div>
      <dt className="font-semibold">{name}</dt>
      <dd className="tabular-nums">{value}</dd>
    </div>
  )
}

interface RiskGroupProps {
  name: string
  ratio?: [string, number | undefined]
  total?: RiskTotals
  parts: [string, RiskTotals | undefined][]
}

function RiskGroup({ name, ratio, total, parts }: RiskGroupProps) {
  const present = parts.filter((part): part is [string, RiskTotals] => part[1] !== undefined)
  if (present.length === 0) return null
  return (
    <div className="card space-y-3 p-4">
      <h3 className="font-semibold">
        {name}
        {ratio?.[1] !== undefined && <span className="ml-3 text-xs font-normal text-slate-500">{ratio[0]}: {ratio[1]}</span>}
      </h3>
      {total && <Totals totals={total} />}
      {present.map(([title, totals]) => (
        <div key={title} className="rounded-lg bg-slate-50 p-3">
          <h4 className="mb-2 text-sm font-semibold">{title}</h4>
          <Totals totals={totals} />
        </div>
      ))}
    </div>
  )
}

function Transactions({ report, nameOf }: { report: Report; nameOf: (code: string) => string }) {
  const [category, setCategory] = useState('')
  const [page, setPage] = useState(1)
  const all = report.output.categorizedTransactions
    .flatMap((account) => account.transactions)
    .reverse()
    .sort((a, b) => b.bookingDate.localeCompare(a.bookingDate))
  const codes = [...new Set(all.map((txn) => txn.category))].sort((a, b) => nameOf(a).localeCompare(nameOf(b)))
  const rows = category ? all.filter((txn) => txn.category === category) : all
  const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE))
  return (
    <section className="card overflow-x-auto p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Categorized Transactions ({rows.length})</h2>
        <label className="flex items-center gap-2 text-sm">
          Category
          <select className="field !w-auto" value={category}
            onChange={(event) => {
              setCategory(event.target.value)
              setPage(1)
            }}>
            <option value="">All</option>
            {codes.map((code) => (
              <option key={code} value={code}>{nameOf(code)}</option>
            ))}
          </select>
        </label>
      </div>
      <table className="w-full text-sm">
        <thead>
          <tr className="text-left uppercase">
            {['Date', 'Transaction ID', 'Category', 'Description', 'Amount', 'Balance'].map((head, index) => (
              <th key={head} className={`px-2 py-2 ${index > 3 ? 'text-right' : ''}`}>{head}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map((txn) => (
            <tr key={txn.transactionId} className="border-b border-slate-100 align-top last:border-0">
              <td className="px-2 py-2 whitespace-nowrap">{txn.bookingDate}</td>
              <td className="w-44 px-2 py-2 text-xs break-all">{txn.transactionId}</td>
              <td className="px-2 py-2">{nameOf(txn.category)}</td>
              <td className="px-2 py-2 break-all">{txn.description}</td>
              <td className="px-2 py-2 text-right whitespace-nowrap tabular-nums">{formatMoney(txn.amount)}</td>
              <td className="px-2 py-2 text-right whitespace-nowrap tabular-nums">{txn.balance ? formatMoney(txn.balance.amount) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {pageCount > 1 && <div className="mt-3 flex justify-end"><Pagination page={page} pageCount={pageCount} onChange={setPage} /></div>}
    </section>
  )
}
