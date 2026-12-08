/** Inline Zero-AI Editors for Requirement Specs, Mission Profile, Load Cases, and External CSV Curves. */
import { useState } from 'react'
import type {
  LedgerLoadCase,
  LedgerMission,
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
import { useT, type I18nKey } from '../../i18n'
import { useStore } from '../../store'

export type ConstraintsDrawerKind = 'none' | 'spec' | 'mission' | 'load_cases' | 'csv'

const SPEC_METRICS: Array<{ qty: string; unit: string; labelKey: I18nKey }> = [
  { qty: 'mass', unit: 'kg', labelKey: 'deck.spec.metric.mass' },
  { qty: 'span', unit: 'm', labelKey: 'deck.spec.metric.span' },
  { qty: 'area', unit: 'm²', labelKey: 'deck.spec.metric.area' },
  { qty: 'xcg', unit: 'm', labelKey: 'deck.spec.metric.xcg' },
  { qty: 'drag', unit: '1', labelKey: 'deck.spec.metric.drag' },
  { qty: 'static_margin', unit: '1', labelKey: 'deck.spec.metric.staticMargin' },
  { qty: 'mission_energy', unit: 'Wh', labelKey: 'deck.spec.metric.missionEnergy' },
  { qty: 'mission_fuel', unit: 'kg', labelKey: 'deck.spec.metric.missionFuel' },
  { qty: 'range', unit: 'km', labelKey: 'deck.spec.metric.range' },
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

function initSpecFields(editingSpec: LedgerSpec | null | undefined, specCount: number, sys: UnitSystem) {
  if (!editingSpec) {
    return {
      id: `req_mass_${specCount + 1}`,
      name: 'MTOW Limit',
      qty: 'mass',
      lower: '',
      upper: formatSiForInput(1200, 'kg', sys, 5),
      hard: true,
      source: 'user_input' as ProvenanceTag,
      geomId: '',
    }
  }
  return {
    id: editingSpec.id,
    name: editingSpec.name,
    qty: editingSpec.quantity,
    lower: editingSpec.lower != null ? formatSiForInput(editingSpec.lower, editingSpec.unit, sys, 6) : '',
    upper: editingSpec.upper != null ? formatSiForInput(editingSpec.upper, editingSpec.unit, sys, 6) : '',
    hard: editingSpec.hard,
    source: editingSpec.source_tag ?? ('user_input' as ProvenanceTag),
    geomId: editingSpec.geometry_id ?? '',
  }
}

function initMissionFields(m: LedgerMission | null | undefined, sys: UnitSystem) {
  if (!m) {
    return {
      name: 'Design Mission',
      prop: 'electric' as const,
      engine: 'piston' as const,
      propEff: '0.80',
      reserve: '0.15',
      energyWh: '12000',
      fuelKg: formatSiForInput(120, 'kg', sys, 5),
      clMax: '1.5',
      hoverDl: formatSiForInput(450, 'Pa', sys, 5),
      figureOfMerit: '0.75',
      tsfc: '',
      bsfc: '0.30',
      hybridRatio: '0.25',
      segments: defaultSegments(),
    }
  }
  const prop: 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered' =
    m.propulsion_type === 'electric' ||
    m.propulsion_type === 'fuel' ||
    m.propulsion_type === 'evtol' ||
    m.propulsion_type === 'hybrid' ||
    m.propulsion_type === 'unpowered'
      ? m.propulsion_type
      : 'electric'
  const engine: 'piston' | 'turboprop' | 'jet' =
    m.engine_type === 'piston' || m.engine_type === 'turboprop' || m.engine_type === 'jet'
      ? m.engine_type
      : 'piston'
  return {
    name: m.name || 'Design Mission',
    prop,
    engine,
    propEff: typeof m.propulsive_efficiency === 'number' ? String(m.propulsive_efficiency) : '0.80',
    reserve: typeof m.reserve_fraction === 'number' ? String(m.reserve_fraction) : '0.15',
    energyWh: typeof m.energy_available_wh === 'number' ? String(m.energy_available_wh) : '12000',
    fuelKg:
      typeof m.fuel_available_kg === 'number'
        ? formatSiForInput(m.fuel_available_kg, 'kg', sys, 5)
        : formatSiForInput(120, 'kg', sys, 5),
    clMax: typeof m.cl_max === 'number' ? String(m.cl_max) : '1.5',
    hoverDl:
      typeof m.hover_disk_loading_pa === 'number'
        ? formatSiForInput(m.hover_disk_loading_pa, 'Pa', sys, 5)
        : formatSiForInput(450, 'Pa', sys, 5),
    figureOfMerit: typeof m.figure_of_merit === 'number' ? String(m.figure_of_merit) : '0.75',
    tsfc: typeof m.tsfc_kg_n_hr === 'number' ? String(m.tsfc_kg_n_hr) : '',
    bsfc: typeof m.bsfc_kg_kw_hr === 'number' ? String(m.bsfc_kg_kw_hr) : '0.30',
    hybridRatio: typeof m.hybrid_power_ratio === 'number' ? String(m.hybrid_power_ratio) : '0.25',
    segments: Array.isArray(m.segments) && m.segments.length > 0 ? m.segments : defaultSegments(),
  }
}

function initLoadCaseDrafts(loadCases: LedgerLoadCase[] | null | undefined, sys: UnitSystem): LoadCaseDraft[] {
  return Array.isArray(loadCases) && loadCases.length > 0
    ? toLoadCaseDrafts(loadCases, sys)
    : defaultLoadCases(sys)
}

export function ConstraintsDrawers({
  drawer,
  projectId,
  specs,
  editingSpec,
  onClose,
}: {
  drawer: ConstraintsDrawerKind
  projectId: string | null
  specs: LedgerSpec[]
  editingSpec?: LedgerSpec | null
  onClose: () => void
}) {
  const t = useT()
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const importExternalCsv = useLedgerStore((s) => s.importExternalCsv)
  const unitSystem = useUnitStore((s) => s.system)
  const geoms = useStore((s) => s.tree?.geoms ?? [])

  const [formError, setFormError] = useState<string | null>(null)

  const [specId, setSpecId] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).id)
  const [specName, setSpecName] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).name)
  const [specQty, setSpecQty] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).qty)
  const [specLower, setSpecLower] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).lower)
  const [specUpper, setSpecUpper] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).upper)
  const [specHard, setSpecHard] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).hard)
  const [specSource, setSpecSource] = useState<ProvenanceTag>(() => initSpecFields(editingSpec, specs.length, unitSystem).source)
  const [specGeomId, setSpecGeomId] = useState(() => initSpecFields(editingSpec, specs.length, unitSystem).geomId)

  const [mName, setMName] = useState(() => initMissionFields(ledger?.mission, unitSystem).name)
  const [mProp, setMProp] = useState<'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'>(() => initMissionFields(ledger?.mission, unitSystem).prop)
  const [mEngine, setMEngine] = useState<'piston' | 'turboprop' | 'jet'>(() => initMissionFields(ledger?.mission, unitSystem).engine)
  const [mPropEff, setMPropEff] = useState(() => initMissionFields(ledger?.mission, unitSystem).propEff)
  const [mReserve, setMReserve] = useState(() => initMissionFields(ledger?.mission, unitSystem).reserve)
  const [mEnergyWh, setMEnergyWh] = useState(() => initMissionFields(ledger?.mission, unitSystem).energyWh)
  const [mFuelKg, setMFuelKg] = useState(() => initMissionFields(ledger?.mission, unitSystem).fuelKg)
  const [mClMax, setMClMax] = useState(() => initMissionFields(ledger?.mission, unitSystem).clMax)
  const [mHoverDl, setMHoverDl] = useState(() => initMissionFields(ledger?.mission, unitSystem).hoverDl)
  const [mFigureOfMerit, setMFigureOfMerit] = useState(() => initMissionFields(ledger?.mission, unitSystem).figureOfMerit)
  const [mTsfc, setMTsfc] = useState(() => initMissionFields(ledger?.mission, unitSystem).tsfc)
  const [mBsfc, setMBsfc] = useState(() => initMissionFields(ledger?.mission, unitSystem).bsfc)
  const [mHybridRatio, setMHybridRatio] = useState(() => initMissionFields(ledger?.mission, unitSystem).hybridRatio)
  const [mSegments, setMSegments] = useState<LedgerMissionSegment[]>(() => initMissionFields(ledger?.mission, unitSystem).segments)

  const [loadCaseDrafts, setLoadCaseDrafts] = useState<LoadCaseDraft[]>(() =>
    initLoadCaseDrafts(ledger?.load_cases, unitSystem),
  )

  const [csvName, setCsvName] = useState('wind_tunnel_polar')
  const [csvSource, setCsvSource] = useState('Engineer CSV Upload')
  const [csvXCol, setCsvXCol] = useState('CD')
  const [csvYCol, setCsvYCol] = useState('CL')
  const [csvText, setCsvText] = useState('Alpha,CL,CD\n0,0.12,0.024\n4,0.52,0.032\n8,0.90,0.056')

  // Clear inline validation error whenever drawer changes
  const formErrorKey = `${drawer}:${editingSpec?.id ?? ''}:${projectId ?? ''}`
  const [prevFormErrorKey, setPrevFormErrorKey] = useState(formErrorKey)
  if (formErrorKey !== prevFormErrorKey) {
    setPrevFormErrorKey(formErrorKey)
    setFormError(null)
  }

  // Convert bare numeric strings in place when unitSystem toggles without wiping unsaved edits.
  // Ordered BEFORE hydration blocks so simultaneous project+unit switches never double-convert.
  const [prevUnitSystem, setPrevUnitSystem] = useState<UnitSystem>(unitSystem)
  if (unitSystem !== prevUnitSystem) {
    const prev = prevUnitSystem
    setPrevUnitSystem(unitSystem)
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
  }

  // Hydrate or cleanly reset Spec drawer when editingSpec / projectId changes
  const [prevSpecHydrate, setPrevSpecHydrate] = useState<{ spec: LedgerSpec | null | undefined; projectId: string | null }>({
    spec: editingSpec,
    projectId,
  })
  if (prevSpecHydrate.spec !== editingSpec || prevSpecHydrate.projectId !== projectId) {
    setPrevSpecHydrate({ spec: editingSpec, projectId })
    const next = initSpecFields(editingSpec, specs.length, unitSystem)
    setSpecId(next.id)
    setSpecName(next.name)
    setSpecQty(next.qty)
    setSpecLower(next.lower)
    setSpecUpper(next.upper)
    setSpecHard(next.hard)
    setSpecSource(next.source)
    setSpecGeomId(next.geomId)
  }

  // Hydrate or cleanly reset Load Cases when project or ledger load_cases changes
  const [prevLoadCases, setPrevLoadCases] = useState<{ projectId: string | null; loadCases: LedgerLoadCase[] | undefined }>({
    projectId,
    loadCases: ledger?.load_cases,
  })
  if (prevLoadCases.projectId !== projectId || prevLoadCases.loadCases !== ledger?.load_cases) {
    setPrevLoadCases({ projectId, loadCases: ledger?.load_cases })
    setLoadCaseDrafts(initLoadCaseDrafts(ledger?.load_cases, unitSystem))
  }

  // Hydrate or cleanly reset Mission when project or ledger mission changes
  const [prevMission, setPrevMission] = useState<{ projectId: string | null; mission: LedgerMission | null | undefined }>({
    projectId,
    mission: ledger?.mission,
  })
  if (prevMission.projectId !== projectId || prevMission.mission !== ledger?.mission) {
    setPrevMission({ projectId, mission: ledger?.mission })
    const next = initMissionFields(ledger?.mission, unitSystem)
    setMName(next.name)
    setMProp(next.prop)
    setMEngine(next.engine)
    setMPropEff(next.propEff)
    setMReserve(next.reserve)
    setMEnergyWh(next.energyWh)
    setMFuelKg(next.fuelKg)
    setMClMax(next.clMax)
    setMHoverDl(next.hoverDl)
    setMFigureOfMerit(next.figureOfMerit)
    setMTsfc(next.tsfc)
    setMBsfc(next.bsfc)
    setMHybridRatio(next.hybridRatio)
    setMSegments(next.segments)
  }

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
        err: t('deck.constraints.err.invalidBound', {
          label,
          raw,
          unit: displayUnit(metric.unit, unitSystem),
        }),
      }
    }

    const loRes = parseBound(specLower, t('deck.constraints.lowerBound'))
    if (!loRes.ok) {
      setFormError(loRes.err)
      return
    }
    const hiRes = parseBound(specUpper, t('deck.constraints.upperBound'))
    if (!hiRes.ok) {
      setFormError(hiRes.err)
      return
    }
    if (loRes.value === null && hiRes.value === null) {
      setFormError(t('deck.constraints.err.boundRequired'))
      return
    }
    if (loRes.value !== null && hiRes.value !== null && loRes.value > hiRes.value) {
      setFormError(t('deck.constraints.err.lowerGtUpper'))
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
      setFormError(t('deck.constraints.err.reserveRange'))
      return
    }
    const clVal = parseFiniteOrNull(mClMax)
    if (clVal === null || clVal <= 0.3 || clVal > 6) {
      setFormError(t('deck.constraints.err.clMaxRange'))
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
        setFormError(t('deck.constraints.err.propEffRange'))
        return
      }
      missionPayload.propulsive_efficiency = effVal
    }

    if (mProp === 'fuel' || mProp === 'hybrid') {
      const parsedFuel = parseToSi(mFuelKg, 'kg', unitSystem)
      if (!parsedFuel || parsedFuel.siValue <= 0) {
        setFormError(t('deck.constraints.err.invalidFuel'))
        return
      }
      missionPayload.engine_type = mEngine
      missionPayload.fuel_available_kg = parsedFuel.siValue
      if (mEngine === 'jet') {
        if (mTsfc.trim()) {
          const tsfcVal = parseFiniteOrNull(mTsfc)
          if (tsfcVal === null || tsfcVal <= 0.01 || tsfcVal > 2.0) {
            setFormError(t('deck.constraints.err.tsfcRange'))
            return
          }
          missionPayload.tsfc_kg_n_hr = tsfcVal
        }
      } else if (mBsfc.trim()) {
        const bsfcVal = parseFiniteOrNull(mBsfc)
        if (bsfcVal === null || bsfcVal <= 0.05 || bsfcVal > 2.0) {
          setFormError(t('deck.constraints.err.bsfcRange'))
          return
        }
        missionPayload.bsfc_kg_kw_hr = bsfcVal
      }
    }

    if (mProp === 'hybrid') {
      const energyVal = parseFiniteOrNull(mEnergyWh)
      const ratioVal = parseFiniteOrNull(mHybridRatio)
      if (energyVal === null || energyVal <= 0) {
        setFormError(t('deck.constraints.err.invalidEnergy'))
        return
      }
      if (ratioVal === null || ratioVal < 0 || ratioVal > 0.95) {
        setFormError(t('deck.constraints.err.hybridRatioRange'))
        return
      }
      missionPayload.energy_available_wh = energyVal
      missionPayload.hybrid_power_ratio = ratioVal
    } else if (mProp === 'electric' || mProp === 'evtol') {
      const energyVal = parseFiniteOrNull(mEnergyWh)
      if (energyVal === null || energyVal <= 0) {
        setFormError(t('deck.constraints.err.invalidEnergy'))
        return
      }
      missionPayload.energy_available_wh = energyVal
      if (mProp === 'evtol') {
        const parsedDl = parseToSi(mHoverDl, 'Pa', unitSystem)
        const fmVal = parseFiniteOrNull(mFigureOfMerit)
        if (!parsedDl || parsedDl.siValue <= 50 || parsedDl.siValue > 5000) {
          setFormError(
            t('deck.constraints.err.hoverDlRange', {
              minPsf: formatSiForInput(50, 'Pa', 'imperial', 3),
              maxPsf: formatSiForInput(5000, 'Pa', 'imperial', 3),
            }),
          )
          return
        }
        if (fmVal === null || fmVal <= 0.2 || fmVal > 1.0) {
          setFormError(t('deck.constraints.err.fmRange'))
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
          setFormError(t('deck.constraints.err.invalidLoadMass', { name, raw: massTrim }))
          return
        }
        primaryMass = parsedM.siValue
      }
      let primaryX = 0
      if (xTrim) {
        const parsedX = parseToSi(xTrim, 'm', unitSystem)
        if (!parsedX) {
          setFormError(t('deck.constraints.err.invalidLoadX', { name, raw: xTrim }))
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
          <label className="deck-field"><span>{t('deck.common.name')}</span><input className="deck-input" data-testid="spec-name-input" value={specName} onChange={(e) => setSpecName(e.target.value)} /></label>
          <label className="deck-field">
            <span>{t('deck.spec.quantity')}</span>
            <select className="deck-input" data-testid="spec-qty-select" value={specQty} onChange={(e) => setSpecQty(e.target.value)}>
              {SPEC_METRICS.map((m) => {
                const label = m.unit === '1' ? t(m.labelKey) : t(m.labelKey, { unit: displayUnit(m.unit, unitSystem) })
                return <option key={m.qty} value={m.qty}>{label}</option>
              })}
            </select>
          </label>
          <label className="deck-field"><span>{t('deck.spec.lowerLabel', { unit: activeUnit })}</span><input className="deck-input" data-testid="spec-lower-input" type="text" inputMode="decimal" placeholder={`e.g. 10 ${activeUnit}`} value={specLower} onChange={(e) => setSpecLower(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.spec.upperLabel', { unit: activeUnit })}</span><input className="deck-input" data-testid="spec-upper-input" type="text" inputMode="decimal" placeholder={`e.g. 1200 ${activeUnit}`} value={specUpper} onChange={(e) => setSpecUpper(e.target.value)} /></label>
          <label className="deck-field">
            <span>{t('deck.spec.provenance')}</span>
            <select className="deck-input" data-testid="spec-source-select" value={specSource} onChange={(e) => setSpecSource(e.target.value as ProvenanceTag)}>
              <option value="user_input">{t('provenance.userFull')}</option>
              <option value="verified_prior">{t('provenance.priorFull')}</option>
              <option value="explicit_assumption">{t('provenance.assumptionFull')}</option>
              <option value="native_evidence">{t('provenance.nativeFull')}</option>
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
            <span>{t('deck.spec.hardGate')}</span>
          </label>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="spec-save-btn" onClick={() => void handleAddSpec()}>
            {saving ? t('deck.common.saving') : editingSpec ? t('deck.spec.updateBtn') : t('deck.spec.saveBtn')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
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
          <label className="deck-field"><span>{t('deck.mission.name')}</span><input className="deck-input" data-testid="mission-name-input" value={mName} onChange={(e) => setMName(e.target.value)} /></label>
          <label className="deck-field">
            <span>{t('deck.mission.propulsion')}</span>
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
              <span>{t('deck.mission.propEff')}</span>
              <input className="deck-input" data-testid="mission-prop-eff-input" type="number" step="0.02" value={mPropEff} onChange={(e) => setMPropEff(e.target.value)} />
            </label>
          )}
          {(mProp === 'fuel' || mProp === 'hybrid') && (
            <>
              <label className="deck-field">
                <span>{t('deck.common.engine')}</span>
                <select className="deck-input" value={mEngine} onChange={(e) => setMEngine(e.target.value as 'piston' | 'turboprop' | 'jet')}>
                  <option value="piston">Piston</option>
                  <option value="turboprop">Turboprop</option>
                  <option value="jet">Jet</option>
                </select>
              </label>
              <label className="deck-field"><span>{t('deck.mission.fuelAvailable', { unit: displayUnit('kg', unitSystem) })}</span><input className="deck-input" type="text" inputMode="decimal" value={mFuelKg} onChange={(e) => setMFuelKg(e.target.value)} /></label>
              {mEngine === 'jet' ? (
                <label className="deck-field"><span>TSFC (kg/N/hr)</span><input className="deck-input" type="number" step="0.01" placeholder="0.08" value={mTsfc} onChange={(e) => setMTsfc(e.target.value)} /></label>
              ) : (
                <label className="deck-field"><span>BSFC (kg/kW/hr)</span><input className="deck-input" type="number" step="0.02" value={mBsfc} onChange={(e) => setMBsfc(e.target.value)} /></label>
              )}
              {mProp === 'hybrid' && (
                <label className="deck-field"><span>{t('deck.mission.hybridRatio')}</span><input className="deck-input" type="number" step="0.05" value={mHybridRatio} onChange={(e) => setMHybridRatio(e.target.value)} /></label>
              )}
            </>
          )}
          {(mProp === 'electric' || mProp === 'evtol' || mProp === 'hybrid') && (
            <label className="deck-field"><span>{t('deck.mission.energyAvailable')}</span><input className="deck-input" type="number" value={mEnergyWh} onChange={(e) => setMEnergyWh(e.target.value)} /></label>
          )}
          {mProp === 'evtol' && (
            <>
              <label className="deck-field"><span>{t('deck.mission.diskLoad', { unit: displayUnit('Pa', unitSystem) })}</span><input className="deck-input" type="text" inputMode="decimal" value={mHoverDl} onChange={(e) => setMHoverDl(e.target.value)} /></label>
              <label className="deck-field"><span>{t('deck.mission.figureOfMerit')}</span><input className="deck-input" type="number" step="0.02" value={mFigureOfMerit} onChange={(e) => setMFigureOfMerit(e.target.value)} /></label>
            </>
          )}
          <label className="deck-field"><span>{t('deck.mission.reserveFrac')}</span><input className="deck-input" type="number" step="0.05" value={mReserve} onChange={(e) => setMReserve(e.target.value)} /></label>
          <label className="deck-field"><span>CLmax</span><input className="deck-input" type="number" step="0.05" value={mClMax} onChange={(e) => setMClMax(e.target.value)} /></label>
        </div>
        <div className="deck-segments-list">
          <div className="deck-card-sub" style={{ fontSize: 10 }}>
            {t('deck.mission.segmentsHint')}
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
            {t('deck.mission.addSegment')}
          </Button>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="mission-save-btn" onClick={() => void handleSaveMission()}>
            {saving ? t('deck.common.saving') : t('deck.mission.saveBtn')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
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
          {t('deck.loadCases.hint', { massUnit: massU, lenUnit: lenU })}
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
            {t('deck.loadCases.addBtn')}
          </Button>
        </div>
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="load-cases-save-btn" onClick={() => void handleSaveLoadCases()}>
            {saving ? t('deck.common.saving') : t('deck.loadCases.saveBtn')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  if (drawer === 'csv') {
    return (
      <div className="deck-drawer" data-testid="csv-import-drawer">
        <div className="deck-form-grid">
          <label className="deck-field"><span>{t('deck.csv.curveName')}</span><input className="deck-input" value={csvName} onChange={(e) => setCsvName(e.target.value)} /></label>
          <label className="deck-field"><span>{t('deck.csv.source')}</span><input className="deck-input" value={csvSource} onChange={(e) => setCsvSource(e.target.value)} /></label>
          <label className="deck-field"><span>X Column</span><input className="deck-input" value={csvXCol} onChange={(e) => setCsvXCol(e.target.value)} /></label>
          <label className="deck-field"><span>Y Column</span><input className="deck-input" value={csvYCol} onChange={(e) => setCsvYCol(e.target.value)} /></label>
        </div>
        <textarea className="deck-textarea" rows={4} value={csvText} onChange={(e) => setCsvText(e.target.value)} />
        <div className="deck-drawer-actions">
          <Button size="xs" variant="primary" disabled={saving} data-testid="csv-import-submit" onClick={() => void handleImportCsv()}>
            {t('deck.csv.importBtn')}
          </Button>
          <Button size="xs" variant="ghost" onClick={onClose}>{t('deck.common.cancel')}</Button>
        </div>
      </div>
    )
  }

  return null
}
