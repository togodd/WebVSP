/** Pure SVG charts for Subsonic / Hybrid / Supersonic conceptual performance. */
import type { LedgerPerformance } from '../../agent/transport/ledgerClient'

function fmt(v: number | null | undefined, digits = 4): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return Number(v.toPrecision(digits)).toString()
}

export function PayloadRangeSvg({
  points,
  rngU,
  massU,
  cRng,
  cMass,
}: {
  points: NonNullable<LedgerPerformance['payload_range']>['points']
  rngU: string
  massU: string
  cRng: (km: number | null | undefined) => number | null
  cMass: (kg: number | null | undefined) => number | null
}) {
  const w = 320
  const h = 152
  const pad = { l: 42, r: 14, t: 14, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const xs = points.map((p) => cRng(p.range_km) ?? 0)
  const ys = points.map((p) => cMass(p.payload_kg) ?? 0)
  const xMax = Math.max(...xs, 1) * 1.08
  const yMax = Math.max(...ys, 1) * 1.15
  const sx = (x: number) => pad.l + (x / xMax) * pw
  const sy = (y: number) => pad.t + ph - (y / yMax) * ph
  const poly = points.map((_, i) => `${i === 0 ? 'M' : 'L'}${sx(xs[i]).toFixed(1)},${sy(ys[i]).toFixed(1)}`).join(' ')
  const area = `${poly} L${sx(xs[xs.length - 1]).toFixed(1)},${sy(0).toFixed(1)} L${sx(0).toFixed(1)},${sy(0).toFixed(1)} Z`

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" data-testid="wb-svg-payload-range" role="img" aria-label="Payload-Range diagram">
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      <path d={area} fill="#38bdf8" fillOpacity="0.16" />
      <path d={poly} fill="none" stroke="#38bdf8" strokeWidth="2" />
      {points.map((p, i) => (
        <g key={p.id}>
          <circle cx={sx(xs[i])} cy={sy(ys[i])} r="3.4" fill="#38bdf8" stroke="#0f172a" strokeWidth="1">
            <title>{`${p.id}: ${fmt(xs[i], 4)} ${rngU}, ${fmt(ys[i], 4)} ${massU}`}</title>
          </circle>
          <text x={sx(xs[i]) + 4} y={Math.max(pad.t + 10, sy(ys[i]) - 4)} fontSize="9" fill="#e2e8f0">{p.id}</text>
        </g>
      ))}
      <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">Range ({rngU})</text>
      <text x={pad.l + pw} y={h - 5} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(xMax, 3)}</text>
      <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(yMax, 3)} {massU}</text>
      <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.65">0</text>
    </svg>
  )
}

export function ClimbCeilingSvg({
  climb,
  lenU,
  spdU,
  cLen,
  cSpd,
}: {
  climb: NonNullable<LedgerPerformance['climb_ceiling']>
  lenU: string
  spdU: string
  cLen: (m: number | null | undefined) => number | null
  cSpd: (v: number | null | undefined) => number | null
}) {
  const w = 320
  const h = 152
  const pad = { l: 42, r: 14, t: 14, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const pts = climb.profile
  const rocs = pts.map((p) => cSpd(p.roc_max_m_s) ?? 0)
  const alts = pts.map((p) => cLen(p.altitude_m) ?? 0)
  const xMax = Math.max(...rocs, 0.5) * 1.15
  const yMax = Math.max(...alts, 100) * 1.08
  const sx = (r: number) => pad.l + (Math.max(0, r) / xMax) * pw
  const sy = (a: number) => pad.t + ph - (Math.max(0, a) / yMax) * ph
  const d = pts.map((_, i) => `${i === 0 ? 'M' : 'L'}${sx(rocs[i]).toFixed(1)},${sy(alts[i]).toFixed(1)}`).join(' ')
  const scAlt = cLen(climb.service_ceiling_m) ?? 0

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" data-testid="wb-svg-climb" role="img" aria-label="Climb rate vs altitude">
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      {scAlt > 0 && (
        <>
          <line x1={pad.l} y1={sy(scAlt)} x2={pad.l + pw} y2={sy(scAlt)} stroke="#22c55e" strokeDasharray="3 2" strokeWidth="1" />
          <text x={pad.l + pw - 2} y={Math.max(pad.t + 9, sy(scAlt) - 3)} textAnchor="end" fontSize="8" fill="#22c55e">
            SC {fmt(scAlt, 3)} {lenU}
          </text>
        </>
      )}
      <path d={d} fill="none" stroke="#a78bfa" strokeWidth="2" />
      <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">ROC ({spdU})</text>
      <text x={pad.l + pw} y={h - 5} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(xMax, 3)}</text>
      <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(yMax, 3)} {lenU}</text>
      <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.65">0</text>
    </svg>
  )
}

export function FlightEnvelopeSvg({
  env,
  lenU,
  cLen,
}: {
  env: NonNullable<LedgerPerformance['flight_envelope']>
  lenU: string
  cLen: (m: number | null | undefined) => number | null
}) {
  const w = 320
  const h = 152
  const pad = { l: 42, r: 14, t: 14, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const feas = env.points.filter((p) => p.m_min_feasible != null && p.m_max_feasible != null)
  const xMax = Math.max(env.m_mo * 1.12, ...env.points.map((p) => p.m_max_feasible ?? p.m_stall), 0.3)
  const yMax = Math.max(...env.points.map((p) => cLen(p.altitude_m) ?? 0), 1000) * 1.08
  const sx = (m: number) => pad.l + (Math.min(xMax, Math.max(0, m)) / xMax) * pw
  const sy = (a: number) => pad.t + ph - (Math.max(0, a) / yMax) * ph

  let polyPath = ''
  if (feas.length >= 2) {
    const left = feas.map((p) => `${sx(p.m_min_feasible!).toFixed(1)},${sy(cLen(p.altitude_m) ?? 0).toFixed(1)}`)
    const right = [...feas].reverse().map((p) => `${sx(p.m_max_feasible!).toFixed(1)},${sy(cLen(p.altitude_m) ?? 0).toFixed(1)}`)
    polyPath = `M ${left.join(' L ')} L ${right.join(' L ')} Z`
  }
  const stallPath = env.points
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(p.m_stall).toFixed(1)},${sy(cLen(p.altitude_m) ?? 0).toFixed(1)}`)
    .join(' ')

  return (
    <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" data-testid="wb-svg-flight-envelope" role="img" aria-label="Altitude-Mach flight envelope">
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      {polyPath && <path d={polyPath} fill="#22c55e" fillOpacity="0.22" stroke="#22c55e" strokeWidth="1.6" />}
      <path d={stallPath} fill="none" stroke="#f59e0b" strokeDasharray="3 2" strokeWidth="1.2" />
      <line x1={sx(env.m_mo)} y1={pad.t} x2={sx(env.m_mo)} y2={pad.t + ph} stroke="#fb7185" strokeDasharray="3 2" strokeWidth="1.2" />
      <text x={Math.min(pad.l + pw - 2, sx(env.m_mo) - 3)} y={pad.t + 10} textAnchor="end" fontSize="8" fill="#fb7185">MMO={fmt(env.m_mo, 2)}</text>
      <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">Mach</text>
      <text x={pad.l + pw} y={h - 5} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(xMax, 2)}</text>
      <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(yMax, 3)} {lenU}</text>
      <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.65">0</text>
    </svg>
  )
}
