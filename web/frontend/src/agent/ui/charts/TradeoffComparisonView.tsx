/** Pure-SVG 2D IPOPT Pareto front + CasADi AD sensitivity + 3D/FLTK/ADB reconciliation table. */
import { useState, type ReactNode } from 'react'
import { convertFromSi, displayUnit, useUnitStore } from '../../../domain/units/unitSystem'
import type { LedgerParetoPoint, LedgerTradeoff, LedgerVerifiedCandidate } from '../../transport/ledgerClient'

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

function paretoObjective(p: LedgerParetoPoint): number {
  const v = p.objective_value ?? p.fuel_mass_kg ?? p.sink_rate_m_s ?? p.energy_wh ?? 0
  return typeof v === 'number' && Number.isFinite(v) ? v : 0
}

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
  const unitSystem = useUnitStore((s) => s.system)
  const lenU = displayUnit('m', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const dLen = (v: number | null | undefined) => (typeof v === 'number' ? convertFromSi(v, 'm', unitSystem).value : v)
  const dMass = (v: number | null | undefined) => (typeof v === 'number' ? convertFromSi(v, 'kg', unitSystem).value : v)
  const propType = (tradeoff as { propulsion_type?: string }).propulsion_type
  const rawObjUnit = pareto[0]?.objective_unit ?? (propType === 'fuel' || propType === 'hybrid' ? 'kg' : propType === 'unpowered' ? 'm/s' : 'Wh')
  const isMassObj = rawObjUnit === 'kg'
  const isSinkObj = rawObjUnit === 'm/s'
  const yUnit = isMassObj ? massU : isSinkObj ? displayUnit('m/s', unitSystem) : rawObjUnit
  const dCost = (v: number) =>
    isMassObj ? convertFromSi(v, 'kg', unitSystem).value : isSinkObj ? convertFromSi(v, 'm/s', unitSystem).value : v
  const chartTitle = isMassObj
    ? l('2D Pareto 前沿（翼展 vs 燃油）', '2D Pareto Front (Span vs Fuel)')
    : isSinkObj
      ? l('2D Pareto 前沿（翼展 vs 下沉率）', '2D Pareto Front (Span vs Sink Rate)')
      : l('2D Pareto 前沿（翼展 vs 能量）', '2D Pareto Front (Span vs Energy)')

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusyKey(key)
    setErr('')
    try { await fn() }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)) }
    finally { setBusyKey(null) }
  }

  let paretoSvg: ReactNode = null
  if (pareto.length >= 2) {
    const w = 320
    const h = 118
    const pad = { l: 42, r: 12, t: 10, b: 24 }
    const pw = w - pad.l - pad.r
    const ph = h - pad.t - pad.b
    const spans = pareto.map(p => p.span_m)
    const costs = pareto.map(paretoObjective)
    const xMin = Math.min(...spans) * 0.96
    const xMax = Math.max(...spans) * 1.04
    const yMin = Math.min(...costs) * 0.94
    const yMax = Math.max(...costs) * 1.06
    const sx = (v: number) => pad.l + ((v - xMin) / Math.max(xMax - xMin, 1e-6)) * pw
    const sy = (v: number) => pad.t + ph - ((v - yMin) / Math.max(yMax - yMin, 1e-6)) * ph
    const sorted = [...pareto].sort((a, b) => a.span_m - b.span_m)
    const poly = sorted.map(p => `${sx(p.span_m).toFixed(1)},${sy(paretoObjective(p)).toFixed(1)}`).join(' ')
    const topKeys = new Set((tradeoff.top_candidates ?? []).map(c => `${c.aspect_ratio}:${c.wing_loading_pa}`))
    paretoSvg = (
      <div className="wb-led-chart" data-testid="wb-svg-pareto">
        <div className="wb-led-chart-title">
          <span>{chartTitle}</span>
          <small>IPOPT + AD</small>
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="2D Pareto front">
          <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <polyline fill="none" stroke="#38bdf8" strokeWidth="1.5" points={poly} />
          {sorted.map((pt, i) => {
            const isTop = topKeys.has(`${pt.aspect_ratio}:${pt.wing_loading_pa}`)
            return <circle key={i} cx={sx(pt.span_m)} cy={sy(paretoObjective(pt))} r={isTop ? 3.8 : 2.3} fill={isTop ? '#facc15' : '#38bdf8'} />
          })}
          <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">{l(`翼展 (${lenU})`, `Span (${lenU})`)}</text>
          <text x={4} y={pad.t + 9} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(dCost(yMax), 3)} {yUnit}</text>
          <text x={4} y={pad.t + ph} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(dCost(yMin), 3)}</text>
        </svg>
      </div>
    )
  }

  return (
    <div className="wb-led-tradeoff" data-testid="wb-tradeoff-view">
      {paretoSvg}
      {sens.length > 0 && (
        <div className="wb-led-sens" data-testid="wb-tradeoff-sensitivity">
          <small className="wb-led-sub"><b>{l('解析灵敏度排序 (AD 弹性 ∂lnJ/∂lnx)', 'AD Sensitivities (∂lnJ/∂lnx)')}</b></small>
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
                  <td><b>{cand.label}</b><small className="wb-led-sub">{cand.role} · #{cand.snapshot_sha256.slice(0, 6)}</small></td>
                  <td><code>{fmt(dLen(cand.native_span), 3)} {lenU}</code><small className="wb-led-sub">{fmt(dMass(cand.native_mass_kg), 3)} {massU}</small></td>
                  <td>
                    <code>{fmt(cand.native_cd_total, 4)}</code>
                    {cand.cd_delta != null && <small className="wb-led-sub">{cand.cd_delta >= 0 ? '+' : ''}{fmt(cand.cd_delta, 3)}</small>}
                  </td>
                  <td>
                    <code>{fmt(cand.native_ld, 3)}</code>
                    <small className="wb-led-sub">SM {cand.native_static_margin != null ? `${(cand.native_static_margin * 100).toFixed(1)}%` : '—'}</small>
                  </td>
                  <td>
                    <div className="wb-led-actions">
                      {onPreviewCandidate && (
                        <button type="button" className="wb-led-btn" data-testid="tradeoff-preview" disabled={busyKey !== null}
                          onClick={() => void runAction(`prev:${cand.candidate_ref}`, () => onPreviewCandidate(cand.candidate_ref))}>3D</button>
                      )}
                      {onFocusGeom && cand.geometry_id && (
                        <button type="button" className="wb-led-btn" data-testid="tradeoff-focus-fltk" disabled={busyKey !== null}
                          onClick={() => void runAction(`fltk:${cand.candidate_ref}`, () => onFocusGeom(cand.geometry_id!))}>{l('参数', 'FLTK')}</button>
                      )}
                      {onOpenAdb && cand.adb_artifact_ref && (
                        <button type="button" className="wb-led-btn" data-testid="tradeoff-open-adb" disabled={busyKey !== null}
                          onClick={() => void runAction(`adb:${cand.candidate_ref}`, () => onOpenAdb(cand))}>ADB</button>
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
