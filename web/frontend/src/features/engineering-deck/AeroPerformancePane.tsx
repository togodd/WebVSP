/**
 * Live Model-Coupled Aero & Performance Deck (`aero` tab):
 * - Directly coupled to the currently open 3D model (`useStore.tree`, `useStore.bounds`,
 *   `useLiveSyncStore.syncedSha`, `useRelayStore.previewDiff`, and `useViewer.polar`).
 * - Eliminates stale cross-aircraft mismatches by verifying model SHA & manual-edit drift
 *   and auto-seeding performance inputs from the active aircraft's real geometry, mass, and polar.
 */
import { useEffect, useMemo, useState } from 'react'
import { fetchBoundedBytes } from '../../agent/httpClient'
import { useLiveSyncStore } from '../../agent/liveSync'
import { useAgent } from '../../agent/store'
import type { VehicleClass, VehiclePropulsion } from '../../agent/transport/ledgerTypes'
import { Button, Popover } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useRelayStore } from '../../domain/relay/relayStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useT } from '../../i18n'
import { artifactRawPath } from '../../kernel/transport/candidateArtifacts'
import { NO_GEOMS, useStore } from '../../store'
import { parseHistory, parsePolar, type HistoryCase, type Polar } from '../../viewer/adb'
import { useViewer } from '../../viewer/store'
import { GliderPolarSvg, HelicopterPowerSvg } from './PerformanceC4Charts'
import { ClimbCeilingSvg, FlightEnvelopeSvg, PayloadRangeSvg } from './PerformanceCharts'
import { ConvergenceHistorySvg, PolarSvg } from './PolarCharts'

function fmt(v: number | null | undefined, digits = 3): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return Number(v.toPrecision(digits)).toString()
}

function inferModelProfile(
  geoms: Array<{ type: string; name: string }>,
  bounds: { size: [number, number, number] } | null,
  sref: number | null,
  bref: number | null,
): { aircraftClass: VehicleClass; propulsion: VehiclePropulsion; vCruise: number; hCruise: number } {
  const types = geoms.map((g) => g.type.toUpperCase())
  const propCount = types.filter((tp) => tp === 'PROP').length
  const wingCount = types.filter((tp) => tp === 'WING').length
  const span = bref ?? (bounds ? Math.max(bounds.size[1], 0.5) : 10)
  const ar = sref && sref > 0 && bref && bref > 0 ? (bref * bref) / sref : 8

  if (propCount >= 3 && wingCount >= 1) {
    return { aircraftClass: 'evtol', propulsion: 'electric', vCruise: 65, hCruise: 1000 }
  }
  if (propCount >= 1 && wingCount === 0) {
    return { aircraftClass: 'helicopter', propulsion: 'fuel', vCruise: 55, hCruise: 1000 }
  }
  if (propCount === 0 && ar >= 16) {
    return { aircraftClass: 'glider', propulsion: 'unpowered', vCruise: 35, hCruise: 1500 }
  }
  if (propCount === 0 && span < 16 && wingCount >= 1 && ar < 4.5) {
    return { aircraftClass: 'supersonic', propulsion: 'fuel', vCruise: 450, hCruise: 11000 }
  }
  if (propCount > 0 && span < 8) {
    return { aircraftClass: 'uav', propulsion: 'electric', vCruise: 35, hCruise: 2000 }
  }
  return {
    aircraftClass: span >= 18 ? 'transport' : 'ga',
    propulsion: 'fuel',
    vCruise: span >= 18 ? 220 : 65,
    hCruise: span >= 18 ? 10000 : 2500,
  }
}

export function AeroPerformancePane() {
  const t = useT()
  const tree = useStore((s) => s.tree)
  const bounds = useStore((s) => s.bounds)
  const viewerPolar = useViewer((s) => s.polar)
  const viewerCandidateVersion = useViewer((s) => s.candidateVersion)
  const viewerVersion = useViewer((s) => s.modelVersion)
  const projectId = useAgent((s) => s.projectId)
  const agentConnected = useAgent((s) => s.connected)
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const ledgerError = useLedgerStore((s) => s.error)
  const runPerformance = useLedgerStore((s) => s.runPerformance)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const syncedSha = useLiveSyncStore((s) => s.syncedSha)
  const syncedEpoch = useLiveSyncStore((s) => s.syncedEpoch)
  const syncedProjectId = useLiveSyncStore((s) => s.syncedProjectId)
  const unitSystem = useUnitStore((s) => s.system)

  const [sidecarPolarState, setSidecarPolarState] = useState<{ key: string; data: Polar | null }>({ key: '', data: null })
  const [historyState, setHistoryState] = useState<{ key: string; cases: HistoryCase[] }>({ key: '', cases: [] })
  const [condOpen, setCondOpen] = useState(false)
  const [showConv, setShowConv] = useState(false)

  // Live model geometry metrics
  const geoms = tree?.geoms ?? NO_GEOMS
  const hasModel = geoms.length > 0
  const buildup = ledger?.buildup ?? null
  const perf = ledger?.performance ?? null

  const manualEditCount =
    (previewDiff?.changed_parms?.length ?? 0) +
    (previewDiff?.added_geoms?.length ?? 0) +
    (previewDiff?.removed_geoms?.length ?? 0)

  const liveMatchesSyncedEpoch = Boolean(
    syncedEpoch &&
      syncedSha &&
      syncedProjectId &&
      syncedProjectId === projectId &&
      tree?.modelEpoch &&
      syncedEpoch === tree.modelEpoch,
  )
  const effectiveLiveSha = liveMatchesSyncedEpoch ? syncedSha : null

  // Positive alignment proof: never silently claim "Synced" when user opened a different local .vsp3
  const buildupAligned = Boolean(
    buildup &&
      manualEditCount === 0 &&
      effectiveLiveSha &&
      buildup.snapshot_sha256 === effectiveLiveSha,
  )

  const perfAligned = Boolean(
    perf &&
      perf.status !== 'stale' &&
      manualEditCount === 0 &&
      effectiveLiveSha &&
      perf.snapshot_sha256 &&
      perf.snapshot_sha256 === effectiveLiveSha &&
      (!buildup?.snapshot_sha256 || perf.snapshot_sha256 === buildup.snapshot_sha256),
  )

  const viewerPolarAligned = Boolean(
    viewerPolar && viewerVersion && manualEditCount === 0 && tree?.dirty === false &&
      tree.modelEpochValid && tree.modelEpoch === viewerVersion.epoch && tree.rev === viewerVersion.revision,
  )

  const polarRef = buildupAligned ? (buildup?.polar_artifact_ref ?? null) : null
  const histRef = buildupAligned ? (buildup?.history_artifact_ref ?? null) : null
  const polarFetchKey = projectId && polarRef ? `${projectId}:${polarRef}` : ''
  const histFetchKey = projectId && histRef ? `${projectId}:${histRef}` : ''

  // Fetch VSPAERO .polar / .history artifacts attached to the aligned buildup
  useEffect(() => {
    if (!projectId || !polarRef) return
    let cancelled = false
    const decoder = new TextDecoder('utf-8')
    void fetchBoundedBytes(artifactRawPath(projectId, polarRef), 4 * 1024 * 1024)
      .then((bytes) => {
        if (!cancelled) setSidecarPolarState({ key: polarFetchKey, data: parsePolar(decoder.decode(bytes)) })
      })
      .catch(() => {
        if (!cancelled) setSidecarPolarState({ key: polarFetchKey, data: null })
      })
    return () => {
      cancelled = true
    }
  }, [projectId, polarRef, polarFetchKey])

  useEffect(() => {
    if (!projectId || !histRef) return
    let cancelled = false
    const decoder = new TextDecoder('utf-8')
    void fetchBoundedBytes(artifactRawPath(projectId, histRef), 4 * 1024 * 1024)
      .then((bytes) => {
        if (!cancelled) setHistoryState({ key: histFetchKey, cases: parseHistory(decoder.decode(bytes)) })
      })
      .catch(() => {
        if (!cancelled) setHistoryState({ key: histFetchKey, cases: [] })
      })
    return () => {
      cancelled = true
    }
  }, [projectId, histRef, histFetchKey])

  const sidecarPolar = polarFetchKey && sidecarPolarState.key === polarFetchKey ? sidecarPolarState.data : null
  const historyCases = histFetchKey && historyState.key === histFetchKey ? historyState.cases : []

  // Derive live model dimensions (prefer aligned buildup native ref, fall back to live 3D bounds)
  const liveSref = (buildupAligned ? buildup?.reference?.sref : null) ?? (bounds ? Math.max(0.2, bounds.size[0] * bounds.size[1] * 0.28) : null)
  const liveBref = (buildupAligned ? buildup?.reference?.bref : null) ?? (bounds ? Math.max(0.5, bounds.size[1]) : null)
  const liveCref = (buildupAligned ? buildup?.reference?.cref : null) ?? (liveSref && liveBref ? liveSref / liveBref : null)
  const liveAr = liveSref && liveBref && liveSref > 0 ? (liveBref * liveBref) / liveSref : null
  const liveMassKg = buildupAligned ? (buildup?.mass?.mass_kg ?? null) : null
  const liveCd0 = buildupAligned ? (buildup?.drag?.parasite ?? null) : null

  const inferred = useMemo(
    () => inferModelProfile(geoms, bounds, liveSref, liveBref),
    [geoms, bounds, liveSref, liveBref],
  )

  // User-overridable flight condition keyed by active model epoch (saving/renaming does not reset user inputs)
  const modelCondKey = tree?.modelEpoch ?? ''
  const [condOverride, setCondOverride] = useState<{
    key: string
    aircraftClass?: VehicleClass
    propulsion?: VehiclePropulsion
    vCruise?: string
    hCruise?: string
    mtowInput?: string
    powerKwInput?: string
  }>({ key: '' })

  const activeOverride = condOverride.key === modelCondKey ? condOverride : null
  const vp = perfAligned ? ledger?.vehicle_profile : null
  const used = perfAligned ? perf?.inputs_used : null
  const aircraftClass: VehicleClass =
    activeOverride?.aircraftClass ?? (vp?.aircraft_class as VehicleClass) ?? inferred.aircraftClass
  const propulsion: VehiclePropulsion =
    activeOverride?.propulsion ?? (vp?.propulsion_type as VehiclePropulsion) ?? inferred.propulsion
  const vCruise =
    activeOverride?.vCruise ??
    String(typeof used?.v_cruise_m_s === 'number' ? Math.round(used.v_cruise_m_s) : inferred.vCruise)
  const hCruise =
    activeOverride?.hCruise ??
    String(typeof used?.cruise_altitude_m === 'number' ? Math.round(used.cruise_altitude_m) : inferred.hCruise)
  const mtowInput =
    activeOverride?.mtowInput ??
    (liveMassKg && liveMassKg > 0
      ? String(Math.round(liveMassKg))
      : typeof used?.mtow_kg === 'number'
        ? String(Math.round(used.mtow_kg))
        : '')
  const powerKwInput =
    activeOverride?.powerKwInput ??
    (typeof used?.installed_power_kw === 'number' ? String(Math.round(used.installed_power_kw)) : '')

  const patchCond = (patch: Partial<Omit<typeof condOverride, 'key'>>) => {
    setCondOverride((prev) => ({
      ...(prev.key === modelCondKey ? prev : {}),
      ...patch,
      key: modelCondKey,
    }))
  }

  const candidatePolarSha = viewerCandidateVersion && viewerCandidateVersion.projectId === projectId && viewerPolar
    ? viewerCandidateVersion.sha256 : null
  const activePolar = viewerPolarAligned || candidatePolarSha ? viewerPolar : viewerCandidateVersion ? null : sidecarPolar
  const polarHasTotalDrag = Boolean(!candidatePolarSha && activePolar?.columns.includes('CDtot'))
  const polarPts = useMemo(() => {
    if (!activePolar || activePolar.rows.length < 2) return []
    const cols = activePolar.columns
    const iAoa = cols.indexOf('AoA')
    const iCl = cols.includes('CLtot') ? cols.indexOf('CLtot') : cols.indexOf('CL')
    const iCd = cols.indexOf('CDtot') >= 0 ? cols.indexOf('CDtot') : cols.indexOf('CDi')
    if (iCl < 0 || iCd < 0) return []
    const out: Array<{ cl: number; cd: number; alpha: number }> = []
    for (const row of activePolar.rows) {
      const cl = row[iCl]
      const cd = row[iCd]
      const alpha = iAoa >= 0 ? row[iAoa] : 0
      if (Number.isFinite(cl) && Number.isFinite(cd)) {
        out.push({ cl, cd, alpha: Number.isFinite(alpha) ? alpha : 0 })
      }
    }
    return out
  }, [activePolar])

  const bestLd = useMemo(() => {
    if (polarHasTotalDrag && polarPts.length > 0) {
      let best = 0
      for (const p of polarPts) {
        if (p.cd >= 0.002) best = Math.max(best, p.cl / p.cd)
      }
      return best > 0 ? best : null
    }
    if (buildupAligned && buildup?.lift && buildup?.drag?.total && buildup.drag.total >= 0.002) {
      return buildup.lift / buildup.drag.total
    }
    return null
  }, [polarHasTotalDrag, polarPts, buildupAligned, buildup])

  const handleComputePerformance = async () => {
    if (!projectId || !hasModel) return
    const srefVal = Math.max(0.1, liveSref ?? 10)
    const arVal = Math.max(1.5, liveAr ?? 8)
    const mtowVal = Math.max(1, Number(mtowInput) || liveMassKg || Math.round(srefVal * 85))
    const cd0FromPolar = polarHasTotalDrag && polarPts.length ? Math.min(...polarPts.map((p) => p.cd)) : null
    const cd0Val = Math.max(0.005, liveCd0 ?? cd0FromPolar ?? 0.025)
    const vVal = Math.max(10, Number(vCruise) || inferred.vCruise)
    const hVal = Math.max(0, Number(hCruise) || inferred.hCruise)
    const priorOew = perfAligned && typeof perf?.inputs_used?.oew_kg === 'number' ? perf.inputs_used.oew_kg : null
    const oewVal = Math.min(mtowVal * 0.85, priorOew && priorOew > 0 && priorOew < mtowVal ? priorOew : mtowVal * 0.62)
    const remaining = Math.max(0.05, mtowVal - oewVal)
    const energyVal = propulsion === 'unpowered' ? 0 : remaining * (propulsion === 'electric' ? 0.55 : 0.45)
    const payloadVal = Math.max(0.05, remaining - energyVal * 0.5)
    const powerVal = Number(powerKwInput) > 0 ? Number(powerKwInput) : Math.max(1, Math.round(mtowVal * 0.14))

    await runPerformance(projectId, {
      aircraft_class: aircraftClass,
      propulsion_type: propulsion,
      mtow_kg: Number(mtowVal.toFixed(2)),
      oew_kg: Number(oewVal.toFixed(2)),
      max_payload_kg: Number(payloadVal.toFixed(2)),
      max_energy_mass_kg: Number(energyVal.toFixed(2)),
      sref_m2: Number(srefVal.toFixed(3)),
      aspect_ratio: Number(arVal.toFixed(2)),
      cd0: Number(cd0Val.toFixed(4)),
      oswald_e: 0.8,
      cl_max: 1.5,
      installed_power_kw: propulsion === 'unpowered' ? undefined : powerVal,
      thrust_to_weight_sl: aircraftClass === 'supersonic' ? 0.85 : 0.32,
      v_cruise_m_s: vVal,
      cruise_altitude_m: hVal,
    })
    setCondOpen(false)
  }

  const lenU = displayUnit('m', unitSystem)
  const spdU = displayUnit('m/s', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const pwrU = displayUnit('kW', unitSystem)
  const rngU = displayUnit('km', unitSystem)
  const cLen = (m: number | null | undefined) => (typeof m === 'number' ? convertFromSi(m, 'm', unitSystem).value : null)
  const cSpd = (v: number | null | undefined) => (typeof v === 'number' ? convertFromSi(v, 'm/s', unitSystem).value : null)
  const cMass = (kg: number | null | undefined) => (typeof kg === 'number' ? convertFromSi(kg, 'kg', unitSystem).value : null)
  const cPwr = (kw: number | null | undefined) => (typeof kw === 'number' ? convertFromSi(kw, 'kw', unitSystem).value : null)
  const cRng = (km: number | null | undefined) => (typeof km === 'number' ? convertFromSi(km, 'km', unitSystem).value : null)

  const syncStatus = !hasModel
    ? 'empty'
    : (buildupAligned || viewerPolarAligned) && (!perf || perfAligned)
      ? 'synced'
      : 'stale'

  return (
    <div className="aero-deck" data-testid="aero-performance-pane">
      {/* Single calm live-model context strip */}
      <div className="aero-deck-bar">
        <div className="aero-deck-model">
          <span className="aero-deck-model-name">
            {tree?.fileName || t('studio.untitled')}
          </span>
          <span className="aero-deck-model-meta">
            {geoms.length} {t('aeroDeck.geomsUnit')}
            {liveBref ? ` · b=${fmt(liveBref, 3)}` : ''}
            {liveSref ? ` · S=${fmt(liveSref, 3)}` : ''}
            {liveCref ? ` · c=${fmt(liveCref, 3)}` : ''}
            {(liveBref || liveSref || liveCref) ? ' (model units)' : ''}
            {liveMassKg ? ` · MTOW=${fmt(cMass(liveMassKg), 4)} ${massU}` : ''}
          </span>
          <span
            className={`aero-sync-pill is-${syncStatus}`}
            data-testid="aero-sync-status"
          >
            {syncStatus === 'empty'
              ? t('aeroDeck.statusEmpty')
              : syncStatus === 'synced'
                ? t('aeroDeck.statusSynced')
                : t('aeroDeck.statusStale')}
          </span>
        </div>

        <div className="aero-deck-actions">
          {agentConnected && projectId && hasModel && (
            <>
              <Popover
                open={condOpen}
                onOpenChange={setCondOpen}
                align="right"
                trigger={
                  <Button variant="ghost" size="xs" data-testid="aero-cond-popover-btn">
                    {t('aeroDeck.flightConditions')} ▾
                  </Button>
                }
              >
                <div className="aero-cond-pop">
                  <div className="aero-cond-grid">
                    <label className="aero-cond-field">
                      <span>{t('aeroDeck.fieldClass')}</span>
                      <select
                        value={aircraftClass}
                        onChange={(e) => patchCond({ aircraftClass: e.target.value as VehicleClass })}
                      >
                        <option value="ga">{t('aeroDeck.class.ga')}</option>
                        <option value="uav">{t('aeroDeck.class.uav')}</option>
                        <option value="evtol">{t('aeroDeck.class.evtol')}</option>
                        <option value="transport">{t('aeroDeck.class.transport')}</option>
                        <option value="supersonic">{t('aeroDeck.class.supersonic')}</option>
                        <option value="glider">{t('aeroDeck.class.glider')}</option>
                        <option value="helicopter">{t('aeroDeck.class.helicopter')}</option>
                      </select>
                    </label>
                    <label className="aero-cond-field">
                      <span>{t('aeroDeck.fieldPropulsion')}</span>
                      <select
                        value={propulsion}
                        onChange={(e) => patchCond({ propulsion: e.target.value as VehiclePropulsion })}
                      >
                        <option value="electric">{t('aeroDeck.prop.electric')}</option>
                        <option value="fuel">{t('aeroDeck.prop.fuel')}</option>
                        <option value="hybrid">{t('aeroDeck.prop.hybrid')}</option>
                        <option value="unpowered">{t('aeroDeck.prop.unpowered')}</option>
                      </select>
                    </label>
                    <label className="aero-cond-field">
                      <span>{t('aeroDeck.fieldVCruise')} (m/s)</span>
                      <input
                        type="number"
                        value={vCruise}
                        onChange={(e) => patchCond({ vCruise: e.target.value })}
                      />
                    </label>
                    <label className="aero-cond-field">
                      <span>{t('aeroDeck.fieldHCruise')} (m)</span>
                      <input
                        type="number"
                        value={hCruise}
                        onChange={(e) => patchCond({ hCruise: e.target.value })}
                      />
                    </label>
                    <label className="aero-cond-field">
                      <span>MTOW (kg)</span>
                      <input
                        type="number"
                        value={mtowInput}
                        placeholder={liveMassKg ? String(Math.round(liveMassKg)) : 'auto'}
                        onChange={(e) => patchCond({ mtowInput: e.target.value })}
                      />
                    </label>
                    {propulsion !== 'unpowered' && (
                      <label className="aero-cond-field">
                        <span>{t('aeroDeck.fieldPower')} (kW)</span>
                        <input
                          type="number"
                          value={powerKwInput}
                          placeholder="auto"
                          onChange={(e) => patchCond({ powerKwInput: e.target.value })}
                        />
                      </label>
                    )}
                  </div>
                </div>
              </Popover>

              <Button
                variant="accent"
                size="xs"
                disabled={saving}
                data-testid="aero-compute-perf-btn"
                onClick={() => void handleComputePerformance()}
              >
                {saving ? t('aeroDeck.computing') : t('aeroDeck.computeFromModel')}
              </Button>
            </>
          )}
        </div>
      </div>

      {ledgerError && <div className="aero-deck-error">{ledgerError}</div>}

      {!hasModel ? (
        <div className="aero-deck-empty">{t('aeroDeck.emptyModelHint')}</div>
      ) : (
        <div className="aero-deck-grid">
          {/* Column 1: Live Aerodynamic Polar & Stability */}
          <div className="deck-card">
            <div className="deck-card-head">
              <span>{t('aeroDeck.cardAero')}</span>
              {historyCases.length > 0 && (
                <Button variant="ghost" size="xs" onClick={() => setShowConv((v) => !v)}>
                  {showConv ? t('aeroDeck.hideConvergence') : t('aeroDeck.showConvergence')}
                </Button>
              )}
            </div>

            <div className="aero-kpi-grid">
              <div className="aero-kpi">
                <span>CD0</span>
                <strong>{fmt(buildupAligned ? buildup?.drag?.parasite : null, 4)}</strong>
              </div>
              <div className="aero-kpi">
                <span>{t('aeroDeck.kpiMaxLd')}</span>
                <strong>{fmt(bestLd, 3)}</strong>
              </div>
              <div className="aero-kpi">
                <span>{t('aeroDeck.kpiSm')}</span>
                <strong>
                  {buildupAligned && typeof buildup?.stability?.static_margin_at_aft_cg === 'number'
                    ? `${(buildup.stability.static_margin_at_aft_cg * 100).toFixed(1)}%`
                    : '—'}
                </strong>
              </div>
              <div className="aero-kpi">
                <span>{buildupAligned && buildup?.drag?.wave ? 'CDw' : 'CDtot'}</span>
                <strong>
                  {fmt(
                    buildupAligned
                      ? (buildup?.drag?.wave ?? buildup?.drag?.total)
                      : null,
                    4,
                  )}
                </strong>
              </div>
            </div>

            {candidatePolarSha && (
              <div data-testid="aero-candidate-snapshot" data-snapshot-sha256={candidatePolarSha} title={candidatePolarSha}>
                {t('aeroDeck.candidatePolar', { sha: candidatePolarSha.slice(0, 12) })}
              </div>
            )}
            {polarPts.length >= 2 ? (
              <PolarSvg points={polarPts} />
            ) : (
              <div className="aero-card-empty">{t('aeroDeck.noPolarHint')}</div>
            )}

            {showConv && historyCases.length > 0 && (
              <div className="aero-conv-wrap">
                <ConvergenceHistorySvg cases={historyCases} />
              </div>
            )}
          </div>

          {/* Column 2: Model-Coupled Performance Envelopes */}
          <div className={`deck-card${perf && !perfAligned ? ' is-stale' : ''}`}>
            <div className="deck-card-head">
              <span>{t('aeroDeck.cardPerformance')}</span>
              {perf && !perfAligned && (
                <span className="aero-stale-note">{t('aeroDeck.staleDataNote')}</span>
              )}
            </div>

            {!perf || perf.status === 'not_applicable' ? (
              <div className="aero-card-empty">
                {perf?.status === 'not_applicable'
                  ? (perf.applicability?.reasons ?? []).join(' · ') || perf.reason || t('aeroDeck.noPerfHint')
                  : t('aeroDeck.noPerfHint')}
              </div>
            ) : (
              <>
                {perf.glider_polar && (
                  <>
                    <div className="aero-kpi-grid">
                      <div className="aero-kpi"><span>{t('aeroDeck.kpiBestGlide')}</span><strong>{fmt(perf.glider_polar.best_ld, 3)}</strong></div>
                      <div className="aero-kpi"><span>{t('aeroDeck.kpiMinSink')}</span><strong>{fmt(cSpd(perf.glider_polar.min_sink_m_s), 3)} {spdU}</strong></div>
                      <div className="aero-kpi"><span>{t('aeroDeck.kpiRange')}</span><strong>{fmt(cRng(perf.glider_polar.still_air_glide_range_km), 3)} {rngU}</strong></div>
                    </div>
                    <GliderPolarSvg polar={perf.glider_polar} spdU={spdU} cSpd={cSpd} />
                  </>
                )}

                {perf.helicopter_power && (
                  <>
                    <div className="aero-kpi-grid">
                      <div className="aero-kpi"><span>{t('aeroDeck.kpiHoverPower')}</span><strong>{fmt(cPwr(perf.helicopter_power.p_hover_oge_kw), 3)} {pwrU}</strong></div>
                      <div className="aero-kpi"><span>{t('aeroDeck.kpiCeiling')}</span><strong>{fmt(cLen(perf.helicopter_power.hover_ceiling_oge_m), 4)} {lenU}</strong></div>
                      <div className="aero-kpi"><span>{t('aeroDeck.kpiRange')}</span><strong>{fmt(cRng(perf.payload_range?.harmonic_range_km), 3)} {rngU}</strong></div>
                    </div>
                    <HelicopterPowerSvg heli={perf.helicopter_power} spdU={spdU} cSpd={cSpd} pwrU={pwrU} cPwr={cPwr} />
                  </>
                )}

                {!perf.glider_polar && !perf.helicopter_power && (
                  <>
                    <div className="aero-kpi-grid">
                      <div className="aero-kpi">
                        <span>{t('aeroDeck.kpiRange')}</span>
                        <strong>{fmt(cRng(perf.payload_range?.harmonic_range_km), 4)} {rngU}</strong>
                      </div>
                      <div className="aero-kpi">
                        <span>{t('aeroDeck.kpiFerry')}</span>
                        <strong>{fmt(cRng(perf.payload_range?.ferry_range_km), 4)} {rngU}</strong>
                      </div>
                      <div className="aero-kpi">
                        <span>{t('aeroDeck.kpiClimb')}</span>
                        <strong>{fmt(cSpd(perf.climb_ceiling?.sea_level_roc_m_s), 3)} {spdU}</strong>
                      </div>
                      <div className="aero-kpi">
                        <span>{t('aeroDeck.kpiCeiling')}</span>
                        <strong>{fmt(cLen(perf.climb_ceiling?.service_ceiling_m), 4)} {lenU}</strong>
                      </div>
                    </div>

                    <div className="aero-perf-charts">
                      {perf.payload_range && (
                        <div className="aero-subchart">
                          <div className="aero-subchart-title">{t('aeroDeck.chartPayloadRange')}</div>
                          <PayloadRangeSvg points={perf.payload_range.points} rngU={rngU} massU={massU} cRng={cRng} cMass={cMass} />
                        </div>
                      )}
                      {perf.climb_ceiling && (
                        <div className="aero-subchart">
                          <div className="aero-subchart-title">{t('aeroDeck.chartClimbCeiling')}</div>
                          <ClimbCeilingSvg climb={perf.climb_ceiling} lenU={lenU} spdU={spdU} cLen={cLen} cSpd={cSpd} />
                        </div>
                      )}
                      {perf.flight_envelope && (
                        <div className="aero-subchart">
                          <div className="aero-subchart-title">{t('aeroDeck.chartFlightEnvelope')}</div>
                          <FlightEnvelopeSvg env={perf.flight_envelope} lenU={lenU} cLen={cLen} />
                        </div>
                      )}
                    </div>
                  </>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
