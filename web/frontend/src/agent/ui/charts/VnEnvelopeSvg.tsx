/** Pure-SVG FAR-23/25 V-n Maneuver & Pratt Gust Flight Envelope Diagram. */
import { convertFromSi, displayUnit, useUnitStore } from '../../../domain/units/unitSystem'
import type { LedgerVnEnvelope } from '../../transport/ledgerClient'

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

export function VnEnvelopeSvg({
  vn,
  l,
}: {
  vn: LedgerVnEnvelope
  l: (cn: string, en: string) => string
}) {
  const unitSystem = useUnitStore((s) => s.system)
  const spdU = displayUnit('m/s', unitSystem)
  const momU = displayUnit('N·m', unitSystem)
  const dSpd = (v: number) => convertFromSi(v, 'm/s', unitSystem).value
  const dMom = (v: number | null | undefined) => (typeof v === 'number' ? convertFromSi(v, 'N·m', unitSystem).value : v)
  const pos = vn.maneuver_positive ?? []
  const neg = vn.maneuver_negative ?? []
  if (pos.length < 2 || neg.length < 2) return null

  const gPos = vn.gust_positive ?? []
  const gNeg = vn.gust_negative ?? []
  const w = 320
  const h = 152
  const pad = { l: 34, r: 12, t: 12, b: 24 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const allV = [...pos, ...neg, ...gPos, ...gNeg].map(p => p.v_m_s)
  const allN = [...pos, ...neg, ...gPos, ...gNeg].map(p => p.n)
  const xMin = 0
  const xMax = Math.max(...allV, 20) * 1.08
  const yMin = Math.min(-2, ...allN) * 1.15
  const yMax = Math.max(4, ...allN) * 1.12

  const sx = (v: number) => pad.l + ((v - xMin) / Math.max(xMax - xMin, 1e-6)) * pw
  const sy = (n: number) => pad.t + ph - ((n - yMin) / Math.max(yMax - yMin, 1e-6)) * ph

  const envPts = [
    ...pos.map(p => `${sx(p.v_m_s).toFixed(1)},${sy(p.n).toFixed(1)}`),
    ...[...neg].reverse().map(p => `${sx(p.v_m_s).toFixed(1)},${sy(p.n).toFixed(1)}`),
  ]
  const envPath = `M ${envPts.join(' L ')} Z`
  const gPosPoly = gPos.map(p => `${sx(p.v_m_s).toFixed(1)},${sy(p.n).toFixed(1)}`).join(' ')
  const gNegPoly = gNeg.map(p => `${sx(p.v_m_s).toFixed(1)},${sy(p.n).toFixed(1)}`).join(' ')
  const { V_S1, V_A, V_C, V_D } = vn.speeds_m_s

  return (
    <div className="wb-led-chart" data-testid="wb-svg-vn">
      <div className="wb-led-chart-title">
        <span>{l('FAR V-n 机动与突风包线', 'FAR V-n Maneuver & Gust Envelope')}</span>
        <small>n=[{fmt(vn.load_factors.n_design_neg, 2)}, +{fmt(vn.load_factors.n_design_pos, 2)}g]</small>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="V-n maneuver and gust flight envelope">
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={sy(0)} x2={pad.l + pw} y2={sy(0)} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={sy(1)} x2={pad.l + pw} y2={sy(1)} stroke="currentColor" strokeOpacity="0.18" strokeDasharray="2 2" />
        <path d={envPath} fill="#38bdf8" fillOpacity="0.16" stroke="#38bdf8" strokeWidth="1.6" />
        {gPosPoly && <polyline fill="none" stroke="#f59e0b" strokeDasharray="4 2" strokeWidth="1.3" points={gPosPoly} />}
        {gNegPoly && <polyline fill="none" stroke="#f59e0b" strokeDasharray="4 2" strokeWidth="1.3" points={gNegPoly} />}
        {[
          { label: 'Vs', v: V_S1, color: '#94a3b8' },
          { label: 'VA', v: V_A, color: '#22c55e' },
          { label: 'VC', v: V_C, color: '#38bdf8' },
          { label: 'VD', v: V_D, color: '#ef4444' },
        ].map(mark => (
          <g key={mark.label}>
            <line x1={sx(mark.v)} y1={pad.t} x2={sx(mark.v)} y2={pad.t + ph} stroke={mark.color} strokeOpacity="0.35" strokeDasharray="2 3" />
            <text x={sx(mark.v)} y={pad.t + 9} textAnchor="middle" fontSize="8" fill={mark.color}>{mark.label}</text>
          </g>
        ))}
        <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8" fill="currentColor" fillOpacity="0.8">
          V ({spdU}) · Vs={fmt(dSpd(V_S1), 3)} VA={fmt(dSpd(V_A), 3)} VC={fmt(dSpd(V_C), 3)} VD={fmt(dSpd(V_D), 3)}
        </text>
        <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.7">+{fmt(yMax, 2)}</text>
        <text x={4} y={sy(0) + 3} fontSize="8" fill="currentColor" fillOpacity="0.7">0</text>
        <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.7">{fmt(yMin, 2)}</text>
      </svg>
      {vn.wing_root_bending?.moment_limit_nm != null && (
        <small className="wb-led-sub">
          {l('翼根弯矩 (VSPAERO_Load)', 'Wing Root Bending (VSPAERO_Load)')}: 1g={fmt(dMom(vn.wing_root_bending.moment_1g_nm), 4)} {momU} ·
          Limit={fmt(dMom(vn.wing_root_bending.moment_limit_nm), 4)} {momU} · Ult={fmt(dMom(vn.wing_root_bending.moment_ultimate_nm), 4)} {momU}
        </small>
      )}
    </div>
  )
}
