import { useEffect, useState } from 'react'
import { agentBase } from '../api'
import { record } from './engineeringPlots'
import { engineeringMetrics, type Metric } from './engineeringMetrics'

type Parameter = { name: string; previous: number; actual: number }
/** Read-only approval evidence is generated from saved base/candidate bytes. */
export function CandidateApproval({ projectId, candidateRef }: { projectId: string; candidateRef: string }) {
  const [open, setOpen] = useState(false)
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Before / after · native geometry and parameter changes</summary>
    {open && <CandidateApprovalEvidence key={`${projectId}:${candidateRef}`} projectId={projectId} candidateRef={candidateRef} />}
  </details>
}

function CandidateApprovalEvidence({ projectId, candidateRef }: { projectId: string; candidateRef: string }) {
  const [result, setResult] = useState<{ images: { label: string; url: string }[]; parameters: Parameter[]; metrics?: { base: Metric[]; candidate: Metric[] }; error?: string }>()
  useEffect(() => {
    const abort = new AbortController(), urls: string[] = []
    let mounted = true
    async function load() {
      const prefix = agentBase()
      const response = await fetch(`${prefix}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(candidateRef)}`, { signal: abort.signal, cache: 'no-store' })
      if (!response.ok) throw new Error(`Candidate HTTP ${response.status}`)
      const candidate = await response.json()
      if (candidate.project_id !== projectId || candidate.type !== 'design_candidate_vsp3') throw new Error('Candidate project/type mismatch')
      const images: { label: string; url: string }[] = []
      const { previewIsolatedDesign } = await import('../isolatedSweep')
      const { renderEngineeringViews } = await import('../../viewport/renderEngineeringViews')
      let baseMeshes: ArrayBuffer[] = []
      let baseDigest = ''
      const refs = [{ label: 'Base', id: candidate.metadata?.derived_from ?? candidate.metadata?.base_ref }, { label: 'Candidate', id: candidateRef }]
      for (const ref of refs) {
        if (typeof ref.id !== 'string') continue
        const raw = await fetch(`${prefix}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref.id)}/raw`, { signal: abort.signal, cache: 'no-store' })
        if (!raw.ok) throw new Error(`${ref.label} HTTP ${raw.status}`)
        const bytes = new Uint8Array(await raw.arrayBuffer())
        if (ref.label === 'Base') {
          baseDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), b => b.toString(16).padStart(2,'0')).join('')
        }
        if (bytes.byteLength > 32 * 1024 * 1024) throw new Error('Approval snapshot exceeds transport limit')
        try {
          const preview = await previewIsolatedDesign({ bytes, name: ref.label }, { signal: abort.signal })
          if (ref.label === 'Base') baseMeshes = preview.meshes
          if (!preview.meshes.length) continue
          const view = await renderEngineeringViews(preview.meshes, { length_unit: 'native' }, 512, preview.control_outlines, ref.label === 'Candidate' ? baseMeshes : [])
          const url = URL.createObjectURL(new Blob([view.bytes], { type: 'image/png' }))
          if (!mounted) { URL.revokeObjectURL(url); return }
          urls.push(url); images.push({ label: ref.label, url })
        } catch (error) {
          // An intentionally empty new-design base has no triangles to render.
          if (ref.label !== 'Base' || !/no previewable|no finite geometry/i.test(String(error))) throw error
        }
      }
      const parameters = (candidate.metadata?.readback ?? []).flatMap((item: { parameters?: Parameter[] }) => item.parameters ?? [])
      const metrics: { base: Metric[]; candidate: Metric[] } = { base: [], candidate: [] }
      const indexResponse = await fetch(`${prefix}/api/projects/${encodeURIComponent(projectId)}/artifacts`, { signal: abort.signal, cache: 'no-store' })
      if (!indexResponse.ok) throw new Error(`Evidence index HTTP ${indexResponse.status}`)
      const index: unknown = await indexResponse.json()
      const seen = new Set<string>()
      for (const item of (Array.isArray(index) ? index : []).slice().reverse()) {
        const artifact = record(item), metadata = record(artifact.metadata)
        const side = metadata.snapshot_sha256 === candidate.content_hash ? 'candidate' : metadata.snapshot_sha256 === baseDigest ? 'base' : undefined
        if (!side || artifact.type !== 'native_analysis_json' || typeof artifact.id !== 'string') continue
        const key = `${side}:${metadata.analysis}`
        if (seen.has(key) || seen.size >= 20) continue
        seen.add(key)
        const receiptResponse = await fetch(`${prefix}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(artifact.id)}/raw`, { signal: abort.signal, cache: 'no-store' })
        if (!receiptResponse.ok) throw new Error(`Evidence HTTP ${receiptResponse.status}`)
        metrics[side].push(...engineeringMetrics(record(await receiptResponse.json())))
      }
      if (mounted) setResult({ images, parameters, metrics })
    }
    void load().catch(error => {
      for (const url of urls.splice(0)) URL.revokeObjectURL(url)
      if (mounted && !abort.signal.aborted) setResult({ images: [], parameters: [], error: String(error) })
    })
    return () => { mounted = false; abort.abort(); for (const url of urls) URL.revokeObjectURL(url) }
  }, [projectId, candidateRef])
  if (!result) return <p role="status">Preparing native before/after views…</p>
  return <>
    {result.error && <p role="alert">{result.error}</p>}
    {result.images.map(image => <figure key={image.label}><figcaption>{image.label}</figcaption><img src={image.url} alt={`${image.label} engineering views`} style={{ width: '100%', maxWidth: 520 }} /></figure>)}
    {result.metrics && <><p>Recorded evidence only. Δ requires identical units, references and flight inputs.</p>
      <table><thead><tr><th>Metric</th><th>Base</th><th>Candidate</th><th>Δ</th></tr></thead><tbody>
        {[...new Set([...result.metrics.base,...result.metrics.candidate].map(m => m.key))].map(key => {
          const a=result.metrics!.base.find(m => m.key===key), b=result.metrics!.candidate.find(m => m.key===key)
          return <tr key={key}><td>{key}</td><td>{a?.value.toPrecision(5) ?? 'No receipt'}</td><td>{b?.value.toPrecision(5) ?? 'No receipt'}</td><td>{a && b && a.context===b.context ? (b.value-a.value).toPrecision(4) : 'Not comparable'}</td></tr>
        })}
      </tbody></table></>}
    {result.parameters.length > 0 && <table><thead><tr><th>Parameter</th><th>Previous</th><th>Actual</th></tr></thead><tbody>{result.parameters.map((row,index) => <tr key={index}><td>{row.name}</td><td>{row.previous}</td><td>{row.actual}</td></tr>)}</tbody></table>}
  </>
}
