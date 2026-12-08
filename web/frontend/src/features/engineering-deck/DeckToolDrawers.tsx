/** Non-AI Action Drawers (Screen, Airfoil 2D, Class II Weights/V-n, Pareto Tradeoff) & 2D Airfoil Summary SVG. */
import { useState } from 'react'
import type { LedgerAirfoilStudy } from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { displayUnit, parseToSi, useUnitStore } from '../../domain/units/unitSystem'

export type DeckToolForm = 'none' | 'screen' | 'airfoil' | 'loads' | 'tradeoff'

function finiteNum(raw: string, fallback: number): number {
  if (!raw.trim()) return fallback
  const n = Number(raw)
  return Number.isFinite(n) ? n : fallback
}

export function DeckToolDrawers({
  toolForm,
  projectId,
  l,
  onClose,
}: {
  toolForm: DeckToolForm
  projectId: string | null
  l: (cn: string, en: string) => string
  onClose: () => void
}) {
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const runScreen = useLedgerStore((s) => s.runScreen)
  const runAirfoil = useLedgerStore((s) => s.runAirfoil)
  const runLoadsWeight = useLedgerStore((s) => s.runLoadsWeight)
  const runTradeoff = useLedgerStore((s) => s.runTradeoff)
  const unitSystem = useUnitStore((s) => s.system)

  const lenU = displayUnit('m', unitSystem)
  const spdU = displayUnit('m/s', unitSystem)
  const massU = displayUnit('kg', unitSystem)
  const areaU = displayUnit('m^2', unitSystem)
  const presU = displayUnit('Pa', unitSystem)
  const toSiNum = (raw: string, siUnit: string, fallback: number): number => {
    if (!raw.trim()) return fallback
    return parseToSi(raw, siUnit, unitSystem)?.siValue ?? fallback
  }

  const [afName, setAfName] = useState('naca2412')
  const [afRe, setAfRe] = useState('1500000')
  const [afMach, setAfMach] = useState('0.18')
  const [afSweep, setAfSweep] = useState('0')

  const [scrAlt, setScrAlt] = useState('2000')
  const [scrSpeed, setScrSpeed] = useState('55')
  const [scrClimb, setScrClimb] = useState('3')
  const [scrClMax, setScrClMax] = useState('1.5')
  const [scrTwAvail, setScrTwAvail] = useState('0.35')
  const [scrK, setScrK] = useState('0.055')
  const [scrWsMin, setScrWsMin] = useState('100')
  const [scrWsMax, setScrWsMax] = useState('1500')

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

  const [trProp, setTrProp] = useState<'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'>('electric')
  const [trEngine, setTrEngine] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [trAlt, setTrAlt] = useState('1000')
  const [trSpeed, setTrSpeed] = useState('25')
  const [trDur, setTrDur] = useState('3600')
  const [trPayload, setTrPayload] = useState('10')
  const [trCd0, setTrCd0] = useState('0.028')
  const [trBattWhKg, setTrBattWhKg] = useState('220')

  const handleRunScreen = async () => {
    if (!projectId) return
    const altSi = Math.max(0, toSiNum(scrAlt, 'm', 2000))
    const spdSi = Math.max(5, toSiNum(scrSpeed, 'm/s', 55))
    const climbSi = Math.max(0, toSiNum(scrClimb, 'm/s', 3))
    const wsLo = Math.max(20, toSiNum(scrWsMin, 'Pa', 100))
    const wsHi = Math.max(wsLo + 50, toSiNum(scrWsMax, 'Pa', 1500))
    const wsGrid = Array.from({ length: 8 }, (_, i) => Math.round(wsLo + ((wsHi - wsLo) * i) / 7))
    const res = await runScreen(projectId, {
      conditions: [
        { name: 'Cruise', altitude_m: altSi, speed_m_s: spdSi, climb_m_s: 0 },
        { name: 'Climb', altitude_m: Math.max(0, altSi * 0.5), speed_m_s: Math.max(15, spdSi * 0.75), climb_m_s: climbSi },
      ],
      wing_loadings_pa: wsGrid,
      cl_max: Math.max(0.3, finiteNum(scrClMax, 1.5)),
      induced_factor: Math.max(0.005, finiteNum(scrK, 0.055)),
      thrust_weight_available: Math.max(0.02, finiteNum(scrTwAvail, 0.35)),
      assumption_source: 'Engineer Direct Screening',
    })
    if (res) onClose()
  }

  const handleRunAirfoil = async () => {
    if (!projectId) return
    const res = await runAirfoil(projectId, {
      name: afName.trim() || 'naca2412',
      reynolds: Math.max(1e4, finiteNum(afRe, 1.5e6)),
      mach: Math.min(0.85, Math.max(0, finiteNum(afMach, 0.18))),
      sweep_c4_deg: finiteNum(afSweep, 0),
    })
    if (res) onClose()
  }

  const handleRunLoads = async () => {
    if (!projectId) return
    const res = await runLoadsWeight(projectId, {
      aircraft_class: lwClass,
      category: lwCat,
      mtow_kg: Math.max(1, toSiNum(lwMtow, 'kg', 1150)),
      sref_m2: Math.max(0.1, toSiNum(lwSref, 'm^2', 16.2)),
      aspect_ratio: Math.max(2, finiteNum(lwAr, 7.4)),
      fuselage_length_m: Math.max(0.5, toSiNum(lwFuseL, 'm', 8.3)),
      fuselage_diameter_m: Math.max(0.1, toSiNum(lwFuseD, 'm', 1.2)),
      v_cruise_m_s: Math.max(10, toSiNum(lwVc, 'm/s', 63)),
      run_class2: true,
    })
    if (res) onClose()
  }

  const handleRunTradeoff = async () => {
    if (!projectId) return
    const nativeCd0 = ledger?.buildup?.drag?.parasite
    const parsedCd0 = Number(trCd0)
    const effectiveCd0 =
      trCd0.trim() !== '' && Number.isFinite(parsedCd0) && parsedCd0 > 0
        ? parsedCd0
        : typeof nativeCd0 === 'number' && nativeCd0 > 0
          ? nativeCd0
          : 0.028
    const study: Record<string, unknown> = {
      propulsion_type: trProp,
      altitude_m: Math.max(0, toSiNum(trAlt, 'm', 1000)),
      speed_m_s: Math.max(10, toSiNum(trSpeed, 'm/s', 25)),
      duration_s: Math.max(60, finiteNum(trDur, 3600)),
      payload_mass_kg: Math.max(0.5, toSiNum(trPayload, 'kg', 10)),
      cd0: effectiveCd0,
      assumption_source: 'Engineer Direct Tradeoff Study',
    }
    if (trProp === 'fuel' || trProp === 'hybrid') study.engine_type = trEngine
    if (trProp === 'electric' || trProp === 'evtol' || trProp === 'hybrid') {
      study.battery_specific_energy_wh_kg = Math.max(50, finiteNum(trBattWhKg, 220))
    }
    const res = await runTradeoff(projectId, { study })
    if (res) onClose()
  }

  if (toolForm === 'screen') {
    return (
      <div className="deck-drawer" data-testid="screen-form-drawer">
        <div className="deck-form-grid">
          <label className="deck-field"><span>h_cruise ({lenU})</span><input className="deck-input" type="number" value={scrAlt} onChange={(e) => setScrAlt(e.target.value)} /></label>
          <label className="deck-field"><span>V_cruise ({spdU})</span><input className="deck-input" type="number" value={scrSpeed} onChange={(e) => setScrSpeed(e.target.value)} /></label>
          <label className="deck-field"><span>ROC ({spdU})</span><input className="deck-input" type="number" value={scrClimb} onChange={(e) => setScrClimb(e.target.value)} /></label>
          <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.1" value={scrClMax} onChange={(e) => setScrClMax(e.target.value)} /></label>
          <label className="deck-field"><span>T/W avail</span><input className="deck-input" type="number" step="0.05" value={scrTwAvail} onChange={(e) => setScrTwAvail(e.target.value)} /></label>
          <label className="deck-field"><span>K (1/πARe)</span><input className="deck-input" type="number" step="0.005" value={scrK} onChange={(e) => setScrK(e.target.value)} /></label>
          <label className="deck-field"><span>W/S min ({presU})</span><input className="deck-input" type="number" value={scrWsMin} onChange={(e) => setScrWsMin(e.target.value)} /></label>
          <label className="deck-field"><span>W/S max ({presU})</span><input className="deck-input" type="number" value={scrWsMax} onChange={(e) => setScrWsMax(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="screen-run-btn" onClick={() => void handleRunScreen()}>
            {saving ? l('计算中…', 'Running…') : l('运行约束筛查', 'Run Screening')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{l('取消', 'Cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'airfoil') {
    return (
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
          <Button size="xs" variant="ghost" onClick={onClose}>{l('取消', 'Cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'loads') {
    return (
      <div className="deck-drawer" data-testid="loads-form-drawer">
        <div className="deck-form-grid">
          <label className="deck-field">
            <span>{l('构型', 'Class')}</span>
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
            <span>{l('适航类别', 'Category')}</span>
            <select className="deck-input" value={lwCat} onChange={(e) => setLwCat(e.target.value as 'normal' | 'utility' | 'aerobatic' | 'transport' | 'uav')}>
              <option value="normal">Normal</option><option value="utility">Utility</option><option value="aerobatic">Aerobatic</option><option value="transport">Transport</option><option value="uav">UAV</option>
            </select>
          </label>
          <label className="deck-field"><span>MTOW ({massU})</span><input className="deck-input" type="number" value={lwMtow} onChange={(e) => setLwMtow(e.target.value)} /></label>
          <label className="deck-field"><span>Sref ({areaU})</span><input className="deck-input" type="number" step="0.1" value={lwSref} onChange={(e) => setLwSref(e.target.value)} /></label>
          <label className="deck-field"><span>AR</span><input className="deck-input" type="number" step="0.1" value={lwAr} onChange={(e) => setLwAr(e.target.value)} /></label>
          <label className="deck-field"><span>L_fuse ({lenU})</span><input className="deck-input" type="number" step="0.1" value={lwFuseL} onChange={(e) => setLwFuseL(e.target.value)} /></label>
          <label className="deck-field"><span>D_fuse ({lenU})</span><input className="deck-input" type="number" step="0.1" value={lwFuseD} onChange={(e) => setLwFuseD(e.target.value)} /></label>
          <label className="deck-field"><span>V_cruise ({spdU})</span><input className="deck-input" type="number" value={lwVc} onChange={(e) => setLwVc(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="loads-run-btn" onClick={() => void handleRunLoads()}>
            {saving ? l('计算中…', 'Computing…') : l('运行 Class II 重量与 V-n 包线', 'Compute Class II Weights & V-n')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{l('取消', 'Cancel')}</Button>
        </div>
      </div>
    )
  }

  if (toolForm === 'tradeoff') {
    return (
      <div className="deck-drawer" data-testid="tradeoff-form-drawer">
        <div className="deck-form-grid">
          <label className="deck-field">
            <span>{l('动力', 'Propulsion')}</span>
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
              <span>{l('发动机', 'Engine')}</span>
              <select className="deck-input" value={trEngine} onChange={(e) => setTrEngine(e.target.value as 'piston' | 'turboprop' | 'jet')}>
                <option value="piston">Piston</option>
                <option value="turboprop">Turboprop</option>
                <option value="jet">Jet</option>
              </select>
            </label>
          )}
          {(trProp === 'electric' || trProp === 'evtol' || trProp === 'hybrid') && (
            <label className="deck-field"><span>{l('电池比能 (Wh/kg)', 'Battery (Wh/kg)')}</span><input className="deck-input" type="number" value={trBattWhKg} onChange={(e) => setTrBattWhKg(e.target.value)} /></label>
          )}
          <label className="deck-field"><span>h ({lenU})</span><input className="deck-input" type="number" value={trAlt} onChange={(e) => setTrAlt(e.target.value)} /></label>
          <label className="deck-field"><span>V ({spdU})</span><input className="deck-input" type="number" value={trSpeed} onChange={(e) => setTrSpeed(e.target.value)} /></label>
          <label className="deck-field"><span>{l('续航 (s)', 'Duration (s)')}</span><input className="deck-input" type="number" value={trDur} onChange={(e) => setTrDur(e.target.value)} /></label>
          <label className="deck-field"><span>{l(`商载 (${massU})`, `Payload (${massU})`)}</span><input className="deck-input" type="number" value={trPayload} onChange={(e) => setTrPayload(e.target.value)} /></label>
          <label className="deck-field"><span>CD0</span><input className="deck-input" type="number" step="0.002" value={trCd0} onChange={(e) => setTrCd0(e.target.value)} /></label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="tradeoff-run-btn" onClick={() => void handleRunTradeoff()}>
            {saving ? l('优化中…', 'Solving…') : l('运行 Pareto 权衡与敏感性', 'Run Pareto Tradeoff & Sensitivity')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{l('取消', 'Cancel')}</Button>
        </div>
      </div>
    )
  }

  return null
}

export function AirfoilSummaryView({ study, l }: { study: LedgerAirfoilStudy; l: (cn: string, en: string) => string }) {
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
