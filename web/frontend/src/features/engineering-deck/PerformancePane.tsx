/**
 * Standard Conceptual Performance Pane (C1 / C3 / Standard Performance Outputs):
 * - Fully operable without AI via POST /api/agent3/ledger/performance.
 * - Computes & renders:
 *   1) Payload–Range Diagram (Points A–D) SVG + table + CSV/SVG export
 *   2) Takeoff & Landing Field Length (Part 23/25 or eVTOL hover pad)
 *   3) Climb & Service/Absolute Ceiling SVG + profile CSV/SVG export
 *   4) Altitude–Mach (h–M) Flight Envelope SVG + CSV/SVG export
 *   5) Optional DAPCA-IV Conceptual Cost Breakdown (explicit_assumption)
 * - Honestly displays `Not Applicable` with engineering reasons for out-of-scope
 *   configurations (glider, helicopter, airship, hybrid, supersonic M >= 1.0).
 */
import { useEffect, useRef, useState } from 'react'
import { useAgent } from '../../agent/store'
import type {
  LedgerPerformance,
  VehicleClass,
  VehiclePropulsion,
} from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { ProvenanceBadge } from './ProvenanceBadge'

function fmt(v: number | null | undefined, digits = 4): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return Number(v.toPrecision(digits)).toString()
}

export function PerformancePane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const projectId = useAgent((s) => s.projectId)
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const error = useLedgerStore((s) => s.error)
  const runPerformance = useLedgerStore((s) => s.runPerformance)
  const unitSystem = useUnitStore((s) => s.system)
  const l = (cn: string, en: string) => (zh ? cn : en)

  const perf = ledger?.performance ?? null
  const profile = ledger?.vehicle_profile
  const buildupRef = ledger?.buildup?.reference
  const buildupDrag = ledger?.buildup?.drag

  const [acClass, setAcClass] = useState<VehicleClass>(profile?.aircraft_class ?? 'ga')
  const [propType, setPropType] = useState<VehiclePropulsion>(profile?.propulsion_type ?? 'fuel')
  const [engineType, setEngineType] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [mtowKg, setMtowKg] = useState('1157')
  const [oewKg, setOewKg] = useState('757')
  const [maxPayloadKg, setMaxPayloadKg] = useState('270')
  const [maxEnergyKg, setMaxEnergyKg] = useState('160')
  const [srefM2, setSrefM2] = useState('16.2')
  const [aspectRatio, setAspectRatio] = useState('7.4')
  const [cd0, setCd0] = useState('0.031')
  const [oswaldE, setOswaldE] = useState('0.80')
  const [clMax, setClMax] = useState('1.55')
  const [twSl, setTwSl] = useState('0.28')
  const [powerKw, setPowerKw] = useState('134')
  const [vCruise, setVCruise] = useState('63')
  const [hCruise, setHCruise] = useState('2440')
  const [includeCost, setIncludeCost] = useState(false)
  const [prodQty, setProdQty] = useState('100')

  const prRef = useRef<HTMLDivElement>(null)
  const climbRef = useRef<HTMLDivElement>(null)
  const envRef = useRef<HTMLDivElement>(null)

  // Auto-sync defaults from ledger vehicle profile / native buildup when available
  useEffect(() => {
    if (profile?.aircraft_class) setAcClass(profile.aircraft_class)
    if (profile?.propulsion_type) setPropType(profile.propulsion_type)
  }, [profile?.aircraft_class, profile?.propulsion_type])

  useEffect(() => {
    if (buildupRef?.sref && Number.isFinite(buildupRef.sref)) {
      setSrefM2(Number(buildupRef.sref.toPrecision(4)).toString())
      if (buildupRef.bref) {
        const ar = (buildupRef.bref * buildupRef.bref) / Math.max(1e-6, buildupRef.sref)
        setAspectRatio(Number(ar.toPrecision(3)).toString())
      }
    }
    if (buildupDrag?.parasite && Number.isFinite(buildupDrag.parasite)) {
      setCd0(Number(buildupDrag.parasite.toPrecision(4)).toString())
    }
  }, [buildupRef?.sref, buildupRef?.bref, buildupDrag?.parasite])

  const handleRun = async () => {
    if (!projectId) return
    const num = (s: string, fallback?: number) => {
      const n = Number(s)
      return Number.isFinite(n) ? n : fallback
    }
    const payload: Record<string, unknown> = {
      aircraft_class: acClass,
      propulsion_type: propType,
      engine_type: engineType,
      mtow_kg: num(mtowKg, 1157),
      oew_kg: num(oewKg, 757),
      max_payload_kg: num(maxPayloadKg, 270),
      max_fuel_or_battery_kg: num(maxEnergyKg, 160),
      sref_m2: num(srefM2, 16.2),
      aspect_ratio: num(aspectRatio, 7.4),
      cd0: num(cd0, 0.031),
      oswald_e: num(oswaldE, 0.8),
      cl_max: num(clMax, 1.55),
      thrust_weight_sl: num(twSl, 0.28),
      v_cruise_m_s: num(vCruise, 63),
      cruise_altitude_m: num(hCruise, 2440),
      include_cost: includeCost,
      production_qty: Math.max(1, Math.round(num(prodQty, 100) ?? 100)),
    }
    const pwr = num(powerKw)
    if (pwr && pwr > 0) payload.power_sl_kw = pwr
    await runPerformance(projectId, payload)
  }

  const lenU = displayUnit('m', unitSystem)
  const spdU = displayUnit('m/s', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const rngU = unitSystem === 'imperial' ? 'nmi' : 'km'
  const cLen = (m: number | null | undefined) => (typeof m === 'number' ? convertFromSi(m, 'm', unitSystem).value : null)
  const cSpd = (v: number | null | undefined) => (typeof v === 'number' ? convertFromSi(v, 'm/s', unitSystem).value : null)
  const cMass = (kg: number | null | undefined) => (typeof kg === 'number' ? convertFromSi(kg, 'kg', unitSystem).value : null)
  const cRng = (km: number | null | undefined) =>
    typeof km === 'number' ? (unitSystem === 'imperial' ? km * 0.539957 : km) : null

  return (
    <div className="perf-pane" data-testid="performance-pane">
      <ClosureChecklistBar />

      {/* Non-AI Conceptual Performance Input Form */}
      <div className="deck-card perf-form-card">
        <div className="deck-card-head">
          <span>{l('标准概念性能分析（无需 AI）', 'Standard Conceptual Performance (No AI Required)')}</span>
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <label className="deck-checkbox">
              <input
                type="checkbox"
                data-testid="perf-include-cost"
                checked={includeCost}
                onChange={(e) => setIncludeCost(e.target.checked)}
              />
              <span>{l('含 DAPCA-IV 估算成本', 'Include DAPCA-IV Cost')}</span>
            </label>
            <Button
              size="xs"
              variant="primary"
              disabled={saving || !projectId}
              data-testid="perf-run-btn"
              onClick={() => void handleRun()}
            >
              {saving ? l('计算中…', 'Computing…') : l('计算性能包线', 'Compute Performance')}
            </Button>
          </div>
        </div>

        <div className="deck-form-grid">
          <label className="deck-field">
            <span>{l('构型', 'Class')}</span>
            <select className="deck-input" data-testid="perf-class" value={acClass} onChange={(e) => setAcClass(e.target.value as VehicleClass)}>
              <option value="ga">GA</option>
              <option value="uav">UAV</option>
              <option value="transport">Transport</option>
              <option value="evtol">eVTOL</option>
              <option value="glider">Glider (N/A)</option>
              <option value="helicopter">Helicopter (N/A)</option>
              <option value="supersonic">Supersonic (N/A)</option>
              <option value="hybrid">Hybrid (N/A)</option>
            </select>
          </label>
          <label className="deck-field">
            <span>{l('动力', 'Propulsion')}</span>
            <select className="deck-input" data-testid="perf-propulsion" value={propType} onChange={(e) => setPropType(e.target.value as VehiclePropulsion)}>
              <option value="fuel">Fuel</option>
              <option value="electric">Electric</option>
              <option value="evtol">eVTOL</option>
              <option value="unpowered">Unpowered</option>
              <option value="hybrid">Hybrid</option>
            </select>
          </label>
          <label className="deck-field">
            <span>{l('发动机', 'Engine')}</span>
            <select className="deck-input" data-testid="perf-engine" value={engineType} onChange={(e) => setEngineType(e.target.value as 'piston' | 'turboprop' | 'jet')}>
              <option value="piston">Piston</option>
              <option value="turboprop">Turboprop</option>
              <option value="jet">Jet</option>
            </select>
          </label>
          <label className="deck-field"><span>MTOW (kg)</span><input className="deck-input" data-testid="perf-mtow" type="number" value={mtowKg} onChange={(e) => setMtowKg(e.target.value)} /></label>
          <label className="deck-field"><span>OEW (kg)</span><input className="deck-input" type="number" value={oewKg} onChange={(e) => setOewKg(e.target.value)} /></label>
          <label className="deck-field"><span>{l('最大商载 (kg)', 'Max Payload (kg)')}</span><input className="deck-input" type="number" value={maxPayloadKg} onChange={(e) => setMaxPayloadKg(e.target.value)} /></label>
          <label className="deck-field"><span>{l('最大燃油/电池 (kg)', 'Max Fuel/Batt (kg)')}</span><input className="deck-input" type="number" value={maxEnergyKg} onChange={(e) => setMaxEnergyKg(e.target.value)} /></label>
          <label className="deck-field"><span>Sref (m²)</span><input className="deck-input" type="number" step="0.1" value={srefM2} onChange={(e) => setSrefM2(e.target.value)} /></label>
          <label className="deck-field"><span>AR</span><input className="deck-input" type="number" step="0.1" value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value)} /></label>
          <label className="deck-field"><span>CD0</span><input className="deck-input" type="number" step="0.001" value={cd0} onChange={(e) => setCd0(e.target.value)} /></label>
          <label className="deck-field"><span>e</span><input className="deck-input" type="number" step="0.02" value={oswaldE} onChange={(e) => setOswaldE(e.target.value)} /></label>
          <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.05" value={clMax} onChange={(e) => setClMax(e.target.value)} /></label>
          <label className="deck-field"><span>T/W SL</span><input className="deck-input" type="number" step="0.02" value={twSl} onChange={(e) => setTwSl(e.target.value)} /></label>
          <label className="deck-field"><span>P_SL (kW)</span><input className="deck-input" type="number" value={powerKw} onChange={(e) => setPowerKw(e.target.value)} /></label>
          <label className="deck-field"><span>V_cruise (m/s)</span><input className="deck-input" type="number" value={vCruise} onChange={(e) => setVCruise(e.target.value)} /></label>
          <label className="deck-field"><span>h_cruise (m)</span><input className="deck-input" type="number" value={hCruise} onChange={(e) => setHCruise(e.target.value)} /></label>
          {includeCost && (
            <label className="deck-field"><span>{l('产量 Q', 'Qty Q')}</span><input className="deck-input" type="number" value={prodQty} onChange={(e) => setProdQty(e.target.value)} /></label>
          )}
        </div>
        {error && <div className="deck-error">{error}</div>}
      </div>

      {/* Honest Not Applicable Guard */}
      {perf?.status === 'not_applicable' && (
        <div className="deck-card perf-na-card" data-testid="perf-not-applicable">
          <div className="deck-card-head">
            <span>{l('当前构型不适用亚音速概念性能包线模型', 'Not Applicable — Out of Subsonic Conceptual Model Scope')}</span>
            <span className="spec-badge is-fail">{l('不适用', 'Not Applicable')}</span>
          </div>
          <p className="wb-led-reason" style={{ margin: 0 }}>
            {(perf.applicability?.reasons ?? []).join(' · ') || perf.reason || l('构型超出验证范围，已停止输出避免误导。', 'Outside validated envelope; no numbers fabricated.')}
          </p>
        </div>
      )}

      {/* Verified Performance Outputs */}
      {perf && perf.status !== 'not_applicable' && perf.payload_range && perf.field_performance && perf.climb_ceiling && perf.flight_envelope && (
        <>
          {/* Provenance & Key KPI Summary */}
          <div className="perf-kpi-row" data-testid="perf-kpi-summary">
            <div className="perf-kpi">
              <span className="perf-kpi-label">{l('谐振航程 (B点)', 'Harmonic Range (Pt B)')}</span>
              <strong>{fmt(cRng(perf.payload_range.harmonic_range_km), 4)} {rngU}</strong>
            </div>
            <div className="perf-kpi">
              <span className="perf-kpi-label">{l('转场航程 (D点)', 'Ferry Range (Pt D)')}</span>
              <strong>{fmt(cRng(perf.payload_range.ferry_range_km), 4)} {rngU}</strong>
            </div>
            <div className="perf-kpi">
              <span className="perf-kpi-label">
                {perf.field_performance.mode === 'vtol' ? l('悬停推重比', 'Hover T/W') : l('起飞总距 (TOFL)', 'Takeoff Distance')}
              </span>
              <strong>
                {perf.field_performance.mode === 'vtol'
                  ? fmt(perf.field_performance.hover_tw_ratio, 3)
                  : `${fmt(cLen(perf.field_performance.takeoff_total_m), 4)} ${lenU}`}
              </strong>
            </div>
            <div className="perf-kpi">
              <span className="perf-kpi-label">{l('着陆总距', 'Landing Distance')}</span>
              <strong>
                {perf.field_performance.mode === 'vtol'
                  ? 'VTOL Pad'
                  : `${fmt(cLen(perf.field_performance.landing_total_m), 4)} ${lenU}`}
              </strong>
            </div>
            <div className="perf-kpi">
              <span className="perf-kpi-label">{l('海平面爬升率', 'SL Climb Rate')}</span>
              <strong>{fmt(cSpd(perf.climb_ceiling.sea_level_roc_m_s), 3)} {spdU}</strong>
            </div>
            <div className="perf-kpi">
              <span className="perf-kpi-label">{l('实用升限', 'Service Ceiling')}</span>
              <strong>{fmt(cLen(perf.climb_ceiling.service_ceiling_m), 4)} {lenU}</strong>
            </div>
            <div className="perf-kpi">
              <span className="perf-kpi-label">{l('最大平飞马赫', 'Max Level Mach')}</span>
              <strong>M {fmt(perf.flight_envelope.max_level_mach, 3)}</strong>
            </div>
          </div>

          {/* Provenance ribbon */}
          {perf.provenance && (
            <div className="perf-prov-ribbon">
              <span className="closure-label">{l('输入来源溯源', 'Input Provenance')}:</span>
              {Object.entries(perf.provenance).map(([k, tag]) => (
                <span key={k} className="perf-prov-item">
                  <code>{k}</code>
                  <ProvenanceBadge tag={tag} zh={zh} />
                </span>
              ))}
            </div>
          )}

          {/* 3 Standard Performance Diagrams */}
          <div className="envelopes-grid">
            {/* 1. Payload-Range SVG */}
            <div className="deck-card" ref={prRef}>
              <div className="deck-card-head">
                <span>{l('载荷-航程图 (Payload–Range)', 'Payload–Range Diagram')}</span>
                <div className="deck-export-btns">
                  <Button
                    size="xs"
                    variant="ghost"
                    data-testid="export-pr-svg"
                    onClick={() => downloadChartContainerSvg(prRef.current, 'payload-range.svg')}
                  >
                    SVG
                  </Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    data-testid="export-pr-csv"
                    onClick={() =>
                      downloadCsv(
                        ['Point', 'Label', 'Range_km', 'Payload_kg', 'Energy_kg', 'TOW_kg'],
                        perf.payload_range!.points.map((p) => [p.id, p.label, p.range_km, p.payload_kg, p.energy_mass_kg, p.tow_kg]),
                        'payload-range.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <PayloadRangeSvg
                points={perf.payload_range.points}
                rngU={rngU}
                massU={massU}
                cRng={cRng}
                cMass={cMass}
              />
              <table className="spec-table">
                <thead>
                  <tr>
                    <th>{l('点', 'Pt')}</th>
                    <th>{l('航程', 'Range')} ({rngU})</th>
                    <th>{l('商载', 'Payload')} ({massU})</th>
                    <th>TOW ({massU})</th>
                  </tr>
                </thead>
                <tbody>
                  {perf.payload_range.points.map((p) => (
                    <tr key={p.id}>
                      <td><strong>{p.id}</strong></td>
                      <td className="num">{fmt(cRng(p.range_km), 4)}</td>
                      <td className="num">{fmt(cMass(p.payload_kg), 4)}</td>
                      <td className="num">{fmt(cMass(p.tow_kg), 4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* 2. Climb & Ceiling SVG */}
            <div className="deck-card" ref={climbRef}>
              <div className="deck-card-head">
                <span>{l('爬升率与升限 (ROC – h)', 'Climb & Ceiling (ROC – h)')}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(climbRef.current, 'climb-ceiling.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Altitude_m', 'ROC_max_m_s', 'Vy_m_s', 'Vx_m_s', 'Time_to_climb_min'],
                        perf.climb_ceiling!.profile.map((r) => [r.altitude_m, r.roc_max_m_s, r.vy_m_s, r.vx_m_s, r.time_to_climb_min]),
                        'climb-ceiling.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <ClimbCeilingSvg
                climb={perf.climb_ceiling}
                lenU={lenU}
                spdU={spdU}
                cLen={cLen}
                cSpd={cSpd}
              />
              <div className="deck-card-sub">
                {l('海平面 Vy', 'SL Vy')}: {fmt(cSpd(perf.climb_ceiling.sea_level_vy_m_s), 3)} {spdU} ·{' '}
                {l('Vx', 'Vx')}: {fmt(cSpd(perf.climb_ceiling.sea_level_vx_m_s), 3)} {spdU} ·{' '}
                {l('绝对升限', 'Abs. Ceiling')}: {fmt(cLen(perf.climb_ceiling.absolute_ceiling_m), 4)} {lenU}
              </div>
            </div>

            {/* 3. Altitude-Mach Flight Envelope SVG */}
            <div className="deck-card" ref={envRef}>
              <div className="deck-card-head">
                <span>{l('高度-马赫飞行包线 (h – M)', 'Flight Envelope (h – M)')}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(envRef.current, 'flight-envelope.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Altitude_m', 'M_stall', 'M_vmo', 'M_mmo', 'M_min_feasible', 'M_max_feasible'],
                        perf.flight_envelope!.points.map((r) => [r.altitude_m, r.m_stall, r.m_vmo, r.m_mmo, r.m_min_feasible ?? '', r.m_max_feasible ?? '']),
                        'flight-envelope.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <FlightEnvelopeSvg env={perf.flight_envelope} lenU={lenU} cLen={cLen} />
              <div className="deck-card-sub">
                VMO: {fmt(cSpd(perf.flight_envelope.v_mo_m_s), 3)} {spdU} · MMO: {fmt(perf.flight_envelope.m_mo, 3)} ·{' '}
                {l('最高可行高度', 'Max Alt')}: {fmt(cLen(perf.flight_envelope.max_envelope_altitude_m), 4)} {lenU}
              </div>
            </div>

            {/* 4. Optional DAPCA-IV Conceptual Cost */}
            {perf.cost_dapca_iv && (
              <div className="deck-card" data-testid="perf-cost-card">
                <div className="deck-card-head">
                  <span>{l('DAPCA-IV 概念成本估算 (Raymer Ch. 18)', 'DAPCA-IV Conceptual Cost (Raymer Ch. 18)')}</span>
                  <ProvenanceBadge tag={perf.cost_dapca_iv.provenance} zh={zh} />
                </div>
                {perf.cost_dapca_iv.status === 'not_applicable' ? (
                  <div className="wb-led-reason">{perf.cost_dapca_iv.reason}</div>
                ) : (
                  <div className="wb-led-dyn">
                    <table>
                      <tbody>
                        <tr>
                          <td>{l('单机飞离估价 (Unit Flyaway)', 'Unit Flyaway (est.)')}</td>
                          <td className="num"><strong>${(perf.cost_dapca_iv.unit_flyaway_usd ?? 0).toLocaleString()}</strong></td>
                        </tr>
                        <tr>
                          <td>{l('项目总估算 (Q=' + perf.cost_dapca_iv.production_qty + ')', 'Total Program (Q=' + perf.cost_dapca_iv.production_qty + ')')}</td>
                          <td className="num">${(perf.cost_dapca_iv.total_program_usd ?? 0).toLocaleString()}</td>
                        </tr>
                        <tr>
                          <td>{l('工程 / 工装 / 制造工时', 'Eng / Tool / Mfg Hours')}</td>
                          <td className="num">
                            {Math.round(perf.cost_dapca_iv.hours?.engineering ?? 0).toLocaleString()} /{' '}
                            {Math.round(perf.cost_dapca_iv.hours?.tooling ?? 0).toLocaleString()} /{' '}
                            {Math.round(perf.cost_dapca_iv.hours?.manufacturing ?? 0).toLocaleString()} hr
                          </td>
                        </tr>
                      </tbody>
                    </table>
                    <div className="deck-card-sub" style={{ marginTop: 6 }}>{perf.cost_dapca_iv.note}</div>
                  </div>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}

function PayloadRangeSvg({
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

function ClimbCeilingSvg({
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

function FlightEnvelopeSvg({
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
