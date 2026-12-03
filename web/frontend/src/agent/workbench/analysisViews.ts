/**
 * Normalize native analysis receipts for the workbench.
 *
 * A single `vsp_analyze` result carries the full native `data` plus a bounded
 * digest. A batch result deliberately omits `data` and returns one digest per
 * analysis, so every consumer must read `digest` first and only fetch the
 * evidence artifact when a view needs the full arrays (for example Cl(y)).
 */
export const record = (value: unknown): Record<string, unknown> =>
  value !== null && typeof value === 'object' ? (value as Record<string, unknown>) : {}

export type AnalysisReceipt = Record<string, unknown>
export type AnalysisProduct = { artifact_ref: string; name: string }

export function analysisReceipts(payload: Record<string, unknown>): AnalysisReceipt[] {
  if (!Array.isArray(payload.batch)) {
    const digest = record(payload.digest)
    // Some callers persist only the bounded digest for a single analysis. Use it
    // as the compact native data source when the full receipt is absent.
    if (Object.keys(digest).length && !Object.keys(record(payload.data)).length) {
      return [{
        ...digest,
        ...payload,
        analysis: payload.analysis ?? digest.analysis,
        data: digest,
        digest,
        products: Array.isArray(payload.products) ? payload.products : digest.products,
        artifact_ref: payload.artifact_ref ?? digest.artifact_ref ?? record(payload.evidence).artifact_ref,
        effective_inputs: payload.effective_inputs ?? digest.effective_inputs,
      }]
    }
    return [payload]
  }
  return payload.batch.map((raw) => {
    const item = record(raw)
    const digest = record(item.digest)
    return {
      ...digest,
      ...item,
      analysis: item.analysis ?? digest.analysis,
      data: Object.keys(record(item.data)).length ? item.data : digest,
      digest,
      products: Array.isArray(item.products) ? item.products : digest.products,
      artifact_ref: item.artifact_ref ?? digest.artifact_ref ?? record(item.evidence).artifact_ref,
      effective_inputs: digest.effective_inputs ?? item.effective_inputs,
    }
  })
}

export function receiptProducts(receipt: AnalysisReceipt): AnalysisProduct[] {
  const products = receipt.products ?? record(receipt.digest).products
  return Array.isArray(products) ? products.filter((value): value is AnalysisProduct => {
    const item = record(value)
    return typeof item.artifact_ref === 'string' && typeof item.name === 'string'
  }) : []
}

export function analysisProducts(payload: Record<string, unknown>): AnalysisProduct[] {
  const products = analysisReceipts(payload).flatMap(receiptProducts)
  return [...new Map(products.map((product) => [product.name, product])).values()]
}

export function evidenceArtifactId(receipt: AnalysisReceipt): string | undefined {
  const id = receipt.artifact_ref ?? record(receipt.evidence).artifact_ref
  return typeof id === 'string' ? id : undefined
}

/** The digest keeps spanwise counts but not coordinates; hydrate only when needed. */
export function needsEvidenceArtifact(receipt: AnalysisReceipt): boolean {
  if (!evidenceArtifactId(receipt)) return false
  if (receipt.analysis === 'planar_slice') return !receipt.results
  const native = record(receipt.data)
  if (Array.isArray(native.spanwise_loads) && native.spanwise_loads.length > 0) return false
  const spanwise = record(receipt.spanwise)
  return typeof spanwise.section_count === 'number' && spanwise.section_count > 0
}

export function hydrateReceipt(
  receipt: AnalysisReceipt,
  evidence: Record<string, unknown>,
): AnalysisReceipt {
  const native = record(evidence.data)
  return {
    ...receipt,
    results: evidence.results ?? receipt.results,
    data: { ...record(receipt.data), ...native },
  }
}

/** Native scalar digests are small enough to show without downloading a result tree. */
export function nativeScalars(receipt: AnalysisReceipt): Record<string, unknown> {
  const fields = record(receipt.data).native_fields
  if (!Array.isArray(fields)) return {}
  return record(record(fields[0]).fields)
}

export function analysisFacts(receipt: AnalysisReceipt) {
  const native = nativeScalars(receipt)
  const report = record(receipt.report)
  const configuration = record(report.configuration)
  const best = record(report.best)
  const fields: [string, unknown][] = []
  const add = (label: string, value: unknown) => fields.push([label, value])
  switch (receipt.analysis) {
    case 'wave_drag':
      add('Mach', native.Mach)
      add('CDWave', native.CDWave)
      break
    case 'projection':
      add('Area (native²)', native.Area)
      break
    case 'planar_slice':
      add('Slices', native.Num_Slices)
      add('Triangles', native.Num_Tris)
      break
    case 'blade_element':
      add('Diameter (native)', native.Diameter)
      add('Blades', native.Num_Blade)
      add('Sections', native.Num_Sections)
      break
    case 'export_cad':
      for (const product of receiptProducts(receipt)) {
        const verification = record(record(product).verification)
        add(product.name, typeof verification.size_bytes === 'number' ? `${verification.size_bytes} B` : undefined)
      }
      break
    case 'vsp_trim': {
      const coordinates = Array.isArray(best.x) ? best.x : []
      add('Target CL', configuration.required_cl)
      add('CL', best.cl)
      add('α (°)', report.alpha_deg ?? best.alpha_deg ?? coordinates[0])
      add('δ (°)', report.deflection_deg ?? coordinates[1])
      add('log10(MaxResidual)', best.log10_max_residual)
      break
    }
    case 'vsp_study': {
      add('Search', report.search ?? configuration.method)
      const variables = Array.isArray(configuration.variables) ? configuration.variables.map(record) : []
      const coordinates = Array.isArray(best.x) ? best.x : []
      variables.forEach((variable, i) => {
        const range = [variable.lower, variable.upper]
        if (range.every(value => typeof value === 'number' && Number.isFinite(value))) {
          add(`x${i + 1} · ${String(variable.parameter_ref ?? '')}`, `[${range.join(', ')}] · ${variable.points ?? '—'} pts`)
        }
        add(`x${i + 1}`, coordinates[i])
      })
      const metric = report.metric ?? configuration.metric
      if (typeof metric === 'string') add(metric, best[metric])
      add('log10(MaxResidual)', best.log10_max_residual)
      break
    }
  }
  if (receipt.analysis === 'vsp_trim' || receipt.analysis === 'vsp_study') {
    if (Array.isArray(report.samples)) add('Samples', report.samples.length)
    if (Array.isArray(report.rejected_samples)) add('Rejected', report.rejected_samples.length)
  }
  return fields.flatMap(([label, value]) => {
    if (typeof value === 'number' && Number.isFinite(value)) return [{ label, value: Number(value.toPrecision(6)).toString() }]
    if (typeof value === 'string' && value) return [{ label, value }]
    return []
  })
}
