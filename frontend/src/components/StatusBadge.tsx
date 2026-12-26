import { label } from '../api'

const COLOURS: Record<string, string> = {
  QUEUED: 'bg-slate-100 text-slate-700 ring-slate-300',
  INITIATED: 'bg-blue-50 text-blue-700 ring-blue-300',
  COMPLETED: 'bg-emerald-50 text-emerald-700 ring-emerald-300',
  ERRORED: 'bg-red-50 text-red-700 ring-red-300',
  VALIDATION_FAILED: 'bg-amber-50 text-amber-800 ring-amber-300',
  ANALYTICS_ERROR: 'bg-red-50 text-red-700 ring-red-300',
  PASSED: 'bg-emerald-50 text-emerald-700 ring-emerald-300',
  SKIPPED: 'bg-amber-50 text-amber-800 ring-amber-300',
  FAILED: 'bg-red-50 text-red-700 ring-red-300',
  PENDING: 'bg-slate-100 text-slate-700 ring-slate-300',
}

interface Props {
  code: string
  onClick?: () => void
  title?: string
}

export default function StatusBadge({ code, onClick, title }: Props) {
  const colours = COLOURS[code] ?? 'bg-slate-100 text-slate-700 ring-slate-300'
  const classes = `inline-block rounded px-2 py-0.5 text-xs font-semibold whitespace-nowrap ring-1 ring-inset ${colours}`
  if (!onClick) return <span className={classes}>{label(code)}</span>
  return (
    <button type="button" onClick={onClick} title={title} className={`${classes} cursor-pointer underline decoration-dotted`}>
      {label(code)}
    </button>
  )
}
