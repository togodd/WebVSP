import { agentBase } from '../api'
import { bestLdCase, parseCases, parsePolar, polarRow } from '../../viewer/adb'
import { analysisReceipts, receiptProducts, type AnalysisProduct } from './analysisViews'

export type AeroBest = {
  alpha: number
  cl?: number
  cd?: number
  cdTotal?: number
  cm?: number
  ld?: number
}

type AeroViewerFiles = { product: AnalysisProduct; casesRef?: string; polarRef?: string; label?: string }

export function aeroBestSummary(casesText: string, polarText: string): AeroBest | undefined {
  const cases = parseCases(casesText)
  const polar = parsePolar(polarText)
  if (!cases.length || !polar) return undefined
  const best = bestLdCase(cases, polar)
  const item = cases[best]
  const row = item ? polarRow(polar, item.mach, item.alpha, item.beta) : null
  return {
    alpha: item?.alpha ?? 0,
    cl: row?.CL ?? row?.CLtot,
    cd: row?.CD ?? row?.CDtot,
    cdTotal: row?.CDtot ?? row?.CD,
    cm: row?.Cm ?? row?.CMytot ?? row?.CMy,
    ld: row?.['L/D'],
  }
}

const rawUrl = (projectId: string, id: string) =>
  `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(id)}/raw`

async function loadText(projectId: string, artifactRef?: string) {
  if (!artifactRef) return ''
  const response = await fetch(rawUrl(projectId, artifactRef), { cache: 'no-store', redirect: 'error' })
  if (!response.ok) throw new Error(`Artifact HTTP ${response.status}`)
  return response.text()
}

export async function loadAeroMetadata(projectId: string, casesRef?: string, polarRef?: string) {
  const [casesText, polarText] = await Promise.all([
    loadText(projectId, casesRef),
    loadText(projectId, polarRef),
  ])
  return { casesText, polarText, best: aeroBestSummary(casesText, polarText) }
}

export async function openAeroProduct(projectId: string, { product, casesRef, polarRef }: AeroViewerFiles) {
  const response = await fetch(rawUrl(projectId, product.artifact_ref), { cache: 'no-store', redirect: 'error' })
  if (!response.ok) throw new Error(`Artifact HTTP ${response.status}`)
  if ((Number(response.headers.get('Content-Length')) || 0) > 32 * 1024 * 1024) throw new Error('Viewer artifact exceeds 32 MiB')
  const bytes = new Uint8Array(await response.arrayBuffer())
  if (!bytes.byteLength || bytes.byteLength > 32 * 1024 * 1024) throw new Error('Viewer artifact exceeds 32 MiB')
  const metadata = await loadAeroMetadata(projectId, casesRef, polarRef)
  const cases = parseCases(metadata.casesText), polar = parsePolar(metadata.polarText)
  const best = bestLdCase(cases, polar)
  const { useWorkspaceFiles } = await import('../../workspace/store')
  const { useViewer } = await import('../../viewer/store')
  useWorkspaceFiles.getState().close()
  useViewer.getState().show(product.name, bytes.buffer, metadata.casesText, metadata.polarText, undefined, best)
  if (useViewer.getState().error) throw new Error(useViewer.getState().error!)
  return { best, cases, polar, summary: metadata.best }
}

/** Keep the ADB, case list and polar from the same solver invocation. */
export function aeroProducts(payload: Record<string, unknown>): AeroViewerFiles[] {
  const receipts = analysisReceipts(payload).reverse()
  const ranked = [...receipts.filter(item => item.delivery_role === 'candidate'),
    ...receipts.filter(item => item.delivery_role !== 'candidate')]
  const seen = new Set<string>()
  return ranked.flatMap(receipt => {
    const products = receiptProducts(receipt)
    return products.flatMap(product => {
      if (!product.name.endsWith('.adb') || seen.has(product.artifact_ref)) return []
      seen.add(product.artifact_ref)
      const base = product.name.slice(0, -4)
      return [{
        product,
        label: typeof receipt.snapshot_label === 'string' ? receipt.snapshot_label : undefined,
        casesRef: products.find(item => item.name === `${base}.adb.cases`)?.artifact_ref,
        polarRef: products.find(item => item.name === `${base}.polar`)?.artifact_ref,
      }]
    })
  })
}
