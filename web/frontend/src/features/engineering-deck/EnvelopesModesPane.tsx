/**
 * Envelopes, Airfoil, Weights/V-n, Dynamics & Pareto Tradeoff Pane (C1–C3):
 * Composes `DeckToolDrawers` + all canonical wb-svg-* charts and SVG/CSV export actions.
 */
import { useRef, useState } from 'react'
import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { ledgerClient } from '../../agent/transport/ledgerClient'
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
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import {
  openProjectAdbArtifact,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { useLayoutStore } from '../../shell/layoutStore'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { AirfoilSummaryView, DeckToolDrawers, type DeckToolForm } from './DeckToolDrawers'
import { FidelityDisclosure } from './FidelityDisclosure'
import { ProvenanceBadge } from './ProvenanceBadge'

export function EnvelopesModesPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const ledger = useLedgerStore((s) => s.ledger)
  const loading = useLedgerStore((s) => s.loading)
  const saving = useLedgerStore((s) => s.saving)
  const error = useLedgerStore((s) => s.error)
  const refresh = useLedgerStore((s) => s.refresh)
  const runDynamics = useLedgerStore((s) => s.runDynamics)
  const projectId = useAgent((s) => s.projectId)
  const unitSystem = useUnitStore((s) => s.system)
  const l = (cn: string, en: string) => (zh ? cn : en)
  const massU = displayUnit('kg', unitSystem)

  const [toolForm, setToolForm] = useState<DeckToolForm>('none')
  const [exportingReview, setExportingReview] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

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

  const handleExportReviewPackage = async () => {
    if (!projectId || exportingReview) return
    setExportingReview(true)
    setActionError(null)
    try {
      const resp = await fetch(`${agentBase()}${ledgerClient.reviewPackageUrl(projectId)}`, { cache: 'no-store' })
      if (!resp.ok) {
        const text = await resp.text().catch(() => '')
        throw new Error(text || `HTTP ${resp.status}`)
      }
      const blob = await resp.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `review-package-${projectId.slice(0, 8)}.zip`
      a.click()
      window.setTimeout(() => URL.revokeObjectURL(url), 10000)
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
              <Button variant="ghost" size="xs" disabled={loading} data-testid="wb-ledger-refresh" onClick={() => void refresh(projectId)}>
                {loading ? l('刷新中…', 'Refreshing…') : l('刷新账本', 'Refresh')}
              </Button>
              <Button variant="ghost" size="xs" disabled={exportingReview} data-testid="wb-review-package-export" onClick={() => void handleExportReviewPackage()}>
                {exportingReview ? l('正在导出…', 'Exporting…') : l('导出工程评审包 (.zip)', 'Export Review Package (.zip)')}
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

      <DeckToolDrawers toolForm={toolForm} projectId={projectId} l={l} onClose={() => setToolForm('none')} />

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
                  <Button size="xs" variant="ghost" onClick={() => downloadCsv(['WingLoading_Pa', 'Required_TW', 'Feasible'], (ledger.constraint_envelope?.wing_loading_pa ?? []).map((ws, i) => [ws, ledger.constraint_envelope?.required_thrust_weight?.[i] ?? '', ledger.constraint_envelope?.feasible?.[i] ?? '']), 'constraint-envelope.csv')}>CSV</Button>
                </div>
              </div>
              <ConstraintEnvelopeSvg envelope={ledger.constraint_envelope} buildup={ledger.buildup ?? null} l={l} />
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
                    <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Alpha_deg', 'CL', 'CD', 'CM'], latestAirfoil.polar!.map((p) => [p.alpha_deg, p.cl, p.cd, p.cm]), `airfoil-${latestAirfoil.airfoil}.csv`)}>CSV</Button>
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
                  <Button size="xs" variant="ghost" onClick={() => downloadCsv(['y', 'eta', 'cl', 'cl_c_cref'], ledger.buildup!.spanwise_profile!.map((p) => [p.y, p.eta, p.cl, p.cl_c_cref]), 'spanwise-lift.csv')}>CSV</Button>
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
                  <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Component', 'Mass_kg'], Object.entries(class2.breakdown_kg).map(([k, v]) => [k, v]), 'class2-weights.csv')}>CSV</Button>
                </div>
              </div>
              <div className="wb-led-dyn">
                <div className="deck-card-sub" style={{ marginBottom: 4 }}>
                  MTOW: {convertFromSi(class2.mtow_target_kg, 'kg', unitSystem).value.toFixed(1)} {massU} · We/W0: {(class2.empty_weight_fraction * 100).toFixed(1)}%
                </div>
                <table>
                  <tbody>
                    {Object.entries(class2.breakdown_kg).map(([k, v]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td className="num">{convertFromSi(Number(v), 'kg', unitSystem).value.toFixed(1)} {massU}</td>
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
