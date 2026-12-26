import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import type { Report, RequestDetail as Detail } from '../api'
import { downloadUrl, excelUrl, formatBytes, formatDateTime, getReport, getRequest, label } from '../api'
import Breadcrumb from '../components/Breadcrumb'
import ReportView from '../components/ReportView'
import StatusBadge from '../components/StatusBadge'

const dash = (value: string | number | null | undefined) => (value === null || value === undefined || value === '' ? '—' : value)

export default function RequestDetail() {
  const { runId = '' } = useParams()
  const [data, setData] = useState<Detail | null>(null)
  const [error, setError] = useState('')
  const [report, setReport] = useState<Report | null>(null)
  const [noReport, setNoReport] = useState(false)

  useEffect(() => {
    getRequest(runId).then(setData, (reason: Error) => setError(reason.message))
    getReport(runId).then(setReport, () => setNoReport(true))
  }, [runId])

  return (
    <>
      <Breadcrumb trail={[{ label: 'Analytics' }, { label: 'Statement Analytics', to: '/' }, { label: 'View Request' }]}
        action={
          report && (
            <span className="flex gap-2">
              <a href={downloadUrl(runId)} download className="btn">
                Download JSON
              </a>
              <a href={excelUrl(runId)} download className="btn btn-primary">
                Download Analytics
              </a>
            </span>
          )
        }
      />
      {error && <p className="rounded bg-red-50 p-3 text-sm text-red-700">{error}</p>}
      {data && (
        <div className="space-y-5">
          <div className="card grid grid-cols-2 gap-4 p-4 text-sm md:grid-cols-5">
            <Fact name="Tracking ID" value={data.trackingId} />
            <Fact name="Run ID" value={data.runId} />
            <Fact name="Created by" value={`${data.createdBy} · ${formatDateTime(data.createdAt)}`} />
            <Fact name="Pages (files)" value={data.pageCount === null ? '—' : `${data.pageCount} (${data.fileCount})`} />
            <div>
              <span className="label">Status</span>
              <StatusBadge code={data.status} /> {data.subStatus && <StatusBadge code={data.subStatus} />}
            </div>
          </div>

          {report && <ReportView report={report} />}
          {noReport && (
            <p className="rounded border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
              There is no report for this request.
              {data.status === 'COMPLETED' && ' It was submitted before the analyzer was added. Upload the statements again to get one.'}
            </p>
          )}

          <div className="card p-4">
            <h2 className="mb-3 font-semibold">Files</h2>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-left text-xs tracking-wide text-slate-500 uppercase">
                  <th className="px-3 py-2">File</th>
                  <th className="px-3 py-2">Size</th>
                  <th className="px-3 py-2">Pages</th>
                  <th className="px-3 py-2">Result</th>
                  <th className="px-3 py-2">Notes</th>
                </tr>
              </thead>
              <tbody>
                {data.files.map((file) => (
                  <tr key={file.id} className="border-b border-slate-100 align-top">
                    <td className="px-3 py-2">{file.name}</td>
                    <td className="px-3 py-2">{formatBytes(file.sizeBytes)}</td>
                    <td className="px-3 py-2">{dash(file.pageCount)}</td>
                    <td className="px-3 py-2">
                      <StatusBadge code={file.responseStatus} />
                    </td>
                    <td className="px-3 py-2">{dash([file.errorSummary, ...file.warnings].filter(Boolean).join(' '))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card p-4 text-sm">
            <h2 className="mb-3 font-semibold">Configuration</h2>
            <dl className="grid grid-cols-[14rem_1fr] gap-y-1">
              <dt className="text-slate-500">Rule-based validation</dt>
              <dd>
                {data.config.recentTransactionMonths
                  ? `At least one transaction in the past ${data.config.recentTransactionMonths} months`
                  : 'Off'}
              </dd>
              <dt className="text-slate-500">Scan check</dt>
              <dd>{label(data.config.scanPolicy)}</dd>
              <dt className="text-slate-500">OD/CC limits</dt>
              <dd>{dash(data.config.odCcLimits.map((row) => `${row.accountNumber}: ${row.limit}`).join(' · '))}</dd>
              <dt className="text-slate-500">Related entities</dt>
              <dd>
                {dash(
                  data.config.relatedEntities
                    .map((row) => [row.name, row.mobile, row.accountNumber].filter(Boolean).join(', '))
                    .join(' · '),
                )}
              </dd>
            </dl>
          </div>
        </div>
      )}
    </>
  )
}

function Fact({ name, value }: { name: string; value: string }) {
  return (
    <div className="min-w-0">
      <span className="label">{name}</span>
      <span className="break-words">{value}</span>
    </div>
  )
}
