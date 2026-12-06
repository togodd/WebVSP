/**
 * Durable project artifact loader for 3D candidate preview and VSPAERO .adb field visualization.
 * Read-only against project artifacts; never mutates the live OpenVSP model.
 */
import { agentBase } from '../../agent/httpClient'
import { previewIsolatedDesign } from '../../agent/isolatedSweep'
import { candidateSnapshots } from '../../agent/snapshotStore'
import { useCandidateView, type CandidateSnapshot } from '../../agent/candidateView'
import { useStore } from '../../store'
import { useViewer } from '../../viewer/store'

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {}
}

export function artifactRawUrl(projectId: string, ref: string): string {
  return `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref)}/raw`
}

async function fetchArtifactMeta(projectId: string, ref: string) {
  const url = `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref)}`
  const res = await fetch(url, { cache: 'no-store', redirect: 'error' })
  if (!res.ok) throw new Error(`Artifact HTTP ${res.status}`)
  const item = asRecord(await res.json())
  const digest = typeof item.content_hash === 'string' ? item.content_hash : ''
  if (item.id !== ref || item.project_id !== projectId || !/^[a-f0-9]{64}$/.test(digest)) {
    throw new Error('Artifact identity or checksum mismatch.')
  }
  return {
    ref,
    url,
    digest,
    type: String(item.type ?? ''),
    metadata: asRecord(item.metadata),
  }
}

async function fetchArtifactBytes(rawUrl: string, expectedSha?: string): Promise<Uint8Array<ArrayBuffer>> {
  const res = await fetch(rawUrl, { cache: 'no-store', redirect: 'error' })
  if (!res.ok || !res.body) throw new Error(`Artifact raw HTTP ${res.status}`)
  const reader = res.body.getReader()
  const chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > 32 * 1024 * 1024) throw new Error('Artifact exceeds 32 MiB limit.')
      chunks.push(value)
    }
  } finally {
    await reader.cancel()
  }
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const c of chunks) {
    bytes.set(c, offset)
    offset += c.byteLength
  }
  if (expectedSha) {
    await candidateSnapshots.put(bytes, expectedSha)
  }
  return bytes
}

/** Preview a historical design_candidate_vsp3 artifact in the 3D viewport (read-only). */
export async function previewProjectCandidate(projectId: string, ref: string): Promise<CandidateSnapshot> {
  const meta = await fetchArtifactMeta(projectId, ref)
  const bytes = await fetchArtifactBytes(`${meta.url}/raw`, meta.digest)
  const label = typeof meta.metadata.label === 'string' && meta.metadata.label ? meta.metadata.label : ref.slice(0, 12)
  const snapshot: CandidateSnapshot = {
    snapshot_sha256: meta.digest,
    candidate_ref: ref,
    applyMode: meta.metadata.apply_mode === 'patch_edit' ? 'patch_edit' : 'full_model',
  }

  if (snapshot.applyMode === 'patch_edit') {
    const baseRef = meta.metadata.base_ref
    const baseEpoch = meta.metadata.base_epoch
    const baseSession = meta.metadata.base_session
    const baseRevision = meta.metadata.base_revision
    const baseSha = meta.metadata.base_sha256
    if (
      typeof baseRef === 'string' &&
      typeof baseEpoch === 'string' &&
      typeof baseSession === 'string' &&
      typeof baseRevision === 'number' &&
      Number.isSafeInteger(baseRevision)
    ) {
      const baseMeta = await fetchArtifactMeta(projectId, baseRef)
      const identity = asRecord(baseMeta.metadata.identity)
      if (
        baseMeta.digest === baseSha &&
        identity.modelEpoch === baseEpoch &&
        identity.sessionId === baseSession
      ) {
        snapshot.applyBase = {
          identity: { modelEpoch: baseEpoch, sessionId: baseSession },
          revision: baseRevision,
          bytes: await fetchArtifactBytes(`${baseMeta.url}/raw`, baseMeta.digest),
        }
        snapshot.baseEpoch = baseEpoch
        snapshot.baseRevision = baseRevision
      }
    }
  }

  const preview = await previewIsolatedDesign({ bytes, name: label })
  useCandidateView.getState().show({
    label,
    digest: snapshot.snapshot_sha256,
    meshes: preview.meshes,
    geometryMeshes: preview.geometry_meshes,
    snapshot,
  })
  useStore.getState().refitAll()
  return snapshot
}

/** Load a project-owned .adb artifact (+ optional .adb.cases & .polar) into the unified 3D Cp field overlay. */
export async function openProjectAdbArtifact(args: {
  projectId: string
  adbRef: string
  casesRef?: string | null
  polarRef?: string | null
  name?: string
}): Promise<void> {
  const { projectId, adbRef, casesRef, polarRef, name } = args
  const [adbBytes, casesBytes, polarBytes] = await Promise.all([
    fetchArtifactBytes(artifactRawUrl(projectId, adbRef)),
    casesRef ? fetchArtifactBytes(artifactRawUrl(projectId, casesRef)).catch(() => null) : null,
    polarRef ? fetchArtifactBytes(artifactRawUrl(projectId, polarRef)).catch(() => null) : null,
  ])
  const dec = new TextDecoder()
  const buf = adbBytes.buffer.slice(adbBytes.byteOffset, adbBytes.byteOffset + adbBytes.byteLength) as ArrayBuffer
  useViewer.getState().show(
    name || 'VSPAERO.adb',
    buf,
    casesBytes ? dec.decode(casesBytes) : '',
    polarBytes ? dec.decode(polarBytes) : '',
  )
}
