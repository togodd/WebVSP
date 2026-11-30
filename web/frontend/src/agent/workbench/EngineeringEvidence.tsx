import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { agentBase } from '../api'
import { useLocale } from '../../i18n'
import { engineeringPlots, type EvidencePlot } from './engineeringPlots'
import { bestLdCase, parseCases, parsePolar, polarRow } from '../../viewer/adb'
import {
  analysisProducts,
  analysisReceipts,
  evidenceArtifactId,
  hydrateReceipt,
  needsEvidenceArtifact,
  record,
} from './analysisViews'

type Product = { artifact_ref: string; name: string }
const rawUrl = (projectId: string, id: string) =>
  `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(id)}/raw`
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
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, setSelected] = useState('lift')
  const [viewerSummary, setViewerSummary] = useState('')
  const [imageOpen, setImageOpen] = useState(false)
  const [loaded, setLoaded] = useState<Record<string, Record<string, unknown>>>({})
  const image = record(data.view_image)
  const products = analysisProducts(data)
  const receipts = useMemo(() => analysisReceipts(data), [data])
  const pendingKey = useMemo(() => [...new Set(receipts
    .filter(needsEvidenceArtifact)
    .map(evidenceArtifactId)
    .filter((id): id is string => Boolean(id)))].join('|'), [receipts])
  const hydrated = receipts.map((receipt) => {
    const id = evidenceArtifactId(receipt)
    const evidence = id ? loaded[id] : undefined
    return evidence ? hydrateReceipt(receipt, evidence) : receipt
  })
  const adbs = products.filter(product => product.name.endsWith('.adb'))
  useEffect(() => {
    if (!pendingKey) return
    let cancelled = false
    void Promise.all(pendingKey.split('|').map(async (id) => {
      const response = await fetch(rawUrl(projectId, id), { cache: 'no-store', redirect: 'error' })
      if (!response.ok) throw new Error(`Evidence HTTP ${response.status}`)
      return [id, record(await response.json())] as const
    })).then((entries) => {
      if (!cancelled) setLoaded((current) => ({ ...current, ...Object.fromEntries(entries) }))
    }).catch((caught) => {
      if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught))
    })
    return () => { cancelled = true }
  }, [pendingKey, projectId])
  useEffect(() => {
    if (!imageOpen) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setImageOpen(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [imageOpen])
  async function view(product: Product) {
    setBusy(true); setError('')
    try {
      const load = async (item?: Product) => {
        if (!item) return new Uint8Array()
        const response = await fetch(rawUrl(projectId, item.artifact_ref), { cache: 'no-store', redirect: 'error' })
        if (!response.ok) throw new Error(`Artifact HTTP ${response.status}`)
        const bytes = new Uint8Array(await response.arrayBuffer())
        if (bytes.byteLength > 32 * 1024 * 1024) throw new Error('Viewer artifact exceeds 32 MiB')
        return bytes
      }
      const base = product.name.slice(0,-4)
      const [adb, cases, polar] = await Promise.all([load(product), load(products.find(p => p.name === `${base}.adb.cases`)), load(products.find(p => p.name === `${base}.polar`))])
      const casesText = new TextDecoder().decode(cases), polarText = new TextDecoder().decode(polar)
      const parsedCases = parseCases(casesText), parsedPolar = parsePolar(polarText)
      const best = bestLdCase(parsedCases, parsedPolar)
      const { useViewer } = await import('../../viewer/store')
      const { useWorkspaceFiles } = await import('../../workspace/store')
      useWorkspaceFiles.getState().close()
      useViewer.getState().show(product.name, adb.buffer, casesText, polarText, undefined, best)
      if (useViewer.getState().error) throw new Error(useViewer.getState().error!)
      const row = parsedCases[best] && parsedPolar ? polarRow(parsedPolar, parsedCases[best].mach, parsedCases[best].alpha, parsedCases[best].beta) : null
      setViewerSummary(row
        ? l(`已定位最佳 L/D 工况：α ${parsedCases[best].alpha}° · CL ${row.CL?.toFixed(4) ?? '—'} · CD ${row.CD?.toFixed(4) ?? '—'} · L/D ${row['L/D']?.toFixed(2) ?? '—'}`,
            `Best L/D case selected: α ${parsedCases[best].alpha}° · CL ${row.CL?.toFixed(4) ?? '—'} · CD ${row.CD?.toFixed(4) ?? '—'} · L/D ${row['L/D']?.toFixed(2) ?? '—'}`)
        : l(`已打开 ${product.name}（无可用极曲线，默认首个工况）`,
            `Opened ${product.name} (no polar available; first case selected)`))
    } catch (caught) { setError(caught instanceof Error ? caught.message : String(caught)) }
    finally { setBusy(false) }
  }
  const plots = engineeringPlots(data, hydrated)
  const plot = plots.find(p => p.id === selected) ?? plots[0]
  return <div className="wb-engineering-evidence">
    {typeof image.artifact_ref === 'string' && <>
      <button type="button" className="wb-evidence-image" onClick={() => setImageOpen(true)} aria-label={l('放大工程四视图', 'Enlarge engineering views')}>
        <img src={rawUrl(projectId, image.artifact_ref)} alt="Native top, side, front and isometric engineering views" loading="lazy" />
      </button>
      {imageOpen && createPortal(<div className="wb-evidence-lightbox" role="dialog" aria-modal="true"
        aria-label={l('原生工程四视图', 'Native engineering views')} onClick={() => setImageOpen(false)}>
        <button type="button" aria-label={l('关闭', 'Close')} onClick={() => setImageOpen(false)}>×</button>
        <img src={rawUrl(projectId, image.artifact_ref)} alt="Native top, side, front and isometric engineering views" />
      </div>, document.body)}
    </>}
    {plot && <><div role="tablist" aria-label="Native engineering plots">{plots.map(p => <button key={p.id} type="button" role="tab" aria-selected={plot.id===p.id} onClick={() => setSelected(p.id)}>{p.title}</button>)}</div>
      <div role="tabpanel" aria-label={plot.title}><ReceiptPlot plot={plot} /></div></>}
    {adbs.map(product => <button type="button" key={product.artifact_ref} className="wb-link" disabled={busy} onClick={() => void view(product)}>3D Cp / wake · {product.name}</button>)}
    {viewerSummary && <p className="wb-note" data-testid="viewer-summary">{viewerSummary}</p>}
    {error && <p role="alert">{error}</p>}
  </div>
}
