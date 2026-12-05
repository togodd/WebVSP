/** Pure-SVG Spanwise Lift Distribution (Step 4 VSPAERO_Load) vs Analytical Elliptic Reference. */
import type { LedgerBuildup } from '../../transport/ledgerClient'

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

export function SpanwiseLoadSvg({
  buildup,
  l,
}: {
  buildup: LedgerBuildup
  l: (cn: string, en: string) => string
}) {
  const profile = buildup.spanwise_profile ?? []
  if (profile.length < 3) return null

  const sorted = [...profile].sort((a, b) => a.eta - b.eta)
  const w = 320
  const h = 132
  const pad = { l: 38, r: 12, t: 12, b: 24 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const etas = sorted.map(p => p.eta)
  const xMin = Math.min(-1, ...etas)
  const xMax = Math.max(1, ...etas)
  const clTot = typeof buildup.lift === 'number' && Number.isFinite(buildup.lift) ? Math.abs(buildup.lift) : 0.4
  const ellPeak = (4 / Math.PI) * clTot
  const ellPts = Array.from({ length: 33 }, (_, i) => {
    const eta = -1 + (2 * i) / 32
    return { eta, val: ellPeak * Math.sqrt(Math.max(0, 1 - eta * eta)) }
  })

  const vals = [...sorted.map(p => p.cl_c_cref), ...ellPts.map(p => p.val), 0]
  const yMin = Math.min(0, ...vals)
  const yMax = Math.max(0.1, ...vals) * 1.12

  const sx = (v: number) => pad.l + ((v - xMin) / Math.max(xMax - xMin, 1e-6)) * pw
  const sy = (v: number) => pad.t + ph - ((v - yMin) / Math.max(yMax - yMin, 1e-6)) * ph

  const actualPoly = sorted.map(p => `${sx(p.eta).toFixed(1)},${sy(p.cl_c_cref).toFixed(1)}`).join(' ')
  const ellPoly = ellPts.map(p => `${sx(p.eta).toFixed(1)},${sy(p.val).toFixed(1)}`).join(' ')
  const rbm = buildup.spanwise?.[0]?.root_bending_moment_coeff

  return (
    <div className="wb-led-chart" data-testid="wb-svg-spanwise">
      <div className="wb-led-chart-title">
        <span>{l('展向升力分布 vs 椭圆参考线 (VSPAERO_Load)', 'Spanwise Lift vs Elliptic (VSPAERO_Load)')}</span>
        <small>{rbm != null ? `CMr=${fmt(rbm, 3)}` : 'cl·c/cref'}</small>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="Spanwise lift distribution vs elliptic reference">
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={sy(0)} x2={pad.l + pw} y2={sy(0)} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={sx(0)} y1={pad.t} x2={sx(0)} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.2" strokeDasharray="3 3" />
        <polyline fill="none" stroke="#94a3b8" strokeDasharray="4 2" strokeWidth="1.2" points={ellPoly} />
        <polyline fill="none" stroke="#38bdf8" strokeWidth="1.8" points={actualPoly} />
        {sorted.map((pt, i) => (
          <circle key={i} cx={sx(pt.eta)} cy={sy(pt.cl_c_cref)} r="1.9" fill="#38bdf8" />
        ))}
        <text x={pad.l + pw - 2} y={pad.t + 10} textAnchor="end" fontSize="8" fill="#38bdf8">{l('实测 cl·c/cref', 'Native cl·c/cref')}</text>
        <text x={pad.l + pw - 2} y={pad.t + 20} textAnchor="end" fontSize="8" fill="#94a3b8">{l('虚线: 椭圆载荷', 'Dashed: Elliptic')}</text>
        <text x={pad.l} y={h - 5} fontSize="8" fill="currentColor" fillOpacity="0.7">-1.0</text>
        <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8" fill="currentColor" fillOpacity="0.8">η = 2y/b</text>
        <text x={pad.l + pw} y={h - 5} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.7">+1.0</text>
        <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.7">{fmt(yMax, 2)}</text>
        <text x={4} y={sy(0) + 3} fontSize="8" fill="currentColor" fillOpacity="0.7">0</text>
      </svg>
    </div>
  )
}
