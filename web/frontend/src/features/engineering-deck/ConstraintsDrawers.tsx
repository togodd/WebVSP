/** Inline Zero-AI Editors for Requirement Specs, Mission Profile, Load Cases, and External CSV Curves. */
import { useEffect, useRef, useState } from 'react'
import type {
  LedgerLoadCase,
  LedgerMissionSegment,
  LedgerSpec,
  ProvenanceTag,
} from '../../agent/transport/ledgerClient'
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
import { useStore } from '../../store'

export type ConstraintsDrawerKind = 'none' | 'spec' | 'mission' | 'load_cases' | 'csv'

const SPEC_METRICS: Array<{ qty: string; unit: string; zh: string; en: string }> = [
  { qty: 'mass', unit: 'kg', zh: '质量 (mass)', en: 'Mass' },
  { qty: 'span', unit: 'm', zh: '翼展 (span)', en: 'Span' },
  { qty: 'area', unit: 'm²', zh: '翼面积 (area)', en: 'Area' },
  { qty: 'xcg', unit: 'm', zh: '纵向重心 (xcg)', en: 'X CG' },
  { qty: 'drag', unit: '1', zh: '总阻系数 (drag)', en: 'Drag CD' },
  { qty: 'static_margin', unit: '1', zh: '静裕度 (static_margin)', en: 'Static Margin' },
  { qty: 'mission_energy', unit: 'Wh', zh: '任务电能 (mission_energy)', en: 'Mission Energy' },
  { qty: 'mission_fuel', unit: 'kg', zh: '任务耗油 (mission_fuel)', en: 'Mission Fuel' },
  { qty: 'range', unit: 'km', zh: '任务航程 (range)', en: 'Mission Range' },
]

interface LoadCaseItem {
  mass_kg: number
  position_m: [number, number, number]
}

interface LoadCaseDraft {
  name: string
  massText: string
  xText: string
  yM: number
  zM: number
  extraItems: LoadCaseItem[]
}

function defaultLoadCases(sys: UnitSystem): LoadCaseDraft[] {
  return [
    { name: 'Empty', massText: '0', xText: '0', yM: 0, zM: 0, extraItems: [] },
    {
      name: 'MTOW',
      massText: formatSiForInput(180, 'kg', sys, 5),
      xText: formatSiForInput(2.2, 'm', sys, 5),
      yM: 0,
      zM: 0,
      extraItems: [],
    },
  ]
}

function toLoadCaseDrafts(cases: LedgerLoadCase[], sys: UnitSystem): LoadCaseDraft[] {
  return cases.map((lc) => {
    const first = lc.items[0]
    return {
      name: lc.name,
      massText: first ? formatSiForInput(first.mass_kg, 'kg', sys, 5) : '0',
      xText: first ? formatSiForInput(first.position_m[0], 'm', sys, 5) : '0',
      yM: first ? first.position_m[1] : 0,
      zM: first ? first.position_m[2] : 0,
      extraItems: lc.items.slice(1),
    }
  })
}

function defaultSegments(): LedgerMissionSegment[] {
  return [
    { name: 'Climb', altitude_m: 1000, speed_m_s: 35, climb_m_s: 3, duration_s: 300, kind: 'climb' },
    { name: 'Cruise', altitude_m: 2000, speed_m_s: 55, climb_m_s: 0, duration_s: 3600, kind: 'cruise' },
  ]
}

function parseFiniteOrNull(raw: string): number | null {
  const t = raw.trim()
  if (!t) return null
  const n = Number(t)
  return Number.isFinite(n) ? n : null
}

export function ConstraintsDrawers({
  drawer,
  projectId,
  specs,
  editingSpec,
  zh,
  onClose,
}: {
  drawer: ConstraintsDrawerKind
  projectId: string | null
  specs: LedgerSpec[]
  editingSpec?: LedgerSpec | null
  zh: boolean
  onClose: () => void
}) {
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const importExternalCsv = useLedgerStore((s) => s.importExternalCsv)
  const unitSystem = useUnitStore((s) => s.system)
  const geoms = useStore((s) => s.tree?.geoms ?? [])

  const prevUnitRef = useRef<UnitSystem>(unitSystem)
  const [formError, setFormError] = useState<string | null>(null)

  const [specId, setSpecId] = useState('req_mass_1')
  const [specName, setSpecName] = useState('MTOW Limit')
  const [specQty, setSpecQty] = useState('mass')
  const [specLower, setSpecLower] = useState('')
  const [specUpper, setSpecUpper] = useState(() => formatSiForInput(1200, 'kg', unitSystem, 5))
  const [specHard, setSpecHard] = useState(true)
  const [specSource, setSpecSource] = useState<ProvenanceTag>('user_input')
  const [specGeomId, setSpecGeomId] = useState('')

  const [mName, setMName] = useState('Design Mission')
  const [mProp, setMProp] = useState<'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'>('electric')
  const [mEngine, setMEngine] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [mPropEff, setMPropEff] = useState('0.80')
  const [mReserve, setMReserve] = useState('0.15')
  const [mEnergyWh, setMEnergyWh] = useState('12000')
  const [mFuelKg, setMFuelKg] = useState(() => formatSiForInput(120, 'kg', unitSystem, 5))
  const [mClMax, setMClMax] = useState('1.5')
  const [mHoverDl, setMHoverDl] = useState(() => formatSiForInput(450, 'Pa', unitSystem, 5))
  const [mFigureOfMerit, setMFigureOfMerit] = useState('0.75')
  const [mTsfc, setMTsfc] = useState('')
  const [mBsfc, setMBsfc] = useState('0.30')
  const [mHybridRatio, setMHybridRatio] = useState('0.25')
  const [mSegments, setMSegments] = useState<LedgerMissionSegment[]>(defaultSegments)

  const [loadCaseDrafts, setLoadCaseDrafts] = useState<LoadCaseDraft[]>(() => defaultLoadCases(unitSystem))

  const [csvName, setCsvName] = useState('wind_tunnel_polar')
  const [csvSource, setCsvSource] = useState('Engineer CSV Upload')
  const [csvXCol, setCsvXCol] = useState('CD')
  const [csvYCol, setCsvYCol] = useState('CL')
  const [csvText, setCsvText] = useState('Alpha,CL,CD\n0,0.12,0.024\n4,0.52,0.032\n8,0.90,0.056')

  // Clear inline validation error whenever drawer changes
  useEffect(() => {
    setFormError(null)
  }, [drawer, editingSpec, projectId])

  // Convert bare numeric strings in place when unitSystem toggles without wiping unsaved edits
  useEffect(() => {
    const prev = prevUnitRef.current
    if (prev === unitSystem) return
    prevUnitRef.current = unitSystem
    const activeMetric = SPEC_METRICS.find((m) => m.qty === specQty) ?? SPEC_METRICS[0]
    setSpecLower((v) => convertInputString(v, activeMetric.unit, prev, unitSystem, 6))
    setSpecUpper((v) => convertInputString(v, activeMetric.unit, prev, unitSystem, 6))
    setMFuelKg((v) => convertInputString(v, 'kg', prev, unitSystem, 5))
    setMHoverDl((v) => convertInputString(v, 'Pa', prev, unitSystem, 5))
    setLoadCaseDrafts((rows) =>
      rows.map((r) => ({
        ...r,
        massText: convertInputString(r.massText, 'kg', prev, unitSystem, 5),
        xText: convertInputString(r.xText, 'm', prev, unitSystem, 5),
      })),
    )
  }, [unitSystem, specQty])

  // Hydrate or cleanly reset Spec drawer when editingSpec / projectId changes
  useEffect(() => {
    const sys = prevUnitRef.current
    if (!editingSpec) {
      setSpecId(`req_mass_${specs.length + 1}`)
      setSpecName('MTOW Limit')
      setSpecQty('mass')
      setSpecLower('')
      setSpecUpper(formatSiForInput(1200, 'kg', sys, 5))
      setSpecHard(true)
      setSpecSource('user_input')
      setSpecGeomId('')
      return
    }
    setSpecId(editingSpec.id)
    setSpecName(editingSpec.name)
    setSpecQty(editingSpec.quantity)
    setSpecLower(editingSpec.lower != null ? formatSiForInput(editingSpec.lower, editingSpec.unit, sys, 6) : '')
    setSpecUpper(editingSpec.upper != null ? formatSiForInput(editingSpec.upper, editingSpec.unit, sys, 6) : '')
    setSpecHard(editingSpec.hard)
    setSpecSource(editingSpec.source_tag ?? 'user_input')
    setSpecGeomId(editingSpec.geometry_id ?? '')
  }, [editingSpec, projectId]) // eslint-disable-line react-hooks/exhaustive-deps

  // Hydrate or cleanly reset Load Cases when project or ledger load_cases changes
  useEffect(() => {
    const sys = prevUnitRef.current
    if (Array.isArray(ledger?.load_cases) && ledger.load_cases.length > 0) {
      setLoadCaseDrafts(toLoadCaseDrafts(ledger.load_cases, sys))
    } else {
      setLoadCaseDrafts(defaultLoadCases(sys))
    }
  }, [projectId, ledger?.load_cases])

  // Hydrate or cleanly reset Mission when project or ledger mission changes
  useEffect(() => {
    const sys = prevUnitRef.current
    const m = ledger?.mission
    if (!m) {
      setMName('Design Mission')
      setMProp('electric')
      setMEngine('piston')
      setMPropEff('0.80')
      setMReserve('0.15')
      setMEnergyWh('12000')
      setMFuelKg(formatSiForInput(120, 'kg', sys, 5))
      setMClMax('1.5')
      setMHoverDl(formatSiForInput(450, 'Pa', sys, 5))
      setMFigureOfMerit('0.75')
      setMTsfc('')
      setMBsfc('0.30')
      setMHybridRatio('0.25')
      setMSegments(defaultSegments())
      return
    }
    setMName(m.name || 'Design Mission')
    if (
      m.propulsion_type === 'electric' ||
      m.propulsion_type === 'fuel' ||
      m.propulsion_type === 'evtol' ||
      m.propulsion_type === 'hybrid' ||
      m.propulsion_type === 'unpowered'
    ) {
      setMProp(m.propulsion_type)
    } else {
      setMProp('electric')
    }
    setMEngine(
      m.engine_type === 'piston' || m.engine_type === 'turboprop' || m.engine_type === 'jet'
        ? m.engine_type
        : 'piston',
    )
    setMPropEff(typeof m.propulsive_efficiency === 'number' ? String(m.propulsive_efficiency) : '0.80')
    setMReserve(typeof m.reserve_fraction === 'number' ? String(m.reserve_fraction) : '0.15')
    setMEnergyWh(typeof m.energy_available_wh === 'number' ? String(m.energy_available_wh) : '12000')
    setMFuelKg(
      typeof m.fuel_available_kg === 'number'
        ? formatSiForInput(m.fuel_available_kg, 'kg', sys, 5)
        : formatSiForInput(120, 'kg', sys, 5),
    )
    setMClMax(typeof m.cl_max === 'number' ? String(m.cl_max) : '1.5')
    setMHoverDl(
      typeof m.hover_disk_loading_pa === 'number'
        ? formatSiForInput(m.hover_disk_loading_pa, 'Pa', sys, 5)
        : formatSiForInput(450, 'Pa', sys, 5),
    )
    setMFigureOfMerit(typeof m.figure_of_merit === 'number' ? String(m.figure_of_merit) : '0.75')
    setMTsfc(typeof m.tsfc_kg_n_hr === 'number' ? String(m.tsfc_kg_n_hr) : '')
    setMBsfc(typeof m.bsfc_kg_kw_hr === 'number' ? String(m.bsfc_kg_kw_hr) : '0.30')
    setMHybridRatio(typeof m.hybrid_power_ratio === 'number' ? String(m.hybrid_power_ratio) : '0.25')
    setMSegments(Array.isArray(m.segments) && m.segments.length > 0 ? m.segments : defaultSegments())
  }, [projectId, ledger?.mission])

  const handleAddSpec = async () => {
    if (!projectId) return
    setFormError(null)
    const metric = SPEC_METRICS.find((m) => m.qty === specQty) ?? SPEC_METRICS[0]
    const cleanId = editingSpec
      ? editingSpec.id
      : specId.trim().replace(/[^A-Za-z0-9_-]/g, '_') || `req_${Date.now()}`

    const parseBound = (raw: string, label: string): { ok: true; value: number | null } | { ok: false; err: string } => {
      if (!raw.trim()) return { ok: true, value: null }
      const parsed = parseToSi(raw, metric.unit, unitSystem)
      if (parsed && Number.isFinite(parsed.siValue)) return { ok: true, value: parsed.siValue }
      return {
        ok: false,
        err: zh
          ? `${label}「${raw}」单位或数值无效（期望 ${displayUnit(metric.unit, unitSystem)}）`
          : `Invalid ${label} "${raw}" (expected ${displayUnit(metric.unit, unitSystem)})`,
      }
    }

    const loRes = parseBound(specLower, zh ? '下限' : 'Lower bound')
    if (!loRes.ok) {
      setFormError(loRes.err)
      return
    }
    const hiRes = parseBound(specUpper, zh ? '上限' : 'Upper bound')
    if (!hiRes.ok) {
      setFormError(hiRes.err)
      return
    }
    if (loRes.value === null && hiRes.value === null) {
      setFormError(zh ? '请至少填写下限或上限之一' : 'Provide at least a lower or upper bound')
      return
    }
    if (loRes.value !== null && hiRes.value !== null && loRes.value > hiRes.value) {
      setFormError(zh ? '下限不能大于上限' : 'Lower bound cannot exceed upper bound')
      return
    }

    const newSpec: Record<string, unknown> = {
      id: cleanId,
      name: specName.trim() || cleanId,
      quantity: specQty,
      unit: metric.unit,
      lower: loRes.value,
      upper: hiRes.value,
      tolerance: editingSpec?.tolerance ?? 0,
      hard: specHard,
      source_tag: specSource,
    }
    if (specQty === 'span' || specQty === 'area') {
      newSpec.geometry_id = specGeomId || editingSpec?.geometry_id || geoms[0]?.id || 'WING_1'
    } else if (specQty === 'drag' || specQty === 'static_margin') {
      if (editingSpec?.condition && Object.keys(editingSpec.condition).length > 0 && editingSpec.quantity === specQty) {
        newSpec.condition = editingSpec.condition
      } else {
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
    setFormError(null)

    const reserveVal = parseFiniteOrNull(mReserve)
    if (reserveVal === null || reserveVal < 0 || reserveVal > 0.5) {
      setFormError(zh ? '余量比例必须在 0 ~ 0.5 之间' : 'Reserve fraction must be between 0 and 0.5')
      return
    }
    const clVal = parseFiniteOrNull(mClMax)
    if (clVal === null || clVal <= 0.3 || clVal > 6) {
      setFormError(zh ? 'CLmax 必须在 (0.3, 6] 之间' : 'CLmax must be in (0.3, 6]')
      return
    }

    const prevRaw = (ledger?.mission ?? {}) as Record<string, unknown>
    const missionPayload: Record<string, unknown> = {
      name: mName.trim() || 'Design Mission',
      propulsion_type: mProp,
      reserve_fraction: reserveVal,
      segments: mSegments,
      cl_max: clVal,
      assumption_source: 'Engineer Mission Editor',
    }

    // Preserve unmodified optional mission fields from existing ledger mission
    for (const k of ['hover_drivetrain_efficiency', 'release_altitude_m', 'cd_wave', 'mode_binding'] as const) {
      if (prevRaw[k] !== undefined && prevRaw[k] !== null) {
        missionPayload[k] = prevRaw[k]
      }
    }

    if (mProp !== 'unpowered') {
      const effVal = parseFiniteOrNull(mPropEff)
      if (effVal === null || effVal <= 0.1 || effVal > 1.0) {
        setFormError(zh ? '推进效率必须在 (0.1, 1.0] 之间' : 'Propulsive efficiency must be in (0.1, 1.0]')
        return
      }
      missionPayload.propulsive_efficiency = effVal
    }

    if (mProp === 'fuel' || mProp === 'hybrid') {
      const parsedFuel = parseToSi(mFuelKg, 'kg', unitSystem)
      if (!parsedFuel || parsedFuel.siValue <= 0) {
        setFormError(zh ? '请输入有效的可用燃油质量' : 'Enter a valid available fuel mass')
        return
      }
      missionPayload.engine_type = mEngine
      missionPayload.fuel_available_kg = parsedFuel.siValue
      if (mEngine === 'jet') {
        if (mTsfc.trim()) {
          const tsfcVal = parseFiniteOrNull(mTsfc)
          if (tsfcVal === null || tsfcVal <= 0.01 || tsfcVal > 2.0) {
            setFormError(zh ? 'TSFC 必须在 (0.01, 2.0] kg/N/hr' : 'TSFC must be in (0.01, 2.0] kg/N/hr')
            return
          }
          missionPayload.tsfc_kg_n_hr = tsfcVal
        }
      } else if (mBsfc.trim()) {
        const bsfcVal = parseFiniteOrNull(mBsfc)
        if (bsfcVal === null || bsfcVal <= 0.05 || bsfcVal > 2.0) {
          setFormError(zh ? 'BSFC 必须在 (0.05, 2.0] kg/kW/hr' : 'BSFC must be in (0.05, 2.0] kg/kW/hr')
          return
        }
        missionPayload.bsfc_kg_kw_hr = bsfcVal
      }
    }

    if (mProp === 'hybrid') {
      const energyVal = parseFiniteOrNull(mEnergyWh)
      const ratioVal = parseFiniteOrNull(mHybridRatio)
      if (energyVal === null || energyVal <= 0) {
        setFormError(zh ? '请输入有效的可用电能 (Wh)' : 'Enter valid available energy (Wh)')
        return
      }
      if (ratioVal === null || ratioVal < 0 || ratioVal > 0.95) {
        setFormError(zh ? '混动电功率比必须在 [0, 0.95]' : 'Hybrid power ratio must be in [0, 0.95]')
        return
      }
      missionPayload.energy_available_wh = energyVal
      missionPayload.hybrid_power_ratio = ratioVal
    } else if (mProp === 'electric' || mProp === 'evtol') {
      const energyVal = parseFiniteOrNull(mEnergyWh)
      if (energyVal === null || energyVal <= 0) {
        setFormError(zh ? '请输入有效的可用电能 (Wh)' : 'Enter valid available energy (Wh)')
        return
      }
      missionPayload.energy_available_wh = energyVal
      if (mProp === 'evtol') {
        const parsedDl = parseToSi(mHoverDl, 'Pa', unitSystem)
        const fmVal = parseFiniteOrNull(mFigureOfMerit)
        if (!parsedDl || parsedDl.siValue <= 50 || parsedDl.siValue > 5000) {
          setFormError(
            zh
              ? `悬停盘载超出有效范围 (50 ~ 5000 Pa / ${formatSiForInput(50, 'Pa', 'imperial', 3)} ~ ${formatSiForInput(5000, 'Pa', 'imperial', 3)} psf)`
              : 'Hover disk loading must be in (50, 5000] Pa (1.04–104 psf)',
          )
          return
        }
        if (fmVal === null || fmVal <= 0.2 || fmVal > 1.0) {
          setFormError(zh ? '悬停品质因数 FM 必须在 (0.2, 1.0]' : 'Figure of Merit must be in (0.2, 1.0]')
          return
        }
        missionPayload.hover_disk_loading_pa = parsedDl.siValue
        missionPayload.figure_of_merit = fmVal
      }
    }

    const res = await updateLedger(projectId, { mission: missionPayload })
    if (res) onClose()
  }

  const handleSaveLoadCases = async () => {
    if (!projectId) return
    setFormError(null)
    const cleaned: LedgerLoadCase[] = []
    for (const draft of loadCaseDrafts) {
      const name = draft.name.trim()
      if (!name) continue
      const massTrim = draft.massText.trim()
      const xTrim = draft.xText.trim()
      let primaryMass = 0
      if (massTrim) {
        const parsedM = parseToSi(massTrim, 'kg', unitSystem)
        if (!parsedM || parsedM.siValue < 0) {
          setFormError(
            zh
              ? `工况「${name}」质量「${massTrim}」无效`
              : `Invalid mass "${massTrim}" in load case "${name}"`,
          )
          return
        }
        primaryMass = parsedM.siValue
      }
      let primaryX = 0
      if (xTrim) {
        const parsedX = parseToSi(xTrim, 'm', unitSystem)
        if (!parsedX) {
          setFormError(
            zh
              ? `工况「${name}」X 站位「${xTrim}」无效`
              : `Invalid X station "${xTrim}" in load case "${name}"`,
          )
          return
        }
        primaryX = parsedX.siValue
      }
      const items: LoadCaseItem[] = []
      if (primaryMass > 0) {
        items.push({ mass_kg: primaryMass, position_m: [primaryX, draft.yM, draft.zM] })
      }
      for (const extra of draft.extraItems) {
        if (Number.isFinite(extra.mass_kg) && extra.mass_kg > 0) {
          items.push(extra)
        }
      }
      cleaned.push({ name, items })
    }
    const res = await updateLedger(projectId, { load_cases: cleaned })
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
        {formError && (
          <div className="deck-error" data-testid="constraints-drawer-error" style={{ marginBottom: 6 }}>
            {formError}
          </div>
        )}
        <div className="deck-form-grid">
          <label className="deck-field">
            <span>ID</span>
            <input
              className="deck-input"
              data-testid="spec-id-input"
              disabled={Boolean(editingSpec)}
              value={specId}
              onChange={(e) => setSpecId(e.target.value)}
            />
          </label>
          <label className="deck-field"><span>{zh ? '名称' : 'Name'}</span><input className="deck-input" data-testid="spec-name-input" value={specName} onChange={(e) => setSpecName(e.target.value)} /></label>
          <label className="deck-field">
            <span>{zh ? '物理量' : 'Quantity'}</span>
            <select className="deck-input" data-testid="spec-qty-select" value={specQty} onChange={(e) => setSpecQty(e.target.value)}>
              {SPEC_METRICS.map((m) => {
                const u = displayUnit(m.unit, unitSystem)
                const labelEn = m.unit === '1' ? m.en : `${m.en} (${u})`
                return <option key={m.qty} value={m.qty}>{zh ? m.zh : labelEn}</option>
              })}
            </select>
          </label>
          <label className="deck-field"><span>{zh ? `下限 (≥ ${activeUnit})` : `Lower (≥ ${activeUnit})`}</span><input className="deck-input" data-testid="spec-lower-input" type="text" inputMode="decimal" placeholder={`e.g. 10 ${activeUnit}`} value={specLower} onChange={(e) => setSpecLower(e.target.value)} /></label>
          <label className="deck-field"><span>{zh ? `上限 (≤ ${activeUnit})` : `Upper (≤ ${activeUnit})`}</span><input className="deck-input" data-testid="spec-upper-input" type="text" inputMode="decimal" placeholder={`e.g. 1200 ${activeUnit}`} value={specUpper} onChange={(e) => setSpecUpper(e.target.value)} /></label>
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
            {saving ? (zh ? '保存中…' : 'Saving…') : editingSpec ? (zh ? '更新指标' : 'Update Spec') : (zh ? '保存指标' : 'Save Spec')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{zh ? '取消' : 'Cancel'}</Button>
        </div>
      </div>
    )
  }

  if (drawer === 'mission') {
    return (
      <div className="deck-drawer" data-testid="mission-editor-drawer">
        {formError && (
          <div className="deck-error" data-testid="constraints-drawer-error" style={{ marginBottom: 6 }}>
            {formError}
          </div>
        )}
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
          {mProp !== 'unpowered' && (
            <label className="deck-field">
              <span>{zh ? '推进效率 η_p' : 'Propulsive Eff η_p'}</span>
              <input className="deck-input" data-testid="mission-prop-eff-input" type="number" step="0.02" value={mPropEff} onChange={(e) => setMPropEff(e.target.value)} />
            </label>
          )}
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
              <label className="deck-field"><span>{zh ? `可用燃油 (${displayUnit('kg', unitSystem)})` : `Fuel (${displayUnit('kg', unitSystem)})`}</span><input className="deck-input" type="text" inputMode="decimal" value={mFuelKg} onChange={(e) => setMFuelKg(e.target.value)} /></label>
              {mEngine === 'jet' ? (
                <label className="deck-field"><span>TSFC (kg/N/hr)</span><input className="deck-input" type="number" step="0.01" placeholder="0.08" value={mTsfc} onChange={(e) => setMTsfc(e.target.value)} /></label>
              ) : (
                <label className="deck-field"><span>BSFC (kg/kW/hr)</span><input className="deck-input" type="number" step="0.02" value={mBsfc} onChange={(e) => setMBsfc(e.target.value)} /></label>
              )}
              {mProp === 'hybrid' && (
                <label className="deck-field"><span>{zh ? '混动电功率比' : 'Hybrid Ratio'}</span><input className="deck-input" type="number" step="0.05" value={mHybridRatio} onChange={(e) => setMHybridRatio(e.target.value)} /></label>
              )}
            </>
          )}
          {(mProp === 'electric' || mProp === 'evtol' || mProp === 'hybrid') && (
            <label className="deck-field"><span>{zh ? '可用电能 (Wh)' : 'Energy (Wh)'}</span><input className="deck-input" type="number" value={mEnergyWh} onChange={(e) => setMEnergyWh(e.target.value)} /></label>
          )}
          {mProp === 'evtol' && (
            <>
              <label className="deck-field"><span>{zh ? `悬停盘载 (${displayUnit('Pa', unitSystem)})` : `Disk Load (${displayUnit('Pa', unitSystem)})`}</span><input className="deck-input" type="text" inputMode="decimal" value={mHoverDl} onChange={(e) => setMHoverDl(e.target.value)} /></label>
              <label className="deck-field"><span>{zh ? '悬停品质因数 FM' : 'Figure of Merit'}</span><input className="deck-input" type="number" step="0.02" value={mFigureOfMerit} onChange={(e) => setMFigureOfMerit(e.target.value)} /></label>
            </>
          )}
          <label className="deck-field"><span>{zh ? '余量比例' : 'Reserve Frac'}</span><input className="deck-input" type="number" step="0.05" value={mReserve} onChange={(e) => setMReserve(e.target.value)} /></label>
          <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.05" value={mClMax} onChange={(e) => setMClMax(e.target.value)} /></label>
        </div>
        <div className="deck-segments-list">
          <div className="deck-card-sub" style={{ fontSize: 10 }}>
            {zh ? '航段参数（SI）：名称 · 阶段 · 高度 (m) · 速度 (m/s) · 爬升率 (m/s) · 时长 (s)' : 'Segments (SI): Name · Kind · Alt (m) · Speed (m/s) · ROC (m/s) · Duration (s)'}
          </div>
          {mSegments.map((seg, idx) => (
            <div key={idx} className="deck-segment-row">
              <input className="deck-input" value={seg.name} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, name: e.target.value } : s)))} />
              <select className="deck-input" value={seg.kind} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, kind: e.target.value as LedgerMissionSegment['kind'] } : s)))}>
                <option value="climb">Climb</option>
                <option value="cruise">Cruise</option>
                <option value="hover">Hover</option>
                <option value="transition">Transition</option>
              </select>
              <input className="deck-input deck-num-sm" type="number" title="Altitude (m)" value={seg.altitude_m} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, altitude_m: parseFiniteOrNull(e.target.value) ?? 0 } : s)))} />
              <input className="deck-input deck-num-sm" type="number" title="Speed (m/s)" value={seg.speed_m_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, speed_m_s: parseFiniteOrNull(e.target.value) ?? 0 } : s)))} />
              <input className="deck-input deck-num-sm" type="number" title="Climb (m/s)" value={seg.climb_m_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, climb_m_s: parseFiniteOrNull(e.target.value) ?? 0 } : s)))} />
              <input className="deck-input deck-num-sm" type="number" title="Duration (s)" value={seg.duration_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, duration_s: Math.max(1, parseFiniteOrNull(e.target.value) ?? 1) } : s)))} />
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

  if (drawer === 'load_cases') {
    const massU = displayUnit('kg', unitSystem)
    const lenU = displayUnit('m', unitSystem)
    return (
      <div className="deck-drawer" data-testid="load-cases-editor-drawer">
        {formError && (
          <div className="deck-error" data-testid="constraints-drawer-error" style={{ marginBottom: 6 }}>
            {formError}
          </div>
        )}
        <div className="deck-card-sub" style={{ marginBottom: 6 }}>
          {zh
            ? `编辑装载工况（质量 ${massU} · X 站位 ${lenU}，支持带单位输入如 "200 lb" / "-0.5 m"；多站位工况保留附加项）：`
            : `Edit loading cases (Mass ${massU} · X ${lenU}, accepts unit strings like "200 lb" / "-0.5 m"; preserves additional items):`}
        </div>
        <div className="deck-segments-list">
          {loadCaseDrafts.map((lc, ci) => (
            <div key={ci} className="deck-segment-row">
              <input
                className="deck-input"
                value={lc.name}
                placeholder="Case name"
                onChange={(e) => setLoadCaseDrafts((prev) => prev.map((c, i) => (i === ci ? { ...c, name: e.target.value } : c)))}
              />
              <input
                className="deck-input deck-num-sm"
                type="text"
                inputMode="decimal"
                title={`Payload/Fuel Mass (${massU})`}
                placeholder={`Mass (${massU})`}
                value={lc.massText}
                onChange={(e) => setLoadCaseDrafts((prev) => prev.map((c, i) => (i === ci ? { ...c, massText: e.target.value } : c)))}
              />
              <input
                className="deck-input deck-num-sm"
                type="text"
                inputMode="decimal"
                title={`X station (${lenU})`}
                placeholder={`X (${lenU})`}
                value={lc.xText}
                onChange={(e) => setLoadCaseDrafts((prev) => prev.map((c, i) => (i === ci ? { ...c, xText: e.target.value } : c)))}
              />
              {lc.extraItems.length > 0 && (
                <span className="deck-card-sub" style={{ fontSize: 10 }}>
                  +{lc.extraItems.length}
                </span>
              )}
              {loadCaseDrafts.length > 1 && (
                <Button size="xs" variant="ghost" onClick={() => setLoadCaseDrafts((prev) => prev.filter((_, i) => i !== ci))}>×</Button>
              )}
            </div>
          ))}
          <Button
            size="xs"
            variant="ghost"
            onClick={() =>
              setLoadCaseDrafts((prev) => [
                ...prev,
                {
                  name: `Case ${prev.length + 1}`,
                  massText: formatSiForInput(120, 'kg', unitSystem, 5),
                  xText: formatSiForInput(2.4, 'm', unitSystem, 5),
                  yM: 0,
                  zM: 0,
                  extraItems: [],
                },
              ])
            }
          >
            {zh ? '+ 添加装载工况' : '+ Add Load Case'}
          </Button>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="load-cases-save-btn" onClick={() => void handleSaveLoadCases()}>
            {saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存装载工况' : 'Save Load Cases')}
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
