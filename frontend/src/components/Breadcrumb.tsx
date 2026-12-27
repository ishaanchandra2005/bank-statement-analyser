import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

interface Props {
  trail: { label: string; to?: string }[]
  action?: ReactNode
}

/** The page heading: where the page is, its name and its main action. */
export default function Breadcrumb({ trail, action }: Props) {
  const parents = trail.filter((item) => item.to)
  const title = trail[trail.length - 1].label
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-3">
      <div>
        {parents.map((item) => (
          <Link key={item.label} to={item.to ?? '/'} className="mb-1 inline-flex items-center gap-1 text-sm text-slate-500 hover:text-indigo-600">
            <span aria-hidden="true">←</span> {item.label}
          </Link>
        ))}
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
      </div>
      {action}
    </div>
  )
}
