/**
 * Constraints & Polar Pane (C1–C3):
 * - Enforces the Honest Baseline rule: NEVER fabricates live aerodynamic numbers after manual edits.
 * - Composes `ConstraintsDrawers` (Spec/Mission/CSV) + `PolarCharts` (CL-CD Polar & Convergence History).
 */
import { useEffect, useRef, useState } from 'react'
import { useCandidateView } from '../../agent/candidateView'
import { agentFetch } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import type { LedgerSpec } from '../../agent/transport/ledgerClient'
import { FidelityDisclosure } from '../../design-system/FidelityDisclosure'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useRelayStore } from '../../domain/relay/relayStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale, useT } from '../../i18n'
import { artifactRawPath } from '../../kernel/transport/candidateArtifacts'
import { evaluateHashAlignedGate } from '../../kernel/transport/contractAdapter'
import { parseHistory, parsePolar, type HistoryCase, type Polar } from '../../viewer/adb'
import { useViewer } from '../../viewer/store'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { ConstraintsDrawers, type ConstraintsDrawerKind } from './ConstraintsDrawers'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { ConvergenceHistorySvg, PolarSvg } from './PolarCharts'
import { ProvenanceBadge } from './ProvenanceBadge'

function fmtVal(v: unknown, unit = ''): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return `${Number(v.toPrecision(4))}${unit ? ` ${unit}` : ''}`
}

function isGeometryQuantity(quantity: string): boolean {
  return /(span|bref|chord|area|sref|length|diameter|aspect|ar|sweep|dihedral|mac)/i.test(quantity)
}

export function ConstraintsPolarPane() {
  const t = useT()
  const locale = useLocale((s) => s.locale)
  const projectId = useAgent((s) => s.projectId)
  const ledger = useLedgerStore((s) => s.ledger)
  const error = useLedgerStore((s) => s.error)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const unitSystem = useUnitStore((s) => s.system)
  const candDigest = useCandidateView((s) => s.digest)
  const candOpened = useCandidateView((s) => s.opened)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const viewerPolar = useViewer((s) => s.polar)

  const polarCardRef = useRef<HTMLDivElement>(null)
  const historyCardRef = useRef<HTMLDivElement>(null)

  const [drawer, setDrawer] = useState<ConstraintsDrawerKind>('none')
  const [editingSpec, setEditingSpec] = useState<LedgerSpec | null>(null)
  const [polarResult, setPolarResult] = useState<{ key: string; polar: Polar | null }>({ key: '', polar: null })
  const [historyResult, setHistoryResult] = useState<{ key: string; cases: HistoryCase[] }>({ key: '', cases: [] })

  const polarRef = ledger?.buildup?.polar_artifact_ref ?? null
  const historyRef = ledger?.buildup?.history_artifact_ref ?? null
  const polarKey = projectId && polarRef ? `${projectId}:${polarRef}` : ''
  const historyKey = projectId && historyRef ? `${projectId}:${historyRef}` : ''
  useEffect(() => {
    let cancelled = false
    if (projectId && polarRef) {
      agentFetch(artifactRawPath(projectId, polarRef), { cache: 'no-store' })
        .then((r) => (r.ok ? r.text() : ''))
        .then((txt) => {
          if (!cancelled) setPolarResult({ key: polarKey, polar: txt ? parsePolar(txt) : null })
        })
        .catch(() => {
          if (!cancelled) setPolarResult({ key: polarKey, polar: null })
        })
    }
    if (projectId && historyRef) {
      agentFetch(artifactRawPath(projectId, historyRef), { cache: 'no-store' })
        .then((r) => (r.ok ? r.text() : ''))
        .then((txt) => {
          if (!cancelled) setHistoryResult({ key: historyKey, cases: txt ? parseHistory(txt) : [] })
        })
        .catch(() => {
          if (!cancelled) setHistoryResult({ key: historyKey, cases: [] })
        })
    }
    return () => {
      cancelled = true
    }
  }, [projectId, polarRef, historyRef, polarKey, historyKey])

  const sidecarPolar = polarKey && polarResult.key === polarKey ? polarResult.polar : null
  const historyCases = historyKey && historyResult.key === historyKey ? historyResult.cases : []

  const polar = viewerPolar ?? sidecarPolar
  const hasManualDrift = Boolean(
    previewDiff &&
      ((previewDiff.changed_parms?.length ?? 0) > 0 ||
        (previewDiff.added_geoms?.length ?? 0) > 0 ||
        (previewDiff.removed_geoms?.length ?? 0) > 0),
  )

  const activeCandSha = candSnapshot && !candOpened ? candDigest : null
  const gate = evaluateHashAlignedGate(ledger, activeCandSha, locale)
  const specs = Object.values(ledger?.specs ?? {})

  const handleDeleteSpec = async (removeId: string) => {
    if (!projectId) return
    await updateLedger(projectId, { specs: specs.filter((s) => s.id !== removeId) })
  }

  const findCol = (names: string[]) =>
    names.map((n) => polar?.columns.indexOf(n) ?? -1).find((i) => i >= 0) ?? -1
  const iCl = findCol(['CL', 'CLtot', 'CLwtot'])
  const iCd = findCol(['CDtot', 'CD', 'CDwtot'])
  const iAoa = findCol(['AoA', 'Alpha'])
  const viewerPolarPts =
    polar && iCl >= 0 && iCd >= 0
      ? polar.rows
          .map((r) => ({ cl: r[iCl], cd: r[iCd], alpha: iAoa >= 0 ? r[iAoa] : 0 }))
          .filter((p) => Number.isFinite(p.cl) && Number.isFinite(p.cd))
      : []

  const polarPts = viewerPolarPts.length
    ? viewerPolarPts
    : (ledger?.tradeoff?.verified_candidates ?? [])
        .filter((c) => typeof c.native_cl === 'number' && typeof c.native_cd_total === 'number')
        .map((c, idx) => ({ cl: c.native_cl!, cd: c.native_cd_total!, alpha: idx }))

  const buildupPoint =
    !polarPts.length &&
    typeof ledger?.buildup?.lift === 'number' &&
    typeof ledger?.buildup?.drag?.total === 'number'
      ? {
          cl: ledger.buildup.lift,
          cd: ledger.buildup.drag.total,
          ld: ledger.buildup.drag.total > 1e-6 ? ledger.buildup.lift / ledger.buildup.drag.total : null,
          res: ledger.buildup.log10_max_residual ?? null,
        }
      : null

  const unconverged =
    candSnapshot?.convergence?.grade === 'unconverged' || candSnapshot?.convergence?.grade === 'invalid'

  return (
    <div className="deck-pane-stack" data-testid="constraints-polar-pane">
      <ClosureChecklistBar />

      {projectId && (
        <div className="deck-action-bar">
          <Button
            size="xs"
            variant={drawer === 'spec' ? 'primary' : 'ghost'}
            data-testid="deck-open-add-spec"
            onClick={() => {
              if (drawer === 'spec' && !editingSpec) {
                setDrawer('none')
              } else {
                setEditingSpec(null)
                setDrawer('spec')
              }
            }}
          >
            {t('deck.constraints.addSpec')}
          </Button>
          <Button size="xs" variant={drawer === 'mission' ? 'primary' : 'ghost'} data-testid="deck-open-mission-editor" onClick={() => setDrawer(drawer === 'mission' ? 'none' : 'mission')}>
            {t('deck.constraints.missionProfile')}
          </Button>
          <Button size="xs" variant={drawer === 'load_cases' ? 'primary' : 'ghost'} data-testid="deck-open-load-cases" onClick={() => setDrawer(drawer === 'load_cases' ? 'none' : 'load_cases')}>
            {t('deck.constraints.loadCases')}
          </Button>
          <Button size="xs" variant={drawer === 'csv' ? 'primary' : 'ghost'} data-testid="deck-open-csv-import" onClick={() => setDrawer(drawer === 'csv' ? 'none' : 'csv')}>
            {t('deck.constraints.importCsv')}
          </Button>
          {specs.length > 0 && (
            <Button
              size="xs"
              variant="ghost"
              data-testid="export-specs-csv"
              onClick={() =>
                downloadCsv(
                  ['ID', 'Name', 'Quantity', 'Unit', 'Lower', 'Upper', 'Hard', 'SourceTag', 'Status', 'Value'],
                  specs.map((s) => {
                    const ev = ledger?.evidence[s.id]
                    const aeroDrifted = hasManualDrift && !isGeometryQuantity(s.quantity)
                    const masked = gate.alignment === 'pending_verification' || aeroDrifted
                    return [
                      s.id,
                      s.name,
                      s.quantity,
                      s.unit,
                      s.lower ?? '',
                      s.upper ?? '',
                      s.hard,
                      s.source_tag ?? 'user_input',
                      masked ? 'pending' : (ev?.status ?? 'unverified'),
                      masked ? '' : (ev?.value ?? ''),
                    ]
                  }),
                  'engineering-specs.csv',
                )
              }
            >
              {t('deck.constraints.exportSpecsCsv')}
            </Button>
          )}
          {ledger?.mission_closure && (
            <span className="deck-card-sub" style={{ marginLeft: 'auto' }} data-testid="mission-closure-pill">
              {t('deck.constraints.missionLabel')}: <strong>{ledger.mission_closure.status}</strong>
              {typeof ledger.mission_closure.range_km === 'number'
                ? (() => {
                    const r = convertFromSi(ledger.mission_closure.range_km, 'km', unitSystem)
                    return ` · ${r.value.toFixed(1)} ${r.unit}`
                  })()
                : ''}
            </span>
          )}
        </div>
      )}

      {error && <div className="deck-error" style={{ margin: '0 12px' }}>{error}</div>}

      <ConstraintsDrawers
        drawer={drawer}
        projectId={projectId}
        specs={specs}
        editingSpec={editingSpec}
        onClose={() => {
          setEditingSpec(null)
          setDrawer('none')
        }}
      />

      <div className="deck-pane-grid">
        <div className="deck-card">
          <div className="deck-card-head">
            <span>{t('deck.constraints.specGateTitle')}</span>
            <span className="deck-card-sub">
              {gate.alignment === 'pending_verification'
                ? t('deck.constraints.hashMismatch')
                : hasManualDrift
                  ? t('deck.constraints.manualDrift')
                  : ledger?.baseline?.snapshot_sha256
                    ? `sha:${ledger.baseline.snapshot_sha256.slice(0, 8)}`
                    : t('deck.constraints.noBaseline')}
            </span>
          </div>

          {specs.length === 0 ? (
            <div className="deck-empty">{t('deck.constraints.emptySpecs')}</div>
          ) : (
            <table className="spec-table">
              <thead>
                <tr>
                  <th>{t('deck.constraints.colSpec')}</th>
                  <th>{t('deck.constraints.colTarget')}</th>
                  <th>{t('deck.constraints.colBaseline')}</th>
                  <th>{t('deck.constraints.colSource')}</th>
                  <th>{t('deck.constraints.colGate')}</th>
                  {projectId && <th />}
                </tr>
              </thead>
              <tbody>
                {specs.map((spec: LedgerSpec) => {
                  const ev = ledger?.evidence[spec.id]
                  const primaryVal = typeof ev?.value === 'number' ? ev.value : undefined
                  const aeroDrifted = hasManualDrift && !isGeometryQuantity(spec.quantity)
                  const convVal = primaryVal !== undefined ? convertFromSi(primaryVal, spec.unit, unitSystem) : undefined
                  const shownBaseline =
                    gate.alignment === 'pending_verification' || aeroDrifted
                      ? '—'
                      : fmtVal(convVal?.value, convVal?.unit ?? displayUnit(spec.unit, unitSystem))

                  const convLo = spec.lower != null ? convertFromSi(spec.lower, spec.unit, unitSystem) : null
                  const convHi = spec.upper != null ? convertFromSi(spec.upper, spec.unit, unitSystem) : null
                  const dispUnit = displayUnit(spec.unit, unitSystem)
                  const fBound = (v: number) => Number(v.toPrecision(4)).toString()
                  const targetText =
                    convLo && convHi
                      ? `${fBound(convLo.value)} ~ ${fBound(convHi.value)} ${dispUnit}`
                      : convLo
                        ? `≥ ${fBound(convLo.value)} ${dispUnit}`
                        : convHi
                          ? `≤ ${fBound(convHi.value)} ${dispUnit}`
                          : '—'

                  const badge =
                    gate.alignment === 'pending_verification' || aeroDrifted
                      ? { cls: 'is-pending', text: t('deck.constraints.badge.pending') }
                      : ev?.status === 'pass'
                        ? { cls: 'is-pass', text: t('deck.constraints.badge.pass') }
                        : ev?.status === 'fail'
                          ? { cls: 'is-fail', text: t('deck.constraints.badge.fail') }
                          : { cls: 'is-neutral', text: t('deck.constraints.badge.unverified') }

                  return (
                    <tr key={spec.id} data-testid={`spec-row-${spec.id}`}>
                      <td>{spec.name}</td>
                      <td className="num">{targetText}</td>
                      <td className="num">{shownBaseline}</td>
                      <td><ProvenanceBadge tag={spec.source_tag ?? 'user_input'} /></td>
                      <td><span className={`spec-badge ${badge.cls}`}>{badge.text}</span></td>
                      {projectId && (
                        <td style={{ whiteSpace: 'nowrap' }}>
                          <button
                            type="button"
                            className="deck-icon-del"
                            data-testid={`spec-edit-btn-${spec.id}`}
                            title={t('deck.constraints.editSpecTitle')}
                            aria-label={`Edit ${spec.name}`}
                            onClick={() => {
                              setEditingSpec(spec)
                              setDrawer('spec')
                            }}
                          >
                            ✎
                          </button>
                          <button type="button" className="deck-icon-del" title={t('deck.constraints.removeSpecTitle')} aria-label={`Remove ${spec.name}`} onClick={() => void handleDeleteSpec(spec.id)}>
                            ×
                          </button>
                        </td>
                      )}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="deck-right-col">
          <div className="deck-card" ref={polarCardRef}>
            <div className="deck-card-head">
              <span>{t('deck.constraints.dragPolarTitle')}</span>
              <div className="deck-export-btns">
                {(polarPts.length >= 2 || buildupPoint) && <ProvenanceBadge tag="native_evidence" />}
                {unconverged && <span className="spec-badge is-fail">{t('deck.constraints.unconverged')}</span>}
                {polarPts.length >= 2 && (
                  <>
                    <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(polarCardRef.current, 'drag-polar.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Alpha_deg', 'CL', 'CD', 'L_D'], polarPts.map((p) => [p.alpha, p.cl, p.cd, p.cd > 1e-6 ? p.cl / p.cd : '']), 'drag-polar.csv')}>CSV</Button>
                  </>
                )}
              </div>
            </div>

            {polarPts.length >= 2 ? (
              <PolarSvg points={polarPts} />
            ) : buildupPoint ? (
              <div className="deck-empty" style={{ textAlign: 'left', fontFamily: 'var(--font-mono)' }}>
                <div>{t('deck.constraints.verifiedBaseline')}</div>
                <div style={{ marginTop: 6, color: 'var(--text-primary)' }}>
                  CL = {buildupPoint.cl.toFixed(3)} · CD = {buildupPoint.cd.toFixed(4)}
                  {buildupPoint.ld != null ? ` · L/D = ${buildupPoint.ld.toFixed(2)}` : ''}
                  {buildupPoint.res != null ? ` · log10(res) = ${buildupPoint.res.toFixed(2)}` : ''}
                </div>
              </div>
            ) : (
              <div className="deck-empty">{t('deck.constraints.polarEmpty')}</div>
            )}
            <FidelityDisclosure fidelity={ledger?.buildup?.fidelity} compact />
          </div>

          {historyCases.length > 0 && (
            <div className="deck-card" ref={historyCardRef} data-testid="vspaero-convergence-card">
              <div className="deck-card-head">
                <span>{t('deck.constraints.convergenceTitle')}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(historyCardRef.current, 'vspaero-convergence.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Case', 'Alpha_deg', 'Iter', 'CL', 'CD', 'Log10_L2_Res', 'Log10_Max_Res'],
                        historyCases.flatMap((c) => c.points.map((p) => [c.caseNumber, c.alpha, p.iter, p.cl, p.cd, p.l2Residual ?? '', p.maxResidual ?? ''])),
                        'vspaero-convergence.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <ConvergenceHistorySvg cases={historyCases} />
            </div>
          )}

          {(ledger?.external_curves?.length ?? 0) > 0 && (
            <div className="deck-card" data-testid="external-curves-card">
              <div className="deck-card-head">
                <span>{t('deck.constraints.externalCurvesTitle')}</span>
              </div>
              <table className="spec-table">
                <thead>
                  <tr>
                    <th>{t('deck.common.name')}</th>
                    <th>X / Y</th>
                    <th>{t('deck.constraints.colRows')}</th>
                    <th>{t('deck.constraints.colSource')}</th>
                  </tr>
                </thead>
                <tbody>
                  {ledger!.external_curves.map((c) => (
                    <tr key={c.name}>
                      <td>{c.name}</td>
                      <td className="num">{c.x_column} / {c.y_column}</td>
                      <td className="num">{c.row_count}</td>
                      <td>{c.source}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
