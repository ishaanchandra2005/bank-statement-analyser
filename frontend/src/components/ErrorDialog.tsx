import { useEffect, useState } from 'react'
import type { MissingFields, RequestErrors } from '../api'
import { getRequestErrors, label } from '../api'
import StatusBadge from './StatusBadge'

const MISSING_LABELS: [keyof MissingFields, string][] = [
  ['type', 'type'],
  ['startDate', 'startDate'],
  ['valueDate', 'valueDate'],
  ['transactionTimestamp', 'transactionTimestamp'],
  ['amount', 'amount'],
  ['balance', 'balance'],
]

export default function ErrorDialog({ runId, onClose }: { runId: string; onClose: () => void }) {
  const [data, setData] = useState<RequestErrors | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    getRequestErrors(runId).then(setData, (reason: Error) => setError(reason.message))
  }, [runId])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <div className="fixed inset-0 z-20 flex items-start justify-center bg-slate-900/40 p-8" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Error details"
        className="card max-h-full w-full max-w-3xl overflow-auto"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
          <div>
            <h2 className="font-semibold">Error details</h2>
            {data && (
              <p className="text-xs text-slate-500">
                {data.trackingId} · {data.runId}
                {data.subStatus && ` · ${label(data.subStatus)}`}
              </p>
            )}
          </div>
          <button type="button" className="btn" onClick={onClose}>
            Close
          </button>
        </div>
        <div className="space-y-3 p-5">
          {error && <p className="text-sm text-red-700">{error}</p>}
          {!data && !error && <p className="text-sm text-slate-500">Loading…</p>}
          {data?.files.map((file) => (
            <div key={file.id} className="rounded border border-slate-200 p-3">
              <div className="flex items-center justify-between gap-3">
                <p className="truncate text-sm font-medium">{file.name}</p>
                <StatusBadge code={file.responseStatus} />
              </div>
              <dl className="mt-2 grid grid-cols-[9rem_1fr] gap-y-1 text-sm">
                <dt className="text-slate-500">Error reason</dt>
                <dd>{file.errorReason ? label(file.errorReason) : '—'}</dd>
                <dt className="text-slate-500">What happened</dt>
                <dd>{file.errorSummary ?? '—'}</dd>
                {file.warnings.length > 0 && (
                  <>
                    <dt className="text-slate-500">Warnings</dt>
                    <dd>{file.warnings.join(' ')}</dd>
                  </>
                )}
                <dt className="text-slate-500">Unreadable fields</dt>
                <dd>
                  {file.missingFields
                    ? MISSING_LABELS.map(([key, text]) => `${text}: ${file.missingFields![key]}`).join(' · ')
                    : 'Not extracted'}
                </dd>
              </dl>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
