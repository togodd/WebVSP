/**
 * Cross-Configuration Conceptual Performance Pane (C1 / C3 / C4 / D2):
 * Composes `PerformanceFormCard` + KPI ribbons + C4/Standard SVG chart cards.
 */
import { useRef } from 'react'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { FidelityDisclosure } from './FidelityDisclosure'
import { GliderPolarSvg, HelicopterPowerSvg } from './PerformanceC4Charts'
import { ClimbCeilingSvg, FlightEnvelopeSvg, PayloadRangeSvg } from './PerformanceCharts'
import { PerformanceFormCard } from './PerformanceFormCard'
import { ProvenanceBadge } from './ProvenanceBadge'

function fmt(v: number | null | undefined, digits = 4): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return Number(v.toPrecision(digits)).toString()
}

export function PerformancePane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const ledger = useLedgerStore((s) => s.ledger)
  const unitSystem = useUnitStore((s) => s.system)
  const l = (cn: string, en: string) => (zh ? cn : en)
  const perf = ledger?.performance ?? null

  const prRef = useRef<HTMLDivElement>(null)
  const climbRef = useRef<HTMLDivElement>(null)
  const envRef = useRef<HTMLDivElement>(null)
  const gliderRef = useRef<HTMLDivElement>(null)
  const heliRef = useRef<HTMLDivElement>(null)

  const lenU = displayUnit('m', unitSystem)
  const spdU = displayUnit('m/s', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const pwrU = displayUnit('kW', unitSystem)
  const presU = displayUnit('Pa', unitSystem)
  const rngU = displayUnit('km', unitSystem)
  const cLen = (m: number | null | undefined) => (typeof m === 'number' ? convertFromSi(m, 'm', unitSystem).value : null)
  const cSpd = (v: number | null | undefined) => (typeof v === 'number' ? convertFromSi(v, 'm/s', unitSystem).value : null)
  const cMass = (kg: number | null | undefined) => (typeof kg === 'number' ? convertFromSi(kg, 'kg', unitSystem).value : null)
  const cPwr = (kw: number | null | undefined) => (typeof kw === 'number' ? convertFromSi(kw, 'kw', unitSystem).value : null)
  const cPres = (pa: number | null | undefined) => (typeof pa === 'number' ? convertFromSi(pa, 'Pa', unitSystem).value : null)
  const cRng = (km: number | null | undefined) => (typeof km === 'number' ? convertFromSi(km, 'km', unitSystem).value : null)

  return (
    <div className="perf-pane" data-testid="performance-pane">
      <ClosureChecklistBar />
      <PerformanceFormCard l={l} />

      {perf?.status === 'not_applicable' && (
        <div className="deck-card perf-na-card" data-testid="perf-not-applicable">
          <div className="deck-card-head">
            <span>{l('当前构型超出概念性能模型适用域', 'Not Applicable — Outside Conceptual Performance Model Scope')}</span>
            <span className="spec-badge is-fail">{l('不适用', 'Not Applicable')}</span>
          </div>
          <p className="wb-led-reason" style={{ margin: 0 }}>
            {(perf.applicability?.reasons ?? []).join(' · ') || perf.reason || l('构型超出验证范围，已停止输出避免误导。', 'Outside validated envelope; no numbers fabricated.')}
          </p>
        </div>
      )}

      {perf && perf.status !== 'not_applicable' && (
        <>
          {perf.fidelity && (
            <div className="perf-c4-strip">
              <FidelityDisclosure fidelity={perf.fidelity} zh={zh} />
            </div>
          )}

          {perf.glider_polar && (
            <div className="perf-kpi-row" data-testid="perf-kpi-summary">
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最大滑翔比 (L/D)max', 'Best Glide L/D')}</span><strong>{fmt(perf.glider_polar.best_ld, 4)}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最佳滑翔速度 Vbg', 'Best Glide Vbg')}</span><strong>{fmt(cSpd(perf.glider_polar.v_best_glide_m_s), 3)} {spdU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最小下沉率 w_min', 'Min Sink Rate')}</span><strong>{fmt(cSpd(perf.glider_polar.min_sink_m_s), 3)} {spdU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('静风滑翔距离', 'Still-Air Glide Range')}</span><strong>{fmt(cRng(perf.glider_polar.still_air_glide_range_km), 3)} {rngU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最大静风滞空', 'Max Glide Endurance')}</span><strong>{fmt(perf.glider_polar.max_glide_endurance_min, 3)} min</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('失速 / 不可超越速度', 'V_stall / V_NE')}</span><strong>{fmt(cSpd(perf.glider_polar.v_stall_m_s), 3)} / {fmt(cSpd(perf.glider_polar.v_ne_m_s), 3)} {spdU}</strong></div>
            </div>
          )}

          {perf.helicopter_power && (
            <div className="perf-kpi-row" data-testid="perf-kpi-summary">
              <div className="perf-kpi"><span className="perf-kpi-label">{l('无地效悬停功率', 'Hover OGE Power')}</span><strong>{fmt(cPwr(perf.helicopter_power.p_hover_oge_kw), 4)} {pwrU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最小平飞功率 Pmin', 'Min Power (Vbe)')}</span><strong>{fmt(cPwr(perf.helicopter_power.p_min_kw), 4)} {pwrU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('无地效悬停升限', 'Hover OGE Ceiling')}</span><strong>{fmt(cLen(perf.helicopter_power.hover_ceiling_oge_m), 4)} {lenU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最佳航程速度 Vbr', 'Best Range Vbr')}</span><strong>{fmt(cSpd(perf.helicopter_power.v_best_range_m_s), 3)} {spdU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('谐振航程 (B点)', 'Harmonic Range')}</span><strong>{fmt(cRng(perf.payload_range?.harmonic_range_km), 4)} {rngU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('不可超越速度 V_NE', 'V_NE (μ≤0.4)')}</span><strong>{fmt(cSpd(perf.helicopter_power.v_ne_m_s), 3)} {spdU}</strong></div>
            </div>
          )}

          {!perf.glider_polar && !perf.helicopter_power && perf.payload_range && perf.field_performance && perf.climb_ceiling && perf.flight_envelope && (
            <div className="perf-kpi-row" data-testid="perf-kpi-summary">
              <div className="perf-kpi"><span className="perf-kpi-label">{l('谐振航程 (B点)', 'Harmonic Range (Pt B)')}</span><strong>{fmt(cRng(perf.payload_range.harmonic_range_km), 4)} {rngU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('转场航程 (D点)', 'Ferry Range (Pt D)')}</span><strong>{fmt(cRng(perf.payload_range.ferry_range_km), 4)} {rngU}</strong></div>
              <div className="perf-kpi">
                <span className="perf-kpi-label">{perf.field_performance.mode === 'vtol' ? l('悬停推重比', 'Hover T/W') : l('起飞总距 (TOFL)', 'Takeoff Distance')}</span>
                <strong>{perf.field_performance.mode === 'vtol' ? fmt(perf.field_performance.hover_tw_ratio, 3) : `${fmt(cLen(perf.field_performance.takeoff_total_m), 4)} ${lenU}`}</strong>
              </div>
              <div className="perf-kpi">
                <span className="perf-kpi-label">{l('着陆总距', 'Landing Distance')}</span>
                <strong>{perf.field_performance.mode === 'vtol' ? 'VTOL Pad' : `${fmt(cLen(perf.field_performance.landing_total_m), 4)} ${lenU}`}</strong>
              </div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('海平面爬升率', 'SL Climb Rate')}</span><strong>{fmt(cSpd(perf.climb_ceiling.sea_level_roc_m_s), 3)} {spdU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('实用升限', 'Service Ceiling')}</span><strong>{fmt(cLen(perf.climb_ceiling.service_ceiling_m), 4)} {lenU}</strong></div>
              <div className="perf-kpi"><span className="perf-kpi-label">{l('最大平飞马赫', 'Max Level Mach')}</span><strong>M {fmt(perf.flight_envelope.max_level_mach, 3)}</strong></div>
            </div>
          )}

          {perf.hybrid_summary && (
            <div className="perf-prov-ribbon" data-testid="perf-hybrid-summary">
              <span className="closure-label">{l('油电混动拆分', 'Hybrid Split')}:</span>
              <span className="perf-prov-item"><code>H_P={fmt(perf.hybrid_summary.power_hybridization_hp, 3)}</code></span>
              <span className="perf-prov-item"><code>H_E={(perf.hybrid_summary.energy_hybridization_he * 100).toFixed(1)}%</code></span>
              <span className="perf-prov-item"><code>Batt={fmt(cMass(perf.hybrid_summary.battery_mass_kg), 4)} {massU} ({fmt(perf.hybrid_summary.battery_energy_kwh, 3)} kWh)</code></span>
              <span className="perf-prov-item"><code>Fuel={fmt(cMass(perf.hybrid_summary.fuel_mass_kg), 4)} {massU}</code></span>
              <span className="perf-prov-item"><code>{l('纯电航程', 'Elec-only')}={fmt(cRng(perf.hybrid_summary.electric_only_harmonic_km), 3)} {rngU}</code></span>
            </div>
          )}

          {perf.supersonic_summary && (
            <div className="perf-prov-ribbon" data-testid="perf-supersonic-summary">
              <span className="closure-label">{l('超音速气动与推力', 'Supersonic Aero & Propulsion')}:</span>
              <span className="perf-prov-item">
                <code>CD_wave={fmt(perf.supersonic_summary.cd_wave_cruise, 4)}</code>
                <ProvenanceBadge tag={perf.supersonic_summary.cd_wave_source} zh={zh} />
              </span>
              <span className="perf-prov-item"><code>K(M)={fmt(perf.supersonic_summary.k_induced_cruise, 3)}</code></span>
              <span className="perf-prov-item"><code>M_dry={fmt(perf.supersonic_summary.max_dry_mach, 3)}</code></span>
              <span className="perf-prov-item"><code>M_AB={fmt(perf.supersonic_summary.max_ab_mach, 3)}</code></span>
              <span className="perf-prov-item"><code>{l('亚音速转场', 'Subsonic Ferry')}={fmt(cRng(perf.supersonic_summary.subsonic_ferry_range_km), 4)} {rngU}</code></span>
            </div>
          )}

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

          <div className="envelopes-grid">
            {perf.glider_polar && (
              <div className="deck-card" ref={gliderRef}>
                <div className="deck-card-head">
                  <span>{l('滑翔极曲线与麦克雷迪速度 (Glide Polar)', 'Sailplane Glide Polar & Speed-to-Fly')}</span>
                  <div className="deck-export-btns">
                    <Button size="xs" variant="ghost" data-testid="export-glider-svg" onClick={() => downloadChartContainerSvg(gliderRef.current, 'glider-polar.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" data-testid="export-glider-csv" onClick={() => downloadCsv(['V_m_s', 'CL', 'CD', 'LD', 'Sink_m_s'], perf.glider_polar!.points.map((p) => [p.v_m_s, p.cl, p.cd, p.ld, p.sink_m_s]), 'glider-polar.csv')}>CSV</Button>
                  </div>
                </div>
                <GliderPolarSvg polar={perf.glider_polar} spdU={spdU} cSpd={cSpd} />
                <table className="spec-table">
                  <thead>
                    <tr>
                      <th>{l('热气流', 'Thermal')} ({spdU})</th>
                      <th>{l('最佳飞速 STF', 'V_STF')} ({spdU})</th>
                      <th>{l('下沉率', 'Sink')} ({spdU})</th>
                      <th>{l('越野均速', 'V_XC')} ({spdU})</th>
                    </tr>
                  </thead>
                  <tbody>
                    {perf.glider_polar.maccready.map((row) => (
                      <tr key={row.thermal_climb_m_s}>
                        <td className="num">{fmt(cSpd(row.thermal_climb_m_s), 3)}</td>
                        <td className="num">{fmt(cSpd(row.v_stf_m_s), 3)}</td>
                        <td className="num">{fmt(cSpd(row.sink_at_stf_m_s), 3)}</td>
                        <td className="num">{fmt(cSpd(row.avg_xc_speed_m_s), 3)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {perf.helicopter_power && (
              <div className="deck-card" ref={heliRef}>
                <div className="deck-card-head">
                  <span>{l('直升机前飞需用功率桶 (P – V)', 'Helicopter Forward-Flight Power Bucket')}</span>
                  <div className="deck-export-btns">
                    <Button size="xs" variant="ghost" data-testid="export-heli-svg" onClick={() => downloadChartContainerSvg(heliRef.current, 'helicopter-power.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" data-testid="export-heli-csv" onClick={() => downloadCsv(['V_m_s', 'mu', 'P_induced_kW', 'P_profile_kW', 'P_parasite_kW', 'P_total_kW'], perf.helicopter_power!.power_curve.map((r) => [r.v_m_s, r.mu, r.p_induced_kw, r.p_profile_kw, r.p_parasite_kw, r.p_total_kw]), 'helicopter-power.csv')}>CSV</Button>
                  </div>
                </div>
                <HelicopterPowerSvg heli={perf.helicopter_power} spdU={spdU} cSpd={cSpd} pwrU={pwrU} cPwr={cPwr} />
                <div className="deck-card-sub">
                  D={fmt(cLen(perf.helicopter_power.rotor_diameter_m), 4)} {lenU} · DL={fmt(cPres(perf.helicopter_power.disk_loading_pa), 4)} {presU} ·{' '}
                  {l('悬停裕度', 'Hover Margin')}={perf.helicopter_power.hover_power_margin}× · {l('等效 L/D', 'Eq. L/D')}={perf.helicopter_power.equivalent_ld_cruise}
                </div>
              </div>
            )}

            {perf.payload_range && (
              <div className="deck-card" ref={prRef}>
                <div className="deck-card-head">
                  <span>{l('载荷-航程图 (Payload–Range)', 'Payload–Range Diagram')}</span>
                  <div className="deck-export-btns">
                    <Button size="xs" variant="ghost" data-testid="export-pr-svg" onClick={() => downloadChartContainerSvg(prRef.current, 'payload-range.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" data-testid="export-pr-csv" onClick={() => downloadCsv(['Point', 'Label', 'Range_km', 'Payload_kg', 'Energy_kg', 'TOW_kg'], perf.payload_range!.points.map((p) => [p.id, p.label, p.range_km, p.payload_kg, p.energy_mass_kg, p.tow_kg]), 'payload-range.csv')}>CSV</Button>
                  </div>
                </div>
                <PayloadRangeSvg points={perf.payload_range.points} rngU={rngU} massU={massU} cRng={cRng} cMass={cMass} />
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
            )}

            {perf.climb_ceiling && (
              <div className="deck-card" ref={climbRef}>
                <div className="deck-card-head">
                  <span>{l('爬升率与升限 (ROC – h)', 'Climb & Ceiling (ROC – h)')}</span>
                  <div className="deck-export-btns">
                    <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(climbRef.current, 'climb-ceiling.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Altitude_m', 'ROC_max_m_s', 'Vy_m_s', 'Vx_m_s', 'Time_to_climb_min'], perf.climb_ceiling!.profile.map((r) => [r.altitude_m, r.roc_max_m_s, r.vy_m_s, r.vx_m_s, r.time_to_climb_min]), 'climb-ceiling.csv')}>CSV</Button>
                  </div>
                </div>
                <ClimbCeilingSvg climb={perf.climb_ceiling} lenU={lenU} spdU={spdU} cLen={cLen} cSpd={cSpd} />
                <div className="deck-card-sub">
                  {l('海平面 Vy', 'SL Vy')}: {fmt(cSpd(perf.climb_ceiling.sea_level_vy_m_s), 3)} {spdU} · Vx: {fmt(cSpd(perf.climb_ceiling.sea_level_vx_m_s), 3)} {spdU} · {l('绝对升限', 'Abs. Ceiling')}: {fmt(cLen(perf.climb_ceiling.absolute_ceiling_m), 4)} {lenU}
                </div>
              </div>
            )}

            {perf.flight_envelope && (
              <div className="deck-card" ref={envRef}>
                <div className="deck-card-head">
                  <span>{l('高度-马赫飞行包线 (h – M)', 'Flight Envelope (h – M)')}</span>
                  <div className="deck-export-btns">
                    <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(envRef.current, 'flight-envelope.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Altitude_m', 'M_stall', 'M_vmo', 'M_mmo', 'M_min_feasible', 'M_max_feasible'], perf.flight_envelope!.points.map((r) => [r.altitude_m, r.m_stall, r.m_vmo, r.m_mmo, r.m_min_feasible ?? '', r.m_max_feasible ?? '']), 'flight-envelope.csv')}>CSV</Button>
                  </div>
                </div>
                <FlightEnvelopeSvg env={perf.flight_envelope} lenU={lenU} cLen={cLen} />
                <div className="deck-card-sub">
                  VMO: {fmt(cSpd(perf.flight_envelope.v_mo_m_s), 3)} {spdU} · MMO: {fmt(perf.flight_envelope.m_mo, 3)} · {l('最高可行高度', 'Max Alt')}: {fmt(cLen(perf.flight_envelope.max_envelope_altitude_m), 4)} {lenU}
                </div>
              </div>
            )}

            {perf.cost_dapca_iv && (
              <div className="deck-card" data-testid="perf-cost-card">
                <div className="deck-card-head">
                  <span>{l('DAPCA-IV 概念成本估算 (Raymer Ch. 18)', 'DAPCA-IV Conceptual Cost (Raymer Ch. 18)')}</span>
                  <div className="deck-export-btns">
                    <ProvenanceBadge tag={perf.cost_dapca_iv.provenance} zh={zh} />
                    {perf.cost_dapca_iv.status !== 'not_applicable' && (
                      <Button
                        size="xs"
                        variant="ghost"
                        data-testid="export-cost-csv"
                        onClick={() =>
                          downloadCsv(
                            ['Item', 'Value', 'Unit'],
                            [
                              ['production_qty', perf.cost_dapca_iv?.production_qty ?? '', 'units'],
                              ['unit_flyaway_usd', perf.cost_dapca_iv?.unit_flyaway_usd ?? '', 'USD'],
                              ['total_program_usd', perf.cost_dapca_iv?.total_program_usd ?? '', 'USD'],
                              ['engineering_hours', perf.cost_dapca_iv?.hours?.engineering ?? '', 'hr'],
                              ['tooling_hours', perf.cost_dapca_iv?.hours?.tooling ?? '', 'hr'],
                              ['manufacturing_hours', perf.cost_dapca_iv?.hours?.manufacturing ?? '', 'hr'],
                              ['quality_control_hours', perf.cost_dapca_iv?.hours?.quality_control ?? '', 'hr'],
                            ],
                            'dapca-iv-cost.csv',
                          )
                        }
                      >
                        CSV
                      </Button>
                    )}
                  </div>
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
                          <td>{l('工程 / 工装 / 制造 / 质控工时', 'Eng / Tool / Mfg / QC Hours')}</td>
                          <td className="num">
                            {Math.round(perf.cost_dapca_iv.hours?.engineering ?? 0).toLocaleString()} /{' '}
                            {Math.round(perf.cost_dapca_iv.hours?.tooling ?? 0).toLocaleString()} /{' '}
                            {Math.round(perf.cost_dapca_iv.hours?.manufacturing ?? 0).toLocaleString()} /{' '}
                            {Math.round(perf.cost_dapca_iv.hours?.quality_control ?? 0).toLocaleString()} hr
                          </td>
                        </tr>
                      </tbody>
                    </table>
                    <div className="deck-card-sub" style={{ marginTop: 6 }}>{perf.cost_dapca_iv.note}</div>
                    <FidelityDisclosure
                      fidelity={{
                        domain: 'cost_dapca_iv',
                        title: 'DAPCA-IV Parametric Cost Model',
                        level: 'L1_Empirical',
                        method: 'RAND DAPCA-IV (Raymer Ch. 18) parametric labor & materials CERs',
                        regime: 'Conceptual metallic/composite airframe rough order-of-magnitude (ROM) budgeting',
                        assumptions: ['Historical aluminum/composite wrap rates indexed to reference CPI year'],
                        limitations: ['Excludes engine procurement, certification fees, avionics customization, and inflation beyond reference CPI year'],
                      }}
                      zh={zh}
                      compact
                    />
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
