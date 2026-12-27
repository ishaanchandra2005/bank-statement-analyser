import { useEffect, useRef, useState } from 'react'
import type { DragEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import type { FieldError, Meta } from '../api'
import { ApiError, formatBytes, getMeta, submitRequest } from '../api'
import Breadcrumb from '../components/Breadcrumb'

interface LimitRow {
  accountNumber: string
  limit: string
}
interface EntityRow {
  name: string
  mobile: string
  accountNumber: string
}

const DEFAULT_LIMITS = { maxFiles: 12, maxTotalBytes: 30 * 1024 * 1024 }
const isPdf = (file: File) => file.name.toLowerCase().endsWith('.pdf')

export default function NewRequest() {
  const navigate = useNavigate()
  const picker = useRef<HTMLInputElement>(null)
  const [meta, setMeta] = useState<Meta | null>(null)
  const [trackingId, setTrackingId] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [advanced, setAdvanced] = useState(false)
  const [ruleOn, setRuleOn] = useState(false)
  const [months, setMonths] = useState('6')
  const [scanPolicy, setScanPolicy] = useState('REJECT_IF_ANY')
  const [limits, setLimits] = useState<LimitRow[]>([])
  const [entities, setEntities] = useState<EntityRow[]>([])
  const [dragging, setDragging] = useState(false)
  const [notice, setNotice] = useState('')
  const [errors, setErrors] = useState<FieldError[]>([])
  const [sending, setSending] = useState(false)

  useEffect(() => {
    getMeta().then(setMeta, () => undefined)
  }, [])

  const { maxFiles, maxTotalBytes } = meta ?? DEFAULT_LIMITS
  const totalBytes = files.reduce((sum, file) => sum + file.size, 0)
  const monthsNumber = Number(months)

  const problems: string[] = []
  if (files.length > maxFiles) problems.push(`Remove ${files.length - maxFiles} file(s): the limit is ${maxFiles}.`)
  if (totalBytes > maxTotalBytes) problems.push(`The files add up to more than ${formatBytes(maxTotalBytes)}.`)
  if (ruleOn && !(Number.isInteger(monthsNumber) && monthsNumber >= 1 && monthsNumber <= 36)) problems.push('Duration must be a whole number of months from 1 to 36.')
  if (limits.some((row) => !row.accountNumber.trim() || !(Number(row.limit) > 0))) problems.push('Each OD/CC row needs an account number and a limit above zero.')
  if (entities.some((row) => !row.name.trim() && !row.mobile.trim() && !row.accountNumber.trim())) problems.push('Each related entity needs a name, mobile or account number.')
  const valid = trackingId.trim() !== '' && files.length > 0 && problems.length === 0

  const addFiles = (incoming: File[]) => {
    const pdfs = incoming.filter(isPdf)
    const fresh = pdfs.filter((file) => !files.some((have) => have.name === file.name && have.size === file.size))
    const skipped = incoming.length - pdfs.length
    setNotice(skipped ? `${skipped} file(s) were not added: only PDF files are accepted.` : '')
    setFiles([...files, ...fresh])
  }
  const onDrop = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    addFiles([...event.dataTransfer.files])
  }

  const reset = () => {
    setTrackingId('')
    setFiles([])
    setRuleOn(false)
    setMonths('6')
    setScanPolicy('REJECT_IF_ANY')
    setLimits([])
    setEntities([])
    setNotice('')
    setErrors([])
  }

  const proceed = async () => {
    setSending(true)
    setErrors([])
    const config = {
      recentTransactionMonths: ruleOn ? monthsNumber : null,
      scanPolicy,
      odCcLimits: limits.map((row) => ({ accountNumber: row.accountNumber, limit: row.limit })),
      relatedEntities: entities,
    }
    try {
      await submitRequest(trackingId, config, files)
      navigate('/')
    } catch (reason) {
      setErrors(reason instanceof ApiError ? reason.errors : [{ field: '', message: 'The request could not be submitted.' }])
      setSending(false)
    }
  }

  return (
    <>
      <Breadcrumb trail={[{ label: 'Statement Analytics', to: '/' }, { label: 'New Request' }]} />
      <div className="grid items-start gap-5 lg:grid-cols-2">
        <section className="card overflow-hidden">
          <h2 className="border-b border-slate-100 px-5 py-4 text-sm font-semibold">Request Details</h2>
          <label className="block max-w-sm p-5">
            <span className="label">Tracking ID *</span>
            <input className="field" maxLength={100} value={trackingId} onChange={(event) => setTrackingId(event.target.value)} />
          </label>
          <button type="button" aria-expanded={advanced} className="flex w-full items-center justify-between cursor-pointer border-t border-slate-100 px-5 py-4 text-left text-sm font-semibold text-slate-900 transition hover:bg-slate-50" onClick={() => setAdvanced(!advanced)}>
            Advanced Configuration
            <span>{advanced ? '▾' : '▸'}</span>
          </button>
          {advanced && (
            <div className="space-y-5 border-t border-slate-100 p-5 text-sm">
              <div>
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" checked={ruleOn} onChange={(event) => setRuleOn(event.target.checked)} />
                  Rule-based validation
                </label>
                {ruleOn && (
                  <div className="mt-2 flex items-center gap-2 pl-6">
                    At least one transaction in the past
                    <input aria-label="Duration in months" type="number" min={1} max={36} className="field !w-20" value={months} onChange={(event) => setMonths(event.target.value)} />
                    months
                  </div>
                )}
              </div>

              <fieldset>
                <legend className="font-medium">Scan check</legend>
                {[
                  ['REJECT_IF_ANY', 'Reject the request if any file is scanned'],
                  ['REJECT_IF_ALL', 'Reject only if all files are scanned (scanned files are left out)'],
                ].map(([value, text]) => (
                  <label key={value} className="mt-1 flex items-center gap-2 pl-6">
                    <input type="radio" name="scanPolicy" checked={scanPolicy === value} onChange={() => setScanPolicy(value)} />
                    {text}
                  </label>
                ))}
              </fieldset>

              <Rows
                title="OD/CC limit"
                addLabel="Add account"
                empty='No accounts added. Click "Add account" to begin.'
                rows={limits}
                blank={{ accountNumber: '', limit: '' }}
                fields={[
                  ['accountNumber', 'Account number', 'text'],
                  ['limit', 'Limit (₹)', 'number'],
                ]}
                onChange={setLimits}
              />
              <Rows
                title="Related entities"
                addLabel="Add entity"
                empty='No entities added. Click "Add entity" to begin.'
                rows={entities}
                blank={{ name: '', mobile: '', accountNumber: '' }}
                fields={[
                  ['name', 'Name', 'text'],
                  ['mobile', 'Mobile', 'tel'],
                  ['accountNumber', 'Account number', 'text'],
                ]}
                onChange={setEntities}
              />
            </div>
          )}
        </section>

        <section className="card overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4">
            <h2 className="text-sm font-semibold">Upload Bank Statements</h2>
            <span className="text-xs text-slate-500">
              Max {maxFiles} files • {Math.round(maxTotalBytes / (1024 * 1024))} MB total
            </span>
          </div>
          <div className="p-5">
          <div
            onDragOver={(event) => {
              event.preventDefault()
              setDragging(true)
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={onDrop}
            className={`rounded-xl border-2 border-dashed px-6 py-12 text-center text-sm transition ${dragging ? 'border-indigo-500 bg-indigo-50' : 'border-slate-200 bg-slate-50/60 hover:border-indigo-300'}`}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true" className="mx-auto mb-3 h-12 w-12 rounded-full bg-indigo-50 fill-indigo-500 p-2.5">
              <path d="M19.4 10A7.5 7.5 0 0 0 5.4 8 6 6 0 0 0 6 20h13a5 5 0 0 0 .4-10ZM14 13v4h-4v-4H7l5-5 5 5h-3Z" />
            </svg>
            <p className="mb-1 font-semibold text-slate-900">Drag &amp; drop PDF files here</p>
            or{' '}
            <button type="button" className="cursor-pointer font-medium text-indigo-600 hover:underline" onClick={() => picker.current?.click()}>
              browse files
            </button>
            <input
              ref={picker}
              type="file"
              accept="application/pdf,.pdf"
              multiple
              hidden
              onChange={(event) => {
                addFiles([...(event.target.files ?? [])])
                event.target.value = ''
              }}
            />
          </div>
          {notice && <p className="mt-2 text-sm text-amber-700">{notice}</p>}
          {files.length > 0 && (
            <ul className="mt-3 divide-y divide-slate-100 rounded-lg border border-slate-200 text-sm">
              {files.map((file, index) => (
                <li key={`${file.name}-${file.size}`} className="flex items-center justify-between px-3 py-2">
                  <span className="truncate">{file.name}</span>
                  <span className="flex shrink-0 items-center gap-3 text-slate-500">
                    {formatBytes(file.size)}
                    <button type="button" className="text-red-600 hover:underline" onClick={() => setFiles(files.filter((_, at) => at !== index))}>
                      Remove
                    </button>
                  </span>
                </li>
              ))}
              <li className="px-3 py-2 text-xs text-slate-500">
                {files.length} of {maxFiles} files · {formatBytes(totalBytes)} of {formatBytes(maxTotalBytes)}
              </li>
            </ul>
          )}
          </div>
        </section>
      </div>

      <div className="mt-6 space-y-4">
        {[...problems, ...errors.map((error) => error.message)].length > 0 && (
          <ul role="alert" className="list-disc rounded-lg bg-red-50 py-3 pr-3 pl-8 text-sm text-red-700">
            {[...problems, ...errors.map((error) => error.message)].map((message) => (
              <li key={message}>{message}</li>
            ))}
          </ul>
        )}

        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={reset}>
            Reset
          </button>
          <button type="button" className="btn btn-primary" disabled={!valid || sending} onClick={proceed}>
            {sending ? 'Uploading…' : 'Proceed'}
          </button>
          <button type="button" className="btn" onClick={() => navigate('/')}>
            Close
          </button>
        </div>
      </div>
    </>
  )
}

interface RowsProps<T extends Record<string, string>> {
  title: string
  addLabel: string
  empty: string
  rows: T[]
  blank: T
  fields: [keyof T & string, string, string][]
  onChange: (rows: T[]) => void
}

function Rows<T extends Record<string, string>>({ title, addLabel, empty, rows, blank, fields, onChange }: RowsProps<T>) {
  const update = (index: number, key: string, value: string) =>
    onChange(rows.map((row, at) => (at === index ? { ...row, [key]: value } : row)))
  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <span className="font-medium">{title}</span>
        <button type="button" className="btn" onClick={() => onChange([...rows, { ...blank }])}>
          + {addLabel}
        </button>
      </div>
      {rows.length === 0 && <p className="text-slate-500">{empty}</p>}
      {rows.map((row, index) => (
        <div key={index} className="mb-2 flex items-center gap-2">
          {fields.map(([key, placeholder, type]) => (
            <input key={key} type={type} aria-label={`${title} ${index + 1}: ${placeholder}`} placeholder={placeholder} className="field" value={row[key]} onChange={(event) => update(index, key, event.target.value)} />
          ))}
          <button type="button" className="text-red-600 hover:underline" onClick={() => onChange(rows.filter((_, at) => at !== index))}>
            Remove
          </button>
        </div>
      ))}
    </div>
  )
}
