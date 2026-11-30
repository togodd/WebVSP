import type { ToolRecord } from './transcript'
import { analysisProducts, analysisReceipts, record, type AnalysisReceipt } from './analysisViews'
import { convergenceGrade, type ConvergenceGrade } from './convergence'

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
}

const isAnalysis = (data: Record<string, unknown>) =>
  typeof data.analysis === 'string' || Object.keys(record(data.digest)).length > 0 ||
  Object.keys(record(data.convergence)).length > 0 ||
  Array.isArray(data.cases) || Array.isArray(data.stability) ||
  Array.isArray(data.components) || Object.keys(record(data.totals)).length > 0

function worstResidual(receipt: AnalysisReceipt): number | undefined {
  const data = record(receipt.data)
  const convergence = record(data.convergence)
  const values: unknown[] = [convergence.max_log10_residual]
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
    const base = typeof row.base === 'number' && Number.isFinite(row.base) ? row.base : undefined
    const candidate = typeof row.candidate === 'number' && Number.isFinite(row.candidate) ? row.candidate : undefined
    const delta = typeof row.delta === 'number' && Number.isFinite(row.delta) ? row.delta : undefined
    if (base === undefined && candidate === undefined) return []
    return [{ key, base, candidate, delta,
      comparable: row.comparable !== false && (delta !== undefined || base !== undefined && candidate !== undefined) }]
  })
}

/** Aggregate one reply's successful evidence into a single professional deliverable. */
export function collectTurnDeliverable(parts: ToolRecord[]): TurnDeliverable | undefined {
  const tools = parts.filter((part): part is Extract<ToolRecord, { result: NonNullable<ToolRecord['result']> }> =>
    Boolean(part.result && part.result.payload.ok === true))
  const data = tools.map((part) => record(part.result!.payload.data))
  const candidate = [...data].reverse().find((item) => typeof item.candidate_ref === 'string')
  const receipts = data.flatMap((item) => isAnalysis(item) ? analysisReceipts(item) : []).map((receipt) => {
    const native = record(receipt.data)
    const digest = record(receipt.digest)
    return Object.keys(native).length ? receipt : {
      ...receipt,
      data: Object.keys(digest).length ? digest : record(receipt),
    }
  })
  const products = data.flatMap((item) => {
    const digest = record(item.digest)
    const batch = Array.isArray(item.batch) ? item.batch.map(record) : []
    return [
      ...analysisProducts(item),
      ...(Array.isArray(item.products) ? item.products.map(record) : []),
      ...(Array.isArray(digest.products) ? digest.products.map(record) : []),
      ...batch.flatMap((row) => analysisProducts(row)),
    ].flatMap((product) => typeof product.artifact_ref === 'string' && typeof product.name === 'string'
      ? [{ artifact_ref: product.artifact_ref, name: product.name }]
      : [])
  })
  // Baseline and candidate commonly emit the same viewer filenames; the latest
  // successful receipt names the current candidate product.
  const uniqueProducts = [...new Map(products.map((item) => [item.name, item])).values()]
  const viewImage = [...data].reverse().map((item) => record(item.view_image)).find((item) => typeof item.artifact_ref === 'string')
  const comparison = [...data].reverse().map((item) => comparisonRows(item.metrics)).find((rows) => rows.length) ?? []
  const residuals = receipts.map(worstResidual).filter((value): value is number => value !== undefined)
  const residual = residuals.length ? Math.max(...residuals) : undefined
  const hasEvidence = Boolean(candidate || receipts.length || uniqueProducts.length || viewImage || comparison.length)
  if (!hasEvidence) return undefined
  return {
    payload: {
      ...(candidate ?? {}),
      ...(receipts.length ? { batch: receipts } : {}),
      ...(uniqueProducts.length ? { products: uniqueProducts } : {}),
      ...(viewImage ? { view_image: viewImage } : {}),
    },
    toolCount: tools.length,
    analysisCount: receipts.length,
    productCount: uniqueProducts.length,
    residual,
    convergence: convergenceGrade(residual),
    comparison,
  }
}
