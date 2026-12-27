import { label } from '../api'

const COLOURS: Record<string, string> = {
  QUEUED: 'bg-neutral-200/70 text-neutral-700',
  INITIATED: 'bg-sky-100 text-sky-800',
  COMPLETED: 'bg-indigo-100 text-indigo-600',
  ERRORED: 'bg-[#fbe6e3] text-[#b3261e]',
  VALIDATION_FAILED: 'bg-[#fcefd3] text-[#93590a]',
  ANALYTICS_ERROR: 'bg-[#fbe6e3] text-[#b3261e]',
  PASSED: 'bg-indigo-100 text-indigo-600',
  SKIPPED: 'bg-[#fcefd3] text-[#93590a]',
  FAILED: 'bg-[#fbe6e3] text-[#b3261e]',
  PENDING: 'bg-neutral-200/70 text-neutral-700',
}

interface Props {
  code: string
  onClick?: () => void
  title?: string
}

export default function StatusBadge({ code, onClick, title }: Props) {
  const colours = COLOURS[code] ?? 'bg-neutral-200/70 text-neutral-700'
  const classes = `inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-semibold whitespace-nowrap before:h-1.5 before:w-1.5 before:rounded-full before:bg-current ${colours}`
  if (!onClick) return <span className={classes}>{label(code)}</span>
  return (
    <button type="button" onClick={onClick} title={title} className={`${classes} cursor-pointer underline decoration-dotted`}>
      {label(code)}
    </button>
  )
}
