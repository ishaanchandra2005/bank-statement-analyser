import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import type { Meta, RequestFilters, RequestPage, RequestSummary } from '../api'
import { downloadUrl, excelUrl, formatDateTime, getMeta, label, listRequests } from '../api'
import Breadcrumb from '../components/Breadcrumb'
import ErrorDialog from '../components/ErrorDialog'
import Pagination from '../components/Pagination'
import StatusBadge from '../components/StatusBadge'

const EMPTY: RequestFilters = { dateFrom: '', dateTo: '', status: '', trackingId: '', createdBy: '' }
const POLL_MS = 3000

export default function RequestList() {
  const [meta, setMeta] = useState<Meta | null>(null)
  const [draft, setDraft] = useState<RequestFilters>(EMPTY)
  const [applied, setApplied] = useState<RequestFilters>(EMPTY)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [data, setData] = useState<RequestPage | null>(null)
  const [error, setError] = useState('')
  const [errorsFor, setErrorsFor] = useState<string | null>(null)

  const load = useCallback(() => {
    listRequests(applied, page, pageSize).then(
      (result) => {
        setData(result)
        setError('')
      },
      (reason: Error) => setError(reason.message),
    )
  }, [applied, page, pageSize])

  useEffect(() => {
    getMeta().then(setMeta, () => undefined)
  }, [])
  useEffect(load, [load])

  const inProgress = data?.items.some((row) => row.status === 'QUEUED' || row.status === 'INITIATED')
  useEffect(() => {
    if (!inProgress) return
    const timer = window.setInterval(load, POLL_MS)
    return () => window.clearInterval(timer)
  }, [inProgress, load])

  const set = (key: keyof RequestFilters) => (event: { target: { value: string } }) =>
    setDraft({ ...draft, [key]: event.target.value })
  const search = () => {
    setApplied(draft)
    setPage(1)
  }
  const reset = () => {
    setDraft(EMPTY)
    setApplied(EMPTY)
    setPage(1)
  }

  return (
    <>
      <Breadcrumb
        trail={[{ label: 'Statement Analytics' }]}
        action={
          <Link to="/new" className="btn btn-primary">
            + New Request
          </Link>
        }
      />

      <form
        className="card mb-5 p-5"
        onSubmit={(event) => {
          event.preventDefault()
          search()
        }}
      >
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[22rem_1fr_1fr_1fr]">
          <div>
            <span className="label">Date range</span>
            <div className="flex items-center gap-1">
              <input type="date" aria-label="From date" className="field min-w-0" max={draft.dateTo || meta?.today} value={draft.dateFrom} onChange={set('dateFrom')} />
              <span>–</span>
              <input type="date" aria-label="To date" className="field min-w-0" min={draft.dateFrom} max={meta?.today} value={draft.dateTo} onChange={set('dateTo')} />
            </div>
          </div>
          <label>
            <span className="label">Status</span>
            <select className="field" value={draft.status} onChange={set('status')}>
              <option value="">All</option>
              {meta?.statuses.map((status) => (
                <option key={status} value={status}>
                  {label(status)}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="label">Tracking ID</span>
            <input className="field" placeholder="Any part of the ID" value={draft.trackingId} onChange={set('trackingId')} />
          </label>
          <label>
            <span className="label">Created by</span>
            <input className="field" value={draft.createdBy} onChange={set('createdBy')} />
          </label>
        </div>
        <div className="mt-4 flex gap-2">
          <button type="submit" className="btn btn-primary">
            Search
          </button>
          <button type="button" className="btn" onClick={reset}>
            Reset
          </button>
        </div>
      </form>

      <div className="card p-5">
        <label className="mb-4 flex items-center gap-2 text-sm">
          Show
          <select
            className="field !w-auto"
            value={pageSize}
            onChange={(event) => {
              setPageSize(Number(event.target.value))
              setPage(1)
            }}
          >
            {(meta?.pageSizes ?? [5, 10, 15, 20]).map((size) => (
              <option key={size}>{size}</option>
            ))}
          </select>
          entries
        </label>

        {error && <p className="mb-3 rounded bg-red-50 p-3 text-sm text-red-700">{error}</p>}

        <table className="sticky-head w-full text-sm">
          <thead>
            <tr className="text-left uppercase">
              <th className="px-3 py-3">Tracking ID</th>
              <th className="px-3 py-3 text-center">Document type</th>
              <th className="px-3 py-3 text-center">Pages</th>
              <th className="px-3 py-3">Created by</th>
              <th className="px-3 py-3 text-center">Status</th>
              <th className="px-3 py-3 text-center">Sub-status</th>
              <th className="px-3 py-3 text-center">Action</th>
            </tr>
          </thead>
          <tbody>
            {data?.items.map((row) => (
              <Row key={row.runId} row={row} onShowErrors={() => setErrorsFor(row.runId)} />
            ))}
          </tbody>
        </table>
        {data && data.items.length === 0 && <p className="py-14 text-center text-sm text-slate-500">No requests yet. Click “New Request” to upload a statement.</p>}
        {!data && !error && <p className="py-10 text-center text-sm text-slate-500">Loading…</p>}

        {data && data.total > 0 && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <p className="text-sm text-slate-500">
              Showing {(data.page - 1) * data.pageSize + 1} to {Math.min(data.page * data.pageSize, data.total)} of {data.total} entries
            </p>
            <Pagination page={data.page} pageCount={data.pageCount} onChange={setPage} />
          </div>
        )}
      </div>

      {errorsFor && <ErrorDialog runId={errorsFor} onClose={() => setErrorsFor(null)} />}
    </>
  )
}

function Row({ row, onShowErrors }: { row: RequestSummary; onShowErrors: () => void }) {
  const errored = row.status === 'ERRORED'
  return (
    <tr className="border-b border-slate-100 align-top transition-colors last:border-0 hover:bg-indigo-50/40">
      <td className="px-3 py-3 font-medium text-slate-900">
        {row.trackingId}
        <div className="text-xs font-normal text-slate-400">{row.runId}</div>
      </td>
      <td className="px-3 py-3 text-center">{label(row.documentType)}</td>
      <td className="px-3 py-3 text-center">{row.pageCount === null ? '—' : `${row.pageCount} (${row.fileCount})`}</td>
      <td className="px-3 py-3">
        {row.createdBy}
        <div className="text-xs text-slate-400">{formatDateTime(row.createdAt)}</div>
      </td>
      <td className="px-3 py-3 text-center">
        <StatusBadge code={row.status} onClick={errored ? onShowErrors : undefined} title="Show error details" />
      </td>
      <td className="px-3 py-3 text-center">
        {row.subStatus ? <StatusBadge code={row.subStatus} onClick={errored ? onShowErrors : undefined} title="Show error details" /> : '—'}
      </td>
      <td className="px-3 py-3 text-center">{row.status === 'COMPLETED' ? <ActionMenu runId={row.runId} /> : '—'}</td>
    </tr>
  )
}

function ActionMenu({ runId }: { runId: string }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="relative inline-block text-left" onBlur={(event) => !event.currentTarget.contains(event.relatedTarget) && setOpen(false)}>
      <button type="button" className="btn px-2.5 py-1 shadow-none" aria-haspopup="menu" aria-expanded={open} aria-label="Actions" onClick={() => setOpen(!open)}>
        ⋮
      </button>
      {open && (
        <div role="menu" className="card absolute right-0 z-10 mt-1 w-44 overflow-hidden py-1 text-left text-sm shadow-lg">
          <Link role="menuitem" to={`/requests/${runId}`} className="block px-3 py-1.5 hover:bg-slate-100">
            View Details
          </Link>
          <a role="menuitem" href={excelUrl(runId)} download className="block px-3 py-1.5 hover:bg-slate-100">
            Download
          </a>
          <a role="menuitem" href={downloadUrl(runId)} download className="block px-3 py-1.5 hover:bg-slate-100">
            Download JSON
          </a>
        </div>
      )}
    </div>
  )
}
