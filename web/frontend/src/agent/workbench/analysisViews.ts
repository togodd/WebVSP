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
        artifact_ref: payload.artifact_ref ?? digest.artifact_ref,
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
      data: Object.keys(digest).length ? digest : record(item.data),
      digest,
      products: Array.isArray(item.products) ? item.products : digest.products,
      artifact_ref: digest.artifact_ref ?? item.artifact_ref,
      effective_inputs: digest.effective_inputs ?? item.effective_inputs,
    }
  })
}

export function analysisProducts(payload: Record<string, unknown>): AnalysisProduct[] {
  const products = analysisReceipts(payload).flatMap((receipt) =>
    Array.isArray(receipt.products)
      ? receipt.products.filter((value): value is AnalysisProduct => {
          const item = record(value)
          return typeof item.artifact_ref === 'string' && typeof item.name === 'string'
        })
      : [],
  )
  return [...new Map(products.map((product) => [product.name, product])).values()]
}

export function evidenceArtifactId(receipt: AnalysisReceipt): string | undefined {
  return typeof receipt.artifact_ref === 'string' ? receipt.artifact_ref : undefined
}

/** The digest keeps spanwise counts but not coordinates; hydrate only when needed. */
export function needsEvidenceArtifact(receipt: AnalysisReceipt): boolean {
  if (!evidenceArtifactId(receipt)) return false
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
  if (!Object.keys(native).length) return receipt
  return { ...receipt, data: native }
}
