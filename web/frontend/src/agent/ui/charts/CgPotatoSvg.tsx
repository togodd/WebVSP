/** Pure-SVG Payload-Fuel CG Potato Envelope vs Xnp Neutral Point & Static Margin. */
import { convertFromSi, displayUnit, useUnitStore } from '../../../domain/units/unitSystem'
import type { LedgerCgPotato, LedgerWeightBalance } from '../../transport/ledgerClient'

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

export function CgPotatoSvg({
  wb,
  potato,
  l,
}: {
  wb?: LedgerWeightBalance | null
  potato?: LedgerCgPotato | null
  l: (cn: string, en: string) => string
}) {
  const unitSystem = useUnitStore((s) => s.system)
  const lenU = displayUnit('m', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const dLen = (v: number) => convertFromSi(v, 'm', unitSystem).value
  const dMass = (v: number) => convertFromSi(v, 'kg', unitSystem).value
  const pts = potato?.points?.length
    ? potato.points
    : (wb?.cases ?? []).map(c => ({ name: c.name, mass_kg: c.mass_kg, xcg_m: c.cg_m[0], static_margin: c.static_margin }))
  const fwd = potato?.forward_cg_m ?? wb?.forward_cg_m
  const aft = potato?.aft_cg_m ?? wb?.aft_cg_m
  const xnp = potato?.neutral_point_m ?? wb?.neutral_point_m
  const sm = wb?.min_static_margin
  if (fwd == null || aft == null) return null

  const xs = [...pts.map(p => p.xcg_m), fwd, aft, ...(xnp != null ? [xnp] : [])]
  const rawMin = Math.min(...xs)
  const rawMax = Math.max(...xs)
  const span = Math.max(rawMax - rawMin, 0.2)
  const xLo = rawMin - span * 0.18
  const xHi = rawMax + span * 0.18

  const masses = pts.map(p => p.mass_kg)
  const hasPotato = pts.length >= 2 && Math.max(...masses) - Math.min(...masses) > 1e-4
  const smColor = sm == null ? '#94a3b8' : sm >= 0.05 ? '#22c55e' : sm > 0 ? '#f59e0b' : '#ef4444'

  const w = 320
  const h = hasPotato ? 124 : 68
  const pad = hasPotato ? { l: 40, r: 14, t: 14, b: 24 } : { l: 16, r: 16, t: 10, b: 14 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const sx = (v: number) => pad.l + ((v - xLo) / Math.max(xHi - xLo, 1e-6)) * pw

  if (!hasPotato) {
    const barY = 30
    return (
      <div className="wb-led-chart" data-testid="wb-svg-cg-sm">
        <div className="wb-led-chart-title">
          <span>{l('CG 包线 vs 中性点 Xnp 静裕度条', 'CG Envelope vs Xnp Static Margin')}</span>
          <small style={{ color: smColor }}>SM = {sm != null ? `${(sm * 100).toFixed(1)}% MAC` : '—'}</small>
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="CG envelope and neutral point">
          <line x1={pad.l} y1={barY} x2={w - pad.r} y2={barY} stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" strokeLinecap="round" />
          <rect x={sx(fwd)} y={barY - 5} width={Math.max(4, sx(aft) - sx(fwd))} height={10} rx={3} fill="#38bdf8" fillOpacity="0.65" />
          {xnp != null && <line x1={sx(aft)} y1={barY} x2={sx(xnp)} y2={barY} stroke={smColor} strokeWidth="3.2" />}
          <circle cx={sx(fwd)} cy={barY} r="3.5" fill="#38bdf8" />
          <text x={sx(fwd)} y={barY - 9} textAnchor="middle" fontSize="8.5" fill="#38bdf8">Fwd {fmt(dLen(fwd), 3)} {lenU}</text>
          <circle cx={sx(aft)} cy={barY} r="3.5" fill="#0ea5e9" />
          <text x={sx(aft)} y={barY + 18} textAnchor="middle" fontSize="8.5" fill="#38bdf8">Aft {fmt(dLen(aft), 3)} {lenU}</text>
          {xnp != null && (
            <g>
              <polygon points={`${sx(xnp)},${barY - 7} ${sx(xnp) - 4.5},${barY + 3} ${sx(xnp) + 4.5},${barY + 3}`} fill={smColor} />
              <text x={sx(xnp)} y={barY - 10} textAnchor="middle" fontSize="8.5" fill={smColor}>Xnp {fmt(dLen(xnp), 3)} {lenU}</text>
            </g>
          )}
        </svg>
      </div>
    )
  }

  const mMin = Math.min(...masses) * 0.92
  const mMax = Math.max(...masses) * 1.06
  const sy = (m: number) => pad.t + ph - ((m - mMin) / Math.max(mMax - mMin, 1e-6)) * ph
  const poly = pts.map(p => `${sx(p.xcg_m).toFixed(1)},${sy(p.mass_kg).toFixed(1)}`).join(' ')

  return (
    <div className="wb-led-chart" data-testid="wb-svg-cg-sm">
      <div className="wb-led-chart-title">
        <span>{l('CG 游移包线 (Potato) vs Xnp', 'CG Travel Envelope (Potato) vs Xnp')}</span>
        <small style={{ color: smColor }}>
          ΔCG={fmt(dLen(aft - fwd), 3)}{lenU} · SM={sm != null ? `${(sm * 100).toFixed(1)}%` : '—'}
        </small>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="CG travel potato envelope vs neutral point">
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <rect x={sx(fwd)} y={pad.t} width={Math.max(3, sx(aft) - sx(fwd))} height={ph} fill="#38bdf8" fillOpacity="0.12" />
        {xnp != null && (
          <g>
            <line x1={sx(xnp)} y1={pad.t} x2={sx(xnp)} y2={pad.t + ph} stroke={smColor} strokeDasharray="4 2" strokeWidth="1.5" />
            <text x={sx(xnp)} y={pad.t + 9} textAnchor="middle" fontSize="8" fill={smColor}>Xnp {fmt(dLen(xnp), 3)}</text>
          </g>
        )}
        <polyline fill="none" stroke="#38bdf8" strokeWidth="1.6" points={poly} />
        {pts.map((p, idx) => (
          <g key={`${p.name}-${idx}`}>
            <circle cx={sx(p.xcg_m)} cy={sy(p.mass_kg)} r="3.2" fill="#facc15" stroke="#0f172a" strokeWidth="0.8" />
            <text x={sx(p.xcg_m) + 4} y={sy(p.mass_kg) - 3} fontSize="7.5" fill="currentColor" fillOpacity="0.85">{p.name}</text>
          </g>
        ))}
        <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8" fill="currentColor" fillOpacity="0.8">
          Xcg ({lenU}) · Fwd={fmt(dLen(fwd), 3)} / Aft={fmt(dLen(aft), 3)}
        </text>
        <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.7">{fmt(dMass(mMax), 3)}{massU}</text>
        <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.7">{fmt(dMass(mMin), 3)}</text>
      </svg>
    </div>
  )
}

export function CgStaticMarginSvg({ wb, l }: { wb: LedgerWeightBalance; l: (cn: string, en: string) => string }) {
  return <CgPotatoSvg wb={wb} l={l} />
}
