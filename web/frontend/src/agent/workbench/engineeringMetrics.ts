import { analysisReceipts, record, type AnalysisReceipt } from './analysisViews'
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
  if (Array.isArray(data.cases)) for (const item of data.cases) {
    const row = record(item)
    if (row.invalid || typeof row.log10_max_residual !== 'number' || row.log10_max_residual > -2) continue
    const context = { reference: data.reference, inputs: receipt.effective_inputs, alpha: row.alpha_deg, beta: row.beta_deg, mach: row.mach, reynolds: row.reynolds }
    for (const key of ['cl','cd','cmy','ld']) add(`${key} @ α=${row.alpha_deg} β=${row.beta_deg ?? 0} M=${row.mach ?? 'native'}`, row[key], context)
  }
  if (Array.isArray(data.stability)) for (const item of data.stability) {
    const fields = record(record(item).fields)
    for (const key of ['CL_Alpha','CMy_Alpha','Cn_Beta','Cl_Beta','X_np']) {
      const values = fields[key]
      if (Array.isArray(values) && values.length === 1) add(key, values[0], { inputs: receipt.effective_inputs, sweep: data.sweep_inputs })
    }
  }
  // A batch item omits native `data`; its stability digest stores one flat row per case.
  if (Array.isArray(data.rows)) for (const item of data.rows) {
    const row = record(item)
    const context = { reference: data.reference, alpha: row.alpha_deg, beta: row.beta_deg }
    for (const key of ['CL_alpha','CMy_alpha','Cn_beta','Cl_beta','X_np']) add(key, row[key], context)
  }
  return output
}

/** Compact, attributable approval metrics. Context mismatch prohibits a numeric delta. */
export function engineeringMetrics(payload: Record<string, unknown>): Metric[] {
  return analysisReceipts(payload).flatMap(receiptMetrics)
}
