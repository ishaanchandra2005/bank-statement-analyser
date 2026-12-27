import type { Score } from '../api'

const LOW = 300
const HIGH = 900
const RADIUS = 80
// The top of each of CRIF's risk areas, from very high risk to very low
const BANDS = [
  { top: 645, color: '#f40e0e' },
  { top: 661, color: '#f97316' },
  { top: 685, color: '#eab308' },
  { top: 707, color: '#22b573' },
  { top: HIGH, color: '#1f6b22' },
]

function point(score: number, radius: number) {
  const angle = Math.PI * (1 - (score - LOW) / (HIGH - LOW))
  return `${110 + radius * Math.cos(angle)} ${100 - radius * Math.sin(angle)}`
}

export default function ScoreGauge({ score }: { score: Score }) {
  const turn = ((score.score - LOW) / (HIGH - LOW)) * 180 - 90
  return (
    <section className="card p-4">
      <h2 className="font-semibold">Transaction Score</h2>
      {score.tranche === 0 ? (
        <p className="py-10 text-center text-sm text-slate-500">
          <strong className="mb-1 block text-xl text-slate-700">No Score</strong>
          The statement covers fewer than 60 days, or no score model has been trained.
        </p>
      ) : (
        <div className="text-center">
          <svg viewBox="0 0 220 122" className="mx-auto w-72" role="img" aria-label={`Estimated score ${score.score} of 900, ${score.area} risk`}>
            {BANDS.map(({ top, color }, index) => {
              const from = index ? BANDS[index - 1].top : LOW
              return <path key={top} d={`M ${point(from, RADIUS)} A ${RADIUS} ${RADIUS} 0 0 1 ${point(top, RADIUS)}`} fill="none" stroke={color} strokeWidth="22" />
            })}
            <path d="M 110 34 l 8 14 h -16 z" transform={`rotate(${turn} 110 100)`} />
            <text x="110" y="98" textAnchor="middle" fontSize="20">{score.score}</text>
            <text x="30" y="117" textAnchor="middle" fontSize="12">{LOW}</text>
            <text x="190" y="117" textAnchor="middle" fontSize="12">{HIGH}</text>
          </svg>
          <div className="text-xl font-bold">{score.area} Risk</div>
          <p className="mx-auto mt-1 max-w-xl text-xs text-slate-500">
            Estimated by Astra Analyzer. CRIF keeps its formula private, so its own score can differ, and so can the risk level. Do not use this number alone for a lending decision.
          </p>
        </div>
      )}
    </section>
  )
}
