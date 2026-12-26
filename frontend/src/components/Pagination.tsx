interface Props {
  page: number
  pageCount: number
  onChange: (page: number) => void
}

const WINDOW = 5

function pageWindow(page: number, pageCount: number): number[] {
  const first = Math.max(1, Math.min(page - Math.floor(WINDOW / 2), pageCount - WINDOW + 1))
  const last = Math.min(pageCount, first + WINDOW - 1)
  return Array.from({ length: last - first + 1 }, (_, index) => first + index)
}

export default function Pagination({ page, pageCount, onChange }: Props) {
  const button = (text: string, target: number, disabled: boolean, current = false) => (
    <button
      key={text}
      type="button"
      disabled={disabled}
      aria-current={current ? 'page' : undefined}
      onClick={() => onChange(target)}
      className={`rounded border px-2.5 py-1 text-sm disabled:opacity-40 ${
        current ? 'border-indigo-600 bg-indigo-600 text-white' : 'border-slate-300 bg-white hover:bg-slate-100'
      }`}
    >
      {text}
    </button>
  )
  return (
    <nav className="flex flex-wrap gap-1" aria-label="Pagination">
      {button('First', 1, page <= 1)}
      {button('Previous', page - 1, page <= 1)}
      {pageWindow(page, pageCount).map((number) => button(String(number), number, false, number === page))}
      {button('Next', page + 1, page >= pageCount)}
      {button('Last', pageCount, page >= pageCount)}
    </nav>
  )
}
