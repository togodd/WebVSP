import { agentBase } from '../api'
import { captureLiveBase } from '../candidateApply'
import { candidateSnapshots } from '../snapshotStore'
import { useCandidateView, type CandidateSnapshot } from '../candidateView'
import { useStore } from '../../store'
import type { DesignOperation, DesignReadback } from '../isolated/types'
import { record } from './engineeringPlots'

function artifactRoot(projectId: string) {
  return `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts`
}

export async function loadArtifact(projectId: string, ref: string, kind: string) {
  const url = `${artifactRoot(projectId)}/${encodeURIComponent(ref)}`
  const response = await fetch(url, { cache: 'no-store', redirect: 'error' })
  if (!response.ok) throw new Error(`Design artifact HTTP ${response.status}`)
  const item = record(await response.json())
  if (item.id !== ref || item.project_id !== projectId || item.type !== kind ||
      typeof item.content_hash !== 'string' || !/^[a-f0-9]{64}$/.test(item.content_hash)) {
    throw new Error('Design artifact project, type or checksum does not match.')
  }
  return { ref, url, digest: item.content_hash, metadata: record(item.metadata) }
}

async function fetchBytes(item: Awaited<ReturnType<typeof loadArtifact>>) {
  const response = await fetch(`${item.url}/raw`, { cache: 'no-store', redirect: 'error' })
  if (!response.ok || !response.body) throw new Error(`Design snapshot HTTP ${response.status}`)
  const reader = response.body.getReader(), chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > 32 * 1024 * 1024) throw new Error('Design snapshot exceeds 32 MiB.')
      chunks.push(value)
    }
  } finally { await reader.cancel() }
  if (!size) throw new Error('Design snapshot is empty.')
  const bytes = new Uint8Array(size)
  let offset = 0
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength }
  await candidateSnapshots.put(bytes, item.digest)
  return bytes
}

export async function loadCandidate(projectId: string, ref: string) {
  const item = await loadArtifact(projectId, ref, 'design_candidate_vsp3')
  const { metadata } = item
  const label = typeof metadata.label === 'string' ? metadata.label : 'Candidate'
  const bytes = await fetchBytes(item)
  const snapshot: CandidateSnapshot = { snapshot_sha256: item.digest, candidate_ref: ref,
    applyMode: metadata.apply_mode === 'patch_edit' ? 'patch_edit' : 'full_model' }
  if (snapshot.applyMode === 'patch_edit') {
    if (typeof metadata.base_ref !== 'string' || typeof metadata.base_epoch !== 'string' ||
        typeof metadata.base_session !== 'string' || typeof metadata.base_revision !== 'number' ||
        !Number.isSafeInteger(metadata.base_revision)) throw new Error('The patch has an invalid live baseline.')
    const base = await loadArtifact(projectId, metadata.base_ref, 'design_base_vsp3')
    const identity = record(base.metadata.identity)
    if (base.digest !== metadata.base_sha256 || identity.modelEpoch !== metadata.base_epoch ||
        identity.sessionId !== metadata.base_session || base.metadata.base_revision !== metadata.base_revision) {
      throw new Error('The patch baseline checksum or native identity does not match.')
    }
    snapshot.applyBase = {
      identity: { modelEpoch: metadata.base_epoch, sessionId: metadata.base_session },
      revision: metadata.base_revision, bytes: await fetchBytes(base),
    }
  }
  await candidateSnapshots.put(bytes, item.digest)
  return { item, bytes, label, snapshot }
}

/** Preview durable project-owned bytes without mutating the live model. */
export async function previewCandidate(projectId: string, ref: string) {
  const candidate = await loadCandidate(projectId, ref)
  const { previewIsolatedDesign } = await import('../isolatedSweep')
  const { bytes, label, snapshot } = candidate
  const preview = await previewIsolatedDesign({ bytes, name: label })
  useCandidateView.getState().show({ label, digest: snapshot.snapshot_sha256, meshes: preview.meshes,
    geometryMeshes: preview.geometry_meshes, snapshot })
  useStore.getState().refitAll()
  return snapshot
}

type ReplayStep = { operations: DesignOperation[]; readback: DesignReadback[] }
const numericOperations = new Set(['set_parameter', 'batch_set_parameters', 'set_container_parameter', 'set_mass_props', 'transform_geometry', 'add_parm_link'])
const wingDimensions = ['previous_projected_span', 'previous_area', 'previous_total_chord', 'projected_span', 'area', 'total_chord']
const near = (a: number, b: number) => Number.isFinite(a) && Number.isFinite(b) &&
  Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(b))

function readStep(metadata: Record<string, unknown>): ReplayStep {
  const operations = metadata.operations as DesignOperation[]
  const readback = metadata.readback as DesignReadback[]
  if (!Array.isArray(operations) || !operations.length || operations.length > 128 ||
      !Array.isArray(readback) || readback.length !== operations.length) {
    throw new Error('The patch lacks a complete native readback.')
  }
  for (const [index, operation] of operations.entries()) {
    const result = readback[index]
    const numeric = numericOperations.has(operation?.kind) && result?.parameters?.length
    const rename = operation?.kind === 'rename_geometry' && typeof result?.details?.previous_name === 'string'
    const set = operation?.kind === 'set_geom_set' && typeof result?.details?.previous_enabled === 'boolean' &&
      (operation.name === undefined || typeof result.details.previous_name === 'string')
    const resize = operation?.kind === 'rescale_wing' && wingDimensions.every(key => Number.isFinite(result?.details?.[key]))
    const drivers = operation?.kind === 'set_driver_group' && Array.isArray(result?.details?.previous_drivers) &&
      result.details.previous_drivers.length === 3
    if (!numeric && !rename && !set && !resize && !drivers) {
      throw new Error(`Operation ${index + 1} (${operation?.kind}) lacks a verifiable pre-edit value. Save a copy or prepare a new patch.`)
    }
  }
  return { operations, readback }
}

function checkReplay(expected: DesignReadback[], actual: DesignReadback[]) {
  if (actual.length !== expected.length) throw new Error('The native replay did not return every operation.')
  for (const [index, old] of expected.entries()) {
    const next = actual[index]
    if (old.kind !== next.kind || old.geometry_id !== next.geometry_id || old.container_id !== next.container_id ||
        old.section_id !== next.section_id || old.parameters?.length !== next.parameters?.length) {
      throw new Error(`Rebase conflict at operation ${index + 1}: the target or its native driver layout changed.`)
    }
    if (old.kind === 'rename_geometry' && (old.details?.previous_name !== next.details?.previous_name || old.name !== next.name) ||
        old.kind === 'set_geom_set' && (old.details?.previous_enabled !== next.details?.previous_enabled ||
          (old.details?.previous_name !== undefined && old.details.previous_name !== next.details?.previous_name) ||
          old.details?.enabled !== next.details?.enabled ||
          old.details?.set_index !== next.details?.set_index || old.details?.name !== next.details?.name)) {
      throw new Error(`Rebase conflict at operation ${index + 1}: the original name or set membership changed.`)
    }
    if (old.kind === 'rescale_wing' && wingDimensions.some(key => !near(Number(old.details?.[key]), Number(next.details?.[key]))) ||
        old.kind === 'set_driver_group' && JSON.stringify(old.details?.previous_drivers) !== JSON.stringify(next.details?.previous_drivers)) {
      throw new Error(`Rebase conflict at operation ${index + 1}: the wing dimensions or drivers changed.`)
    }
    const current = new Map(next.parameters?.map(parameter => [parameter.parameter_ref, parameter]))
    for (const parameter of old.parameters ?? []) {
      const readback = current.get(parameter.parameter_ref)
      if (!readback || !near(readback.previous, parameter.previous) || !near(readback.actual, parameter.actual)) {
        throw new Error(`Rebase conflict at ${parameter.name} (${parameter.parameter_ref}): the original value or native result changed.`)
      }
    }
  }
}

// A native write can also move linked or driven parameters outside its direct readback.
// Reject a replay that would change a manually edited value or reach a new parameter.
function snapshotParameters(bytes: Uint8Array<ArrayBuffer>) {
  const model = new DOMParser().parseFromString(new TextDecoder().decode(bytes), 'application/xml')
  if (model.documentElement.tagName !== 'Vsp_Geometry') throw new Error('The native snapshot could not be checked for rebase conflicts.')
  const parameters = new Map<string, { name: string; value: number; relativePose?: number[] }>()
  for (const node of model.querySelectorAll('[Value][ID]')) {
    const group = node.parentElement
    let relativePose: number[] | undefined
    // Bounding boxes and the inactive coordinate representation are native readbacks.
    if (group?.tagName === 'BBox') continue
    if (group?.tagName === 'XForm' && /^[XYZ]_(Rel_)?(Location|Rotation)$/.test(node.tagName)) {
      const mode = group.querySelector('Abs_Or_Relitive_flag')?.getAttribute('Value')
      if (mode != null && (Number(mode) === 1) !== node.tagName.includes('_Rel_')) continue
      if (mode != null && Number(mode) === 0) {
        relativePose = Array.from(group.children).filter(part => /^[XYZ]_Rel_(Location|Rotation)$/.test(part.tagName))
          .map(part => Number(part.getAttribute('Value')))
      }
    }
    const value = Number(node.getAttribute('Value'))
    if (Number.isFinite(value)) parameters.set(node.getAttribute('ID')!, { name: node.tagName, value, relativePose })
  }
  return parameters
}

function checkIndirectWrites(original: Uint8Array<ArrayBuffer>, candidate: Uint8Array<ArrayBuffer>,
  latest: Uint8Array<ArrayBuffer>, replay: Uint8Array<ArrayBuffer>) {
  const baseline = snapshotParameters(original), planned = snapshotParameters(candidate)
  const before = snapshotParameters(latest), after = snapshotParameters(replay)
  for (const [id, value] of before) {
    const measured = after.get(id)
    if (measured && near(measured.value, value.value)) continue
    // OpenVSP also updates a child's absolute coordinates when its attachment moves.
    if (value.relativePose?.length === 6 && measured?.relativePose?.length === 6 &&
        value.relativePose.every((coordinate, index) => near(coordinate, measured.relativePose![index]))) continue
    const old = baseline.get(id), next = planned.get(id)
    if (!old || !next || near(old.value, next.value) || !near(value.value, old.value)) {
      throw new Error(`Rebase conflict at ${value.name} (${id}): the patch would alter a parameter outside its original changes.`)
    }
  }
}

export async function rebaseCandidate(projectId: string, ref: string) {
  const { item, snapshot, label, bytes: originalCandidate } = await loadCandidate(projectId, ref)
  if (!snapshot.applyBase) throw new Error('This candidate has no live patch baseline.')
  const steps: ReplayStep[] = []
  let current = item
  for (;;) {
    if (steps.length >= 16 || current.metadata.apply_mode !== 'patch_edit' ||
        current.metadata.base_ref !== item.metadata.base_ref || current.metadata.base_sha256 !== item.metadata.base_sha256) {
      throw new Error('The patch lineage cannot be replayed safely.')
    }
    steps.unshift(readStep(current.metadata))
    const parent = current.metadata.derived_from
    if (parent == null || parent === item.metadata.base_ref) break
    if (typeof parent !== 'string') throw new Error('The patch lineage is invalid.')
    current = await loadArtifact(projectId, parent, 'design_candidate_vsp3')
  }
  const base = await captureLiveBase()
  // Never bind IDs from an unrelated or reopened model to a saved patch.
  if (base.identity.sessionId !== snapshot.applyBase.identity.sessionId ||
      base.identity.modelEpoch !== snapshot.applyBase.identity.modelEpoch) {
    throw new Error('The original model is no longer open in this tab. Save a copy or create a new patch.')
  }
  const { buildIsolatedDesign, previewIsolatedDesign } = await import('../isolatedSweep')
  let bytes = base.bytes
  for (const { operations, readback } of steps) {
    const replay = await buildIsolatedDesign({ bytes, name: label }, operations)
    checkReplay(readback, replay.readback)
    if (replay.changed_after_write?.length) throw new Error('Rebase conflict: native drivers changed written values.')
    bytes = replay.bytes
  }
  checkIndirectWrites(snapshot.applyBase.bytes, originalCandidate, base.bytes, bytes)
  const changed = await previewIsolatedDesign({ bytes, name: label })
  const before = await previewIsolatedDesign({ bytes: base.bytes, name: base.name })
  const digest = await candidateSnapshots.put(bytes, changed.snapshotSha256)
  const rebased: CandidateSnapshot = { ...snapshot, snapshot_sha256: digest, applyBase: base, rebased: true }
  useCandidateView.getState().show({ label, digest, meshes: changed.meshes, baseMeshes: before.meshes,
    geometryMeshes: changed.geometry_meshes, snapshot: rebased })
  useStore.getState().refitAll()
  return rebased
}
