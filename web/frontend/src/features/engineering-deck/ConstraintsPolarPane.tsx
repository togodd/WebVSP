/**
 * Constraints & Polar Pane (C1–C3):
 * - Enforces the Honest Baseline rule: NEVER fabricates live aerodynamic numbers after manual edits.
 * - Full non-AI editors for Requirement Specs (with provenance tags), Mission Profile, and External CSV import.
 * - Sidecar `.polar` & `.history` auto-fetch with interactive Polar SVG, Convergence Residual SVG, and CSV/SVG export.
 * - Gate statuses are strictly hash-aligned via evaluateHashAlignedGate.
 */
import { useEffect, useRef, useState } from 'react'
import { useCandidateView } from '../../agent/candidateView'
import { useAgent } from '../../agent/store'
import type {
  LedgerMissionSegment,
  LedgerSpec,
  ProvenanceTag,
} from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useRelayStore } from '../../domain/relay/relayStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import { artifactRawUrl } from '../../kernel/transport/candidateArtifacts'
import { evaluateHashAlignedGate } from '../../kernel/transport/contractAdapter'
import { useStore } from '../../store'
import { parseHistory, parsePolar, type HistoryCase, type Polar } from '../../viewer/adb'
import { useViewer } from '../../viewer/store'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { FidelityDisclosure } from './FidelityDisclosure'
import { ProvenanceBadge } from './ProvenanceBadge'

function fmtVal(v: unknown, unit = ''): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return `${Number(v.toPrecision(4))}${unit ? ` ${unit}` : ''}`
}

function isGeometryQuantity(quantity: string): boolean {
  return /(span|bref|chord|area|sref|length|diameter|aspect|ar|sweep|dihedral|mac)/i.test(quantity)
}

const SPEC_METRICS: Array<{ qty: string; unit: string; zh: string; en: string }> = [
  { qty: 'mass', unit: 'kg', zh: '质量 (mass)', en: 'Mass (kg)' },
  { qty: 'span', unit: 'm', zh: '翼展 (span)', en: 'Span (m)' },
  { qty: 'area', unit: 'm²', zh: '翼面积 (area)', en: 'Area (m²)' },
  { qty: 'xcg', unit: 'm', zh: '纵向重心 (xcg)', en: 'X CG (m)' },
  { qty: 'drag', unit: '1', zh: '总阻系数 (drag)', en: 'Drag CD' },
  { qty: 'static_margin', unit: '1', zh: '静裕度 (static_margin)', en: 'Static Margin' },
  { qty: 'mission_energy', unit: 'Wh', zh: '任务能耗 (mission_energy)', en: 'Mission Energy (Wh)' },
]

export function ConstraintsPolarPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const projectId = useAgent((s) => s.projectId)
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const error = useLedgerStore((s) => s.error)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const importExternalCsv = useLedgerStore((s) => s.importExternalCsv)
  const unitSystem = useUnitStore((s) => s.system)
  const candDigest = useCandidateView((s) => s.digest)
  const candOpened = useCandidateView((s) => s.opened)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const viewerPolar = useViewer((s) => s.polar)
  const geoms = useStore((s) => s.tree?.geoms ?? [])

  const polarCardRef = useRef<HTMLDivElement>(null)
  const historyCardRef = useRef<HTMLDivElement>(null)

  const [drawer, setDrawer] = useState<'none' | 'spec' | 'mission' | 'csv'>('none')
  // Sidecar polar & convergence history fallback when viewer has no open .adb
  const [sidecarPolar, setSidecarPolar] = useState<Polar | null>(null)
  const [historyCases, setHistoryCases] = useState<HistoryCase[]>([])

  // Add Spec form state
  const [specId, setSpecId] = useState('req_mass_1')
  const [specName, setSpecName] = useState('MTOW Limit')
  const [specQty, setSpecQty] = useState('mass')
  const [specLower, setSpecLower] = useState('')
  const [specUpper, setSpecUpper] = useState('1200')
  const [specHard, setSpecHard] = useState(true)
  const [specSource, setSpecSource] = useState<ProvenanceTag>('user_input')
  const [specGeomId, setSpecGeomId] = useState('')

  // Mission Editor form state
  const [mName, setMName] = useState('Design Mission')
  const [mProp, setMProp] = useState<'electric' | 'fuel' | 'evtol'>('electric')
  const [mEngine, setMEngine] = useState<'piston' | 'turboprop' | 'jet'>('piston')
  const [mReserve, setMReserve] = useState('0.15')
  const [mEnergyWh, setMEnergyWh] = useState('12000')
  const [mFuelKg, setMFuelKg] = useState('120')
  const [mClMax, setMClMax] = useState('1.5')
  const [mSegments, setMSegments] = useState<LedgerMissionSegment[]>([
    { name: 'Climb', altitude_m: 1000, speed_m_s: 35, climb_m_s: 3, duration_s: 300, kind: 'climb' },
    { name: 'Cruise', altitude_m: 2000, speed_m_s: 55, climb_m_s: 0, duration_s: 3600, kind: 'cruise' },
  ])

  // External CSV form state
  const [csvName, setCsvName] = useState('wind_tunnel_polar')
  const [csvSource, setCsvSource] = useState('Engineer CSV Upload')
  const [csvXCol, setCsvXCol] = useState('CD')
  const [csvYCol, setCsvYCol] = useState('CL')
  const [csvText, setCsvText] = useState('Alpha,CL,CD\n0,0.12,0.024\n4,0.52,0.032\n8,0.90,0.056')

  // Hydrate mission editor when ledger mission changes
  useEffect(() => {
    const m = ledger?.mission
    if (!m) return
    setMName(m.name || 'Design Mission')
    if (m.propulsion_type === 'electric' || m.propulsion_type === 'fuel' || m.propulsion_type === 'evtol') {
      setMProp(m.propulsion_type)
    }
    if (m.engine_type === 'piston' || m.engine_type === 'turboprop' || m.engine_type === 'jet') {
      setMEngine(m.engine_type)
    }
    if (typeof m.reserve_fraction === 'number') setMReserve(String(m.reserve_fraction))
    if (typeof m.energy_available_wh === 'number') setMEnergyWh(String(m.energy_available_wh))
    if (typeof m.fuel_available_kg === 'number') setMFuelKg(String(m.fuel_available_kg))
    if (typeof m.cl_max === 'number') setMClMax(String(m.cl_max))
    if (Array.isArray(m.segments) && m.segments.length > 0) setMSegments(m.segments)
  }, [ledger?.mission])

  // Auto-fetch Sidecar .polar & .history artifacts from ledger.buildup
  const polarRef = ledger?.buildup?.polar_artifact_ref ?? null
  const historyRef = ledger?.buildup?.history_artifact_ref ?? null
  useEffect(() => {
    let cancelled = false
    if (!projectId || !polarRef) {
      setSidecarPolar(null)
    } else {
      fetch(artifactRawUrl(projectId, polarRef), { cache: 'no-store' })
        .then((r) => (r.ok ? r.text() : ''))
        .then((txt) => {
          if (!cancelled) setSidecarPolar(txt ? parsePolar(txt) : null)
        })
        .catch(() => {
          if (!cancelled) setSidecarPolar(null)
        })
    }
    if (!projectId || !historyRef) {
      setHistoryCases([])
    } else {
      fetch(artifactRawUrl(projectId, historyRef), { cache: 'no-store' })
        .then((r) => (r.ok ? r.text() : ''))
        .then((txt) => {
          if (!cancelled) setHistoryCases(txt ? parseHistory(txt) : [])
        })
        .catch(() => {
          if (!cancelled) setHistoryCases([])
        })
    }
    return () => {
      cancelled = true
    }
  }, [projectId, polarRef, historyRef])

  const polar = viewerPolar ?? sidecarPolar

  const hasManualDrift = Boolean(
    previewDiff &&
      ((previewDiff.changed_parms?.length ?? 0) > 0 ||
        (previewDiff.added_geoms?.length ?? 0) > 0 ||
        (previewDiff.removed_geoms?.length ?? 0) > 0),
  )

  const activeCandSha = candSnapshot && !candOpened ? candDigest : null
  const gate = evaluateHashAlignedGate(ledger, activeCandSha, zh)
  const specs = Object.values(ledger?.specs ?? {})

  const handleAddSpec = async () => {
    if (!projectId) return
    const metric = SPEC_METRICS.find((m) => m.qty === specQty) ?? SPEC_METRICS[0]
    const cleanId = specId.trim().replace(/[^A-Za-z0-9_-]/g, '_') || `req_${Date.now()}`
    const lo = specLower.trim() === '' ? null : Number(specLower)
    const hi = specUpper.trim() === '' ? null : Number(specUpper)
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
      newSpec.condition = { mach: 0.18, reynolds: 1e6, beta_deg: 0, alpha_deg: 4 }
    }
    const existingSpecs = specs.filter((s) => s.id !== cleanId)
    const res = await updateLedger(projectId, { specs: [...existingSpecs, newSpec] })
    if (res) {
      setSpecId(`req_${specQty}_${existingSpecs.length + 2}`)
      setDrawer('none')
    }
  }

  const handleDeleteSpec = async (removeId: string) => {
    if (!projectId) return
    const nextSpecs = specs.filter((s) => s.id !== removeId)
    await updateLedger(projectId, { specs: nextSpecs })
  }

  const handleSaveMission = async () => {
    if (!projectId) return
    const missionPayload: Record<string, unknown> = {
      name: mName.trim() || 'Design Mission',
      propulsion_type: mProp,
      reserve_fraction: Math.min(0.95, Math.max(0, Number(mReserve) || 0.15)),
      segments: mSegments,
      cl_max: Number(mClMax) > 0 ? Number(mClMax) : 1.5,
      assumption_source: 'Engineer Mission Editor',
    }
    if (mProp === 'fuel') {
      missionPayload.engine_type = mEngine
      missionPayload.fuel_available_kg = Math.max(1, Number(mFuelKg) || 100)
    } else {
      missionPayload.energy_available_wh = Math.max(10, Number(mEnergyWh) || 10000)
    }
    const res = await updateLedger(projectId, { mission: missionPayload })
    if (res) setDrawer('none')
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
    if (res) setDrawer('none')
  }

  // Real VSPAERO 3.55 .polar files emit CLtot/CDtot (or CLwtot/CDwtot); legacy/compact tables may use CL/CD.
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

  const ledgerPolarPts = viewerPolarPts.length
    ? viewerPolarPts
    : (ledger?.tradeoff?.verified_candidates ?? [])
        .filter((c) => typeof c.native_cl === 'number' && typeof c.native_cd_total === 'number')
        .map((c, idx) => ({ cl: c.native_cl!, cd: c.native_cd_total!, alpha: idx }))

  const buildupPoint =
    !ledgerPolarPts.length &&
    typeof ledger?.buildup?.lift === 'number' &&
    typeof ledger?.buildup?.drag?.total === 'number'
      ? {
          cl: ledger.buildup.lift,
          cd: ledger.buildup.drag.total,
          ld: ledger.buildup.drag.total > 1e-6 ? ledger.buildup.lift / ledger.buildup.drag.total : null,
          res: ledger.buildup.log10_max_residual ?? null,
        }
      : null

  const polarPts = ledgerPolarPts
  const unconverged =
    candSnapshot?.convergence?.grade === 'unconverged' || candSnapshot?.convergence?.grade === 'invalid'

  return (
    <div className="deck-pane-stack" data-testid="constraints-polar-pane">
      <ClosureChecklistBar />

      {/* Non-AI Engineering Action Toolbar */}
      {projectId && (
        <div className="deck-action-bar">
          <Button
            size="xs"
            variant={drawer === 'spec' ? 'primary' : 'ghost'}
            data-testid="deck-open-add-spec"
            onClick={() => setDrawer(drawer === 'spec' ? 'none' : 'spec')}
          >
            {zh ? '+ 添加约束指标' : '+ Add Spec'}
          </Button>
          <Button
            size="xs"
            variant={drawer === 'mission' ? 'primary' : 'ghost'}
            data-testid="deck-open-mission-editor"
            onClick={() => setDrawer(drawer === 'mission' ? 'none' : 'mission')}
          >
            {zh ? '编辑任务剖面' : 'Mission Profile'}
          </Button>
          <Button
            size="xs"
            variant={drawer === 'csv' ? 'primary' : 'ghost'}
            data-testid="deck-open-csv-import"
            onClick={() => setDrawer(drawer === 'csv' ? 'none' : 'csv')}
          >
            {zh ? '导入外部 CSV 曲线' : 'Import External CSV'}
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
                    return [s.id, s.name, s.quantity, s.unit, s.lower ?? '', s.upper ?? '', s.hard, s.source_tag ?? 'user_input', ev?.status ?? 'unverified', ev?.value ?? '']
                  }),
                  'engineering-specs.csv',
                )
              }
            >
              {zh ? '导出指标 CSV' : 'Export Specs CSV'}
            </Button>
          )}
          {ledger?.mission_closure && (
            <span className="deck-card-sub" style={{ marginLeft: 'auto' }} data-testid="mission-closure-pill">
              {zh ? '任务闭合' : 'Mission'}: <strong>{ledger.mission_closure.status}</strong>
              {typeof ledger.mission_closure.range_km === 'number' ? ` · ${ledger.mission_closure.range_km.toFixed(1)} km` : ''}
            </span>
          )}
        </div>
      )}

      {error && <div className="deck-error" style={{ margin: '0 12px' }}>{error}</div>}

      {/* Inline Collapsible Editors (Zero-AI CRUD) */}
      {drawer === 'spec' && (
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
            <label className="deck-field"><span>{zh ? '下限 (≥)' : 'Lower (≥)'}</span><input className="deck-input" data-testid="spec-lower-input" type="number" step="any" value={specLower} onChange={(e) => setSpecLower(e.target.value)} /></label>
            <label className="deck-field"><span>{zh ? '上限 (≤)' : 'Upper (≤)'}</span><input className="deck-input" data-testid="spec-upper-input" type="number" step="any" value={specUpper} onChange={(e) => setSpecUpper(e.target.value)} /></label>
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
            <Button size="xs" variant="ghost" onClick={() => setDrawer('none')}>{zh ? '取消' : 'Cancel'}</Button>
          </div>
        </div>
      )}

      {drawer === 'mission' && (
        <div className="deck-drawer" data-testid="mission-editor-drawer">
          <div className="deck-form-grid">
            <label className="deck-field"><span>{zh ? '任务名称' : 'Mission Name'}</span><input className="deck-input" data-testid="mission-name-input" value={mName} onChange={(e) => setMName(e.target.value)} /></label>
            <label className="deck-field">
              <span>{zh ? '动力体制' : 'Propulsion'}</span>
              <select className="deck-input" value={mProp} onChange={(e) => setMProp(e.target.value as 'electric' | 'fuel' | 'evtol')}>
                <option value="electric">Electric</option>
                <option value="fuel">Fuel</option>
                <option value="evtol">eVTOL</option>
              </select>
            </label>
            {mProp === 'fuel' ? (
              <>
                <label className="deck-field">
                  <span>{zh ? '发动机' : 'Engine'}</span>
                  <select className="deck-input" value={mEngine} onChange={(e) => setMEngine(e.target.value as 'piston' | 'turboprop' | 'jet')}>
                    <option value="piston">Piston</option>
                    <option value="turboprop">Turboprop</option>
                    <option value="jet">Jet</option>
                  </select>
                </label>
                <label className="deck-field"><span>{zh ? '可用燃油 (kg)' : 'Fuel (kg)'}</span><input className="deck-input" type="number" value={mFuelKg} onChange={(e) => setMFuelKg(e.target.value)} /></label>
              </>
            ) : (
              <label className="deck-field"><span>{zh ? '可用电能 (Wh)' : 'Energy (Wh)'}</span><input className="deck-input" type="number" value={mEnergyWh} onChange={(e) => setMEnergyWh(e.target.value)} /></label>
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
                <input className="deck-input deck-num-sm" type="number" title="Altitude (m)" value={seg.altitude_m} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, altitude_m: Number(e.target.value) || 0 } : s)))} />
                <input className="deck-input deck-num-sm" type="number" title="Speed (m/s)" value={seg.speed_m_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, speed_m_s: Number(e.target.value) || 0 } : s)))} />
                <input className="deck-input deck-num-sm" type="number" title="Climb (m/s)" value={seg.climb_m_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, climb_m_s: Number(e.target.value) || 0 } : s)))} />
                <input className="deck-input deck-num-sm" type="number" title="Duration (s)" value={seg.duration_s} onChange={(e) => setMSegments((prev) => prev.map((s, i) => (i === idx ? { ...s, duration_s: Number(e.target.value) || 60 } : s)))} />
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
            <Button size="xs" variant="ghost" onClick={() => setDrawer('none')}>{zh ? '取消' : 'Cancel'}</Button>
          </div>
        </div>
      )}

      {drawer === 'csv' && (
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
            <Button size="xs" variant="ghost" onClick={() => setDrawer('none')}>{zh ? '取消' : 'Cancel'}</Button>
          </div>
        </div>
      )}

      {/* Main 2-column grid */}
      <div className="deck-pane-grid">
        {/* Left: Honest Baseline vs Target Constraints Table */}
        <div className="deck-card">
          <div className="deck-card-head">
            <span>{zh ? '设计约束门禁' : 'Design Specification Gate'}</span>
            <span className="deck-card-sub">
              {gate.alignment === 'pending_verification'
                ? zh
                  ? '当前候选快照与账本哈希未对齐 · 门禁待复核'
                  : 'Candidate hash mismatch · Pending verification'
                : hasManualDrift
                  ? zh
                    ? '模型已手改 · 未重跑气动前气动基线标为 —'
                    : 'Manual edits detected · Aero baseline unverified (—)'
                  : ledger?.baseline?.snapshot_sha256
                    ? `sha:${ledger.baseline.snapshot_sha256.slice(0, 8)}`
                    : zh
                      ? '未绑定冻结基线'
                      : 'No frozen baseline'}
            </span>
          </div>

          {specs.length === 0 ? (
            <div className="deck-empty">
              {zh
                ? '暂未设定工程约束指标。点击上方“+ 添加约束指标”直接录入，或在右侧 AI 协同面板输入设计目标。'
                : 'No engineering specs defined yet. Click "+ Add Spec" above or describe targets in the AI Copilot.'}
            </div>
          ) : (
            <table className="spec-table">
              <thead>
                <tr>
                  <th>{zh ? '指标' : 'Spec'}</th>
                  <th>{zh ? '目标范围' : 'Target'}</th>
                  <th>{zh ? '基线' : 'Baseline'}</th>
                  <th>{zh ? '来源' : 'Source'}</th>
                  <th>{zh ? '门禁状态' : 'Gate'}</th>
                  {projectId && <th />}
                </tr>
              </thead>
              <tbody>
                {specs.map((spec: LedgerSpec) => {
                  const ev = ledger?.evidence[spec.id]
                  const primaryVal = typeof ev?.value === 'number' ? ev.value : undefined
                  // Never fabricate live aerodynamic values when manual edits invalidated the baseline solve
                  const aeroDrifted = hasManualDrift && !isGeometryQuantity(spec.quantity)
                  const convVal =
                    primaryVal !== undefined ? convertFromSi(primaryVal, spec.unit, unitSystem) : undefined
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
                      ? { cls: 'is-pending', text: zh ? '待复核' : 'Pending' }
                      : ev?.status === 'pass'
                        ? { cls: 'is-pass', text: zh ? '通过' : 'Pass' }
                        : ev?.status === 'fail'
                          ? { cls: 'is-fail', text: zh ? '超限' : 'Fail' }
                          : { cls: 'is-neutral', text: zh ? '未测' : 'Unverified' }

                  return (
                    <tr key={spec.id} data-testid={`spec-row-${spec.id}`}>
                      <td>{spec.name}</td>
                      <td className="num">{targetText}</td>
                      <td className="num">{shownBaseline}</td>
                      <td>
                        <ProvenanceBadge tag={spec.source_tag ?? 'user_input'} zh={zh} />
                      </td>
                      <td>
                        <span className={`spec-badge ${badge.cls}`}>{badge.text}</span>
                      </td>
                      {projectId && (
                        <td>
                          <button
                            type="button"
                            className="deck-icon-del"
                            title={zh ? '删除指标' : 'Remove spec'}
                            aria-label={`Remove ${spec.name}`}
                            onClick={() => void handleDeleteSpec(spec.id)}
                          >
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

        {/* Right: CL-CD Polar SVG + Sidecar Convergence Residual SVG */}
        <div className="deck-right-col">
          <div className="deck-card" ref={polarCardRef}>
            <div className="deck-card-head">
              <span>{zh ? '升阻极曲线 (CL – CD)' : 'Drag Polar (CL – CD)'}</span>
              <div className="deck-export-btns">
                {unconverged && (
                  <span className="spec-badge is-fail">{zh ? '求解未收敛' : 'Unconverged'}</span>
                )}
                {polarPts.length >= 2 && (
                  <>
                    <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(polarCardRef.current, 'drag-polar.svg')}>SVG</Button>
                    <Button
                      size="xs"
                      variant="ghost"
                      onClick={() =>
                        downloadCsv(
                          ['Alpha_deg', 'CL', 'CD', 'L_D'],
                          polarPts.map((p) => [p.alpha, p.cl, p.cd, p.cd > 1e-6 ? p.cl / p.cd : '']),
                          'drag-polar.csv',
                        )
                      }
                    >
                      CSV
                    </Button>
                  </>
                )}
              </div>
            </div>

            {polarPts.length >= 2 ? (
              <PolarSvg points={polarPts} />
            ) : buildupPoint ? (
              <div className="deck-empty" style={{ textAlign: 'left', fontFamily: 'var(--font-mono)' }}>
                <div>{zh ? '账本已验证气动单点基线：' : 'Verified ledger aero baseline:'}</div>
                <div style={{ marginTop: 6, color: 'var(--text-primary)' }}>
                  CL = {buildupPoint.cl.toFixed(3)} · CD = {buildupPoint.cd.toFixed(4)}
                  {buildupPoint.ld != null ? ` · L/D = ${buildupPoint.ld.toFixed(2)}` : ''}
                  {buildupPoint.res != null ? ` · log10(res) = ${buildupPoint.res.toFixed(2)}` : ''}
                </div>
              </div>
            ) : (
              <div className="deck-empty">
                {zh
                  ? '运行 VSPAERO 扫攻角或在左侧打开 .adb 气动结果文件后，此处显示实测极曲线。'
                  : 'Run a VSPAERO sweep or open an .adb result to display the measured drag polar.'}
              </div>
            )}
            <FidelityDisclosure fidelity={ledger?.buildup?.fidelity} zh={zh} compact />
          </div>

          {historyCases.length > 0 && (
            <div className="deck-card" ref={historyCardRef} data-testid="vspaero-convergence-card">
              <div className="deck-card-head">
                <span>{zh ? 'VSPAERO 收敛残差历史 (.history)' : 'VSPAERO Convergence History (.history)'}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(historyCardRef.current, 'vspaero-convergence.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Case', 'Alpha_deg', 'Iter', 'CL', 'CD', 'Log10_L2_Res', 'Log10_Max_Res'],
                        historyCases.flatMap((c) =>
                          c.points.map((p) => [c.caseNumber, c.alpha, p.iter, p.cl, p.cd, p.l2Residual ?? '', p.maxResidual ?? '']),
                        ),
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
                <span>{zh ? '已导入外部曲线' : 'Imported External Curves'}</span>
              </div>
              <table className="spec-table">
                <thead>
                  <tr>
                    <th>{zh ? '名称' : 'Name'}</th>
                    <th>X / Y</th>
                    <th>{zh ? '点数' : 'Rows'}</th>
                    <th>{zh ? '来源' : 'Source'}</th>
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

function PolarSvg({ points }: { points: Array<{ cl: number; cd: number; alpha: number }> }) {
  const w = 320
  const h = 148
  const pad = { l: 36, r: 12, t: 12, b: 24 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const cds = points.map((p) => p.cd)
  const cls = points.map((p) => p.cl)
  const xMin = Math.min(...cds) * 0.92
  const xMax = Math.max(...cds) * 1.08 + 1e-4
  const yMin = Math.min(...cls) - 0.05
  const yMax = Math.max(...cls) + 0.05

  const sx = (cd: number) => pad.l + ((cd - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  const sy = (cl: number) => pad.t + ph - ((cl - yMin) / Math.max(1e-6, yMax - yMin)) * ph

  const d = points
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(p.cd).toFixed(1)},${sy(p.cl).toFixed(1)}`)
    .join(' ')

  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: 148 }}>
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="var(--border-default)" />
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="var(--border-default)" />
      <path d={d} fill="none" stroke="var(--accent)" strokeWidth="1.8" />
      {points.map((p, idx) => (
        <circle key={idx} cx={sx(p.cd)} cy={sy(p.cl)} r="2.6" fill="var(--accent)">
          <title>{`α=${p.alpha}° CL=${p.cl.toFixed(3)} CD=${p.cd.toFixed(4)}`}</title>
        </circle>
      ))}
      <text x={pad.l + pw / 2} y={h - 4} fill="var(--text-muted)" fontSize="9.5" textAnchor="middle">
        CDtot
      </text>
      <text
        x={10}
        y={pad.t + ph / 2}
        fill="var(--text-muted)"
        fontSize="9.5"
        textAnchor="middle"
        transform={`rotate(-90 10 ${pad.t + ph / 2})`}
      >
        CL
      </text>
    </svg>
  )
}

function ConvergenceHistorySvg({ cases }: { cases: HistoryCase[] }) {
  const w = 320
  const h = 112
  const pad = { l: 38, r: 10, t: 10, b: 22 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const allPts = cases.flatMap((c) => c.points)
  const iters = allPts.map((p) => p.iter)
  const ress = allPts.map((p) => p.maxResidual ?? p.l2Residual).filter((v): v is number => v !== null && Number.isFinite(v))
  if (iters.length < 2 || ress.length < 2) return null

  const xMin = Math.min(...iters)
  const xMax = Math.max(...iters, xMin + 1)
  const yMin = Math.min(...ress, -4)
  const yMax = Math.max(...ress, 0)
  const sx = (it: number) => pad.l + ((it - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  const sy = (r: number) => pad.t + ph - ((r - yMin) / Math.max(1e-6, yMax - yMin)) * ph
  const colors = ['#38bdf8', '#22c55e', '#f59e0b', '#a78bfa', '#fb7185']

  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: 112 }} role="img" aria-label="VSPAERO convergence residual history">
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="var(--border-default)" />
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="var(--border-default)" />
      {cases.slice(0, 5).map((c, idx) => {
        const pts = c.points
          .map((p) => {
            const rv = p.maxResidual ?? p.l2Residual
            return rv !== null && Number.isFinite(rv) ? `${sx(p.iter).toFixed(1)},${sy(rv).toFixed(1)}` : null
          })
          .filter(Boolean)
          .join(' ')
        if (!pts) return null
        return (
          <polyline key={c.caseNumber} fill="none" stroke={colors[idx % colors.length]} strokeWidth="1.4" points={pts}>
            <title>{`Case ${c.caseNumber} (α=${c.alpha}°)`}</title>
          </polyline>
        )
      })}
      <text x={pad.l + pw / 2} y={h - 4} fill="var(--text-muted)" fontSize="8.5" textAnchor="middle">Wake Iter</text>
      <text x={4} y={pad.t + 8} fill="var(--text-muted)" fontSize="8">{yMax.toFixed(1)}</text>
      <text x={4} y={pad.t + ph} fill="var(--text-muted)" fontSize="8">{yMin.toFixed(1)}</text>
    </svg>
  )
}
