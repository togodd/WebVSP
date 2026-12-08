/** Inline Zero-AI Editors for Requirement Specs, Mission Profile, and External CSV Curves. */
import { useEffect, useState } from 'react'
import type {
  LedgerMissionSegment,
  LedgerSpec,
  ProvenanceTag,
} from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { convertFromSi, displayUnit, parseToSi, useUnitStore } from '../../domain/units/unitSystem'
import { useStore } from '../../store'

export type ConstraintsDrawerKind = 'none' | 'spec' | 'mission' | 'csv'

const SPEC_METRICS: Array<{ qty: string; unit: string; zh: string; en: string }> = [
  { qty: 'mass', unit: 'kg', zh: '质量 (mass)', en: 'Mass (kg)' },
  { qty: 'span', unit: 'm', zh: '翼展 (span)', en: 'Span (m)' },
  { qty: 'area', unit: 'm²', zh: '翼面积 (area)', en: 'Area (m²)' },
  { qty: 'xcg', unit: 'm', zh: '纵向重心 (xcg)', en: 'X CG (m)' },
  { qty: 'drag', unit: '1', zh: '总阻系数 (drag)', en: 'Drag CD' },
  { qty: 'static_margin', unit: '1', zh: '静裕度 (static_margin)', en: 'Static Margin' },
  { qty: 'mission_energy', unit: 'Wh', zh: '任务电能 (mission_energy)', en: 'Mission Energy (Wh)' },
  { qty: 'mission_fuel', unit: 'kg', zh: '任务耗油 (mission_fuel)', en: 'Mission Fuel (kg)' },
  { qty: 'range', unit: 'km', zh: '任务航程 (range)', en: 'Mission Range (km)' },
]

function finiteNum(raw: string, fallback: number): number {
  if (!raw.trim()) return fallback
  const n = Number(raw)
  return Number.isFinite(n) ? n : fallback
}

export function ConstraintsDrawers({
  drawer,
  projectId,
  specs,
  zh,
  onClose,
}: {
  drawer: ConstraintsDrawerKind
  projectId: string | null
  specs: LedgerSpec[]
  zh: boolean
  onClose: () => void
}) {
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const importExternalCsv = useLedgerStore((s) => s.importExternalCsv)
  const unitSystem = useUnitStore((s) => s.system)
  const geoms = useStore((s) => s.tree?.geoms ?? [])

  const [specId, setSpecId] = useState('req_mass_1')
  const [specName, setSpecName] = useState('MTOW Limit')
  const [specQty, setSpecQty] = useState('mass')
  const [specLower, setSpecLower] = useState('')
  const [specUpper, setSpecUpper] = useState('1200')
  const [specHard, setSpecHard] = useState(true)
  const [specSource, setSpecSource] = useState<ProvenanceTag>('user_input')
  const [specGeomId, setSpecGeomId] = useState('')

  const [mName, setMName] = useState('Design Mission')
  const [mProp, setMProp] = useState<'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'>('electric')
  const [mEngine, setMEngine] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [mReserve, setMReserve] = useState('0.15')
  const [mEnergyWh, setMEnergyWh] = useState('12000')
  const [mFuelKg, setMFuelKg] = useState('120')
  const [mClMax, setMClMax] = useState('1.5')
  const [mHoverDl, setMHoverDl] = useState('450')
  const [mSegments, setMSegments] = useState<LedgerMissionSegment[]>([
    { name: 'Climb', altitude_m: 1000, speed_m_s: 35, climb_m_s: 3, duration_s: 300, kind: 'climb' },
    { name: 'Cruise', altitude_m: 2000, speed_m_s: 55, climb_m_s: 0, duration_s: 3600, kind: 'cruise' },
  ])

  const [csvName, setCsvName] = useState('wind_tunnel_polar')
  const [csvSource, setCsvSource] = useState('Engineer CSV Upload')
  const [csvXCol, setCsvXCol] = useState('CD')
  const [csvYCol, setCsvYCol] = useState('CL')
  const [csvText, setCsvText] = useState('Alpha,CL,CD\n0,0.12,0.024\n4,0.52,0.032\n8,0.90,0.056')

  useEffect(() => {
    const m = ledger?.mission
    if (!m) return
    setMName(m.name || 'Design Mission')
    if (
      m.propulsion_type === 'electric' ||
      m.propulsion_type === 'fuel' ||
      m.propulsion_type === 'evtol' ||
      m.propulsion_type === 'hybrid' ||
      m.propulsion_type === 'unpowered'
    ) {
      setMProp(m.propulsion_type)
    }
    if (m.engine_type === 'piston' || m.engine_type === 'turboprop' || m.engine_type === 'jet') {
      setMEngine(m.engine_type)
    }
    if (typeof m.reserve_fraction === 'number') setMReserve(String(m.reserve_fraction))
    if (typeof m.energy_available_wh === 'number') setMEnergyWh(String(m.energy_available_wh))
    if (typeof m.fuel_available_kg === 'number') {
      const dispFuel = convertFromSi(m.fuel_available_kg, 'kg', unitSystem).value
      setMFuelKg(String(Number(dispFuel.toPrecision(4))))
    }
    if (typeof m.cl_max === 'number') setMClMax(String(m.cl_max))
    if (Array.isArray(m.segments) && m.segments.length > 0) setMSegments(m.segments)
  }, [ledger?.mission, unitSystem])

  const handleAddSpec = async () => {
    if (!projectId) return
    const metric = SPEC_METRICS.find((m) => m.qty === specQty) ?? SPEC_METRICS[0]
    const cleanId = specId.trim().replace(/[^A-Za-z0-9_-]/g, '_') || `req_${Date.now()}`
    const parseBound = (raw: string): number | null => {
      if (!raw.trim()) return null
      const parsed = parseToSi(raw, metric.unit, unitSystem)
      if (parsed) return parsed.siValue
      const n = Number(raw)
      return Number.isFinite(n) ? n : null
    }
    const lo = parseBound(specLower)
    const hi = parseBound(specUpper)
    const newSpec: Record<string, unknown> = {
      id: cleanId,
      name: specName.trim() || cleanId,
      quantity: specQty,
      unit: metric.unit,
      lower: lo !== null && Number.isFinite(lo) ? lo : null,
      upper: hi !== null && Number.isFinite(hi) ? hi : null,
      tolerance: 0,
      hard: specHard,
      source_tag: specSource,
    }
    if (specQty === 'span' || specQty === 'area') {
      newSpec.geometry_id = specGeomId || geoms[0]?.id || 'WING_1'
    } else if (specQty === 'drag' || specQty === 'static_margin') {
      const cond = ledger?.buildup?.condition ?? {}
      const profileMach = ledger?.vehicle_profile?.cruise_mach
      const fallbackMach = typeof profileMach === 'number' && Number.isFinite(profileMach) ? profileMach : 0.18
      newSpec.condition = {
        mach: typeof cond.mach === 'number' && Number.isFinite(cond.mach) ? cond.mach : fallbackMach,
        reynolds: typeof cond.reynolds === 'number' && Number.isFinite(cond.reynolds) ? cond.reynolds : 1e6,
        beta_deg: typeof cond.beta_deg === 'number' && Number.isFinite(cond.beta_deg) ? cond.beta_deg : 0,
        alpha_deg: typeof cond.alpha_deg === 'number' && Number.isFinite(cond.alpha_deg) ? cond.alpha_deg : 4,
      }
    }
    const existingSpecs = specs.filter((s) => s.id !== cleanId)
    const res = await updateLedger(projectId, { specs: [...existingSpecs, newSpec] })
    if (res) {
      setSpecId(`req_${specQty}_${existingSpecs.length + 2}`)
      onClose()
    }
  }

  const handleSaveMission = async () => {
    if (!projectId) return
    const parsedFuel = parseToSi(mFuelKg, 'kg', unitSystem)?.siValue ?? finiteNum(mFuelKg, 100)
    const parsedHoverDl = parseToSi(mHoverDl, 'Pa', unitSystem)?.siValue ?? finiteNum(mHoverDl, 450)
    const clVal = finiteNum(mClMax, 1.5)
    const missionPayload: Record<string, unknown> = {
      name: mName.trim() || 'Design Mission',
      propulsion_type: mProp,
      reserve_fraction: Math.min(0.95, Math.max(0, finiteNum(mReserve, 0.15))),
      segments: mSegments,
      cl_max: clVal > 0 ? clVal : 1.5,
      assumption_source: 'Engineer Mission Editor',
    }
    if (mProp === 'fuel') {
      missionPayload.engine_type = mEngine
      missionPayload.fuel_available_kg = Math.max(1, parsedFuel)
    } else if (mProp === 'hybrid') {
      missionPayload.engine_type = mEngine
      missionPayload.fuel_available_kg = Math.max(1, parsedFuel)
      missionPayload.energy_available_wh = Math.max(10, finiteNum(mEnergyWh, 10000))
    } else if (mProp === 'electric' || mProp === 'evtol') {
      missionPayload.energy_available_wh = Math.max(10, finiteNum(mEnergyWh, 10000))
      if (mProp === 'evtol') {
        missionPayload.hover_disk_loading_pa = Math.max(10, parsedHoverDl)
      }
    }
    const res = await updateLedger(projectId, { mission: missionPayload })
    if (res) onClose()
  }

  const handleImportCsv = async () => {
    if (!projectId) return
    const res = await importExternalCsv(projectId, {
      name: csvName.trim() || 'external_polar',
      source: csvSource.trim() || 'Engineer CSV',
      csv_text: csvText,
      x_column: csvXCol.trim() || 'CD',
      y_column: csvYCol.trim() || 'CL',
      x_unit: '1',
      y_unit: '1',
    })
    if (res) onClose()
  }

  if (drawer === 'spec') {
    const activeMetric = SPEC_METRICS.find((m) => m.qty === specQty) ?? SPEC_METRICS[0]
    const activeUnit = displayUnit(activeMetric.unit, unitSystem)
    return (
      <div className="deck-drawer" data-testid="add-spec-drawer">
        <div className="deck-form-grid">
          <label className="deck-field"><span>ID</span><input className="deck-input" data-testid="spec-id-input" value={specId} onChange={(e) => setSpecId(e.target.value)} /></label>
          <label className="deck-field"><span>{zh ? '名称' : 'Name'}</span><input className="deck-input" data-testid="spec-name-input" value={specName} onChange={(e) => setSpecName(e.target.value)} /></label>
          <label className="deck-field">
            <span>{zh ? '物理量' : 'Quantity'}</span>
            <select className="deck-input" data-testid="spec-qty-select" value={specQty} onChange={(e) => setSpecQty(e.target.value)}>
              {SPEC_METRICS.map((m) => <option key={m.qty} value={m.qty}>{zh ? m.zh : m.en}</option>)}
            </select>
          </label>
          <label className="deck-field"><span>{zh ? `下限 (≥ ${activeUnit})` : `Lower (≥ ${activeUnit})`}</span><input className="deck-input" data-testid="spec-lower-input" type="number" step="any" value={specLower} onChange={(e) => setSpecLower(e.target.value)} /></label>
          <label className="deck-field"><span>{zh ? `上限 (≤ ${activeUnit})` : `Upper (≤ ${activeUnit})`}</span><input className="deck-input" data-testid="spec-upper-input" type="number" step="any" value={specUpper} onChange={(e) => setSpecUpper(e.target.value)} /></label>
          <label className="deck-field">
            <span>{zh ? '来源标注' : 'Provenance'}</span>
            <select className="deck-input" data-testid="spec-source-select" value={specSource} onChange={(e) => setSpecSource(e.target.value as ProvenanceTag)}>
              <option value="user_input">{zh ? '用户输入' : 'User Input'}</option>
              <option value="verified_prior">{zh ? '文献先验' : 'Verified Prior'}</option>
              <option value="explicit_assumption">{zh ? '显式假设' : 'Explicit Assumption'}</option>
              <option value="native_evidence">{zh ? '原生实测' : 'Native Evidence'}</option>
            </select>
          </label>
          {(specQty === 'span' || specQty === 'area') && (
            <label className="deck-field">
              <span>Geometry ID</span>
              <select className="deck-input" value={specGeomId || geoms[0]?.id || ''} onChange={(e) => setSpecGeomId(e.target.value)}>
                {geoms.length === 0 ? <option value="WING_1">WING_1</option> : geoms.map((g) => <option key={g.id} value={g.id}>{g.name} ({g.id})</option>)}
              </select>
            </label>
          )}
          <label className="deck-checkbox" style={{ alignSelf: 'end', paddingBottom: 4 }}>
            <input type="checkbox" checked={specHard} onChange={(e) => setSpecHard(e.target.checked)} />
            <span>{zh ? '硬约束' : 'Hard Gate'}</span>
          </label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="spec-save-btn" onClick={() => void handleAddSpec()}>
            {saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存指标' : 'Save Spec')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{zh ? '取消' : 'Cancel'}</Button>
        </div>
      </div>
    )
  }

  if (drawer === 'mission') {
    return (
      <div className="deck-drawer" data-testid="mission-editor-drawer">
        <div className="deck-form-grid">
          <label className="deck-field"><span>{zh ? '任务名称' : 'Mission Name'}</span><input className="deck-input" data-testid="mission-name-input" value={mName} onChange={(e) => setMName(e.target.value)} /></label>
          <label className="deck-field">
            <span>{zh ? '动力体制' : 'Propulsion'}</span>
            <select className="deck-input" data-testid="mission-propulsion-select" value={mProp} onChange={(e) => setMProp(e.target.value as 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered')}>
              <option value="electric">Electric</option>
              <option value="fuel">Fuel</option>
              <option value="evtol">eVTOL</option>
              <option value="hybrid">Hybrid</option>
              <option value="unpowered">Unpowered (Glider)</option>
            </select>
          </label>
          {(mProp === 'fuel' || mProp === 'hybrid') && (
            <>
              <label className="deck-field">
                <span>{zh ? '发动机' : 'Engine'}</span>
                <select className="deck-input" value={mEngine} onChange={(e) => setMEngine(e.target.value as 'piston' | 'turboprop' | 'jet')}>
                  <option value="piston">Piston</option>
                  <option value="turboprop">Turboprop</option>
                  <option value="jet">Jet</option>
                </select>
              </label>
              <label className="deck-field"><span>{zh ? `可用燃油 (${displayUnit('kg', unitSystem)})` : `Fuel (${displayUnit('kg', unitSystem)})`}</span><input className="deck-input" type="number" value={mFuelKg} onChange={(e) => setMFuelKg(e.target.value)} /></label>
            </>
          )}
          {(mProp === 'electric' || mProp === 'evtol' || mProp === 'hybrid') && (
            <label className="deck-field"><span>{zh ? '可用电能 (Wh)' : 'Energy (Wh)'}</span><input className="deck-input" type="number" value={mEnergyWh} onChange={(e) => setMEnergyWh(e.target.value)} /></label>
          )}
          {mProp === 'evtol' && (
            <label className="deck-field"><span>{zh ? `悬停盘载 (${displayUnit('Pa', unitSystem)})` : `Disk Load (${displayUnit('Pa', unitSystem)})`}</span><input className="deck-input" type="number" value={mHoverDl} onChange={(e) => setMHoverDl(e.target.value)} /></label>
          )}
          <label className="deck-field"><span>{zh ? '余量比例' : 'Reserve Frac'}</span><input className="deck-input" type="number" step="0.05" value={mReserve} onChange={(e) => setMReserve(e.target.value)} /></label>
          <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.05" value={mClMax} onChange={(e) => setMClMax(e.target.value)} /></label>
        </div>
        <div className="deck-segments-list">
          {mSegments.map((seg, idx) => (
            <div key={idx} className="deck-segment-row">
              <input className="deck-input" value={seg.name} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, name: e.target.value } : s)))} />
              <select className="deck-input" value={seg.kind} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, kind: e.target.value as LedgerMissionSegment['kind'] } : s)))}>
                <option value="climb">Climb</option>
                <option value="cruise">Cruise</option>
                <option value="hover">Hover</option>
                <option value="transition">Transition</option>
              </select>
              <input className="deck-input deck-num-sm" type="number" title="Altitude (m)" value={seg.altitude_m} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, altitude_m: finiteNum(e.target.value, 0) } : s)))} />
              <input className="deck-input deck-num-sm" type="number" title="Speed (m/s)" value={seg.speed_m_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, speed_m_s: finiteNum(e.target.value, 0) } : s)))} />
              <input className="deck-input deck-num-sm" type="number" title="Climb (m/s)" value={seg.climb_m_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, climb_m_s: finiteNum(e.target.value, 0) } : s)))} />
              <input className="deck-input deck-num-sm" type="number" title="Duration (s)" value={seg.duration_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, duration_s: Math.max(1, finiteNum(e.target.value, 60)) } : s)))} />
              {mSegments.length > 1 && (
                <Button size="xs" variant="ghost" onClick={() => setMSegments((prev) => prev.filter((_, i) => i !== idx))}>×</Button>
              )}
            </div>
          ))}
          <Button
            size="xs"
            variant="ghost"
            onClick={() =>
              setMSegments((prev) => [
                ...prev,
                { name: `Leg ${prev.length + 1}`, altitude_m: 1500, speed_m_s: 50, climb_m_s: 0, duration_s: 1200, kind: 'cruise' },
              ])
            }
          >
            {zh ? '+ 添加航段' : '+ Add Segment'}
          </Button>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="mission-save-btn" onClick={() => void handleSaveMission()}>
            {saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存任务剖面' : 'Save Mission')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{zh ? '取消' : 'Cancel'}</Button>
        </div>
      </div>
    )
  }

  if (drawer === 'csv') {
    return (
      <div className="deck-drawer" data-testid="csv-import-drawer">
        <div className="deck-form-grid">
          <label className="deck-field"><span>{zh ? '曲线名' : 'Curve Name'}</span><input className="deck-input" value={csvName} onChange={(e) => setCsvName(e.target.value)} /></label>
          <label className="deck-field"><span>{zh ? '来源说明' : 'Source'}</span><input className="deck-input" value={csvSource} onChange={(e) => setCsvSource(e.target.value)} /></label>
          <label className="deck-field"><span>X Column</span><input className="deck-input" value={csvXCol} onChange={(e) => setCsvXCol(e.target.value)} /></label>
          <label className="deck-field"><span>Y Column</span><input className="deck-input" value={csvYCol} onChange={(e) => setCsvYCol(e.target.value)} /></label>
        </div>
        <textarea className="deck-textarea" rows={4} value={csvText} onChange={(e) => setCsvText(e.target.value)} />
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="csv-import-submit" onClick={() => void handleImportCsv()}>
            {zh ? '导入 CSV' : 'Import CSV'}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{zh ? '取消' : 'Cancel'}</Button>
        </div>
      </div>
    )
  }

  return null
}
