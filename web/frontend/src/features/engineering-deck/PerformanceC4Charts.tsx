/**
 * C4 Cross-Configuration SVG Charts (Glider Glide Polar & Helicopter Power Bucket).
 */
import type {
  LedgerGliderPolar,
  LedgerHelicopterPower,
} from '../../agent/transport/ledgerClient'

function fmt(v: number | null | undefined, digits = 4): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return Number(v.toPrecision(digits)).toString()
}

export function GliderPolarSvg({
  polar,
  spdU,
  cSpd,
}: {
  polar: LedgerGliderPolar
  spdU: string
  cSpd: (v: number | null | undefined) => number | null
}) {
  const w = 320
  const h = 158
  const pad = { l: 42, r: 14, t: 18, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const pts = polar.points
  const vs = pts.map((p) => cSpd(p.v_m_s) ?? p.v_m_s)
  const sinks = pts.map((p) => cSpd(p.sink_m_s) ?? p.sink_m_s)
  // Keep xMin = 0 so the Best-L/D tangent from (0, 0) is geometrically exact.
  const xMin = 0
  const xMax = Math.max(...vs, 1) * 1.05
  const yMax = Math.max(...sinks, 0.5) * 1.12
  const sx = (v: number) => pad.l + ((v - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  // Sailplane polar convention: sink increases downward from top axis
  const sy = (s: number) => pad.t + (Math.max(0, s) / yMax) * ph
  const path = pts
    .map((_, i) => `${i === 0 ? 'M' : 'L'}${sx(vs[i]).toFixed(1)},${sy(sinks[i]).toFixed(1)}`)
    .join(' ')

  const vBg = cSpd(polar.v_best_glide_m_s) ?? polar.v_best_glide_m_s
  const vMs = cSpd(polar.v_min_sink_m_s) ?? polar.v_min_sink_m_s
  const sinkBg = cSpd(polar.sink_at_best_glide_m_s) ?? polar.sink_at_best_glide_m_s
  const minSink = cSpd(polar.min_sink_m_s) ?? polar.min_sink_m_s

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      className="wb-led-svg"
      data-testid="wb-svg-glider-polar"
      role="img"
      aria-label="Sailplane glide polar"
    >
      <line x1={pad.l} y1={pad.t} x2={pad.l + pw} y2={pad.t} stroke="currentColor" strokeOpacity="0.35" />
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      {/* Best L/D tangent line from origin */}
      <line
        x1={pad.l}
        y1={pad.t}
        x2={sx(vBg)}
        y2={sy(sinkBg)}
        stroke="#38bdf8"
        strokeDasharray="3 2"
        strokeOpacity="0.65"
      />
      <path d={path} fill="none" stroke="#38bdf8" strokeWidth="2" />
      <circle cx={sx(vBg)} cy={sy(sinkBg)} r="3.5" fill="#38bdf8" stroke="#0f172a" strokeWidth="1">
        <title>{`Best L/D=${polar.best_ld} @ ${fmt(vBg, 3)} ${spdU}`}</title>
      </circle>
      <circle cx={sx(vMs)} cy={sy(minSink)} r="3.5" fill="#22c55e" stroke="#0f172a" strokeWidth="1">
        <title>{`Min Sink=${fmt(minSink, 3)} ${spdU} @ ${fmt(vMs, 3)} ${spdU}`}</title>
      </circle>
      <text x={sx(vBg) + 5} y={sy(sinkBg) - 4} fontSize="8" fill="#38bdf8">
        Vbg ({fmt(polar.best_ld, 3)})
      </text>
      <text x={sx(vMs) + 5} y={sy(minSink) + 10} fontSize="8" fill="#22c55e">
        Vms
      </text>
      <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">
        Airspeed ({spdU})
      </text>
      <text x={pad.l + pw} y={pad.t - 4} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.65">
        {fmt(xMax, 3)}
      </text>
      <text x={4} y={pad.t + 6} fontSize="8" fill="currentColor" fillOpacity="0.65">0</text>
      <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.65">
        -{fmt(yMax, 2)} {spdU}
      </text>
    </svg>
  )
}

export function HelicopterPowerSvg({
  heli,
  spdU,
  cSpd,
  pwrU = 'kW',
  cPwr,
}: {
  heli: LedgerHelicopterPower
  spdU: string
  cSpd: (v: number | null | undefined) => number | null
  pwrU?: string
  cPwr?: (kw: number | null | undefined) => number | null
}) {
  const w = 320
  const h = 158
  const pad = { l: 44, r: 14, t: 16, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const toPwr = (kw: number) => (cPwr ? (cPwr(kw) ?? kw) : kw)
  const pts = heli.power_curve
  const vs = pts.map((p) => cSpd(p.v_m_s) ?? p.v_m_s)
  const pSl = toPwr(heli.power_sl_kw)
  const pMin = toPwr(heli.p_min_kw)
  const pBr = toPwr(heli.p_best_range_kw)
  const xMax = Math.max(...vs, 1) * 1.05
  const yMax = Math.max(pSl, ...pts.map((p) => toPwr(p.p_total_kw)), 1) * 1.12
  const sx = (v: number) => pad.l + (Math.max(0, v) / xMax) * pw
  const sy = (p: number) => pad.t + ph - (Math.max(0, p) / yMax) * ph
  const mkPath = (pick: (p: LedgerHelicopterPower['power_curve'][number]) => number) =>
    pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(vs[i]).toFixed(1)},${sy(toPwr(pick(p))).toFixed(1)}`).join(' ')

  const vBe = cSpd(heli.v_best_endurance_m_s) ?? heli.v_best_endurance_m_s
  const vBr = cSpd(heli.v_best_range_m_s) ?? heli.v_best_range_m_s

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      className="wb-led-svg"
      data-testid="wb-svg-heli-power"
      role="img"
      aria-label="Helicopter forward-flight power required bucket"
    >
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
      {/* Installed SL Power limit */}
      <line
        x1={pad.l}
        y1={sy(pSl)}
        x2={pad.l + pw}
        y2={sy(pSl)}
        stroke="#fb7185"
        strokeDasharray="4 2"
        strokeWidth="1.2"
      />
      <text x={pad.l + pw - 2} y={Math.max(pad.t + 9, sy(pSl) - 3)} textAnchor="end" fontSize="8" fill="#fb7185">
        P_SL {fmt(pSl, 4)} {pwrU}
      </text>
      <path d={mkPath((p) => p.p_induced_kw)} fill="none" stroke="#94a3b8" strokeDasharray="3 2" strokeWidth="1.2" />
      <path d={mkPath((p) => p.p_profile_kw)} fill="none" stroke="#a78bfa" strokeDasharray="2 2" strokeWidth="1.1" />
      <path d={mkPath((p) => p.p_parasite_kw)} fill="none" stroke="#f59e0b" strokeDasharray="3 2" strokeWidth="1.2" />
      <path d={mkPath((p) => p.p_total_kw)} fill="none" stroke="#38bdf8" strokeWidth="2.1" />
      <circle cx={sx(vBe)} cy={sy(pMin)} r="3.4" fill="#22c55e" stroke="#0f172a" strokeWidth="1">
        <title>{`Vbe=${fmt(vBe, 3)} ${spdU}, Pmin=${fmt(pMin, 4)} ${pwrU}`}</title>
      </circle>
      <circle cx={sx(vBr)} cy={sy(pBr)} r="3.4" fill="#38bdf8" stroke="#0f172a" strokeWidth="1">
        <title>{`Vbr=${fmt(vBr, 3)} ${spdU}, P=${fmt(pBr, 4)} ${pwrU}`}</title>
      </circle>
      <text x={sx(vBe)} y={sy(pMin) - 5} textAnchor="middle" fontSize="8" fill="#22c55e">Vbe</text>
      <text x={sx(vBr) + 4} y={sy(pBr) - 4} fontSize="8" fill="#38bdf8">Vbr</text>
      <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">
        Forward Speed ({spdU})
      </text>
      <text x={pad.l + pw} y={h - 5} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(xMax, 3)}</text>
      <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.65">{fmt(yMax, 3)} {pwrU}</text>
      <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.65">0</text>
    </svg>
  )
}
