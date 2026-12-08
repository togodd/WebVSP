/**
 * Envelopes, Airfoil, Weights/V-n, Dynamics & Pareto Tradeoff Pane (C1–C3):
 * Composes `DeckToolDrawers` + all canonical wb-svg-* charts and SVG/CSV export actions.
 */
import { useRef, useState } from 'react'
import { agentFetch } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { ledgerClient, type LedgerDynamicMode } from '../../agent/transport/ledgerClient'
import { focusGeomEditor } from '../../api/wasmEngine'
import { FidelityDisclosure } from '../../design-system/FidelityDisclosure'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { convertFromSi, displayUnit, M2_PER_FT2, parseToSi, useUnitStore } from '../../domain/units/unitSystem'
import { useT } from '../../i18n'
import { triggerBlobDownload } from '../../lib/download'
import {
  openProjectAdbArtifact,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { useLayoutStore } from '../../shell/layoutStore'
import { CarpetPlotSvg } from './charts/CarpetPlotSvg'
import { CgPotatoSvg } from './charts/CgPotatoSvg'
import { ConstraintEnvelopeSvg } from './charts/ConstraintEnvelopeSvg'
import { DynamicsModesView } from './charts/DynamicsModesView'
import { SpanwiseLoadSvg } from './charts/SpanwiseLoadSvg'
import { TradeoffComparisonView } from './charts/TradeoffComparisonView'
import { VnEnvelopeSvg } from './charts/VnEnvelopeSvg'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { AirfoilSummaryView, DeckToolDrawers, type DeckToolForm } from './DeckToolDrawers'
import { ProvenanceBadge } from './ProvenanceBadge'

export function EnvelopesModesPane() {
  const t = useT()
  const ledger = useLedgerStore((s) => s.ledger)
  const loading = useLedgerStore((s) => s.loading)
  const saving = useLedgerStore((s) => s.saving)
  const error = useLedgerStore((s) => s.error)
  const refresh = useLedgerStore((s) => s.refresh)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const runLoadsWeight = useLedgerStore((s) => s.runLoadsWeight)
  const runDynamics = useLedgerStore((s) => s.runDynamics)
  const projectId = useAgent((s) => s.projectId)
  const unitSystem = useUnitStore((s) => s.system)
  const massU = displayUnit('kg', unitSystem)

  const [toolForm, setToolForm] = useState<DeckToolForm>('none')
  const [exportingReview, setExportingReview] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [overrideDrafts, setOverrideDrafts] = useState<Record<string, string>>({})

  const constraintRef = useRef<HTMLDivElement>(null)
  const spanwiseRef = useRef<HTMLDivElement>(null)
  const vnRef = useRef<HTMLDivElement>(null)
  const cgRef = useRef<HTMLDivElement>(null)
  const airfoilRef = useRef<HTMLDivElement>(null)
  const dynamicsRef = useRef<HTMLDivElement>(null)
  const tradeoffRef = useRef<HTMLDivElement>(null)
  const carpetRef = useRef<HTMLDivElement>(null)

  const cgPotato = ledger?.loads_weight?.cg_potato ?? null
  const vnEnvelope = ledger?.loads_weight?.vn_envelope ?? null
  const class2 = ledger?.loads_weight?.class2_weights ?? null
  const tradeoff = ledger?.tradeoff ?? null
  const parameterSweep = ledger?.parameter_sweep ?? null
  const latestAirfoil = ledger?.airfoil_studies?.length
    ? ledger.airfoil_studies[ledger.airfoil_studies.length - 1]
    : null

  const hasAny = Boolean(
    ledger?.weight_balance ||
      cgPotato ||
      vnEnvelope ||
      class2 ||
      latestAirfoil ||
      ledger?.dynamics ||
      ledger?.buildup?.spanwise_profile?.length ||
      ledger?.constraint_envelope ||
      tradeoff ||
      parameterSweep,
  )

  const resetScopeKey = `${projectId ?? ''}:${unitSystem}`
  const [prevResetScopeKey, setPrevResetScopeKey] = useState(resetScopeKey)
  if (resetScopeKey !== prevResetScopeKey) {
    setPrevResetScopeKey(resetScopeKey)
    setOverrideDrafts({})
    setActionError(null)
  }

  const OVERRIDABLE_CLASS2_KEYS = new Set([
    'wing', 'fuselage', 'htail', 'vtail', 'landing_gear', 'propulsion', 'systems_avionics',
  ])

  const handleApplyClass2Overrides = async (reset = false, removeKey?: string) => {
    if (!projectId || !class2) return
    setActionError(null)
    const nextOverrides: Record<string, number> = {}
    if (!reset) {
      for (const [k, existing] of Object.entries(class2.component_overrides_kg ?? {})) {
        if (OVERRIDABLE_CLASS2_KEYS.has(k) && k !== removeKey && typeof existing === 'number') {
          nextOverrides[k] = existing
        }
      }
      if (!removeKey) {
        for (const [k, raw] of Object.entries(overrideDrafts)) {
          if (!OVERRIDABLE_CLASS2_KEYS.has(k)) continue
          if (!raw.trim()) continue
          const parsed = parseToSi(raw, 'kg', unitSystem)
          if (!parsed || !Number.isFinite(parsed.siValue) || parsed.siValue < 0 || parsed.siValue > 1e6) {
            setActionError(
              t('deck.envelopes.err.invalidOverride', { component: k, raw, unit: massU }),
            )
            return
          }
          nextOverrides[k] = parsed.siValue
        }
      }
    }
    const savedInputs = ledger?.loads_weight?.inputs_used
    const buildupUnit = ledger?.buildup?.length_unit
    const rawSref = ledger?.buildup?.reference?.sref
    const rawBref = ledger?.buildup?.reference?.bref
    const srefSi =
      typeof rawSref === 'number' && rawSref > 0
        ? buildupUnit === 'ft'
          ? rawSref * M2_PER_FT2
          : rawSref
        : 16.2
    const arFallback =
      typeof rawBref === 'number' && rawBref > 0 && typeof rawSref === 'number' && rawSref > 0
        ? Math.max(2, (rawBref * rawBref) / rawSref)
        : 7.4
    const basePayload: Record<string, unknown> =
      savedInputs && typeof savedInputs === 'object' && Object.keys(savedInputs).length > 0
        ? { ...savedInputs, run_class2: true }
        : {
            aircraft_class: class2.aircraft_class,
            category: vnEnvelope?.category ?? 'normal',
            mtow_kg: class2.mtow_target_kg,
            sref_m2: srefSi,
            aspect_ratio: arFallback,
            fuselage_length_m: 8.3,
            fuselage_diameter_m: 1.2,
            v_cruise_m_s: vnEnvelope?.speeds_m_s?.V_C ?? 63,
            fuel_mass_kg: class2.breakdown_kg.fuel ?? 0,
            battery_mass_kg: class2.breakdown_kg.battery ?? 0,
            payload_mass_kg: class2.breakdown_kg.payload ?? 0,
            run_class2: true,
          }
    const res = await runLoadsWeight(projectId, {
      ...basePayload,
      ...(Object.keys(nextOverrides).length > 0 ? { component_overrides_kg: nextOverrides } : {}),
    })
    if (res) setOverrideDrafts({})
  }

  const handleExportReviewPackage = async () => {
    if (!projectId || exportingReview) return
    setExportingReview(true)
    setActionError(null)
    try {
      const resp = await agentFetch(ledgerClient.reviewPackageUrl(projectId), { cache: 'no-store' })
      if (!resp.ok) {
        const text = await resp.text().catch(() => '')
        throw new Error(text || `HTTP ${resp.status}`)
      }
      triggerBlobDownload(await resp.blob(), `review-package-${projectId.slice(0, 8)}.zip`, 10000)
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e))
    } finally {
      setExportingReview(false)
    }
  }

  return (
    <div className="deck-pane-stack" data-testid="envelopes-modes-pane">
      <ClosureChecklistBar />

      <div className="envelopes-toolbar">
        <span>{t('deck.envelopes.toolbar')}</span>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          {projectId && (
            <>
              <Button size="xs" variant={toolForm === 'screen' ? 'primary' : 'ghost'} data-testid="env-open-screen" onClick={() => setToolForm(toolForm === 'screen' ? 'none' : 'screen')}>
                {t('deck.envelopes.btn.screen')}
              </Button>
              <Button size="xs" variant={toolForm === 'airfoil' ? 'primary' : 'ghost'} data-testid="env-open-airfoil" onClick={() => setToolForm(toolForm === 'airfoil' ? 'none' : 'airfoil')}>
                {t('deck.envelopes.btn.airfoil')}
              </Button>
              <Button size="xs" variant={toolForm === 'loads' ? 'primary' : 'ghost'} data-testid="env-open-loads" onClick={() => setToolForm(toolForm === 'loads' ? 'none' : 'loads')}>
                {t('deck.envelopes.btn.loads')}
              </Button>
              <Button size="xs" variant="ghost" disabled={saving} data-testid="env-run-dynamics" onClick={() => void runDynamics(projectId)}>
                {t('deck.envelopes.btn.dynamics')}
              </Button>
              <Button size="xs" variant={toolForm === 'tradeoff' ? 'primary' : 'ghost'} data-testid="env-open-tradeoff" onClick={() => setToolForm(toolForm === 'tradeoff' ? 'none' : 'tradeoff')}>
                {t('deck.envelopes.btn.tradeoff')}
              </Button>
              <Button size="xs" variant={toolForm === 'sweep' ? 'primary' : 'ghost'} data-testid="env-open-sweep" onClick={() => setToolForm(toolForm === 'sweep' ? 'none' : 'sweep')}>
                {t('deck.envelopes.btn.sweep')}
              </Button>
              <Button variant="ghost" size="xs" disabled={loading} data-testid="wb-ledger-refresh" onClick={() => void refresh(projectId)}>
                {loading ? t('deck.common.refreshing') : t('deck.envelopes.btn.refresh')}
              </Button>
              <Button variant="ghost" size="xs" disabled={exportingReview} data-testid="wb-review-package-export" onClick={() => void handleExportReviewPackage()}>
                {exportingReview ? t('deck.envelopes.btn.exporting') : t('deck.envelopes.btn.exportReview')}
              </Button>
            </>
          )}
        </div>
      </div>

      {(error || actionError) && (
        <div className="deck-error" style={{ margin: '4px 12px' }}>
          {error || actionError}
        </div>
      )}

      <DeckToolDrawers toolForm={toolForm} projectId={projectId} onClose={() => setToolForm('none')} />

      {!hasAny ? (
        <div className="deck-empty">{t('deck.envelopes.empty')}</div>
      ) : (
        <div className="envelopes-grid">
          {ledger?.constraint_envelope && (
            <div className="deck-card" ref={constraintRef}>
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.constraint')}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="explicit_assumption" />
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(constraintRef.current, 'constraint-envelope.svg')}>SVG</Button>
                  <Button size="xs" variant="ghost" onClick={() => downloadCsv(['WingLoading_Pa', 'Required_TW', 'Feasible'], (ledger.constraint_envelope?.wing_loading_pa ?? []).map((ws, i) => [ws, ledger.constraint_envelope?.required_thrust_weight?.[i] ?? '', ledger.constraint_envelope?.feasible?.[i] ?? '']), 'constraint-envelope.csv')}>CSV</Button>
                </div>
              </div>
              <ConstraintEnvelopeSvg
                envelope={ledger.constraint_envelope}
                buildup={ledger.buildup ?? null}
                onDesignPointCommit={
                  projectId
                    ? (pt) => {
                        void updateLedger(projectId, { selected_design_point: pt })
                      }
                    : undefined
                }
                onDesignPointClear={
                  projectId
                    ? () => {
                        void updateLedger(projectId, { clear_selected_design_point: true })
                      }
                    : undefined
                }
              />
              <FidelityDisclosure fidelity={ledger.constraint_envelope.fidelity} compact />
            </div>
          )}

          {parameterSweep && (
            <div className="deck-card" ref={carpetRef} data-testid="carpet-sweep-card">
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.carpet')}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="explicit_assumption" />
                  {parameterSweep.grid.some((row) => row.some((c) => typeof c.mtow_kg === 'number' && Number.isFinite(c.mtow_kg))) && (
                    <Button size="xs" variant="ghost" data-testid="export-carpet-svg" onClick={() => downloadChartContainerSvg(carpetRef.current, 'carpet-sweep.svg')}>SVG</Button>
                  )}
                  <Button
                    size="xs"
                    variant="ghost"
                    data-testid="export-carpet-csv"
                    onClick={() =>
                      downloadCsv(
                        [parameterSweep.x_param, parameterSweep.y_param, 'Feasible', 'MTOW_kg', 'EnergyMass_kg', 'LD', 'TW_req'],
                        parameterSweep.grid.flatMap((row) =>
                          row.map((c) => [c.x, c.y, c.feasible, c.mtow_kg ?? '', c.energy_mass_kg ?? '', c.ld_cruise ?? '', c.tw_required ?? '']),
                        ),
                        'carpet-sweep.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <CarpetPlotSvg sweep={parameterSweep} />
              <FidelityDisclosure fidelity={parameterSweep.fidelity} compact />
            </div>
          )}

          {latestAirfoil && (
            <div className="deck-card" ref={airfoilRef} data-testid="wb-svg-airfoil">
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.airfoil', { airfoil: latestAirfoil.airfoil })}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="explicit_assumption" />
                  {latestAirfoil.polar && latestAirfoil.polar.length > 0 && (
                    <>
                      <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(airfoilRef.current, `airfoil-${latestAirfoil.airfoil}.svg`)}>SVG</Button>
                      <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Alpha_deg', 'CL', 'CD', 'CM'], latestAirfoil.polar!.map((p) => [p.alpha_deg, p.cl, p.cd, p.cm]), `airfoil-${latestAirfoil.airfoil}.csv`)}>CSV</Button>
                    </>
                  )}
                </div>
              </div>
              <AirfoilSummaryView study={latestAirfoil} />
              <FidelityDisclosure fidelity={latestAirfoil.fidelity} compact />
            </div>
          )}

          {ledger?.buildup?.spanwise_profile && ledger.buildup.spanwise_profile.length >= 3 && (
            <div className="deck-card" ref={spanwiseRef}>
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.spanwise')}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="native_evidence" />
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(spanwiseRef.current, 'spanwise-lift.svg')}>SVG</Button>
                  <Button size="xs" variant="ghost" onClick={() => downloadCsv(['y', 'eta', 'cl', 'cl_c_cref'], ledger.buildup!.spanwise_profile!.map((p) => [p.y, p.eta, p.cl, p.cl_c_cref]), 'spanwise-lift.csv')}>CSV</Button>
                </div>
              </div>
              <SpanwiseLoadSvg buildup={ledger.buildup} />
              <FidelityDisclosure fidelity={ledger.buildup.fidelity} compact />
            </div>
          )}

          {vnEnvelope && (
            <div className="deck-card" ref={vnRef}>
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.vn')}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="verified_prior" />
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(vnRef.current, 'vn-envelope.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Curve', 'V_m_s', 'n'],
                        [
                          ...vnEnvelope.maneuver_positive.map((p) => ['maneuver_pos', p.v_m_s, p.n]),
                          ...vnEnvelope.maneuver_negative.map((p) => ['maneuver_neg', p.v_m_s, p.n]),
                          ...vnEnvelope.gust_positive.map((p) => ['gust_pos', p.v_m_s, p.n]),
                          ...vnEnvelope.gust_negative.map((p) => ['gust_neg', p.v_m_s, p.n]),
                        ],
                        'vn-envelope.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <VnEnvelopeSvg vn={vnEnvelope} />
              <FidelityDisclosure fidelity={vnEnvelope.fidelity} compact />
            </div>
          )}

          {class2 && (
            <div className="deck-card" data-testid="class2-weights-card">
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.class2', { aircraftClass: class2.aircraft_class.toUpperCase() })}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag={(class2.overridden_components?.length ?? 0) > 0 ? 'user_input' : 'verified_prior'} />
                  <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Component', 'Mass_kg', 'Overridden'], Object.entries(class2.breakdown_kg).map(([k, v]) => [k, v, Boolean(class2.overridden_components?.includes(k))]), 'class2-weights.csv')}>CSV</Button>
                </div>
              </div>
              <div className="wb-led-dyn">
                <div className="deck-card-sub" style={{ marginBottom: 4 }}>
                  MTOW: {convertFromSi(class2.mtow_target_kg, 'kg', unitSystem).value.toFixed(1)} {massU} · We/W0: {(class2.empty_weight_fraction * 100).toFixed(1)}%
                </div>
                <table>
                  <tbody>
                    {Object.entries(class2.breakdown_kg).map(([k, v]) => {
                      const canOverride = OVERRIDABLE_CLASS2_KEYS.has(k) && Boolean(projectId)
                      const isOverridden = Boolean(class2.overridden_components?.includes(k))
                      const dispVal = convertFromSi(Number(v), 'kg', unitSystem).value.toFixed(1)
                      return (
                        <tr key={k}>
                          <td>
                            {k}
                            {isOverridden && <span style={{ marginLeft: 4 }}><ProvenanceBadge tag="user_input" /></span>}
                          </td>
                          <td className="num">
                            {canOverride ? (
                              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                                <input
                                  className="deck-input deck-num-sm"
                                  style={{ width: 76, textAlign: 'right' }}
                                  type="text"
                                  inputMode="decimal"
                                  data-testid={`class2-override-${k}`}
                                  placeholder={`${dispVal} ${massU}`}
                                  value={overrideDrafts[k] ?? ''}
                                  onChange={(e) => setOverrideDrafts((prev) => ({ ...prev, [k]: e.target.value }))}
                                />
                                {isOverridden && (
                                  <button
                                    type="button"
                                    className="deck-icon-del"
                                    title={t('deck.envelopes.clearOverride')}
                                    onClick={() => void handleApplyClass2Overrides(false, k)}
                                  >
                                    ×
                                  </button>
                                )}
                              </span>
                            ) : (
                              `${dispVal} ${massU}`
                            )}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
                {projectId && (
                  <div className="deck-drawer-actions" style={{ marginTop: 6 }}>
                    <Button
                      size="xs"
                      variant="primary"
                      disabled={saving || Object.values(overrideDrafts).every((v) => !v.trim())}
                      data-testid="class2-apply-overrides"
                      onClick={() => void handleApplyClass2Overrides(false)}
                    >
                      {t('deck.envelopes.applyOverrides')}
                    </Button>
                    {(class2.overridden_components?.length ?? 0) > 0 && (
                      <Button
                        size="xs"
                        variant="ghost"
                        disabled={saving}
                        data-testid="class2-reset-overrides"
                        onClick={() => void handleApplyClass2Overrides(true)}
                      >
                        {t('deck.envelopes.resetOverrides')}
                      </Button>
                    )}
                  </div>
                )}
              </div>
              <FidelityDisclosure fidelity={class2.fidelity} compact />
            </div>
          )}

          {(ledger?.weight_balance || cgPotato) && (
            <div className="deck-card" ref={cgRef}>
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.cg')}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge
                    tag={ledger?.weight_balance?.status && ledger.weight_balance.status !== 'stale' ? 'native_evidence' : 'explicit_assumption'}
                  />
                  {((cgPotato?.points?.length ?? 0) > 0 || (ledger?.weight_balance?.cases?.length ?? 0) > 0) && (
                    <>
                      <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(cgRef.current, 'cg-envelope.svg')}>SVG</Button>
                      <Button
                        size="xs"
                        variant="ghost"
                        data-testid="export-cg-csv"
                        onClick={() => {
                          const rows = cgPotato?.points?.length
                            ? cgPotato.points.map((p) => [p.name, p.mass_kg, p.xcg_m, p.static_margin ?? ''])
                            : (ledger?.weight_balance?.cases ?? []).map((c) => [c.name, c.mass_kg, c.cg_m[0], c.static_margin ?? ''])
                          downloadCsv(['Point', 'Mass_kg', 'Xcg_m', 'StaticMargin'], rows, 'cg-envelope.csv')
                        }}
                      >
                        CSV
                      </Button>
                    </>
                  )}
                </div>
              </div>
              <CgPotatoSvg wb={ledger?.weight_balance} potato={cgPotato} />
              <FidelityDisclosure
                fidelity={
                  ledger?.buildup?.fidelity ?? {
                    domain: 'weight_balance_cg',
                    title: 'OpenVSP MassProp & Loading CG Travel Envelope',
                    level: 'L2_Conceptual_Analytical',
                    method: 'Native OpenVSP MassProp empty CG combined with discrete loading stations & neutral-point margin',
                    regime: 'Rigid-body static CG excursion and linear static stability margin',
                    assumptions: ['Point-mass loading stations combined linearly with OpenVSP empty mass/CG'],
                    limitations: ['Requires current baseline MassProp & VSPAERO_Stab neutral point for verified static margin'],
                  }
                }
                compact
              />
            </div>
          )}

          {ledger?.dynamics && (() => {
            const rawDyn: Array<[string, LedgerDynamicMode | null | undefined]> = [
              ['short_period', ledger.dynamics.longitudinal?.short_period],
              ['phugoid', ledger.dynamics.longitudinal?.phugoid],
              ['dutch_roll', ledger.dynamics.lateral_directional?.dutch_roll],
              ['roll_subsidence', ledger.dynamics.lateral_directional?.roll],
              ['spiral', ledger.dynamics.lateral_directional?.spiral],
            ]
            const dynModes = rawDyn.filter((entry): entry is [string, LedgerDynamicMode] => Boolean(entry[1]))
            return (
              <div className="deck-card" ref={dynamicsRef}>
                <div className="deck-card-head">
                  <span>{t('deck.envelopes.card.dynamics')}</span>
                  <div className="deck-export-btns">
                    <ProvenanceBadge tag={ledger.dynamics.status === 'pass' ? 'native_evidence' : 'explicit_assumption'} />
                    {dynModes.length > 0 && (
                      <>
                        <Button size="xs" variant="ghost" data-testid="export-dynamics-svg" onClick={() => downloadChartContainerSvg(dynamicsRef.current, 'dynamics-modes.svg')}>SVG</Button>
                        <Button
                          size="xs"
                          variant="ghost"
                          data-testid="export-dynamics-csv"
                          onClick={() =>
                            downloadCsv(
                              ['Mode', 'Sigma', 'Omega', 'Omega_n', 'Zeta', 'Stable', 'MIL_Level'],
                              dynModes.map(([name, m]) => [name, m.eigenvalue[0], m.eigenvalue[1], m.omega_n_rad_s, m.zeta, m.stable, m.mil_level]),
                              'dynamics-modes.csv',
                            )
                          }
                        >
                          CSV
                        </Button>
                      </>
                    )}
                  </div>
                </div>
                <DynamicsModesView dynamics={ledger.dynamics} />
                <FidelityDisclosure fidelity={ledger.dynamics.fidelity} compact />
              </div>
            )
          })()}

          {tradeoff && (
            <div className="deck-card" ref={tradeoffRef}>
              <div className="deck-card-head">
                <span>{t('deck.envelopes.card.tradeoff')}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="explicit_assumption" />
                  {(tradeoff.pareto_front?.length ?? 0) > 0 && (
                    <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(tradeoffRef.current, 'pareto-tradeoff.svg')}>SVG</Button>
                  )}
                  {(tradeoff.pareto_front?.length ?? 0) > 0 && (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() => {
                        const objUnit = tradeoff.pareto_front?.[0]?.objective_unit ?? (tradeoff.propulsion_type === 'fuel' || tradeoff.propulsion_type === 'hybrid' ? 'kg' : tradeoff.propulsion_type === 'unpowered' ? 'm/s' : 'Wh')
                        downloadCsv(
                          ['AR', 'WingLoading_Pa', 'MTOW_kg', `Objective_${objUnit}`, 'Span_m', 'Sref_m2', 'CL', 'CD', 'LD', 'TW_req'],
                          tradeoff.pareto_front!.map((p) => [
                            p.aspect_ratio, p.wing_loading_pa, p.mtow_kg,
                            p.objective_value ?? p.fuel_mass_kg ?? p.sink_rate_m_s ?? p.energy_wh ?? '',
                            p.span_m, p.sref_m2, p.cl, p.cd, p.ld, p.tw_required,
                          ]),
                          'pareto-tradeoff.csv',
                        )
                      }}
                    >
                      CSV
                    </Button>
                  )}
                </div>
              </div>
              <TradeoffComparisonView
                tradeoff={tradeoff}
                onPreviewCandidate={projectId ? async (ref) => { await previewProjectCandidate(projectId, ref) } : undefined}
                onFocusGeom={async (geomId) => {
                  await focusGeomEditor(geomId)
                  useLayoutStore.getState().focusParams()
                }}
                onOpenAdb={
                  projectId
                    ? async (cand) => {
                        if (!cand.adb_artifact_ref) return
                        await openProjectAdbArtifact({
                          projectId,
                          adbRef: cand.adb_artifact_ref,
                          casesRef: cand.cases_artifact_ref,
                          polarRef: cand.polar_artifact_ref,
                          name: `${cand.label || cand.candidate_ref.slice(0, 8)}.adb`,
                        })
                      }
                    : undefined
                }
              />
              <FidelityDisclosure fidelity={tradeoff.fidelity} compact />
            </div>
          )}
        </div>
      )}
    </div>
  )
}
