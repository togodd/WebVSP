import { agentBase } from '../api'
import { record } from './engineeringPlots'

/** Preview durable project-owned bytes. No model mutation or approval grant. */
export async function previewCandidate(projectId: string, candidateRef: string) {
  const root = `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts`
  const response = await fetch(`${root}/${encodeURIComponent(candidateRef)}`, { cache: 'no-store', redirect: 'error' })
  if (!response.ok) throw new Error(`Candidate HTTP ${response.status}`)
  const candidate = record(await response.json())
  if (candidate.project_id !== projectId || candidate.type !== 'design_candidate_vsp3' || typeof candidate.content_hash !== 'string') throw new Error('Candidate project/type mismatch')
  const raw = await fetch(`${root}/${encodeURIComponent(candidateRef)}/raw`, { cache: 'no-store', redirect: 'error' })
  if (!raw.ok || !raw.body) throw new Error(`Snapshot HTTP ${raw.status}`)
  const reader = raw.body.getReader(), chunks: Uint8Array[] = []
  let size = 0
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > 32 * 1024 * 1024) throw new Error('Candidate exceeds 32 MiB')
      chunks.push(value)
    }
  } finally { await reader.cancel() }
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength }
  const { candidateSnapshots } = await import('../snapshotStore')
  const digest = await candidateSnapshots.put(bytes, candidate.content_hash)
  const { previewIsolatedDesign } = await import('../isolatedSweep')
  const metadata = record(candidate.metadata)
  const label = typeof metadata.label === 'string' ? metadata.label : 'Candidate'
  const preview = await previewIsolatedDesign({ bytes, name: label })
  const { useCandidateView } = await import('../candidateView')
  const { useCandidateApply } = await import('../candidateApply')
  useCandidateApply.getState().clearUndo()
  useCandidateView.getState().show({ label, digest, meshes: preview.meshes,
    geometryMeshes: preview.geometry_meshes, snapshot: { snapshot_sha256: digest, candidate_ref: candidateRef } })
  useCandidateView.getState().setMode('overlay')
  const { useStore } = await import('../../store')
  useStore.getState().refitAll()
}
