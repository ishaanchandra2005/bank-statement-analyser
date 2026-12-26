import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

interface Props {
  trail: { label: string; to?: string }[]
  action?: ReactNode
}

export default function Breadcrumb({ trail, action }: Props) {
  return (
    <div className="mb-4 flex items-center justify-between">
      <div className="text-sm text-slate-500">
        {trail.map((item, index) => (
          <span key={item.label}>
            {index > 0 && <span className="mx-2">&gt;</span>}
            {item.to ? (
              <Link to={item.to} className="hover:underline">
                {item.label}
              </Link>
            ) : (
              <span className={index === trail.length - 1 ? 'font-semibold text-slate-800' : undefined}>{item.label}</span>
            )}
          </span>
        ))}
      </div>
      {action}
    </div>
  )
}
