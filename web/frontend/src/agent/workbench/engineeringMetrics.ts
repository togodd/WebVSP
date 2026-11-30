import { analysisReceipts, record, type AnalysisReceipt } from './analysisViews'
import { acceptableConvergence, convergenceGrade } from './convergence'
export type Metric = { key: string; value: number; context: string }

function receiptMetrics(receipt: AnalysisReceipt): Metric[] {
  const data = record(receipt.data), analysis = String(receipt.analysis ?? data.analysis ?? 'unknown')
  const output: Metric[] = []
  const add = (key: string, value: unknown, context: unknown) => {
    if (typeof value === 'number' && Number.isFinite(value)) output.push({ key: `${analysis} · ${key}`, value, context: JSON.stringify(context) })
  }
  const mass = record(data.mass_properties)
  add('mass (kg)', mass.mass_kg ?? mass.mass, { unit: data.length_unit, density: data.density_assumptions, approximation: mass.approximation })
  const totals = record(data.totals)
  for (const key of ['wet_area','wet_volume']) add(`${key} (${data.length_unit ?? 'native'}^${key==='wet_area' ? 2 : 3})`, totals[key], { unit: data.length_unit })
  const convergence = record(data.convergence)
  const historyResiduals = Array.isArray(data.convergence)
    ? data.convergence.map(record).map((row) => row.max_log10_residual)
      .filter((value): value is number => typeof value === 'number' && Number.isFinite(value))
    : []
  const summaryResidual = typeof convergence.max_log10_residual === 'number'
    ? convergence.max_log10_residual
    : historyResiduals.length ? Math.max(...historyResiduals) : undefined
  if (Array.isArray(data.cases)) for (const item of data.cases) {
    const row = record(item)
    if (row.invalid || !acceptableConvergence(row.log10_max_residual)) continue
    const context = { reference: data.reference, inputs: receipt.effective_inputs, alpha: row.alpha_deg, beta: row.beta_deg, mach: row.mach, reynolds: row.reynolds,
      residual: row.log10_max_residual, convergence: convergenceGrade(row.log10_max_residual) }
    for (const key of ['cl','cd','cmy','ld']) add(`${key} @ α=${row.alpha_deg} β=${row.beta_deg ?? 0} M=${row.mach ?? 'native'}`, row[key], context)
  }
  if (Array.isArray(data.stability)) for (const item of data.stability) {
    const fields = record(record(item).fields)
    const context = { inputs: receipt.effective_inputs, sweep: data.sweep_inputs,
      residual: summaryResidual, convergence: convergenceGrade(summaryResidual) }
    for (const key of ['CL_Alpha','CMy_Alpha','Cn_Beta','Cl_Beta','X_np']) {
      const values = fields[key]
      if (Array.isArray(values) && values.length === 1) add(key, values[0], context)
    }
  }
  // A batch item omits native `data`; its stability digest stores one flat row per case.
  if (Array.isArray(data.rows)) for (const item of data.rows) {
    const row = record(item)
    const context = { reference: data.reference, alpha: row.alpha_deg, beta: row.beta_deg,
      residual: summaryResidual, convergence: convergenceGrade(summaryResidual) }
    for (const key of ['CL_alpha','CMy_alpha','Cn_beta','Cl_beta','X_np']) add(key, row[key], context)
  }
  return output
}

/** Compact, attributable approval metrics. Context mismatch prohibits a numeric delta. */
export function engineeringMetrics(payload: Record<string, unknown>): Metric[] {
  return analysisReceipts(payload).flatMap(receiptMetrics)
}
