import { useState } from 'react'
import { agentBase } from '../api'
import { engineeringPlots, record, type EvidencePlot } from './engineeringPlots'

type Product = { artifact_ref: string; name: string }
function ReceiptPlot({ plot }: { plot: EvidencePlot }) {
  const points = plot.series.flatMap(s => s.points)
  const minX = Math.min(...points.map(p => p.x)), maxX = Math.max(...points.map(p => p.x))
  const minY = Math.min(plot.bars ? 0 : Infinity, ...points.map(p => p.y)), maxY = Math.max(...points.map(p => p.y))
  const px = (x: number) => 50 + 310 * (x-minX)/(maxX-minX || 1)
  const py = (y: number) => 155 - 115 * (y-minY)/(maxY-minY || 1)
  const palette = ['#639ac6','#c18045','#68a478','#ad7bb7','#b09a40']
  return <figure><svg viewBox="0 0 410 205" role="img" aria-label={`${plot.title}: ${plot.y} versus ${plot.x}`} style={{ width: '100%', maxWidth: 560 }}>
    <path d="M50 35 V155 H380" fill="none" stroke="currentColor" />
    {plot.series.map((series,i) => <g key={series.label+i} fill={palette[i%palette.length]} stroke={palette[i%palette.length]}>
      {plot.bars ? series.points.map((p,j) => <rect key={j} x={px(p.x)-12} y={py(p.y)} width="24" height={155-py(p.y)} />)
        : <><polyline points={series.points.map(p => `${px(p.x)},${py(p.y)}`).join(' ')} fill="none" strokeWidth="2" />
          {series.points.map((p,j) => <circle key={j} cx={px(p.x)} cy={py(p.y)} r="3" />)}</>}
    </g>)}
    <text x="50" y="23" fill="currentColor" fontSize="12">{plot.y}: {minY.toPrecision(3)} … {maxY.toPrecision(3)}</text>
    <text x="50" y="180" fill="currentColor" fontSize="12">{plot.x}: {minX.toPrecision(3)} … {maxX.toPrecision(3)}</text>
  </svg><figcaption>{plot.series.map((s,i) => <span key={s.label+i} style={{ marginRight: 12 }}>{s.label}{plot.bars ? `: ${s.points[0].y.toPrecision(4)} kg` : ''}</span>)}</figcaption></figure>
}

/** Render attributable images/plots and load native ADB into the existing viewer. */
export function EngineeringEvidence({ data, projectId }: { data: Record<string, unknown>; projectId: string }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, setSelected] = useState('lift')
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
  const plots = engineeringPlots(data)
  const plot = plots.find(p => p.id === selected) ?? plots[0]
  return <div className="wb-engineering-evidence">
    {typeof image.artifact_ref === 'string' && <a href={raw(image.artifact_ref)} target="_blank" rel="noreferrer"><img src={raw(image.artifact_ref)} alt="Native top, side, front and isometric engineering views" loading="lazy" style={{ width: '100%', maxWidth: 720 }} /></a>}
    {plot && <><div role="tablist" aria-label="Native engineering plots">{plots.map(p => <button key={p.id} type="button" role="tab" aria-selected={plot.id===p.id} onClick={() => setSelected(p.id)}>{p.title}</button>)}</div>
      <div role="tabpanel" aria-label={plot.title}><ReceiptPlot plot={plot} /></div></>}
    {adbs.map(product => <button type="button" key={product.artifact_ref} className="wb-link" disabled={busy} onClick={() => void view(product)}>3D Cp / wake · {product.name}</button>)}
    {error && <p role="alert">{error}</p>}
  </div>
}
