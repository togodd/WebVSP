/**
 * Envelopes, Airfoil, Weights/V-n, Dynamics & Pareto Tradeoff Pane (C1–C3):
 * - Fully operable without AI via dedicated forms over all ledger physics endpoints
 *   (screen, airfoil, loads-weight, dynamics, tradeoff).
 * - Preserves all canonical wb-svg-* charts and adds SVG/CSV export buttons on each card.
 */
import { useRef, useState } from 'react'
import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { ledgerClient, type LedgerAirfoilStudy } from '../../agent/transport/ledgerClient'
import {
  CgPotatoSvg,
  ConstraintEnvelopeSvg,
  DynamicsModesView,
  SpanwiseLoadSvg,
  TradeoffComparisonView,
  VnEnvelopeSvg,
} from '../../agent/ui/LedgerCharts'
import { focusGeomEditor } from '../../api/wasmEngine'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useLocale } from '../../i18n'
import {
  openProjectAdbArtifact,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { useLayoutStore } from '../../shell/layoutStore'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { FidelityDisclosure } from './FidelityDisclosure'
import { ProvenanceBadge } from './ProvenanceBadge'

type ToolForm = 'none' | 'screen' | 'airfoil' | 'loads' | 'tradeoff'

export function EnvelopesModesPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const ledger = useLedgerStore((s) => s.ledger)
  const loading = useLedgerStore((s) => s.loading)
  const saving = useLedgerStore((s) => s.saving)
  const error = useLedgerStore((s) => s.error)
  const refresh = useLedgerStore((s) => s.refresh)
  const runScreen = useLedgerStore((s) => s.runScreen)
  const runAirfoil = useLedgerStore((s) => s.runAirfoil)
  const runLoadsWeight = useLedgerStore((s) => s.runLoadsWeight)
  const runDynamics = useLedgerStore((s) => s.runDynamics)
  const runTradeoff = useLedgerStore((s) => s.runTradeoff)
  const projectId = useAgent((s) => s.projectId)
  const l = (cn: string, en: string) => (zh ? cn : en)

  const [toolForm, setToolForm] = useState<ToolForm>('none')

  // Airfoil 2D form state
  const [afName, setAfName] = useState('naca2412')
  const [afRe, setAfRe] = useState('1500000')
  const [afMach, setAfMach] = useState('0.18')
  const [afSweep, setAfSweep] = useState('0')

  // Constraint screen form state
  const [scrAlt, setScrAlt] = useState('2000')
  const [scrSpeed, setScrSpeed] = useState('55')
  const [scrClimb, setScrClimb] = useState('3')
  const [scrClMax, setScrClMax] = useState('1.5')
  const [scrTwAvail, setScrTwAvail] = useState('0.35')

  // Class II Weights + V-n form state (supports C4 configurations)
  const [lwClass, setLwClass] = useState<
    'ga' | 'uav' | 'transport' | 'evtol' | 'glider' | 'helicopter' | 'supersonic' | 'hybrid'
  >('ga')
  const [lwCat, setLwCat] = useState<'normal' | 'utility' | 'aerobatic' | 'transport' | 'uav'>('normal')
  const [lwMtow, setLwMtow] = useState('1150')
  const [lwSref, setLwSref] = useState('16.2')
  const [lwAr, setLwAr] = useState('7.4')
  const [lwFuseL, setLwFuseL] = useState('8.3')
  const [lwFuseD, setLwFuseD] = useState('1.2')
  const [lwVc, setLwVc] = useState('63')

  // Tradeoff form state (defaults calibrated for feasible subsonic electric UAV sizing)
  const [trProp, setTrProp] = useState<'electric' | 'fuel' | 'evtol'>('electric')
  const [trAlt, setTrAlt] = useState('1000')
  const [trSpeed, setTrSpeed] = useState('25')
  const [trDur, setTrDur] = useState('3600')
  const [trPayload, setTrPayload] = useState('10')
  const [trCd0, setTrCd0] = useState('0.028')

  // Card refs for SVG export
  const constraintRef = useRef<HTMLDivElement>(null)
  const spanwiseRef = useRef<HTMLDivElement>(null)
  const vnRef = useRef<HTMLDivElement>(null)
  const cgRef = useRef<HTMLDivElement>(null)
  const airfoilRef = useRef<HTMLDivElement>(null)
  const tradeoffRef = useRef<HTMLDivElement>(null)

  const cgPotato = ledger?.loads_weight?.cg_potato ?? null
  const vnEnvelope = ledger?.loads_weight?.vn_envelope ?? null
  const class2 = ledger?.loads_weight?.class2_weights ?? null
  const tradeoff = ledger?.tradeoff ?? null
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
      tradeoff,
  )

  const handleRunScreen = async () => {
    if (!projectId) return
    const res = await runScreen(projectId, {
      conditions: [
        { name: 'Cruise', altitude_m: Number(scrAlt) || 2000, speed_m_s: Number(scrSpeed) || 55, climb_m_s: 0 },
        { name: 'Climb', altitude_m: Math.max(0, (Number(scrAlt) || 2000) * 0.5), speed_m_s: Math.max(20, (Number(scrSpeed) || 55) * 0.75), climb_m_s: Number(scrClimb) || 3 },
      ],
      wing_loadings_pa: [100, 200, 350, 500, 700, 900, 1200, 1500],
      cl_max: Number(scrClMax) || 1.5,
      induced_factor: 0.055,
      thrust_weight_available: Number(scrTwAvail) || 0.35,
      assumption_source: 'Engineer Direct Screening',
    })
    if (res) setToolForm('none')
  }

  const handleRunAirfoil = async () => {
    if (!projectId) return
    const res = await runAirfoil(projectId, {
      name: afName.trim() || 'naca2412',
      reynolds: Math.max(1e4, Number(afRe) || 1.5e6),
      mach: Math.min(0.85, Math.max(0, Number(afMach) || 0.18)),
      sweep_c4_deg: Number(afSweep) || 0,
    })
    if (res) setToolForm('none')
  }

  const handleRunLoads = async () => {
    if (!projectId) return
    const res = await runLoadsWeight(projectId, {
      aircraft_class: lwClass,
      category: lwCat,
      mtow_kg: Math.max(1, Number(lwMtow) || 1150),
      sref_m2: Math.max(0.1, Number(lwSref) || 16.2),
      aspect_ratio: Math.max(2, Number(lwAr) || 7.4),
      fuselage_length_m: Math.max(0.5, Number(lwFuseL) || 8.3),
      fuselage_diameter_m: Math.max(0.1, Number(lwFuseD) || 1.2),
      v_cruise_m_s: Math.max(10, Number(lwVc) || 63),
      run_class2: true,
    })
    if (res) setToolForm('none')
  }

  const handleRunTradeoff = async () => {
    if (!projectId) return
    const nativeCd0 = ledger?.buildup?.drag?.parasite
    const parsedCd0 = Number(trCd0)
    const effectiveCd0 =
      Number.isFinite(parsedCd0) && parsedCd0 > 0
        ? parsedCd0
        : typeof nativeCd0 === 'number' && nativeCd0 > 0
          ? nativeCd0
          : 0.028
    const res = await runTradeoff(projectId, {
      study: {
        propulsion_type: trProp,
        altitude_m: Number(trAlt) || 1500,
        speed_m_s: Math.max(10, Number(trSpeed) || 45),
        duration_s: Math.max(60, Number(trDur) || 3600),
        payload_mass_kg: Math.max(0.5, Number(trPayload) || 20),
        cd0: effectiveCd0,
        assumption_source: 'Engineer Direct Tradeoff Study',
      },
    })
    if (res) setToolForm('none')
  }

  return (
    <div className="deck-pane-stack" data-testid="envelopes-modes-pane">
      <ClosureChecklistBar />

      <div className="envelopes-toolbar">
        <span>
          {l(
            '约束包线、2D 翼型、Class II 重量/V-n、展向载荷、动态模态与 Pareto 权衡',
            'Constraint Envelope, 2D Airfoil, Class II Weights/V-n, Spanwise Lift, Dynamics & Pareto Tradeoff',
          )}
        </span>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          {projectId && (
            <>
              <Button size="xs" variant={toolForm === 'screen' ? 'primary' : 'ghost'} data-testid="env-open-screen" onClick={() => setToolForm(toolForm === 'screen' ? 'none' : 'screen')}>
                {l('约束筛查', 'Screen')}
              </Button>
              <Button size="xs" variant={toolForm === 'airfoil' ? 'primary' : 'ghost'} data-testid="env-open-airfoil" onClick={() => setToolForm(toolForm === 'airfoil' ? 'none' : 'airfoil')}>
                {l('翼型 2D', 'Airfoil 2D')}
              </Button>
              <Button size="xs" variant={toolForm === 'loads' ? 'primary' : 'ghost'} data-testid="env-open-loads" onClick={() => setToolForm(toolForm === 'loads' ? 'none' : 'loads')}>
                {l('重量/V-n', 'Weights/V-n')}
              </Button>
              <Button size="xs" variant="ghost" disabled={saving} data-testid="env-run-dynamics" onClick={() => void runDynamics(projectId)}>
                {l('动态模态', 'Dynamics')}
              </Button>
              <Button size="xs" variant={toolForm === 'tradeoff' ? 'primary' : 'ghost'} data-testid="env-open-tradeoff" onClick={() => setToolForm(toolForm === 'tradeoff' ? 'none' : 'tradeoff')}>
                {l('Pareto权衡', 'Tradeoff')}
              </Button>
              <Button
                variant="ghost"
                size="xs"
                disabled={loading}
                data-testid="wb-ledger-refresh"
                onClick={() => void refresh(projectId)}
              >
                {loading ? l('刷新中…', 'Refreshing…') : l('刷新账本', 'Refresh')}
              </Button>
              <Button
                variant="ghost"
                size="xs"
                data-testid="wb-review-package-export"
                onClick={() =>
                  window.open(
                    `${agentBase()}${ledgerClient.reviewPackageUrl(projectId)}`,
                    '_blank',
                    'noopener,noreferrer',
                  )
                }
              >
                {l('导出工程评审包 (.zip)', 'Export Review Package (.zip)')}
              </Button>
            </>
          )}
        </div>
      </div>

      {error && <div className="deck-error" style={{ margin: '4px 12px' }}>{error}</div>}

      {/* Direct Non-AI Action Drawers */}
      {toolForm === 'screen' && (
        <div className="deck-drawer" data-testid="screen-form-drawer">
          <div className="deck-form-grid">
            <label className="deck-field"><span>h_cruise (m)</span><input className="deck-input" type="number" value={scrAlt} onChange={(e) => setScrAlt(e.target.value)} /></label>
            <label className="deck-field"><span>V_cruise (m/s)</span><input className="deck-input" type="number" value={scrSpeed} onChange={(e) => setScrSpeed(e.target.value)} /></label>
            <label className="deck-field"><span>ROC (m/s)</span><input className="deck-input" type="number" value={scrClimb} onChange={(e) => setScrClimb(e.target.value)} /></label>
            <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.1" value={scrClMax} onChange={(e) => setScrClMax(e.target.value)} /></label>
            <label className="deck-field"><span>T/W avail</span><input className="deck-input" type="number" step="0.05" value={scrTwAvail} onChange={(e) => setScrTwAvail(e.target.value)} /></label>
          </div>
          <div className="deck-drawer-actions">
            <Button size="xs" variant="primary" disabled={saving} data-testid="screen-run-btn" onClick={() => void handleRunScreen()}>
              {saving ? l('计算中…', 'Running…') : l('运行约束筛查', 'Run Screening')}
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setToolForm('none')}>{l('取消', 'Cancel')}</Button>
          </div>
        </div>
      )}

      {toolForm === 'airfoil' && (
        <div className="deck-drawer" data-testid="airfoil-form-drawer">
          <div className="deck-form-grid">
            <label className="deck-field"><span>{l('翼型名 (NACA/UIUC)', 'Airfoil Name')}</span><input className="deck-input" data-testid="airfoil-name-input" value={afName} onChange={(e) => setAfName(e.target.value)} /></label>
            <label className="deck-field"><span>Reynolds</span><input className="deck-input" type="number" value={afRe} onChange={(e) => setAfRe(e.target.value)} /></label>
            <label className="deck-field"><span>Mach</span><input className="deck-input" type="number" step="0.02" value={afMach} onChange={(e) => setAfMach(e.target.value)} /></label>
            <label className="deck-field"><span>{l('1/4弦后掠 (°)', 'Sweep c/4 (°)')}</span><input className="deck-input" type="number" value={afSweep} onChange={(e) => setAfSweep(e.target.value)} /></label>
          </div>
          <div className="deck-drawer-actions">
            <Button size="xs" variant="primary" disabled={saving} data-testid="airfoil-run-btn" onClick={() => void handleRunAirfoil()}>
              {saving ? l('评估中…', 'Evaluating…') : l('运行 NeuralFoil 2D + CST 拟合', 'Run NeuralFoil 2D + CST')}
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setToolForm('none')}>{l('取消', 'Cancel')}</Button>
          </div>
        </div>
      )}

      {toolForm === 'loads' && (
        <div className="deck-drawer" data-testid="loads-form-drawer">
          <div className="deck-form-grid">
            <label className="deck-field">
              <span>{l('构型', 'Class')}</span>
              <select
                className="deck-input"
                value={lwClass}
                onChange={(e) =>
                  setLwClass(
                    e.target.value as
                      | 'ga'
                      | 'uav'
                      | 'transport'
                      | 'evtol'
                      | 'glider'
                      | 'helicopter'
                      | 'supersonic'
                      | 'hybrid',
                  )
                }
              >
                <option value="ga">GA</option>
                <option value="uav">UAV</option>
                <option value="transport">Transport</option>
                <option value="evtol">eVTOL</option>
                <option value="glider">Glider (C4)</option>
                <option value="helicopter">Helicopter (C4)</option>
                <option value="supersonic">Supersonic (C4)</option>
                <option value="hybrid">Hybrid (C4)</option>
              </select>
            </label>
            <label className="deck-field">
              <span>{l('适航类别', 'Category')}</span>
              <select className="deck-input" value={lwCat} onChange={(e) => setLwCat(e.target.value as 'normal' | 'utility' | 'aerobatic' | 'transport' | 'uav')}>
                <option value="normal">Normal</option><option value="utility">Utility</option><option value="aerobatic">Aerobatic</option><option value="transport">Transport</option><option value="uav">UAV</option>
              </select>
            </label>
            <label className="deck-field"><span>MTOW (kg)</span><input className="deck-input" type="number" value={lwMtow} onChange={(e) => setLwMtow(e.target.value)} /></label>
            <label className="deck-field"><span>Sref (m²)</span><input className="deck-input" type="number" step="0.1" value={lwSref} onChange={(e) => setLwSref(e.target.value)} /></label>
            <label className="deck-field"><span>AR</span><input className="deck-input" type="number" step="0.1" value={lwAr} onChange={(e) => setLwAr(e.target.value)} /></label>
            <label className="deck-field"><span>L_fuse (m)</span><input className="deck-input" type="number" step="0.1" value={lwFuseL} onChange={(e) => setLwFuseL(e.target.value)} /></label>
            <label className="deck-field"><span>D_fuse (m)</span><input className="deck-input" type="number" step="0.1" value={lwFuseD} onChange={(e) => setLwFuseD(e.target.value)} /></label>
            <label className="deck-field"><span>V_cruise (m/s)</span><input className="deck-input" type="number" value={lwVc} onChange={(e) => setLwVc(e.target.value)} /></label>
          </div>
          <div className="deck-drawer-actions">
            <Button size="xs" variant="primary" disabled={saving} data-testid="loads-run-btn" onClick={() => void handleRunLoads()}>
              {saving ? l('计算中…', 'Computing…') : l('运行 Class II 重量与 V-n 包线', 'Compute Class II Weights & V-n')}
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setToolForm('none')}>{l('取消', 'Cancel')}</Button>
          </div>
        </div>
      )}

      {toolForm === 'tradeoff' && (
        <div className="deck-drawer" data-testid="tradeoff-form-drawer">
          <div className="deck-form-grid">
            <label className="deck-field">
              <span>{l('动力', 'Propulsion')}</span>
              <select className="deck-input" value={trProp} onChange={(e) => setTrProp(e.target.value as 'electric' | 'fuel' | 'evtol')}>
                <option value="electric">Electric</option><option value="fuel">Fuel</option><option value="evtol">eVTOL</option>
              </select>
            </label>
            <label className="deck-field"><span>h (m)</span><input className="deck-input" type="number" value={trAlt} onChange={(e) => setTrAlt(e.target.value)} /></label>
            <label className="deck-field"><span>V (m/s)</span><input className="deck-input" type="number" value={trSpeed} onChange={(e) => setTrSpeed(e.target.value)} /></label>
            <label className="deck-field"><span>{l('续航 (s)', 'Duration (s)')}</span><input className="deck-input" type="number" value={trDur} onChange={(e) => setTrDur(e.target.value)} /></label>
            <label className="deck-field"><span>{l('商载 (kg)', 'Payload (kg)')}</span><input className="deck-input" type="number" value={trPayload} onChange={(e) => setTrPayload(e.target.value)} /></label>
            <label className="deck-field"><span>CD0</span><input className="deck-input" type="number" step="0.002" value={trCd0} onChange={(e) => setTrCd0(e.target.value)} /></label>
          </div>
          <div className="deck-drawer-actions">
            <Button size="xs" variant="primary" disabled={saving} data-testid="tradeoff-run-btn" onClick={() => void handleRunTradeoff()}>
              {saving ? l('优化中…', 'Solving…') : l('运行 Pareto 权衡与敏感性', 'Run Pareto Tradeoff & Sensitivity')}
            </Button>
            <Button size="xs" variant="ghost" onClick={() => setToolForm('none')}>{l('取消', 'Cancel')}</Button>
          </div>
        </div>
      )}

      {!hasAny ? (
        <div className="deck-empty">
          {l(
            '尚未生成包线、翼型、权衡或动态模态数据。可使用上方快捷按钮直接运行（无需 AI），或由 AI 协同自动推进。',
            'No flight envelope, airfoil, tradeoff, or dynamic mode data yet. Use the toolbar actions above directly (no AI required) or run via AI Copilot.',
          )}
        </div>
      ) : (
        <div className="envelopes-grid">
          {ledger?.constraint_envelope && (
            <div className="deck-card" ref={constraintRef}>
              <div className="deck-card-head">
                <span>{l('推重比-翼载约束图 (T/W – W/S)', 'Constraint Diagram (T/W – W/S)')}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(constraintRef.current, 'constraint-envelope.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['WingLoading_Pa', 'Required_TW', 'Feasible'],
                        (ledger.constraint_envelope?.wing_loading_pa ?? []).map((ws, i) => [
                          ws,
                          ledger.constraint_envelope?.required_thrust_weight?.[i] ?? '',
                          ledger.constraint_envelope?.feasible?.[i] ?? '',
                        ]),
                        'constraint-envelope.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <ConstraintEnvelopeSvg
                envelope={ledger.constraint_envelope}
                buildup={ledger.buildup ?? null}
                l={l}
              />
              <FidelityDisclosure fidelity={ledger.constraint_envelope.fidelity} zh={zh} compact />
            </div>
          )}

          {latestAirfoil && (
            <div className="deck-card" ref={airfoilRef} data-testid="wb-svg-airfoil">
              <div className="deck-card-head">
                <span>{l(`2D 翼型 NeuralFoil → CST (${latestAirfoil.airfoil})`, `2D Airfoil NeuralFoil → CST (${latestAirfoil.airfoil})`)}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="verified_prior" zh={zh} />
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(airfoilRef.current, `airfoil-${latestAirfoil.airfoil}.svg`)}>SVG</Button>
                  {latestAirfoil.polar && latestAirfoil.polar.length > 0 && (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() =>
                        downloadCsv(
                          ['Alpha_deg', 'CL', 'CD', 'CM'],
                          latestAirfoil.polar!.map((p) => [p.alpha_deg, p.cl, p.cd, p.cm]),
                          `airfoil-${latestAirfoil.airfoil}.csv`,
                        )
                      }
                    >
                      CSV
                    </Button>
                  )}
                </div>
              </div>
              <AirfoilSummaryView study={latestAirfoil} l={l} />
              <FidelityDisclosure fidelity={latestAirfoil.fidelity} zh={zh} compact />
            </div>
          )}

          {ledger?.buildup?.spanwise_profile && ledger.buildup.spanwise_profile.length >= 3 && (
            <div className="deck-card" ref={spanwiseRef}>
              <div className="deck-card-head">
                <span>{l('展向升力分布', 'Spanwise Lift')}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(spanwiseRef.current, 'spanwise-lift.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['y', 'eta', 'cl', 'cl_c_cref'],
                        ledger.buildup!.spanwise_profile!.map((p) => [p.y, p.eta, p.cl, p.cl_c_cref]),
                        'spanwise-lift.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <SpanwiseLoadSvg buildup={ledger.buildup} l={l} />
            </div>
          )}

          {vnEnvelope && (
            <div className="deck-card" ref={vnRef}>
              <div className="deck-card-head">
                <span>{l('V-n 飞行包线', 'V-n Envelope')}</span>
                <div className="deck-export-btns">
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
              <VnEnvelopeSvg vn={vnEnvelope} l={l} />
              <FidelityDisclosure fidelity={vnEnvelope.fidelity} zh={zh} compact />
            </div>
          )}

          {class2 && (
            <div className="deck-card" data-testid="class2-weights-card">
              <div className="deck-card-head">
                <span>{l(`Class II 部件重量分解 (${class2.aircraft_class.toUpperCase()})`, `Class II Weights (${class2.aircraft_class.toUpperCase()})`)}</span>
                <div className="deck-export-btns">
                  <ProvenanceBadge tag="verified_prior" zh={zh} />
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Component', 'Mass_kg'],
                        Object.entries(class2.breakdown_kg).map(([k, v]) => [k, v]),
                        'class2-weights.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <div className="wb-led-dyn">
                <div className="deck-card-sub" style={{ marginBottom: 4 }}>
                  MTOW: {class2.mtow_target_kg.toFixed(1)} kg · We/W0: {(class2.empty_weight_fraction * 100).toFixed(1)}%
                </div>
                <table>
                  <tbody>
                    {Object.entries(class2.breakdown_kg).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td className="num">{Number(v).toFixed(1)} kg</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <FidelityDisclosure fidelity={class2.fidelity} zh={zh} compact />
            </div>
          )}

          {(ledger?.weight_balance || cgPotato) && (
            <div className="deck-card" ref={cgRef}>
              <div className="deck-card-head">
                <span>{l('重心包线 (CG Potato)', 'CG Envelope')}</span>
                <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(cgRef.current, 'cg-envelope.svg')}>SVG</Button>
              </div>
              <CgPotatoSvg wb={ledger?.weight_balance} potato={cgPotato} l={l} />
            </div>
          )}

          {ledger?.dynamics && (
            <div className="deck-card">
              <div className="deck-card-head">{l('4-DOF 动态模态与配平', 'Dynamic Modes & Trim')}</div>
              <DynamicsModesView dynamics={ledger.dynamics} l={l} />
              <FidelityDisclosure fidelity={ledger.dynamics.fidelity} zh={zh} compact />
            </div>
          )}

          {tradeoff && (
            <div className="deck-card" ref={tradeoffRef}>
              <div className="deck-card-head">
                <span>{l('多学科 Pareto 权衡与敏感性', 'MDO Pareto Tradeoff & Sensitivity')}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(tradeoffRef.current, 'pareto-tradeoff.svg')}>SVG</Button>
                  {(tradeoff.pareto_front?.length ?? 0) > 0 && (
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() =>
                        downloadCsv(
                          ['AR', 'WingLoading_Pa', 'MTOW_kg', 'Energy_Wh', 'Span_m', 'Sref_m2', 'CL', 'CD', 'LD', 'TW_req'],
                          tradeoff.pareto_front!.map((p) => [p.aspect_ratio, p.wing_loading_pa, p.mtow_kg, p.energy_wh, p.span_m, p.sref_m2, p.cl, p.cd, p.ld, p.tw_required]),
                          'pareto-tradeoff.csv',
                        )
                      }
                    >
                      CSV
                    </Button>
                  )}
                </div>
              </div>
              <TradeoffComparisonView
                tradeoff={tradeoff}
                onPreviewCandidate={
                  projectId
                    ? async (ref) => {
                        await previewProjectCandidate(projectId, ref)
                      }
                    : undefined
                }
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
                l={l}
              />
              <FidelityDisclosure fidelity={tradeoff.fidelity} zh={zh} compact />
            </div>
          )}
        </div>
      )}
    </div>
  )
}

function AirfoilSummaryView({ study, l }: { study: LedgerAirfoilStudy; l: (cn: string, en: string) => string }) {
  const pts = study.polar ?? []
  const w = 300
  const h = 110
  const pad = { l: 34, r: 10, t: 10, b: 20 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const alphas = pts.map((p) => p.alpha_deg)
  const cls = pts.map((p) => p.cl)
  const xMin = alphas.length ? Math.min(...alphas) : -6
  const xMax = alphas.length ? Math.max(...alphas) : 18
  const yMin = cls.length ? Math.min(...cls) - 0.1 : -0.5
  const yMax = cls.length ? Math.max(...cls) + 0.1 : 1.8
  const sx = (a: number) => pad.l + ((a - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  const sy = (cl: number) => pad.t + ph - ((cl - yMin) / Math.max(1e-6, yMax - yMin)) * ph
  const d = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(p.alpha_deg).toFixed(1)},${sy(p.cl).toFixed(1)}`).join(' ')

  return (
    <div className="wb-led-dyn">
      {pts.length >= 2 && (
        <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="2D Airfoil CL vs Alpha">
          <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <path d={d} fill="none" stroke="#38bdf8" strokeWidth="1.8" />
          <text x={pad.l + pw / 2} y={h - 4} textAnchor="middle" fontSize="8" fill="currentColor" fillOpacity="0.7">α (deg)</text>
          <text x={4} y={pad.t + 8} fontSize="8" fill="currentColor" fillOpacity="0.7">{yMax.toFixed(1)}</text>
        </svg>
      )}
      <div className="deck-card-sub" style={{ fontFamily: 'var(--font-mono)', marginTop: 4 }}>
        CLmax(2D)={study.summary.cl_max.toFixed(2)} · CLmax(3D)={study.summary.cl_max_3d_est.toFixed(2)} · CDmin={study.summary.cd_min.toFixed(4)} · (L/D)max={study.summary.ld_max_2d.toFixed(1)} · Mdd={study.summary.mach_dd.toFixed(2)}
      </div>
      <div className="deck-card-sub" style={{ marginTop: 2 }}>
        {l('CST 权重阶数', 'CST Weights')}: {study.kulfan_parameters.upper_weights.length}U / {study.kulfan_parameters.lower_weights.length}L · TE={study.kulfan_parameters.TE_thickness.toFixed(4)}
      </div>
    </div>
  )
}
