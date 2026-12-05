/** Zero-dependency pure-SVG engineering decision visualizations driven directly by design_ledger. */
import { useState, type ReactNode } from 'react'
import type {
  LedgerBuildup,
  LedgerConstraintEnvelope,
  LedgerTradeoff,
  LedgerVerifiedCandidate,
  LedgerWeightBalance,
} from '../transport/ledgerClient'

const G = 9.80665

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

/** 1) T/W vs W/S constraint envelope SVG with shaded feasible region, limit curves, and current design point. */
export function ConstraintEnvelopeSvg({
  envelope,
  buildup,
  l,
}: {
  envelope: LedgerConstraintEnvelope
  buildup: LedgerBuildup | null
  l: (cn: string, en: string) => string
}) {
  const ws = envelope.wing_loading_pa ?? []
  const reqTw = envelope.required_thrust_weight ?? []
  const curves = envelope.curves ?? []
  const feasible = envelope.feasible ?? []
  if (ws.length < 2) return null

  const twAvail = envelope.assumptions?.thrust_weight_available ?? Math.max(...reqTw, 0.35)
  const w = 320
  const h = 152
  const pad = { l: 38, r: 12, t: 12, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const xMin = Math.min(...ws)
  const xMax = Math.max(...ws)
  const allTw = [...reqTw, twAvail, ...curves.flatMap(c => c.thrust_weight)].filter(Number.isFinite)
  const yMin = 0
  const yMax = Math.max(twAvail * 1.25, ...allTw, 0.1)

  const sx = (v: number) => pad.l + ((v - xMin) / Math.max(xMax - xMin, 1e-6)) * pw
  const sy = (v: number) => pad.t + ph - ((v - yMin) / Math.max(yMax - yMin, 1e-6)) * ph

  // Shaded feasible polygon between required T/W curve and T/W_avail for feasible W/S indices
  const feasIdxs = ws.map((_, i) => i).filter(i => feasible[i])
  let feasPath = ''
  if (feasIdxs.length >= 2) {
    const top = feasIdxs.map(i => `${sx(ws[i]).toFixed(1)},${sy(twAvail).toFixed(1)}`).join(' ')
    const bot = [...feasIdxs].reverse().map(i => `${sx(ws[i]).toFixed(1)},${sy(reqTw[i] ?? 0).toFixed(1)}`).join(' ')
    feasPath = `M ${top.replace(/ /g, ' L ')} L ${bot.replace(/ /g, ' L ')} Z`
  }

  // Current baseline design point (W/S, CD/CL) if buildup has mass, sref, lift, drag
  let designPt: { x: number; y: number; ws: number; tw: number } | null = null
  if (buildup?.mass?.mass_kg && buildup.reference?.sref && buildup.lift && buildup.drag?.total) {
    const curWs = (buildup.mass.mass_kg * G) / buildup.reference.sref
    const curTw = buildup.drag.total / Math.max(Math.abs(buildup.lift), 1e-4)
    if (curWs >= xMin * 0.5 && curWs <= xMax * 1.5 && Number.isFinite(curTw)) {
      designPt = {
        x: Math.min(pad.l + pw, Math.max(pad.l, sx(curWs))),
        y: Math.min(pad.t + ph, Math.max(pad.t, sy(curTw))),
        ws: curWs,
        tw: curTw,
      }
    }
  }

  const palette = ['#38bdf8', '#a78bfa', '#f59e0b', '#fb7185']

  return (
    <div className="wb-led-chart" data-testid="wb-svg-constraint">
      <div className="wb-led-chart-title">
        <span>{l('T/W – W/S 约束包线', 'T/W – W/S Constraint Envelope')}</span>
        <small>{l('绿区: 可行域', 'Green: Feasible')}</small>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="T/W vs W/S constraint envelope">
        {/* Axes */}
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        {/* Feasible shaded region */}
        {feasPath && <path d={feasPath} fill="#22c55e" fillOpacity="0.18" />}
        {/* T/W available ceiling */}
        <line
          x1={pad.l}
          y1={sy(twAvail)}
          x2={pad.l + pw}
          y2={sy(twAvail)}
          stroke="#22c55e"
          strokeDasharray="4 2"
          strokeWidth="1.2"
        />
        <text x={pad.l + pw - 2} y={Math.max(pad.t + 9, sy(twAvail) - 3)} textAnchor="end" fontSize="8.5" fill="#22c55e">
          T/W avail={fmt(twAvail, 2)}
        </text>
        {/* Limit curves */}
        {curves.map((curve, idx) => {
          const pts = curve.thrust_weight.map((tw, i) => `${sx(ws[i]).toFixed(1)},${sy(tw).toFixed(1)}`).join(' ')
          return (
            <polyline
              key={curve.name}
              fill="none"
              stroke={palette[idx % palette.length]}
              strokeWidth="1.6"
              points={pts}
            />
          )
        })}
        {/* Current baseline design point */}
        {designPt && (
          <g>
            <circle cx={designPt.x} cy={designPt.y} r="3.8" fill="#facc15" stroke="#0f172a" strokeWidth="1" />
            <text x={Math.min(pad.l + pw - 2, designPt.x + 5)} y={Math.max(pad.t + 10, designPt.y - 4)} fontSize="8.5" fill="#facc15">
              {l('当前点', 'Design')} ({fmt(designPt.ws, 3)} Pa)
            </text>
          </g>
        )}
        {/* Axis labels */}
        <text x={pad.l} y={h - 6} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(xMin, 3)}</text>
        <text x={pad.l + pw / 2} y={h - 6} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">W/S (Pa)</text>
        <text x={pad.l + pw} y={h - 6} textAnchor="end" fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(xMax, 3)}</text>
        <text x={4} y={pad.t + 9} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(yMax, 2)}</text>
        <text x={4} y={pad.t + ph} fontSize="8.5" fill="currentColor" fillOpacity="0.7">0</text>
      </svg>
    </div>
  )
}

/** 2) CG envelope vs Neutral Point X_np static margin bar SVG. */
export function CgStaticMarginSvg({
  wb,
  l,
}: {
  wb: LedgerWeightBalance
  l: (cn: string, en: string) => string
}) {
  if (wb.forward_cg_m == null || wb.aft_cg_m == null) return null
  const fwd = wb.forward_cg_m
  const aft = wb.aft_cg_m
  const xnp = wb.neutral_point_m
  const pts = [fwd, aft, ...(xnp != null ? [xnp] : [])]
  const rawMin = Math.min(...pts)
  const rawMax = Math.max(...pts)
  const span = Math.max(rawMax - rawMin, 0.25)
  const lo = rawMin - span * 0.2
  const hi = rawMax + span * 0.2

  const w = 320
  const h = 68
  const padL = 16
  const padR = 16
  const sx = (v: number) => padL + ((v - lo) / Math.max(hi - lo, 1e-6)) * (w - padL - padR)
  const barY = 30
  const sm = wb.min_static_margin
  const smColor = sm == null ? '#94a3b8' : sm >= 0.05 ? '#22c55e' : sm > 0 ? '#f59e0b' : '#ef4444'

  return (
    <div className="wb-led-chart" data-testid="wb-svg-cg-sm">
      <div className="wb-led-chart-title">
        <span>{l('CG 包线 vs 中性点 Xnp 静裕度条', 'CG Envelope vs Xnp Static Margin')}</span>
        <small style={{ color: smColor }}>
          SM = {sm != null ? `${(sm * 100).toFixed(1)}% MAC` : '—'}
        </small>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="CG envelope and neutral point">
        {/* Baseline track */}
        <line x1={padL} y1={barY} x2={w - padR} y2={barY} stroke="currentColor" strokeOpacity="0.25" strokeWidth="3" strokeLinecap="round" />
        {/* CG travel band */}
        <rect
          x={sx(fwd)}
          y={barY - 5}
          width={Math.max(4, sx(aft) - sx(fwd))}
          height={10}
          rx={3}
          fill="#38bdf8"
          fillOpacity="0.65"
        />
        {/* Static margin span from aft CG to Xnp */}
        {xnp != null && (
          <line
            x1={sx(aft)}
            y1={barY}
            x2={sx(xnp)}
            y2={barY}
            stroke={smColor}
            strokeWidth="3.2"
          />
        )}
        {/* Markers */}
        <circle cx={sx(fwd)} cy={barY} r="3.5" fill="#38bdf8" />
        <text x={sx(fwd)} y={barY - 9} textAnchor="middle" fontSize="8.5" fill="#38bdf8">Fwd {fmt(fwd, 3)}</text>
        <circle cx={sx(aft)} cy={barY} r="3.5" fill="#0ea5e9" />
        <text x={sx(aft)} y={barY + 18} textAnchor="middle" fontSize="8.5" fill="#38bdf8">Aft {fmt(aft, 3)}</text>
        {xnp != null && (
          <g>
            <polygon points={`${sx(xnp)},${barY - 7} ${sx(xnp) - 4.5},${barY + 3} ${sx(xnp) + 4.5},${barY + 3}`} fill={smColor} />
            <text x={sx(xnp)} y={barY - 10} textAnchor="middle" fontSize="8.5" fill={smColor}>Xnp {fmt(xnp, 3)}</text>
          </g>
        )}
      </svg>
    </div>
  )
}

/** 3) AeroSandbox AD sensitivity + 2D Pareto SVG + Multi-Candidate Tradeoff Table with 3D/FLTK/ADB actions. */
export function TradeoffComparisonView({
  tradeoff,
  onPreviewCandidate,
  onFocusGeom,
  onOpenAdb,
  l,
}: {
  tradeoff: LedgerTradeoff
  onPreviewCandidate?: (candidateRef: string) => Promise<void>
  onFocusGeom?: (geomId: string) => Promise<void>
  onOpenAdb?: (cand: LedgerVerifiedCandidate) => Promise<void>
  l: (cn: string, en: string) => string
}) {
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [err, setErr] = useState<string>('')
  const pareto = tradeoff.pareto_front ?? []
  const sens = tradeoff.sensitivity?.ranked_sensitivities ?? []
  const verified = tradeoff.verified_candidates ?? []
  const flips = (tradeoff.rank_flip_assumptions ?? []).filter(r => r.can_flip_top2_rank)

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusyKey(key)
    setErr('')
    try { await fn() }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusyKey(null) }
  }

  // Optional compact 2D Pareto SVG (Span vs Energy)
  let paretoSvg: ReactNode = null
  if (pareto.length >= 2) {
    const w = 320
    const h = 118
    const pad = { l: 42, r: 12, t: 10, b: 24 }
    const pw = w - pad.l - pad.r
    const ph = h - pad.t - pad.b
    const spans = pareto.map(p => p.span_m)
    const energies = pareto.map(p => p.energy_wh)
    const xMin = Math.min(...spans) * 0.96
    const xMax = Math.max(...spans) * 1.04
    const yMin = Math.min(...energies) * 0.94
    const yMax = Math.max(...energies) * 1.06
    const sx = (v: number) => pad.l + ((v - xMin) / Math.max(xMax - xMin, 1e-6)) * pw
    const sy = (v: number) => pad.t + ph - ((v - yMin) / Math.max(yMax - yMin, 1e-6)) * ph
    const sorted = [...pareto].sort((a, b) => a.span_m - b.span_m)
    const poly = sorted.map(p => `${sx(p.span_m).toFixed(1)},${sy(p.energy_wh).toFixed(1)}`).join(' ')
    const topKeys = new Set((tradeoff.top_candidates ?? []).map(c => `${c.aspect_ratio}:${c.wing_loading_pa}`))
    paretoSvg = (
      <div className="wb-led-chart" data-testid="wb-svg-pareto">
        <div className="wb-led-chart-title">
          <span>{l('2D Pareto 前沿（翼展 vs 能量）', '2D Pareto Front (Span vs Energy)')}</span>
          <small>AeroSandbox AD</small>
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="2D Pareto front">
          <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <polyline fill="none" stroke="#38bdf8" strokeWidth="1.5" points={poly} />
          {sorted.map((pt, i) => {
            const isTop = topKeys.has(`${pt.aspect_ratio}:${pt.wing_loading_pa}`)
            return (
              <circle
                key={i}
                cx={sx(pt.span_m)}
                cy={sy(pt.energy_wh)}
                r={isTop ? 3.8 : 2.3}
                fill={isTop ? '#facc15' : '#38bdf8'}
              />
            )
          })}
          <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">Span (m)</text>
          <text x={4} y={pad.t + 9} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(yMax, 3)} Wh</text>
          <text x={4} y={pad.t + ph} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(yMin, 3)}</text>
        </svg>
      </div>
    )
  }

  return (
    <div className="wb-led-tradeoff" data-testid="wb-tradeoff-view">
      {paretoSvg}

      {sens.length > 0 && (
        <div className="wb-led-sens" data-testid="wb-tradeoff-sensitivity">
          <small className="wb-led-sub"><b>{l('解析灵敏度排序 (AD 弹性 ∂lnE/∂lnx)', 'AD Sensitivities (∂lnE/∂lnx)')}</b></small>
          <div className="wb-led-sens-list">
            {sens.slice(0, 5).map(row => (
              <div key={row.variable} className="wb-led-sens-row">
                <code>{row.variable}</code>
                <span>{row.elasticity_energy >= 0 ? '+' : ''}{row.elasticity_energy.toFixed(2)}</span>
              </div>
            ))}
          </div>
          {flips.length > 0 && (
            <small className="wb-led-reason">
              {l('可能翻转排序的敏感假设', 'Rank-flipping assumptions (±10%)')}: {flips.map(f => f.variable).join(', ')}
            </small>
          )}
        </div>
      )}

      {verified.length > 0 && (
        <div data-testid="wb-tradeoff-table">
          <small className="wb-led-sub"><b>{l('多候选 3D 原生验真对比（筛选 vs OpenVSP）', 'Multi-Candidate 3D Native Reconciliation')}</b></small>
          <table className="wb-led-table">
            <thead>
              <tr>
                <th>{l('候选', 'Candidate')}</th>
                <th>{l('翼展 / 质量', 'Span / Mass')}</th>
                <th>{l('CD (Δ筛选)', 'CD (ΔScr)')}</th>
                <th>{l('L/D / SM', 'L/D / SM')}</th>
                <th>{l('联动', 'Actions')}</th>
              </tr>
            </thead>
            <tbody>
              {verified.map(cand => (
                <tr key={cand.candidate_ref} data-testid={`wb-tradeoff-row-${cand.candidate_ref}`}>
                  <td>
                    <b>{cand.label}</b>
                    <small className="wb-led-sub">{cand.role} · #{cand.snapshot_sha256.slice(0, 6)}</small>
                  </td>
                  <td>
                    <code>{fmt(cand.native_span, 3)} m</code>
                    <small className="wb-led-sub">{fmt(cand.native_mass_kg, 3)} kg</small>
                  </td>
                  <td>
                    <code>{fmt(cand.native_cd_total, 4)}</code>
                    {cand.cd_delta != null && (
                      <small className="wb-led-sub">{cand.cd_delta >= 0 ? '+' : ''}{fmt(cand.cd_delta, 3)}</small>
                    )}
                  </td>
                  <td>
                    <code>{fmt(cand.native_ld, 3)}</code>
                    <small className="wb-led-sub">
                      SM {cand.native_static_margin != null ? `${(cand.native_static_margin * 100).toFixed(1)}%` : '—'}
                    </small>
                  </td>
                  <td>
                    <div className="wb-led-actions">
                      {onPreviewCandidate && (
                        <button
                          type="button"
                          className="wb-led-btn"
                          data-testid="tradeoff-preview"
                          disabled={busyKey !== null}
                          onClick={() => void runAction(`prev:${cand.candidate_ref}`, () => onPreviewCandidate(cand.candidate_ref))}
                        >
                          3D
                        </button>
                      )}
                      {onFocusGeom && cand.geometry_id && (
                        <button
                          type="button"
                          className="wb-led-btn"
                          data-testid="tradeoff-focus-fltk"
                          disabled={busyKey !== null}
                          onClick={() => void runAction(`fltk:${cand.candidate_ref}`, () => onFocusGeom(cand.geometry_id!))}
                        >
                          FLTK
                        </button>
                      )}
                      {onOpenAdb && cand.adb_artifact_ref && (
                        <button
                          type="button"
                          className="wb-led-btn"
                          data-testid="tradeoff-open-adb"
                          disabled={busyKey !== null}
                          onClick={() => void runAction(`adb:${cand.candidate_ref}`, () => onOpenAdb(cand))}
                        >
                          ADB
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {err && <p className="wb-led-reason">{err}</p>}
        </div>
      )}
    </div>
  )
}
