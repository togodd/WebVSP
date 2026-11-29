import { useEffect, useState } from 'react'
import { agentBase } from '../api'

type Parameter = { name: string; previous: number; actual: number }
/** Read-only approval evidence is generated from saved base/candidate bytes. */
export function CandidateApproval({ projectId, candidateRef }: { projectId: string; candidateRef: string }) {
  const [result, setResult] = useState<{ images: { label: string; url: string }[]; parameters: Parameter[]; error?: string }>()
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
      const { renderIsolatedViews } = await import('../isolatedSweep')
      const refs = [{ label: 'Base', id: candidate.metadata?.base_ref }, { label: 'Candidate', id: candidateRef }]
      for (const ref of refs) {
        if (typeof ref.id !== 'string') continue
        const raw = await fetch(`${prefix}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref.id)}/raw`, { signal: abort.signal, cache: 'no-store' })
        if (!raw.ok) throw new Error(`${ref.label} HTTP ${raw.status}`)
        const bytes = new Uint8Array(await raw.arrayBuffer())
        if (bytes.byteLength > 32 * 1024 * 1024) throw new Error('Approval snapshot exceeds transport limit')
        try {
          const view = await renderIsolatedViews({ bytes, name: ref.label }, { length_unit: 'native' }, { signal: abort.signal })
          const url = URL.createObjectURL(new Blob([view.bytes], { type: 'image/png' }))
          if (!mounted) { URL.revokeObjectURL(url); return }
          urls.push(url); images.push({ label: ref.label, url })
        } catch (error) {
          // An intentionally empty new-design base has no triangles to render.
          if (ref.label !== 'Base' || !/no previewable|no finite geometry/i.test(String(error))) throw error
        }
      }
      const parameters = (candidate.metadata?.readback ?? []).flatMap((item: { parameters?: Parameter[] }) => item.parameters ?? [])
      if (mounted) setResult({ images, parameters })
    }
    void load().catch(error => { if (mounted && !abort.signal.aborted) setResult({ images: [], parameters: [], error: String(error) }) })
    return () => { mounted = false; abort.abort(); for (const url of urls) URL.revokeObjectURL(url) }
  }, [projectId, candidateRef])
  if (!result) return <p role="status">Preparing native before/after views…</p>
  return <details><summary>Before / after · native geometry and parameter changes</summary>
    {result.error && <p role="alert">{result.error}</p>}
    {result.images.map(image => <figure key={image.label}><figcaption>{image.label}</figcaption><img src={image.url} alt={`${image.label} engineering views`} style={{ width: '100%', maxWidth: 520 }} /></figure>)}
    {result.parameters.length > 0 && <table><thead><tr><th>Parameter</th><th>Previous</th><th>Actual</th></tr></thead><tbody>{result.parameters.map((row,index) => <tr key={index}><td>{row.name}</td><td>{row.previous}</td><td>{row.actual}</td></tr>)}</tbody></table>}
  </details>
}
