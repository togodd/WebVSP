/** Non-AI Cross-Configuration Conceptual Performance Input Form & Reference Aircraft Presets. */
import { useState } from 'react'
import { useAgent } from '../../agent/store'
import type { VehicleClass, VehiclePropulsion } from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useT } from '../../i18n'

export function PerformanceFormCard() {
  const t = useT()
  const projectId = useAgent((s) => s.projectId)
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const error = useLedgerStore((s) => s.error)
  const runPerformance = useLedgerStore((s) => s.runPerformance)

  const profile = ledger?.vehicle_profile
  const buildupRef = ledger?.buildup?.reference
  const buildupDrag = ledger?.buildup?.drag

  const [acClass, setAcClass] = useState<VehicleClass>(profile?.aircraft_class ?? 'ga')
  const [propType, setPropType] = useState<VehiclePropulsion>(profile?.propulsion_type ?? 'fuel')
  const [engineType, setEngineType] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [mtowKg, setMtowKg] = useState('1157')
  const [oewKg, setOewKg] = useState('757')
  const [maxPayloadKg, setMaxPayloadKg] = useState('256')
  const [maxEnergyKg, setMaxEnergyKg] = useState('144')
  const [srefM2, setSrefM2] = useState(() =>
    buildupRef?.sref && Number.isFinite(buildupRef.sref)
      ? Number(buildupRef.sref.toPrecision(4)).toString()
      : '16.2',
  )
  const [aspectRatio, setAspectRatio] = useState(() => {
    if (buildupRef?.sref && Number.isFinite(buildupRef.sref) && buildupRef.bref) {
      const ar = (buildupRef.bref * buildupRef.bref) / Math.max(1e-6, buildupRef.sref)
      return Number(ar.toPrecision(3)).toString()
    }
    return '7.32'
  })
  const [cd0, setCd0] = useState(() =>
    buildupDrag?.parasite && Number.isFinite(buildupDrag.parasite)
      ? Number(buildupDrag.parasite.toPrecision(4)).toString()
      : '0.032',
  )
  const [oswaldE, setOswaldE] = useState('0.78')
  const [clMax, setClMax] = useState('1.5')
  const [twSl, setTwSl] = useState('0.28')
  const [powerKw, setPowerKw] = useState('134')
  const [vCruise, setVCruise] = useState('63')
  const [hCruise, setHCruise] = useState('2440')
  const [includeCost, setIncludeCost] = useState(false)
  const [prodQty, setProdQty] = useState('100')

  const [releaseAltM, setReleaseAltM] = useState('1000')
  const [rotorD, setRotorD] = useState('10.06')
  const [rotorSolidity, setRotorSolidity] = useState('0.0322')
  const [rotorVtip, setRotorVtip] = useState('215')
  const [heliFe, setHeliFe] = useState('0.78')
  const [hybridHp, setHybridHp] = useState('0.40')
  const [hybridBattKg, setHybridBattKg] = useState('140')
  const [finenessRatio, setFinenessRatio] = useState('9.5')
  const [abRatio, setAbRatio] = useState('1.43')
  const [mMoInput, setMMoInput] = useState('1.85')

  const profClass = profile?.aircraft_class
  const profProp = profile?.propulsion_type
  const profKey = `${profClass ?? ''}|${profProp ?? ''}`
  const [prevProfKey, setPrevProfKey] = useState(profKey)
  if (profKey !== prevProfKey) {
    setPrevProfKey(profKey)
    if (profClass) setAcClass(profClass)
    if (profProp) setPropType(profProp)
  }

  const buildupKey = `${buildupRef?.sref ?? ''}|${buildupRef?.bref ?? ''}|${buildupDrag?.parasite ?? ''}`
  const [prevBuildupKey, setPrevBuildupKey] = useState(buildupKey)
  if (buildupKey !== prevBuildupKey) {
    setPrevBuildupKey(buildupKey)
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
  }

  const applyPreset = (kind: 'c172' | 'ask21' | 'r44' | 'hybrid' | 'f5e') => {
    if (kind === 'c172') {
      setAcClass('ga'); setPropType('fuel'); setEngineType('piston')
      setMtowKg('1157'); setOewKg('757'); setMaxPayloadKg('256'); setMaxEnergyKg('144')
      setSrefM2('16.2'); setAspectRatio('7.32'); setCd0('0.032'); setOswaldE('0.78')
      setClMax('1.5'); setTwSl('0.28'); setPowerKw('134'); setVCruise('63'); setHCruise('2440')
    } else if (kind === 'ask21') {
      setAcClass('glider'); setPropType('unpowered'); setEngineType('piston')
      setMtowKg('600'); setOewKg('360'); setMaxPayloadKg('200'); setMaxEnergyKg('0')
      setSrefM2('17.95'); setAspectRatio('16.1'); setCd0('0.010'); setOswaldE('0.85')
      setClMax('1.45'); setVCruise('25'); setHCruise('1000'); setReleaseAltM('1000')
    } else if (kind === 'r44') {
      setAcClass('helicopter'); setPropType('fuel'); setEngineType('piston')
      setMtowKg('1134'); setOewKg('680'); setMaxPayloadKg('318'); setMaxEnergyKg('136')
      setPowerKw('183'); setVCruise('50'); setHCruise('1000')
      setRotorD('10.06'); setRotorSolidity('0.0322'); setRotorVtip('215'); setHeliFe('0.78')
    } else if (kind === 'hybrid') {
      setAcClass('hybrid'); setPropType('hybrid'); setEngineType('piston')
      setMtowKg('1600'); setOewKg('960'); setMaxPayloadKg('320'); setMaxEnergyKg('320')
      setSrefM2('15.5'); setAspectRatio('9.5'); setCd0('0.024'); setOswaldE('0.82')
      setClMax('1.55'); setTwSl('0.30'); setPowerKw('210'); setVCruise('72'); setHCruise('3000')
      setHybridHp('0.40'); setHybridBattKg('140')
    } else if (kind === 'f5e') {
      setAcClass('supersonic'); setPropType('fuel'); setEngineType('jet')
      setMtowKg('11214'); setOewKg('4349'); setMaxPayloadKg('3175'); setMaxEnergyKg('3000')
      setSrefM2('17.28'); setAspectRatio('3.82'); setCd0('0.020'); setOswaldE('0.78')
      setClMax('1.25'); setTwSl('0.284'); setPowerKw(''); setVCruise('440'); setHCruise('11000')
      setFinenessRatio('9.5'); setAbRatio('1.43'); setMMoInput('2.1')
    }
  }

  const handleRun = async () => {
    if (!projectId) return
    const num = (s: string, fallback?: number) => {
      if (!s.trim()) return fallback
      const n = Number(s)
      return Number.isFinite(n) ? n : fallback
    }
    const payload: Record<string, unknown> = {
      aircraft_class: acClass,
      propulsion_type: propType,
      engine_type: engineType,
      mtow_kg: num(mtowKg, 1157),
      oew_kg: num(oewKg, 757),
      max_payload_kg: num(maxPayloadKg, 256),
      max_fuel_or_battery_kg: num(maxEnergyKg, 144),
      sref_m2: num(srefM2, 16.2),
      aspect_ratio: num(aspectRatio, 7.32),
      cd0: num(cd0, 0.032),
      oswald_e: num(oswaldE, 0.8),
      cl_max: num(clMax, 1.5),
      thrust_weight_sl: num(twSl, 0.28),
      v_cruise_m_s: num(vCruise, 63),
      cruise_altitude_m: num(hCruise, 2440),
      include_cost: includeCost,
      production_qty: Math.max(1, Math.round(num(prodQty, 100) ?? 100)),
    }
    const pwr = num(powerKw)
    if (pwr && pwr > 0 && acClass !== 'supersonic' && acClass !== 'glider' && engineType !== 'jet') {
      payload.power_sl_kw = pwr
    }
    if (acClass === 'glider') {
      payload.release_altitude_m = num(releaseAltM, 1000)
    } else if (acClass === 'helicopter') {
      payload.rotor_diameter_m = num(rotorD, 10.06)
      payload.rotor_solidity = num(rotorSolidity, 0.0322)
      payload.rotor_tip_speed_m_s = num(rotorVtip, 215)
      payload.equiv_flat_plate_area_m2 = num(heliFe, 0.78)
    } else if (acClass === 'supersonic') {
      payload.fineness_ratio = num(finenessRatio, 9.5)
      payload.afterburner_thrust_ratio = num(abRatio, 1.43)
      payload.m_mo = num(mMoInput, 2.1)
      payload.tsfc_kg_n_hr = 0.102
    }
    if (acClass === 'hybrid' || propType === 'hybrid') {
      payload.hybrid_power_ratio = num(hybridHp, 0.4)
      payload.hybrid_battery_mass_kg = num(hybridBattKg, 140)
    }
    await runPerformance(projectId, payload)
  }

  return (
    <div className="deck-card perf-form-card">
      <div className="deck-card-head">
        <span>{t('perf.form.title')}</span>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <Button size="xs" variant="ghost" data-testid="perf-preset-c172" onClick={() => applyPreset('c172')}>C172S</Button>
          <Button size="xs" variant="ghost" data-testid="perf-preset-ask21" onClick={() => applyPreset('ask21')}>ASK 21</Button>
          <Button size="xs" variant="ghost" data-testid="perf-preset-r44" onClick={() => applyPreset('r44')}>R44</Button>
          <Button size="xs" variant="ghost" data-testid="perf-preset-hybrid" onClick={() => applyPreset('hybrid')}>Hybrid</Button>
          <Button size="xs" variant="ghost" data-testid="perf-preset-f5e" onClick={() => applyPreset('f5e')}>F-5E</Button>
          <label className="deck-checkbox">
            <input
              type="checkbox"
              data-testid="perf-include-cost"
              checked={includeCost}
              onChange={(e) => setIncludeCost(e.target.checked)}
            />
            <span>{t('perf.form.includeCost')}</span>
          </label>
          <Button
            size="xs"
            variant="primary"
            disabled={saving || !projectId}
            data-testid="perf-run-btn"
            onClick={() => void handleRun()}
          >
            {saving ? t('deck.tools.computing') : t('perf.form.compute')}
          </Button>
        </div>
      </div>

      <div className="deck-form-grid">
        <label className="deck-field">
          <span>{t('deck.common.class')}</span>
          <select className="deck-input" data-testid="perf-class" value={acClass} onChange={(e) => setAcClass(e.target.value as VehicleClass)}>
            <option value="ga">GA</option>
            <option value="uav">UAV</option>
            <option value="transport">Transport</option>
            <option value="evtol">eVTOL</option>
            <option value="glider">Glider (C4)</option>
            <option value="helicopter">Helicopter (C4)</option>
            <option value="supersonic">Supersonic (C4)</option>
            <option value="hybrid">Hybrid (C4)</option>
            <option value="airship">Airship (N/A)</option>
            <option value="custom">Custom (N/A)</option>
          </select>
        </label>
        <label className="deck-field">
          <span>{t('deck.common.propulsion')}</span>
          <select className="deck-input" data-testid="perf-propulsion" value={propType} onChange={(e) => setPropType(e.target.value as VehiclePropulsion)}>
            <option value="fuel">Fuel</option>
            <option value="electric">Electric</option>
            <option value="evtol">eVTOL</option>
            <option value="unpowered">Unpowered</option>
            <option value="hybrid">Hybrid</option>
          </select>
        </label>
        <label className="deck-field">
          <span>{t('deck.common.engine')}</span>
          <select className="deck-input" data-testid="perf-engine" value={engineType} onChange={(e) => setEngineType(e.target.value as 'piston' | 'turboprop' | 'jet')}>
            <option value="piston">Piston</option>
            <option value="turboprop">Turboprop</option>
            <option value="jet">Jet</option>
          </select>
        </label>
        <label className="deck-field"><span>MTOW (kg)</span><input className="deck-input" data-testid="perf-mtow" type="number" value={mtowKg} onChange={(e) => setMtowKg(e.target.value)} /></label>
        <label className="deck-field"><span>OEW (kg)</span><input className="deck-input" type="number" value={oewKg} onChange={(e) => setOewKg(e.target.value)} /></label>
        <label className="deck-field"><span>{t('perf.form.maxPayload')}</span><input className="deck-input" type="number" value={maxPayloadKg} onChange={(e) => setMaxPayloadKg(e.target.value)} /></label>
        <label className="deck-field"><span>{t('perf.form.maxFuelBatt')}</span><input className="deck-input" type="number" value={maxEnergyKg} onChange={(e) => setMaxEnergyKg(e.target.value)} /></label>
        {acClass !== 'helicopter' && (
          <>
            <label className="deck-field"><span>Sref (m²)</span><input className="deck-input" type="number" step="0.1" value={srefM2} onChange={(e) => setSrefM2(e.target.value)} /></label>
            <label className="deck-field"><span>AR</span><input className="deck-input" type="number" step="0.1" value={aspectRatio} onChange={(e) => setAspectRatio(e.target.value)} /></label>
            <label className="deck-field"><span>CD0</span><input className="deck-input" type="number" step="0.001" value={cd0} onChange={(e) => setCd0(e.target.value)} /></label>
            <label className="deck-field"><span>e</span><input className="deck-input" type="number" step="0.02" value={oswaldE} onChange={(e) => setOswaldE(e.target.value)} /></label>
            <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.05" value={clMax} onChange={(e) => setClMax(e.target.value)} /></label>
          </>
        )}
        {acClass !== 'glider' && acClass !== 'helicopter' && (
          <label className="deck-field"><span>T/W SL</span><input className="deck-input" type="number" step="0.02" value={twSl} onChange={(e) => setTwSl(e.target.value)} /></label>
        )}
        {acClass !== 'glider' && acClass !== 'supersonic' && (
          <label className="deck-field"><span>P_SL (kW)</span><input className="deck-input" type="number" value={powerKw} onChange={(e) => setPowerKw(e.target.value)} /></label>
        )}
        <label className="deck-field"><span>V_cruise (m/s)</span><input className="deck-input" type="number" value={vCruise} onChange={(e) => setVCruise(e.target.value)} /></label>
        <label className="deck-field"><span>h_cruise (m)</span><input className="deck-input" type="number" value={hCruise} onChange={(e) => setHCruise(e.target.value)} /></label>

        {acClass === 'glider' && (
          <label className="deck-field">
            <span>{t('perf.form.releaseAlt')}</span>
            <input className="deck-input" data-testid="perf-release-alt" type="number" value={releaseAltM} onChange={(e) => setReleaseAltM(e.target.value)} />
          </label>
        )}
        {acClass === 'helicopter' && (
          <>
            <label className="deck-field"><span>{t('perf.form.rotorD')}</span><input className="deck-input" data-testid="perf-rotor-d" type="number" step="0.1" value={rotorD} onChange={(e) => setRotorD(e.target.value)} /></label>
            <label className="deck-field"><span>{t('perf.form.solidity')}</span><input className="deck-input" data-testid="perf-rotor-solidity" type="number" step="0.002" value={rotorSolidity} onChange={(e) => setRotorSolidity(e.target.value)} /></label>
            <label className="deck-field"><span>V_tip (m/s)</span><input className="deck-input" data-testid="perf-rotor-vtip" type="number" value={rotorVtip} onChange={(e) => setRotorVtip(e.target.value)} /></label>
            <label className="deck-field"><span>f_e (m²)</span><input className="deck-input" data-testid="perf-heli-fe" type="number" step="0.05" value={heliFe} onChange={(e) => setHeliFe(e.target.value)} /></label>
          </>
        )}
        {(acClass === 'hybrid' || propType === 'hybrid') && (
          <>
            <label className="deck-field"><span>{t('perf.form.powerSplit')}</span><input className="deck-input" data-testid="perf-hybrid-hp" type="number" step="0.05" value={hybridHp} onChange={(e) => setHybridHp(e.target.value)} /></label>
            <label className="deck-field"><span>{t('perf.form.batteryMass')}</span><input className="deck-input" data-testid="perf-hybrid-batt" type="number" value={hybridBattKg} onChange={(e) => setHybridBattKg(e.target.value)} /></label>
          </>
        )}
        {acClass === 'supersonic' && (
          <>
            <label className="deck-field"><span>{t('perf.form.fineness')}</span><input className="deck-input" data-testid="perf-fineness" type="number" step="0.5" value={finenessRatio} onChange={(e) => setFinenessRatio(e.target.value)} /></label>
            <label className="deck-field"><span>{t('perf.form.abRatio')}</span><input className="deck-input" data-testid="perf-ab-ratio" type="number" step="0.05" value={abRatio} onChange={(e) => setAbRatio(e.target.value)} /></label>
            <label className="deck-field"><span>M_MO</span><input className="deck-input" data-testid="perf-mmo" type="number" step="0.1" value={mMoInput} onChange={(e) => setMMoInput(e.target.value)} /></label>
          </>
        )}
        {includeCost && (
          <label className="deck-field"><span>{t('perf.form.qty')}</span><input className="deck-input" type="number" value={prodQty} onChange={(e) => setProdQty(e.target.value)} /></label>
        )}
      </div>
      {error && <div className="deck-error">{error}</div>}
    </div>
  )
}
