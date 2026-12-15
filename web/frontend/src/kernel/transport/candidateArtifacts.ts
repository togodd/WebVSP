/**
 * Durable project artifact loader for 3D candidate preview and VSPAERO .adb field visualization.
 * Read-only against project artifacts; never mutates the live OpenVSP model.
 */
import { agentFetch, fetchBoundedBytes } from '../../agent/httpClient'
import { previewIsolatedDesign } from '../../agent/isolatedSweep'
import { candidateSnapshots, SnapshotCacheMiss } from '../../agent/snapshotStore'
import { useCandidateView, type CandidateSnapshot } from '../../agent/candidateView'
import { readEngineFile } from '../../api/wasmEngine'
import { base64ToBytes, sha256Hex } from '../../lib/crypto'
import { asRecord } from '../../lib/records'
import { useStore } from '../../store'
import { useViewer } from '../../viewer/store'
import {
  normalizeParmDiff,
  type CandidateConvergence,
  type CandidateParmDiffRow,
} from './contractAdapter'

export function artifactRawPath(projectId: string, ref: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref)}/raw`
}

async function fetchArtifactMeta(projectId: string, ref: string) {
  const path = `/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref)}`
  const res = await agentFetch(path, { cache: 'no-store', redirect: 'error' })
  if (!res.ok) throw new Error(`Artifact HTTP ${res.status}`)
  const item = asRecord(await res.json())
  const digest = typeof item.content_hash === 'string' ? item.content_hash : ''
  if (item.id !== ref || item.project_id !== projectId || !/^[a-f0-9]{64}$/.test(digest)) {
    throw new Error('Artifact identity or checksum mismatch.')
  }
  return {
    ref,
    path,
    digest,
    type: String(item.type ?? ''),
    metadata: asRecord(item.metadata),
  }
}

async function fetchArtifactBytes(rawPath: string, expectedSha?: string): Promise<Uint8Array<ArrayBuffer>> {
  const bytes = await fetchBoundedBytes(rawPath, 32 * 1024 * 1024, undefined, 'Artifact exceeds 32 MiB limit.')
  if (expectedSha) {
    await candidateSnapshots.put(bytes, expectedSha)
  }
  return bytes
}

/**
 * Resolve candidate .vsp3 bytes from inline base64, tab-local LRU cache, or
 * (after 48 MiB LRU eviction) transparently from the durable backend artifact store.
 */
export async function resolveCandidateBytes(
  snapshot: CandidateSnapshot,
  projectId: string | null,
): Promise<Uint8Array<ArrayBuffer>> {
  if (snapshot.snapshot_base64) {
    return base64ToBytes(snapshot.snapshot_base64)
  }
  try {
    return candidateSnapshots.get(snapshot.snapshot_sha256)
  } catch (error) {
    if (!(error instanceof SnapshotCacheMiss) || !projectId || !snapshot.candidate_ref) {
      throw error
    }
    return await fetchArtifactBytes(
      artifactRawPath(projectId, snapshot.candidate_ref),
      snapshot.snapshot_sha256,
    )
  }
}

export interface PreviewCandidateHints {
  hasAdvLinks?: boolean
  parmDiff?: CandidateParmDiffRow[]
  convergence?: CandidateConvergence
}

async function candidateParmDiff(
  projectId: string,
  meta: Awaited<ReturnType<typeof fetchArtifactMeta>>,
  hints?: PreviewCandidateHints,
): Promise<CandidateParmDiffRow[]> {
  const data = meta.metadata
  if (data.source !== 'isolated_python' && !('parameter_diff_base' in data) && !('parameter_readback_status' in data)) {
    return normalizeParmDiff({
      parm_diff: data.parm_diff ?? hints?.parmDiff,
      readback: data.readback,
      adv_link_readback: data.adv_link_readback,
    })
  }
  const base = asRecord(data.parameter_diff_base)
  if (data.parameter_readback_status !== 'complete' || !Array.isArray(data.parm_diff) ||
      typeof base.ref !== 'string' || base.ref === meta.ref ||
      base.ref !== data.derived_from || base.ref !== data.parent_candidate_id ||
      typeof base.sha256 !== 'string') return []
  const rows = normalizeParmDiff({ parm_diff: data.parm_diff })
  if (rows.length !== data.parm_diff.length || rows.some((row) => !row.parm_id)) return []
  try {
    const parent = await fetchArtifactMeta(projectId, base.ref)
    return parent.digest === base.sha256 ? rows : []
  } catch {
    return []
  }
}

let previewSeq = 0

/** Cancel any in-flight async candidate preview (e.g. on thread switch). */
export function cancelPendingCandidatePreview(): void {
  previewSeq++
}

/** Preview a historical or Sidecar-built design_candidate_vsp3 artifact in the 3D viewport (read-only). */
export async function previewProjectCandidate(
  projectId: string,
  ref: string,
  hints?: PreviewCandidateHints,
): Promise<CandidateSnapshot> {
  const seq = ++previewSeq
  const startGen = useCandidateView.getState().generation
  const meta = await fetchArtifactMeta(projectId, ref)
  const bytes = await fetchArtifactBytes(`${meta.path}/raw`, meta.digest)
  const label = typeof meta.metadata.label === 'string' && meta.metadata.label ? meta.metadata.label : ref.slice(0, 12)
  const cfgCounts = asRecord(meta.metadata.configuration_counts)
  const advLinkCount = typeof cfgCounts.adv_links === 'number' ? cfgCounts.adv_links : 0
  const advReadback = meta.metadata.adv_link_readback
  const hasAdvLinks = Boolean(
    hints?.hasAdvLinks ||
      meta.metadata.has_adv_links ||
      advLinkCount > 0 ||
      (Array.isArray(advReadback) && advReadback.length > 0),
  )
  const parmDiff = await candidateParmDiff(projectId, meta, hints)

  const currentView = useCandidateView.getState()
  const preservedConvergence =
    hints?.convergence ??
    (currentView.digest === meta.digest ? currentView.snapshot?.convergence : undefined)

  const snapshot: CandidateSnapshot = {
    snapshot_sha256: meta.digest,
    candidate_ref: ref,
    applyMode: meta.metadata.apply_mode === 'patch_edit' ? 'patch_edit' : 'full_model',
    ...(hasAdvLinks ? { hasAdvLinks: true } : {}),
    ...(parmDiff.length ? { parmDiff } : {}),
    ...(preservedConvergence ? { convergence: preservedConvergence } : {}),
  }

  let baseBytesForOverlay: Uint8Array<ArrayBuffer> | null = null
  const baseRef = meta.metadata.base_ref
  if (snapshot.applyMode === 'patch_edit') {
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
        const fetchedBase = await fetchArtifactBytes(`${baseMeta.path}/raw`, baseMeta.digest)
        baseBytesForOverlay = fetchedBase
        snapshot.applyBase = {
          identity: { modelEpoch: baseEpoch, sessionId: baseSession },
          revision: baseRevision,
          bytes: fetchedBase,
        }
        snapshot.baseEpoch = baseEpoch
        snapshot.baseRevision = baseRevision
      }
    }
  } else if (typeof meta.metadata.derived_from === 'string' && meta.metadata.derived_from) {
    const parentMeta = await fetchArtifactMeta(projectId, meta.metadata.derived_from).catch(() => null)
    if (parentMeta && Number(parentMeta.metadata.geometry_count ?? 0) > 0) {
      baseBytesForOverlay = await fetchArtifactBytes(`${parentMeta.path}/raw`, parentMeta.digest).catch(() => null)
    }
  }

  const preview = await previewIsolatedDesign({ bytes, name: label })
  let baseMeshes: ArrayBuffer[] = []
  if (baseBytesForOverlay) {
    baseMeshes = await previewIsolatedDesign({ bytes: baseBytesForOverlay, name: `${label}-base` })
      .then((res) => res.meshes)
      .catch(() => [])
  }
  if (seq !== previewSeq || useCandidateView.getState().generation !== startGen) {
    return snapshot
  }
  useCandidateView.getState().show({
    label,
    digest: snapshot.snapshot_sha256,
    meshes: preview.meshes,
    baseMeshes,
    geometryMeshes: preview.geometry_meshes,
    snapshot,
  })
  useStore.getState().refitAll()
  return snapshot
}

/** Load 1+ candidate artifacts into multi-overlay 3D comparison without altering the live model. */
export async function overlayProjectCandidates(
  projectId: string,
  refs: Array<{ ref: string; label?: string }>,
): Promise<void> {
  for (const item of refs.slice(0, 4)) {
    const meta = await fetchArtifactMeta(projectId, item.ref)
    const bytes = await fetchArtifactBytes(`${meta.path}/raw`, meta.digest)
    const label =
      item.label ||
      (typeof meta.metadata.label === 'string' && meta.metadata.label ? meta.metadata.label : item.ref.slice(0, 12))
    const preview = await previewIsolatedDesign({ bytes, name: `${label}.vsp3` })
    useCandidateView.getState().addCompareOverlay({
      id: `art_${item.ref}`,
      label,
      digest: meta.digest,
      meshes: preview.meshes,
    })
  }
}

/** Load a project-owned .adb artifact (+ optional .adb.cases & .polar) into the unified 3D Cp field overlay. */
export async function openProjectAdbArtifact(args: {
  projectId: string
  adbRef: string
  casesRef?: string | null
  polarRef?: string | null
  expectedSnapshotSha?: string
  name?: string
}): Promise<void> {
  const { projectId, adbRef, casesRef, polarRef, expectedSnapshotSha, name } = args
  const model = useStore.getState().tree
  const [adbMeta, casesMeta, polarMeta] = await Promise.all([
    fetchArtifactMeta(projectId, adbRef),
    casesRef ? fetchArtifactMeta(projectId, casesRef) : null,
    polarRef ? fetchArtifactMeta(projectId, polarRef) : null,
  ])
  const sha = adbMeta.metadata.snapshot_sha256
  const sourceRef = adbMeta.metadata.source_ref
  const matches = (meta: Awaited<ReturnType<typeof fetchArtifactMeta>>) =>
    meta.metadata.snapshot_sha256 === sha && meta.metadata.source_ref === sourceRef &&
    meta.metadata.analysis === adbMeta.metadata.analysis
  if ((expectedSnapshotSha && expectedSnapshotSha !== sha) ||
      (casesMeta && !matches(casesMeta)) || (polarMeta && !matches(polarMeta))) {
    useViewer.getState().close()
    throw new Error('Aerodynamic artifacts do not match the analysis snapshot.')
  }
  const matchingPolar = !!polarMeta && typeof sha === 'string' && /^[a-f0-9]{64}$/.test(sha)
  const source = matchingPolar && typeof sourceRef === 'string'
    ? await fetchArtifactMeta(projectId, sourceRef).catch(() => null) : null
  if (source && source.digest !== sha) {
    useViewer.getState().close()
    throw new Error('Aerodynamic artifacts do not match the source snapshot checksum.')
  }
  const candidateVersion = source?.type === 'design_candidate_vsp3' && typeof sha === 'string'
    ? { projectId, sha256: sha } : undefined
  const [adbBytes, casesBytes, polarBytes, diskSha] = await Promise.all([
    fetchArtifactBytes(`${adbMeta.path}/raw`, adbMeta.digest),
    casesMeta ? fetchArtifactBytes(`${casesMeta.path}/raw`, casesMeta.digest) : null,
    polarMeta ? fetchArtifactBytes(`${polarMeta.path}/raw`, polarMeta.digest) : null,
    matchingPolar && model?.dirty === false && model.rawFileName?.startsWith('/work/')
      ? readEngineFile(model.rawFileName).then(sha256Hex).catch(() => null) : null,
  ])
  const version = matchingPolar && diskSha === sha && model?.modelEpochValid && model.modelEpoch
    ? { epoch: model.modelEpoch, revision: model.rev }
    : undefined
  const dec = new TextDecoder()
  const buf = adbBytes.buffer.slice(adbBytes.byteOffset, adbBytes.byteOffset + adbBytes.byteLength) as ArrayBuffer
  useViewer.getState().show(
    name || 'VSPAERO.adb',
    buf,
    casesBytes ? dec.decode(casesBytes) : '',
    polarBytes && (matchingPolar || !sha) ? dec.decode(polarBytes) : '',
    undefined,
    0,
    version,
    version ? undefined : candidateVersion,
  )
}
