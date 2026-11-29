import { useState } from 'react'
import { agentBase } from '../api'

type Product = { artifact_ref: string; name: string }
const record = (value: unknown): Record<string, unknown> => value !== null && typeof value === 'object' ? value as Record<string, unknown> : {}

/** Render attributable images/plots and load native ADB into the existing viewer. */
export function EngineeringEvidence({ data, projectId }: { data: Record<string, unknown>; projectId: string }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const image = record(data.view_image)
  const products = Array.isArray(data.products) ? data.products.filter(value => {
    const item = record(value)
    return typeof item.artifact_ref === 'string' && typeof item.name === 'string'
  }) as Product[] : []
  const raw = (id: string) => `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(id)}/raw`
  const adbs = products.filter(product => product.name.endsWith('.adb'))
  async function view(product: Product) {
    setBusy(true); setError('')
    try {
      const load = async (item?: Product) => {
        if (!item) return new Uint8Array()
        const response = await fetch(raw(item.artifact_ref), { cache: 'no-store', redirect: 'error' })
        if (!response.ok) throw new Error(`Artifact HTTP ${response.status}`)
        const bytes = new Uint8Array(await response.arrayBuffer())
        if (bytes.byteLength > 32 * 1024 * 1024) throw new Error('Viewer artifact exceeds 32 MiB')
        return bytes
      }
      const base = product.name.slice(0,-4)
      const [adb, cases, polar] = await Promise.all([load(product), load(products.find(p => p.name === `${base}.adb.cases`)), load(products.find(p => p.name === `${base}.polar`))])
      const { useViewer } = await import('../../viewer/store')
      useViewer.getState().show(product.name, adb.buffer, new TextDecoder().decode(cases), new TextDecoder().decode(polar))
      if (useViewer.getState().error) throw new Error(useViewer.getState().error!)
    } catch (caught) { setError(caught instanceof Error ? caught.message : String(caught)) }
    finally { setBusy(false) }
  }
  const native = record(data.data)
  const cases = Array.isArray(native.cases) ? native.cases.map(record).filter(row => Number.isFinite(row.alpha_deg) && Number.isFinite(row.cl)) : []
  const xs = cases.map(row => Number(row.alpha_deg)), ys = cases.map(row => Number(row.cl))
  const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys)
  const points = cases.map(row => `${40 + 300 * (Number(row.alpha_deg) - minX) / (maxX - minX || 1)},${150 - 110 * (Number(row.cl) - minY) / (maxY - minY || 1)}`).join(' ')
  return <div className="wb-engineering-evidence">
    {typeof image.artifact_ref === 'string' && <a href={raw(image.artifact_ref)} target="_blank" rel="noreferrer"><img src={raw(image.artifact_ref)} alt="Native top, side, front and isometric engineering views" loading="lazy" style={{ width: '100%', maxWidth: 720 }} /></a>}
    {cases.length > 1 && <figure><svg viewBox="0 0 380 190" role="img" aria-label="Native lift coefficient versus angle of attack" style={{ width: '100%', maxWidth: 480 }}>
      <path d="M40 30 V150 H350" fill="none" stroke="currentColor" />
      <polyline points={points} fill="none" stroke="#639ac6" strokeWidth="2" />
      <text x="42" y="22" fill="currentColor" fontSize="12">CL {minY.toPrecision(3)} … {maxY.toPrecision(3)}</text>
      <text x="40" y="176" fill="currentColor" fontSize="12">α {minX} … {maxX} deg · native linear-flow result</text>
    </svg></figure>}
    {adbs.map(product => <button type="button" key={product.artifact_ref} className="wb-link" disabled={busy} onClick={() => void view(product)}>3D Cp / wake · {product.name}</button>)}
    {error && <p role="alert">{error}</p>}
  </div>
}
