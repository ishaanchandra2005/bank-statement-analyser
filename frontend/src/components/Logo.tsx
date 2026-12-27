/** The Astra sun. */
export default function Logo({ className = 'h-7 w-7' }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" className={`fill-none stroke-sun ${className}`} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <circle cx="12" cy="12" r="6" />
      <path d="M12 2v1.5M12 20.500V22M2 12h1.500M20.500 12H22M4.900 4.900l1.100 1.100M18 18l1.100 1.100M4.900 19.100 6 18M18 6l1.100-1.100" />
      <path d="m9.800 14.500 2.200-5 2.200 5" />
    </svg>
  )
}
