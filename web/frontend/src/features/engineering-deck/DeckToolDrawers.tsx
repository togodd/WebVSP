/** Non-AI Action Drawers (Screen, Airfoil 2D, Class II Weights/V-n, Pareto Tradeoff, 2D Parameter Sweep) & 2D Airfoil Summary SVG. */
import { useEffect, useRef, useState } from 'react'
import type { LedgerAirfoilStudy } from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import {
  convertInputString,
  displayUnit,
  formatSiForInput,
  parseToSi,
  useUnitStore,
  type UnitSystem,
} from '../../domain/units/unitSystem'
import { useT } from '../../i18n'

export type DeckToolForm = 'none' | 'screen' | 'airfoil' | 'loads' | 'tradeoff' | 'sweep'

const SWEEP_PARAM_DEFAULTS: Record<string, { siUnit?: string; min: number; max: number }> = {
  aspect_ratio: { min: 6, max: 14 },
  wing_loading_pa: { siUnit: 'Pa', min: 200, max: 800 },
  cd0: { min: 0.015, max: 0.045 },
  oswald_e: { min: 0.65, max: 0.92 },
  speed_m_s: { siUnit: 'm/s', min: 25, max: 70 },
  altitude_m: { siUnit: 'm', min: 0, max: 4000 },
  battery_specific_energy_wh_kg: { min: 150, max: 400 },
  empty_weight_fraction: { min: 0.35, max: 0.65 },
}

function fmtSweepBound(param: string, siVal: number, sys: UnitSystem): string {
  const meta = SWEEP_PARAM_DEFAULTS[param]
  if (meta?.siUnit) return formatSiForInput(siVal, meta.siUnit, sys, 4)
  return Number(siVal.toPrecision(4)).toString()
}

export function DeckToolDrawers({
  toolForm,
  projectId,
  onClose,
}: {
  toolForm: DeckToolForm
  projectId: string | null
  onClose: () => void
}) {
  const t = useT()
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const runScreen = useLedgerStore((s) => s.runScreen)
  const runAirfoil = useLedgerStore((s) => s.runAirfoil)
  const runLoadsWeight = useLedgerStore((s) => s.runLoadsWeight)
  const runTradeoff = useLedgerStore((s) => s.runTradeoff)
  const runSweep = useLedgerStore((s) => s.runSweep)
  const unitSystem = useUnitStore((s) => s.system)

  const prevUnitRef = useRef<UnitSystem>(unitSystem)
  const [formError, setFormError] = useState<string | null>(null)

  const lenU = displayUnit('m', unitSystem)
  const spdU = displayUnit('m/s', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const areaU = displayUnit('m²', unitSystem)
  const presU = displayUnit('Pa', unitSystem)

  const parseStrictUnit = (raw: string, siUnit: string, fieldLabel: string): number | null => {
    const parsed = parseToSi(raw, siUnit, unitSystem)
    if (!parsed || !Number.isFinite(parsed.siValue)) {
      setFormError(t('deck.tools.err.invalidUnitVal', { field: fieldLabel, raw }))
      return null
    }
    return parsed.siValue
  }

  const parseStrictNum = (raw: string, fieldLabel: string): number | null => {
    const trimmed = raw.trim()
    const n = trimmed ? Number(trimmed) : NaN
    if (!Number.isFinite(n)) {
      setFormError(t('deck.tools.err.invalidNumber', { field: fieldLabel, raw }))
      return null
    }
    return n
  }

  const nativeCd0 = ledger?.buildup?.drag?.parasite
  const initialNativeCd0 =
    typeof nativeCd0 === 'number' && Number.isFinite(nativeCd0) && nativeCd0 > 0
      ? Number(nativeCd0.toPrecision(4)).toString()
      : null

  const [afName, setAfName] = useState('naca2412')
  const [afRe, setAfRe] = useState('1500000')
  const [afMach, setAfMach] = useState('0.18')
  const [afSweep, setAfSweep] = useState('0')

  const [scrAlt, setScrAlt] = useState(() => formatSiForInput(2000, 'm', unitSystem, 4))
  const [scrSpeed, setScrSpeed] = useState(() => formatSiForInput(55, 'm/s', unitSystem, 4))
  const [scrClimb, setScrClimb] = useState(() => formatSiForInput(3, 'm/s', unitSystem, 4))
  const [scrClMax, setScrClMax] = useState('1.5')
  const [scrTwAvail, setScrTwAvail] = useState('0.35')
  const [scrK, setScrK] = useState('0.055')
  const [scrCd0, setScrCd0] = useState(() => initialNativeCd0 ?? '0.028')
  const [scrWsMin, setScrWsMin] = useState(() => formatSiForInput(100, 'Pa', unitSystem, 4))
  const [scrWsMax, setScrWsMax] = useState(() => formatSiForInput(1500, 'Pa', unitSystem, 4))

  const [swProp, setSwProp] = useState<'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'>('electric')
  const [swXParam, setSwXParam] = useState('aspect_ratio')
  const [swYParam, setSwYParam] = useState('wing_loading_pa')
  const [swXMin, setSwXMin] = useState(() => fmtSweepBound('aspect_ratio', 6, unitSystem))
  const [swXMax, setSwXMax] = useState(() => fmtSweepBound('aspect_ratio', 14, unitSystem))
  const [swYMin, setSwYMin] = useState(() => fmtSweepBound('wing_loading_pa', 200, unitSystem))
  const [swYMax, setSwYMax] = useState(() => fmtSweepBound('wing_loading_pa', 800, unitSystem))
  const [swSteps, setSwSteps] = useState('6')
  const [swAlt, setSwAlt] = useState(() => formatSiForInput(1500, 'm', unitSystem, 4))
  const [swSpeed, setSwSpeed] = useState(() => formatSiForInput(42, 'm/s', unitSystem, 4))
  const [swPayload, setSwPayload] = useState(() => formatSiForInput(25, 'kg', unitSystem, 4))
  const [swCd0, setSwCd0] = useState(() => initialNativeCd0 ?? '0.024')

  const [lwClass, setLwClass] = useState<
    'ga' | 'uav' | 'transport' | 'evtol' | 'glider' | 'helicopter' | 'supersonic' | 'hybrid'
  >('ga')
  const [lwCat, setLwCat] = useState<'normal' | 'utility' | 'aerobatic' | 'transport' | 'uav'>('normal')
  const [lwMtow, setLwMtow] = useState(() => formatSiForInput(1150, 'kg', unitSystem, 4))
  const [lwSref, setLwSref] = useState(() => formatSiForInput(16.2, 'm²', unitSystem, 4))
  const [lwAr, setLwAr] = useState('7.4')
  const [lwFuseL, setLwFuseL] = useState(() => formatSiForInput(8.3, 'm', unitSystem, 4))
  const [lwFuseD, setLwFuseD] = useState(() => formatSiForInput(1.2, 'm', unitSystem, 4))
  const [lwVc, setLwVc] = useState(() => formatSiForInput(63, 'm/s', unitSystem, 4))

  const [trProp, setTrProp] = useState<'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'>('electric')
  const [trEngine, setTrEngine] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [trAlt, setTrAlt] = useState(() => formatSiForInput(1000, 'm', unitSystem, 4))
  const [trSpeed, setTrSpeed] = useState(() => formatSiForInput(25, 'm/s', unitSystem, 4))
  const [trDur, setTrDur] = useState('3600')
  const [trPayload, setTrPayload] = useState(() => formatSiForInput(10, 'kg', unitSystem, 4))
  const [trCd0, setTrCd0] = useState(() => initialNativeCd0 ?? '0.028')
  const [trBattWhKg, setTrBattWhKg] = useState('220')

  const formErrorKey = `${toolForm}:${projectId ?? ''}`
  const [prevFormErrorKey, setPrevFormErrorKey] = useState(formErrorKey)
  if (formErrorKey !== prevFormErrorKey) {
    setPrevFormErrorKey(formErrorKey)
    setFormError(null)
  }

  // Sync native parasite CD0 when buildup arrives and user hasn't customized CD0 away from factory default
  const [prevNativeCd0, setPrevNativeCd0] = useState(nativeCd0)
  if (!Object.is(nativeCd0, prevNativeCd0)) {
    setPrevNativeCd0(nativeCd0)
    if (initialNativeCd0) {
      setScrCd0((v) => (v === '0.028' || !v.trim() ? initialNativeCd0 : v))
      setSwCd0((v) => (v === '0.024' || !v.trim() ? initialNativeCd0 : v))
      setTrCd0((v) => (v === '0.028' || !v.trim() ? initialNativeCd0 : v))
    }
  }

  // Convert bare numeric strings in place whenever SI <-> Imperial toggles
  useEffect(() => {
    const prev = prevUnitRef.current
    if (prev === unitSystem) return
    prevUnitRef.current = unitSystem
    setScrAlt((v) => convertInputString(v, 'm', prev, unitSystem, 4))
    setScrSpeed((v) => convertInputString(v, 'm/s', prev, unitSystem, 4))
    setScrClimb((v) => convertInputString(v, 'm/s', prev, unitSystem, 4))
    setScrWsMin((v) => convertInputString(v, 'Pa', prev, unitSystem, 4))
    setScrWsMax((v) => convertInputString(v, 'Pa', prev, unitSystem, 4))
    const xU = SWEEP_PARAM_DEFAULTS[swXParam]?.siUnit
    const yU = SWEEP_PARAM_DEFAULTS[swYParam]?.siUnit
    if (xU) {
      setSwXMin((v) => convertInputString(v, xU, prev, unitSystem, 4))
      setSwXMax((v) => convertInputString(v, xU, prev, unitSystem, 4))
    }
    if (yU) {
      setSwYMin((v) => convertInputString(v, yU, prev, unitSystem, 4))
      setSwYMax((v) => convertInputString(v, yU, prev, unitSystem, 4))
    }
    setSwAlt((v) => convertInputString(v, 'm', prev, unitSystem, 4))
    setSwSpeed((v) => convertInputString(v, 'm/s', prev, unitSystem, 4))
    setSwPayload((v) => convertInputString(v, 'kg', prev, unitSystem, 4))
    setLwMtow((v) => convertInputString(v, 'kg', prev, unitSystem, 4))
    setLwSref((v) => convertInputString(v, 'm²', prev, unitSystem, 4))
    setLwFuseL((v) => convertInputString(v, 'm', prev, unitSystem, 4))
    setLwFuseD((v) => convertInputString(v, 'm', prev, unitSystem, 4))
    setLwVc((v) => convertInputString(v, 'm/s', prev, unitSystem, 4))
    setTrAlt((v) => convertInputString(v, 'm', prev, unitSystem, 4))
    setTrSpeed((v) => convertInputString(v, 'm/s', prev, unitSystem, 4))
    setTrPayload((v) => convertInputString(v, 'kg', prev, unitSystem, 4))
  }, [unitSystem, swXParam, swYParam])

  const handleSelectSweepX = (nextParam: string) => {
    setSwXParam(nextParam)
    const def = SWEEP_PARAM_DEFAULTS[nextParam]
    if (def) {
      setSwXMin(fmtSweepBound(nextParam, def.min, unitSystem))
      setSwXMax(fmtSweepBound(nextParam, def.max, unitSystem))
    }
  }

  const handleSelectSweepY = (nextParam: string) => {
    setSwYParam(nextParam)
    const def = SWEEP_PARAM_DEFAULTS[nextParam]
    if (def) {
      setSwYMin(fmtSweepBound(nextParam, def.min, unitSystem))
      setSwYMax(fmtSweepBound(nextParam, def.max, unitSystem))
    }
  }

  const handleRunScreen = async () => {
    if (!projectId) return
    setFormError(null)
    const altSi = parseStrictUnit(scrAlt, 'm', 'h_cruise')
    const spdSi = parseStrictUnit(scrSpeed, 'm/s', 'V_cruise')
    const climbSi = parseStrictUnit(scrClimb, 'm/s', 'ROC')
    const wsLo = parseStrictUnit(scrWsMin, 'Pa', 'W/S min')
    const wsHi = parseStrictUnit(scrWsMax, 'Pa', 'W/S max')
    const clMaxVal = parseStrictNum(scrClMax, 'CLmax')
    const twAvailVal = parseStrictNum(scrTwAvail, 'T/W avail')
    const kVal = parseStrictNum(scrK, 'K')
    const cd0Val = parseStrictNum(scrCd0, 'CD0')
    if (
      altSi === null || spdSi === null || climbSi === null || wsLo === null || wsHi === null ||
      clMaxVal === null || twAvailVal === null || kVal === null || cd0Val === null
    ) {
      return
    }
    if (wsLo <= 0 || wsHi <= wsLo) {
      setFormError(t('deck.tools.err.wsRange'))
      return
    }
    if (cd0Val <= 0) {
      setFormError(t('deck.tools.err.cd0Positive'))
      return
    }
    const wsGrid = Array.from({ length: 8 }, (_, i) => Math.round(wsLo + ((wsHi - wsLo) * i) / 7))
    const res = await runScreen(projectId, {
      conditions: [
        { name: 'Cruise', altitude_m: Math.max(0, altSi), speed_m_s: Math.max(5, spdSi), climb_m_s: 0 },
        { name: 'Climb', altitude_m: Math.max(0, altSi * 0.5), speed_m_s: Math.max(15, spdSi * 0.75), climb_m_s: Math.max(0, climbSi) },
      ],
      wing_loadings_pa: wsGrid,
      cl_max: Math.max(0.3, clMaxVal),
      induced_factor: Math.max(0.005, kVal),
      thrust_weight_available: Math.max(0.02, twAvailVal),
      assumption_source: 'Engineer Direct Screening',
      options: { cd0: cd0Val },
    })
    if (res) onClose()
  }

  const handleRunSweep = async () => {
    if (!projectId) return
    setFormError(null)
    if (swXParam === swYParam) {
      setFormError(t('deck.tools.err.sameSweepAxes'))
      return
    }
    const parseAxis = (param: string, raw: string, label: string): number | null => {
      const meta = SWEEP_PARAM_DEFAULTS[param]
      return meta?.siUnit ? parseStrictUnit(raw, meta.siUnit, label) : parseStrictNum(raw, label)
    }
    const xLo = parseAxis(swXParam, swXMin, 'X min')
    const xHi = parseAxis(swXParam, swXMax, 'X max')
    const yLo = parseAxis(swYParam, swYMin, 'Y min')
    const yHi = parseAxis(swYParam, swYMax, 'Y max')
    const stepsRaw = parseStrictNum(swSteps, 'Grid Steps')
    const altSi = parseStrictUnit(swAlt, 'm', 'h')
    const spdSi = parseStrictUnit(swSpeed, 'm/s', 'V')
    const paySi = parseStrictUnit(swPayload, 'kg', 'Payload')
    const cd0Val = parseStrictNum(swCd0, 'CD0')
    if (
      xLo === null || xHi === null || yLo === null || yHi === null ||
      stepsRaw === null || altSi === null || spdSi === null || paySi === null || cd0Val === null
    ) {
      return
    }
    if (xHi <= xLo || yHi <= yLo) {
      setFormError(t('deck.tools.err.sweepBounds'))
      return
    }
    const steps = Math.max(3, Math.min(11, Math.round(stepsRaw)))
    const res = await runSweep(projectId, {
      propulsion_type: swProp,
      x_param: swXParam,
      y_param: swYParam,
      x_min: xLo,
      x_max: xHi,
      x_steps: steps,
      y_min: yLo,
      y_max: yHi,
      y_steps: steps,
      altitude_m: altSi,
      speed_m_s: spdSi,
      payload_mass_kg: paySi,
      cd0: cd0Val,
    })
    if (res) onClose()
  }

  const handleRunAirfoil = async () => {
    if (!projectId) return
    setFormError(null)
    const reVal = parseStrictNum(afRe, 'Reynolds')
    const mVal = parseStrictNum(afMach, 'Mach')
    const swpVal = parseStrictNum(afSweep, 'Sweep')
    if (reVal === null || mVal === null || swpVal === null) return
    const res = await runAirfoil(projectId, {
      name: afName.trim() || 'naca2412',
      reynolds: Math.max(1e4, reVal),
      mach: Math.min(0.85, Math.max(0, mVal)),
      sweep_c4_deg: swpVal,
    })
    if (res) onClose()
  }

  const handleRunLoads = async () => {
    if (!projectId) return
    setFormError(null)
    const mtowSi = parseStrictUnit(lwMtow, 'kg', 'MTOW')
    const srefSi = parseStrictUnit(lwSref, 'm²', 'Sref')
    const arVal = parseStrictNum(lwAr, 'AR')
    const flSi = parseStrictUnit(lwFuseL, 'm', 'L_fuse')
    const fdSi = parseStrictUnit(lwFuseD, 'm', 'D_fuse')
    const vcSi = parseStrictUnit(lwVc, 'm/s', 'V_cruise')
    if (mtowSi === null || srefSi === null || arVal === null || flSi === null || fdSi === null || vcSi === null) {
      return
    }
    const existingOverrides = ledger?.loads_weight?.class2_weights?.component_overrides_kg
    const hasOverrides = existingOverrides && Object.keys(existingOverrides).length > 0
    const res = await runLoadsWeight(projectId, {
      aircraft_class: lwClass,
      category: lwCat,
      mtow_kg: Math.max(1, mtowSi),
      sref_m2: Math.max(0.1, srefSi),
      aspect_ratio: Math.max(2, arVal),
      fuselage_length_m: Math.max(0.5, flSi),
      fuselage_diameter_m: Math.max(0.1, fdSi),
      v_cruise_m_s: Math.max(10, vcSi),
      run_class2: true,
      ...(hasOverrides ? { component_overrides_kg: existingOverrides } : {}),
    })
    if (res) onClose()
  }

  const handleRunTradeoff = async () => {
    if (!projectId) return
    setFormError(null)
    const altSi = parseStrictUnit(trAlt, 'm', 'h')
    const spdSi = parseStrictUnit(trSpeed, 'm/s', 'V')
    const durVal = parseStrictNum(trDur, 'Duration')
    const paySi = parseStrictUnit(trPayload, 'kg', 'Payload')
    const cd0Val = parseStrictNum(trCd0, 'CD0')
    if (altSi === null || spdSi === null || durVal === null || paySi === null || cd0Val === null) {
      return
    }
    const study: Record<string, unknown> = {
      propulsion_type: trProp,
      altitude_m: Math.max(0, altSi),
      speed_m_s: Math.max(10, spdSi),
      duration_s: Math.max(60, durVal),
      payload_mass_kg: Math.max(0.5, paySi),
      cd0: cd0Val,
      assumption_source: 'Engineer Direct Tradeoff Study',
    }
    if (trProp === 'fuel' || trProp === 'hybrid') study.engine_type = trEngine
    if (trProp === 'electric' || trProp === 'evtol' || trProp === 'hybrid') {
      const battVal = parseStrictNum(trBattWhKg, 'Battery (Wh/kg)')
      if (battVal === null) return
      study.battery_specific_energy_wh_kg = Math.max(50, battVal)
    }
    const res = await runTradeoff(projectId, { study })
    if (res) onClose()
  }

  const errBanner = formError ? (
    <div className="deck-error" data-testid="deck-tool-error" style={{ marginBottom: 6 }}>
      {formError}
    </div>
  ) : null

  if (toolForm === 'screen') {
    return (
      <div className="deck-drawer" data-testid="screen-form-drawer">
        {errBanner}
        <div className="deck-form-grid">
          <label className="deck-field"><span>h_cruise ({lenU})</span><input className="deck-input" data-testid="screen-alt-input" type="text" inputMode="decimal" placeholder={`${formatSiForInput(2000, 'm', unitSystem, 4)} ${lenU} / 6000 ft`} value={scrAlt} onChange={(e) => setScrAlt(e.target.value)} /></label>
          <label className="deck-field"><span>V_cruise ({spdU})</span><input className="deck-input" data-testid="screen-speed-input" type="text" inputMode="decimal" placeholder={`${formatSiForInput(55, 'm/s', unitSystem, 4)} ${spdU} / 110 kt`} value={scrSpeed} onChange={(e) => setScrSpeed(e.target.value)} /></label>
          <label className="deck-field"><span>ROC ({spdU})</span><input className="deck-input" type="text" inputMode="decimal" value={scrClimb} onChange={(e) => setScrClimb(e.target.value)} /></label>
          <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.1" value={scrClMax} onChange={(e) => setScrClMax(e.target.value)} /></label>
          <label className="deck-field"><span>T/W avail</span><input className="deck-input" type="number" step="0.05" value={scrTwAvail} onChange={(e) => setScrTwAvail(e.target.value)} /></label>
          <label className="deck-field"><span>K (1/πARe)</span><input className="deck-input" type="number" step="0.005" value={scrK} onChange={(e) => setScrK(e.target.value)} /></label>
          <label className="deck-field"><span>CD0</span><input className="deck-input" data-testid="screen-cd0-input" type="number" step="0.002" value={scrCd0} onChange={(e) => setScrCd0(e.target.value)} /></label>
          <label className="deck-field"><span>W/S min ({presU})</span><input className="deck-input" type="text" inputMode="decimal" value={scrWsMin} onChange={(e) => setScrWsMin(e.target.value)} /></label>
          <label className="deck-field"><span>W/S max ({presU})</span><input className="deck-input" type="text" inputMode="decimal" value={scrWsMax} onChange={(e) => setScrWsMax(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="screen-run-btn" onClick={() => void handleRunScreen()}>
            {saving ? t('deck.tools.running') : t('deck.tools.runScreening')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'airfoil') {
    return (
      <div className="deck-drawer" data-testid="airfoil-form-drawer">
        {errBanner}
        <div className="deck-form-grid">
          <label className="deck-field"><span>{t('deck.tools.airfoilName')}</span><input className="deck-input" data-testid="airfoil-name-input" value={afName} onChange={(e) => setAfName(e.target.value)} /></label>
          <label className="deck-field"><span>Reynolds</span><input className="deck-input" type="number" value={afRe} onChange={(e) => setAfRe(e.target.value)} /></label>
          <label className="deck-field"><span>Mach</span><input className="deck-input" type="number" step="0.02" value={afMach} onChange={(e) => setAfMach(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.tools.sweepC4')}</span><input className="deck-input" type="number" value={afSweep} onChange={(e) => setAfSweep(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="airfoil-run-btn" onClick={() => void handleRunAirfoil()}>
            {saving ? t('deck.tools.evaluating') : t('deck.tools.runAirfoil')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'loads') {
    return (
      <div className="deck-drawer" data-testid="loads-form-drawer">
        {errBanner}
        <div className="deck-form-grid">
          <label className="deck-field">
            <span>{t('deck.common.class')}</span>
            <select
              className="deck-input"
              value={lwClass}
              onChange={(e) => setLwClass(e.target.value as 'ga' | 'uav' | 'transport' | 'evtol' | 'glider' | 'helicopter' | 'supersonic' | 'hybrid')}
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
            <span>{t('deck.tools.category')}</span>
            <select className="deck-input" value={lwCat} onChange={(e) => setLwCat(e.target.value as 'normal' | 'utility' | 'aerobatic' | 'transport' | 'uav')}>
              <option value="normal">Normal</option><option value="utility">Utility</option><option value="aerobatic">Aerobatic</option><option value="transport">Transport</option><option value="uav">UAV</option>
            </select>
          </label>
          <label className="deck-field"><span>MTOW ({massU})</span><input className="deck-input" type="text" inputMode="decimal" value={lwMtow} onChange={(e) => setLwMtow(e.target.value)} /></label>
          <label className="deck-field"><span>Sref ({areaU})</span><input className="deck-input" type="text" inputMode="decimal" value={lwSref} onChange={(e) => setLwSref(e.target.value)} /></label>
          <label className="deck-field"><span>AR</span><input className="deck-input" type="number" step="0.1" value={lwAr} onChange={(e) => setLwAr(e.target.value)} /></label>
          <label className="deck-field"><span>L_fuse ({lenU})</span><input className="deck-input" type="text" inputMode="decimal" value={lwFuseL} onChange={(e) => setLwFuseL(e.target.value)} /></label>
          <label className="deck-field"><span>D_fuse ({lenU})</span><input className="deck-input" type="text" inputMode="decimal" value={lwFuseD} onChange={(e) => setLwFuseD(e.target.value)} /></label>
          <label className="deck-field"><span>V_cruise ({spdU})</span><input className="deck-input" type="text" inputMode="decimal" value={lwVc} onChange={(e) => setLwVc(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="loads-run-btn" onClick={() => void handleRunLoads()}>
            {saving ? t('deck.tools.computing') : t('deck.tools.runLoads')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'tradeoff') {
    return (
      <div className="deck-drawer" data-testid="tradeoff-form-drawer">
        {errBanner}
        <div className="deck-form-grid">
          <label className="deck-field">
            <span>{t('deck.common.propulsion')}</span>
            <select
              className="deck-input"
              value={trProp}
              onChange={(e) => setTrProp(e.target.value as 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered')}
            >
              <option value="electric">Electric</option>
              <option value="fuel">Fuel</option>
              <option value="evtol">eVTOL</option>
              <option value="hybrid">Hybrid</option>
              <option value="unpowered">Unpowered (Glider)</option>
            </select>
          </label>
          {(trProp === 'fuel' || trProp === 'hybrid') && (
            <label className="deck-field">
              <span>{t('deck.common.engine')}</span>
              <select className="deck-input" value={trEngine} onChange={(e) => setTrEngine(e.target.value as 'piston' | 'turboprop' | 'jet')}>
                <option value="piston">Piston</option>
                <option value="turboprop">Turboprop</option>
                <option value="jet">Jet</option>
              </select>
            </label>
          )}
          {(trProp === 'electric' || trProp === 'evtol' || trProp === 'hybrid') && (
            <label className="deck-field"><span>{t('deck.tools.batteryWhKg')}</span><input className="deck-input" type="number" value={trBattWhKg} onChange={(e) => setTrBattWhKg(e.target.value)} /></label>
          )}
          <label className="deck-field"><span>h ({lenU})</span><input className="deck-input" type="text" inputMode="decimal" value={trAlt} onChange={(e) => setTrAlt(e.target.value)} /></label>
          <label className="deck-field"><span>V ({spdU})</span><input className="deck-input" type="text" inputMode="decimal" value={trSpeed} onChange={(e) => setTrSpeed(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.tools.durationS')}</span><input className="deck-input" type="number" value={trDur} onChange={(e) => setTrDur(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.tools.payload', { unit: massU })}</span><input className="deck-input" type="text" inputMode="decimal" value={trPayload} onChange={(e) => setTrPayload(e.target.value)} /></label>
          <label className="deck-field"><span>CD0</span><input className="deck-input" type="number" step="0.002" value={trCd0} onChange={(e) => setTrCd0(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="tradeoff-run-btn" onClick={() => void handleRunTradeoff()}>
            {saving ? t('deck.tools.solving') : t('deck.tools.runTradeoff')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'sweep') {
    const paramOpts = [
      ['aspect_ratio', t('deck.tools.sweep.aspectRatio')],
      ['wing_loading_pa', t('deck.tools.sweep.wingLoading', { unit: presU })],
      ['cd0', 'CD0'],
      ['oswald_e', 'Oswald e'],
      ['speed_m_s', t('deck.tools.sweep.cruiseSpeed', { unit: spdU })],
      ['altitude_m', t('deck.tools.sweep.altitude', { unit: lenU })],
      ['battery_specific_energy_wh_kg', t('deck.tools.batteryWhKg')],
      ['empty_weight_fraction', t('deck.tools.sweep.emptyWtFrac')],
    ]
    return (
      <div className="deck-drawer" data-testid="sweep-form-drawer">
        {errBanner}
        <div className="deck-form-grid">
          <label className="deck-field">
            <span>{t('deck.common.propulsion')}</span>
            <select className="deck-input" value={swProp} onChange={(e) => setSwProp(e.target.value as 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered')}>
              <option value="electric">Electric</option>
              <option value="fuel">Fuel</option>
              <option value="evtol">eVTOL</option>
              <option value="hybrid">Hybrid</option>
              <option value="unpowered">Unpowered</option>
            </select>
          </label>
          <label className="deck-field">
            <span>{t('deck.tools.sweep.axisX')}</span>
            <select className="deck-input" data-testid="sweep-x-select" value={swXParam} onChange={(e) => handleSelectSweepX(e.target.value)}>
              {paramOpts.map(([k, lbl]) => <option key={k} value={k} disabled={k === swYParam}>{lbl}</option>)}
            </select>
          </label>
          <label className="deck-field"><span>X min</span><input className="deck-input" type="text" inputMode="decimal" value={swXMin} onChange={(e) => setSwXMin(e.target.value)} /></label>
          <label className="deck-field"><span>X max</span><input className="deck-input" type="text" inputMode="decimal" value={swXMax} onChange={(e) => setSwXMax(e.target.value)} /></label>
          <label className="deck-field">
            <span>{t('deck.tools.sweep.axisY')}</span>
            <select className="deck-input" data-testid="sweep-y-select" value={swYParam} onChange={(e) => handleSelectSweepY(e.target.value)}>
              {paramOpts.map(([k, lbl]) => <option key={k} value={k} disabled={k === swXParam}>{lbl}</option>)}
            </select>
          </label>
          <label className="deck-field"><span>Y min</span><input className="deck-input" type="text" inputMode="decimal" value={swYMin} onChange={(e) => setSwYMin(e.target.value)} /></label>
          <label className="deck-field"><span>Y max</span><input className="deck-input" type="text" inputMode="decimal" value={swYMax} onChange={(e) => setSwYMax(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.tools.sweep.gridSteps')}</span><input className="deck-input" type="number" min={3} max={11} value={swSteps} onChange={(e) => setSwSteps(e.target.value)} /></label>
          <label className="deck-field"><span>h ({lenU})</span><input className="deck-input" type="text" inputMode="decimal" value={swAlt} onChange={(e) => setSwAlt(e.target.value)} /></label>
          <label className="deck-field"><span>V ({spdU})</span><input className="deck-input" type="text" inputMode="decimal" value={swSpeed} onChange={(e) => setSwSpeed(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.tools.payload', { unit: massU })}</span><input className="deck-input" type="text" inputMode="decimal" value={swPayload} onChange={(e) => setSwPayload(e.target.value)} /></label>
          <label className="deck-field"><span>CD0</span><input className="deck-input" type="number" step="0.002" value={swCd0} onChange={(e) => setSwCd0(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="sweep-run-btn" onClick={() => void handleRunSweep()}>
            {saving ? t('deck.tools.sweep.sweeping') : t('deck.tools.sweep.runSweep')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  return null
}

export function AirfoilSummaryView({ study }: { study: LedgerAirfoilStudy }) {
  const t = useT()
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
    <div className="wb-led-chart">
      <div className="wb-led-chart-title">
        <span>{study.airfoil.toUpperCase()} · Re={(study.condition.reynolds / 1e6).toFixed(2)}M · M={study.condition.mach.toFixed(2)}</span>
        <small>
          CLmax={study.summary.cl_max.toFixed(2)} (3D≈{study.summary.cl_max_3d_est.toFixed(2)}) · CDmin={study.summary.cd_min.toFixed(4)} · L/Dmax={study.summary.ld_max_2d.toFixed(1)}
        </small>
      </div>
      {pts.length > 0 && (
        <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="2D airfoil CL vs alpha">
          <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          <path d={d} fill="none" stroke="#38bdf8" strokeWidth="1.8" />
          <text x={pad.l} y={h - 5} fontSize="8" fill="currentColor" fillOpacity="0.7">{xMin.toFixed(0)}°</text>
          <text x={pad.l + pw / 2} y={h - 5} textAnchor="middle" fontSize="8" fill="currentColor" fillOpacity="0.7">{t('chart.airfoil.alphaToCl')}</text>
          <text x={pad.l + pw} y={h - 5} textAnchor="end" fontSize="8" fill="currentColor" fillOpacity="0.7">{xMax.toFixed(0)}°</text>
          <text x={4} y={pad.t + 8} fontSize="8" fill="currentColor" fillOpacity="0.7">{yMax.toFixed(1)}</text>
          <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.7">{yMin.toFixed(1)}</text>
        </svg>
      )}
    </div>
  )
}
