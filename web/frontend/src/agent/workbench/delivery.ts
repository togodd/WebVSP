import type { ToolRecord } from './transcript'
import { analysisReceipts, receiptProducts, record, type AnalysisReceipt } from './analysisViews'
import { convergenceGrade, STANDARD_MAX_LOG10_RESIDUAL, type ConvergenceGrade } from './convergence'
import { workspacePath } from '../../api/workspacePersistence'

export type ComparisonRow = {
  key: string
  base?: number
  candidate?: number
  delta?: number
  comparable: boolean
}

export type TurnDeliverable = {
  payload: Record<string, unknown>
  toolCount: number
  analysisCount: number
  productCount: number
  residual?: number
  convergence?: ConvergenceGrade
  comparison: ComparisonRow[]
  comparisonNote?: string
  savedFiles: SavedWorkspaceFile[]
  pythonScripts: DeliveredPythonScript[]
}

export type SavedWorkspaceFile = { path: string; sha256?: string }
export type DeliveredPythonScript = { ref: string; candidateRef: string; candidateSha: string; label: string }

export function receiptWorkspacePath(value: unknown): string | undefined {
  if (typeof value !== 'string' || !value) return undefined
  try { return workspacePath(value) } catch { return undefined }
}

export function workspaceMutationPaths(payload: Record<string, unknown>): string[] | undefined {
  if (payload.ok !== true) return undefined
  const data = record(payload.data)
  let paths: unknown[]
  switch (payload.tool) {
    case 'workspace_save_candidate':
    case 'workspace_write_text':
      paths = [data.path]
      break
    case 'workspace_mkdir':
      paths = Array.isArray(data.created_paths) ? data.created_paths : [data.path]
      break
    case 'workspace_apply_change':
      paths = Array.isArray(data.removed_paths) ? data.removed_paths : []
      break
    case 'workspace_restore':
      paths = Array.isArray(data.restored_paths) ? data.restored_paths : []
      break
    default:
      return undefined
  }
  return data.effect_state === 'no_change' ? [] : paths.flatMap(value => {
    const path = receiptWorkspacePath(value)
    return path ? [path] : []
  })
}

const isAnalysis = (data: Record<string, unknown>) =>
  typeof data.analysis === 'string' || Object.keys(record(data.digest)).length > 0 ||
  Object.keys(record(data.convergence)).length > 0 ||
  Object.keys(record(data.report)).length > 0 ||
  Array.isArray(data.cases) || Array.isArray(data.stability) ||
  Array.isArray(data.components) || Object.keys(record(data.totals)).length > 0

export type DeliverableKpi = {
  label: string
  value: string
  unit?: string
  note?: string
  tone?: 'accent' | 'good'
}

export type DeliverableKpis = {
  native: DeliverableKpi[]
  flight: DeliverableKpi[]
  conditions: string
}

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const numberText = (value: unknown, digits: number, fallback = '—') =>
  finite(value) ? value.toFixed(digits) : fallback

/** Read only measured values; unknown units remain native rather than inferred. */
export function deliverableKpis(payload: Record<string, unknown>): DeliverableKpis {
  const summary = record(payload.model_summary)
  const wing = record(summary.wing)
  const receipts = analysisReceipts(payload).map((receipt) => {
    const native = record(receipt.data)
    return Object.keys(native).length ? receipt : { ...receipt, data: record(receipt.digest) }
  })
  const preferred = (analysis: string) => receipts.find((receipt) =>
    receipt.delivery_role === 'candidate' && receipt.analysis === analysis) ??
    [...receipts].reverse().find((receipt) => receipt.analysis === analysis)
  const massReceipt = preferred('comp_mass')
  const mass = record(record(massReceipt?.data).mass_properties)
  const lengthUnit = typeof payload.length_unit === 'string' ? payload.length_unit : 'native'
  const native: DeliverableKpi[] = [
    { label: 'Span', value: numberText(wing.span, 2), unit: lengthUnit },
    { label: 'Area', value: numberText(wing.area, 2), unit: lengthUnit === 'native' ? 'native²' : `${lengthUnit}²` },
    { label: 'AR / MAC', value: `${numberText(wing.ar, 2)} / ${numberText(wing.mac, 3)}` },
    { label: 'Mass', value: numberText(mass.mass_kg ?? mass.mass, 3), unit: 'kg' },
  ]
  const aero = preferred('vspaero_sweep')
  const aeroData = record(aero?.data)
  const cases = Array.isArray(aeroData.cases) ? aeroData.cases.map(record) : []
  const nativeBest = record(aeroData.max_ld_case)
  const bestCase = finite(nativeBest.ld) ? nativeBest : aeroData.max_ld_case === null ? undefined
    : cases.filter(row => finite(row.ld) && !row.invalid &&
      (!finite(row.log10_max_residual) || row.log10_max_residual <= STANDARD_MAX_LOG10_RESIDUAL))
      .sort((a, b) => Number(b.ld) - Number(a.ld))[0]
  const stability = preferred('vspaero_stability')
  const stabilityData = record(stability?.data)
  const rows = Array.isArray(stabilityData.rows) ? stabilityData.rows.map(record) : []
  const staticMargin = rows.map((row) => row.SM).find(finite)
  const trim = preferred('vsp_trim') ?? receipts.find(receipt => record(receipt.report).deflection_deg !== undefined)
  const trimReport = record(trim?.report)
  const firstCase = cases[0]
  const reference = {
    ...record(aeroData.reference),
    ...record(aeroData.sweep_inputs),
    ...record(aeroData.sweepInputs),
    ...record(aeroData.effective_setup),
  }
  const conditions = [
    finite(reference.MachStart) ? `M=${reference.MachStart}` : '',
    finite(reference.BetaStart) ? `β=${reference.BetaStart}°` : '',
    finite(reference.ReCref) ? `Re=${reference.ReCref}` : '',
  ].filter(Boolean).join(' · ') || 'flight conditions recorded in native receipts'
  return {
    native,
    flight: [
      { label: 'Max L/D', value: numberText(bestCase?.ld, 2), note: finite(bestCase?.alpha_deg) ? `@${bestCase.alpha_deg}°` : undefined, tone: 'accent' },
      { label: 'Static margin', value: finite(staticMargin) ? staticMargin.toFixed(2) : '—', unit: finite(staticMargin) ? '%' : undefined, tone: 'good' },
      { label: 'Trim δ', value: numberText(trimReport.deflection_deg, 2), unit: finite(trimReport.deflection_deg) ? '°' : undefined },
      { label: 'Cm @ α', value: numberText(firstCase?.cmy, 4), note: finite(firstCase?.alpha_deg) ? `@${firstCase.alpha_deg}°` : undefined },
    ],
    conditions,
  }
}

function worstResidual(receipt: AnalysisReceipt): number | undefined {
  const data = record(receipt.data)
  const convergence = record(data.convergence)
  const values: unknown[] = [
    convergence.max_log10_residual,
    record(receipt.convergence).max_log10_residual,
    record(record(receipt.digest).convergence).max_log10_residual,
    record(record(receipt.report).flow_convergence).max_log10_residual,
  ]
  if (Array.isArray(data.convergence)) for (const item of data.convergence) values.push(record(item).max_log10_residual)
  if (Array.isArray(data.cases)) for (const item of data.cases) values.push(record(item).log10_max_residual)
  if (Array.isArray(data.rows)) for (const item of data.rows) values.push(record(item).residual)
  const finite = values.filter((value): value is number => typeof value === 'number' && Number.isFinite(value))
  return finite.length ? Math.max(...finite) : undefined
}

export function comparisonRows(metrics: unknown): ComparisonRow[] {
  const values = record(metrics)
  return Object.entries(values).flatMap(([key, raw]) => {
    const row = record(raw)
    const a = row.base ?? row.a, b = row.candidate ?? row.b
    const base = typeof a === 'number' && Number.isFinite(a) ? a : undefined
    const candidate = typeof b === 'number' && Number.isFinite(b) ? b : undefined
    const delta = typeof row.delta === 'number' && Number.isFinite(row.delta) ? row.delta : undefined
    if (base === undefined && candidate === undefined) return []
    return [{ key, base, candidate, delta,
      comparable: row.comparable !== false && (delta !== undefined || base !== undefined && candidate !== undefined) }]
  })
}

/** Aggregate one reply's successful evidence into a single professional deliverable. */
export function collectTurnDeliverable(parts: ToolRecord[]): TurnDeliverable | undefined {
  const results = parts.flatMap(part => part.result ? [{
    tool: part.result.payload.tool,
    ok: part.result.payload.ok === true,
    data: record(part.result.payload.data),
    args: record(part.call?.payload.args),
  }] : [])
  const successful = results.filter(item => item.ok)
  const data = successful.map(item => item.data)
  const latestCandidate = [...successful].reverse().find(item =>
    typeof item.data.candidate_ref === 'string' && item.tool !== 'workspace_save_candidate')?.data
  const binding = latestCandidate && data.findLast(item => item.candidate_ref === latestCandidate.candidate_ref &&
    (item.apply_mode === 'patch_edit' || item.apply_mode === 'full_model'))
  const candidate = binding ? { ...latestCandidate, ...binding } : latestCandidate
  const pythonScripts = [...new Map(data.flatMap(item => {
    const ref = record(item.python_evidence).artifact_ref
    if (typeof ref !== 'string' || typeof item.candidate_ref !== 'string' ||
        typeof item.snapshot_sha256 !== 'string') return []
    return [[ref, { ref, candidateRef: item.candidate_ref, candidateSha: item.snapshot_sha256,
      label: typeof item.label === 'string' ? item.label : 'Python candidate' }]] as const
  })).values()]
  const savedFiles = [...new Map(successful.flatMap(item => {
    if (item.tool !== 'workspace_save_candidate' && item.tool !== 'workspace_write_text') return []
    const path = receiptWorkspacePath(item.data.path ?? item.args.path)
    if (!path) return []
    const sha256 = item.data.durable_sha256 ?? item.data.sha256 ?? item.data.file_version
    const saved: SavedWorkspaceFile = { path, sha256: typeof sha256 === 'string' && /^[a-f0-9]{64}$/i.test(sha256) ? sha256 : undefined }
    return [[path, saved] as const]
  })).values()]
  const saved = [...savedFiles].reverse().find(item => /\.vsp3$/i.test(item.path))
  const candidateHash = typeof candidate?.snapshot_sha256 === 'string'
    ? candidate.snapshot_sha256
    : typeof candidate?.content_hash === 'string' ? candidate.content_hash : undefined
  const receipts = results.flatMap(({ tool, ok, data }) => {
    if ((tool === 'vsp_trim' || tool === 'vsp_study') && Object.keys(record(data.report)).length) {
      return [{ ...data, analysis: tool }]
    }
    return ok && (Array.isArray(data.batch) || isAnalysis(data)) ? analysisReceipts(data) : []
  }).map((receipt) => {
    const native = record(receipt.data)
    const digest = record(receipt.digest)
    const normalized = Object.keys(native).length ? receipt : {
      ...receipt,
      data: Object.keys(digest).length ? digest : record(receipt),
    }
    const hash = typeof normalized.snapshot_sha256 === 'string'
      ? normalized.snapshot_sha256 : typeof record(normalized.data).snapshot_sha256 === 'string'
        ? String(record(normalized.data).snapshot_sha256) : undefined
    return candidateHash && hash
      ? { ...normalized, delivery_role: hash === candidateHash ? 'candidate' : 'base' }
      : normalized
  })
  const products = data.flatMap(item => [...receiptProducts(item), ...analysisReceipts(item).flatMap(receiptProducts)])
  // Export filenames can repeat across different snapshots. Keep each artifact.
  const uniqueProducts = [...new Map(products.map(item => [item.artifact_ref, item])).values()]
  const viewImage = [...data].reverse().map((item) => record(item.view_image)).find((item) => typeof item.artifact_ref === 'string')
  const comparison = [...data].reverse().map((item) => {
    const engineering = record(item.engineering)
    const metrics = record(engineering.metrics)
    return engineering.comparable === true ? comparisonRows(metrics.fields ?? metrics) : comparisonRows(item.metrics)
  }).find(rows => rows.length) ?? []
  const engineering = record([...data].reverse().find(item => typeof record(item.engineering).comparable === 'boolean')?.engineering)
  const comparisonNote = !comparison.length && engineering.comparable === false && typeof engineering.note === 'string'
    ? engineering.note : undefined
  const residuals = receipts.map(worstResidual).filter((value): value is number => value !== undefined)
  const residual = residuals.length ? Math.max(...residuals) : undefined
  const hasEvidence = Boolean(candidate || receipts.length || uniqueProducts.length || viewImage || comparison.length || comparisonNote || savedFiles.length)
  if (!hasEvidence) return undefined
  return {
    payload: {
      ...(candidate ?? {}),
      ...(saved && (!candidateHash || saved.sha256 === candidateHash) ? { file_name: saved.path.split('/').pop() } : {}),
      ...(candidate && !candidate.snapshot_sha256 && typeof candidate.content_hash === 'string'
        ? { snapshot_sha256: candidate.content_hash } : {}),
      ...(receipts.length ? { batch: receipts } : {}),
      ...(uniqueProducts.length ? { products: uniqueProducts } : {}),
      ...(viewImage ? { view_image: viewImage } : {}),
    },
    toolCount: successful.length,
    analysisCount: receipts.length,
    productCount: uniqueProducts.length,
    residual,
    convergence: convergenceGrade(residual),
    comparison,
    comparisonNote,
    savedFiles,
    pythonScripts,
  }
}
