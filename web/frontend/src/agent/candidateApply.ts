import { effectGuard } from './effectGuard'
import { create } from 'zustand'
import { WasmEngineError } from '../api/engineTypes'
import type { ModelTree } from '../api/types'
import { applyAgentDesignSnapshot, captureAgentDesignSnapshot, saveWorkspaceCopy } from '../api/wasmEngine'
import {
  rebindPinnedEpoch,
  restoreManualBaseline,
  snapshotManualBaseline,
  syncManualBaseline,
  type ManualBaselineSnapshot,
} from '../domain/relay/relayStore'
import { classifyRuntimeErrorCode } from '../kernel/transport/contractAdapter'
import { resolveCandidateBytes } from '../kernel/transport/candidateArtifacts'
import { createBrowserModelingService, type ModelIdentity } from '../modeling'
import { useStore } from '../store'
import { associateWorkspaceModel, useModelAssociation } from '../workspace/modelAssociation'
import { useCandidateView, type CandidateSnapshot } from './candidateView'
import { useAgent } from './store'

export interface ApplyHistorySyncHook {
  setAiSyncing: (active: boolean) => void
  acknowledgeAiSync: (tree: ModelTree | null) => void
}

export interface ApplyLiveSyncHook {
  markSynced: (info: {
    sha: string
    projectId: string | null
    epoch: string
    candidateRef?: string
  }) => void
}

let historySyncHook: ApplyHistorySyncHook | null = null
let liveSyncHook: ApplyLiveSyncHook | null = null

export function registerApplyHistorySyncHook(hook: ApplyHistorySyncHook | null): () => void {
  historySyncHook = hook
  return () => {
    if (historySyncHook === hook) historySyncHook = null
  }
}

export function registerApplyLiveSyncHook(hook: ApplyLiveSyncHook | null): () => void {
  liveSyncHook = hook
  return () => {
    if (liveSyncHook === hook) liveSyncHook = null
  }
}

export function notifyAppliedLiveSync(info: {
  sha: string
  projectId: string | null
  epoch: string
  candidateRef?: string
}): void {
  liveSyncHook?.markSynced(info)
}

export type ApplyMode = 'full_model'
export type ApplyBase = {
  identity: ModelIdentity
  revision: number
  bytes: Uint8Array<ArrayBuffer>
}
export type CandidateUndo = {
  before: ApplyBase
  after: ApplyBase
  candidateRef?: string
  digest: string
  path: string | null
  previousName: string
  preApplyManualBaseline: ManualBaselineSnapshot | null
}
type ApplyState = { undo: CandidateUndo | null; clearUndo: () => void }
export const useCandidateApply = create<ApplyState>((set) => ({
  undo: null,
  clearUndo: () => set({ undo: null }),
}))

export class CandidateConflict extends Error {
  readonly code: 'patch' | 'undo'
  constructor(code: 'patch' | 'undo', message: string) { super(message); this.code = code }
}
type Capture = Awaited<ReturnType<typeof captureLiveBase>>

export async function captureLiveBase() {
  const service = createBrowserModelingService()
  try {
    const info = await service.model.getInfo()
    if (info.geometries.some(geom => /^(?:ngon|ngonmesh)$/i.test(geom.type))) {
      throw new Error('A native NGon mesh cannot round-trip through .vsp3.')
    }
    const { bytes, name } = await captureAgentDesignSnapshot()
    const after = await service.model.getInfo(info.identity)
    if (after.context.engineRevision !== info.context.engineRevision) {
      throw new Error('The live model changed during capture. Try again.')
    }
    return { identity: info.identity, revision: info.context.engineRevision, bytes, name }
  } finally { service.close() }
}

let txChain: Promise<void> = Promise.resolve()

async function transact<T>(work: () => Promise<T>): Promise<T> {
  const prev = txChain
  let release!: () => void
  txChain = new Promise<void>((resolve) => {
    release = resolve
  })
  await prev
  try {
    return await work()
  } finally {
    release()
  }
}

/** Shared serialized mutual-exclusion lock for all live WASM snapshot writes (manual apply, undo, open, and AI live sync). */
export function runWithApplyTransaction<T>(work: () => Promise<T>): Promise<T> {
  return transact(work)
}

function currentPath(base: ApplyBase) {
  const association = useModelAssociation.getState()
  return association.status === 'present' && association.epoch === base.identity.modelEpoch ? association.path : null
}

async function refreshLiveModel(path: string | null, epoch: string) {
  useCandidateView.getState().setMode('current')
  // The engine receipt already confirmed the write. A view refresh can fail independently.
  await useStore.getState().loadTree().catch(() => {})
  const tree = useStore.getState().tree
  historySyncHook?.acknowledgeAiSync(tree)
  if (path && tree?.modelEpoch === epoch) associateWorkspaceModel(path, tree)
  useStore.getState().refitAll()
}

async function applyNative(base: ApplyBase, bytes: Uint8Array<ArrayBuffer>, modelName?: string) {
  const result = await applyAgentDesignSnapshot(base.bytes, bytes, base.identity.modelEpoch, base.revision, modelName)
  if (result.epoch === base.identity.modelEpoch || result.revision <= base.revision) {
    throw new Error('OpenVSP did not confirm the replacement identity. Inspect the live model.')
  }
  return { result, after: {
    bytes: result.bytes,
    revision: result.revision,
    identity: { sessionId: base.identity.sessionId, modelEpoch: result.epoch },
  } }
}

/** Both the approved browser RPC and the workbench use this transaction. */
export async function applyGuardedCandidate(
  base: ApplyBase, bytes: Uint8Array<ArrayBuffer>,
  candidate: Pick<CandidateSnapshot, 'snapshot_sha256' | 'candidate_ref' | 'applyMode'>,
  check = effectGuard(), runId?: string,
) {
  return transact(async () => {
    const service = createBrowserModelingService()
    historySyncHook?.setAiSyncing(true)
    try {
      const live = await service.model.getInfo(base.identity)
      if (live.context.engineRevision !== base.revision) throw new CandidateConflict('patch', 'The live model changed after this base was frozen.')
      if (live.geometries.some(geom => /^(?:ngon|ngonmesh)$/i.test(geom.type))) {
        throw new WasmEngineError(422, 'A native NGon mesh cannot round-trip through .vsp3.', 'not_written', null, 'APPLY_UNAVAILABLE')
      }
      const existingUndo = useCandidateApply.getState().undo
      const undoStillContiguous = Boolean(
        existingUndo &&
          existingUndo.after.identity.modelEpoch === base.identity.modelEpoch &&
          existingUndo.after.revision === base.revision,
      )
      const path = currentPath(base)
      const preApplyManualBaseline = undoStillContiguous
        ? existingUndo!.preApplyManualBaseline
        : snapshotManualBaseline()
      const preserveName = undoStillContiguous && existingUndo!.digest === candidate.snapshot_sha256
      await check('apply_live', runId)
      const { result, after } = await applyNative(base, bytes, preserveName ? undefined : 'Untitled.vsp3')
      useCandidateApply.setState({
        undo: {
          before: undoStillContiguous ? existingUndo!.before : base,
          after,
          candidateRef: candidate.candidate_ref,
          digest: candidate.snapshot_sha256,
          path: undoStillContiguous ? existingUndo!.path : path,
          previousName: undoStillContiguous ? existingUndo!.previousName : result.previousName,
          preApplyManualBaseline,
        },
      })
      useCandidateView.getState().clear()
      if (undoStillContiguous) rebindPinnedEpoch(result.epoch)
      await refreshLiveModel(preserveName ? (undoStillContiguous ? existingUndo!.path : path) : null, result.epoch)
      await syncManualBaseline().catch(() => {})
      notifyAppliedLiveSync({
        sha: candidate.snapshot_sha256,
        projectId: useAgent.getState().projectId,
        epoch: result.epoch,
        candidateRef: candidate.candidate_ref,
      })
      return { identity: after.identity, context: { ...live.context, engineRevision: result.revision },
        geometry_count: result.geometryCount, replaced_live_model: !preserveName }
    } finally {
      historySyncHook?.setAiSyncing(false)
      service.close()
    }
  })
}

function conflict(error: unknown) {
  return error instanceof CandidateConflict || (typeof error === 'object' && error !== null && 'code' in error &&
    (error.code === 'STALE_BASE' || error.code === 'STALE_MODEL'))
}

export async function applyCandidateToLive(snapshot: CandidateSnapshot, replacement?: ApplyBase) {
  if (!replacement) throw new Error('Choose explicit full-model replacement or save a copy.')
  try {
    const check = effectGuard()
    const bytes = await resolveCandidateBytes(snapshot, useAgent.getState().projectId)
    await applyGuardedCandidate(replacement, bytes, snapshot, check)
  } catch (error) {
    if (classifyRuntimeErrorCode(error) === 'LIVE_APPLY_REQUIRES_NATIVE_OPEN') {
      useCandidateView.getState().markHasAdvLinks(snapshot.snapshot_sha256)
    }
    throw error
  }
}

/** Forced undo is guarded against the model the user actually reviewed in the warning. */
export async function undoCandidateApply(forceBase?: Capture) {
  await transact(async () => {
    const undo = useCandidateApply.getState().undo
    if (!undo) throw new Error('There is no applied candidate to undo.')
    if (forceBase && (forceBase.identity.sessionId !== undo.after.identity.sessionId ||
        forceBase.identity.modelEpoch !== undo.after.identity.modelEpoch)) {
      throw new Error('A different model is open. Reopen a saved copy to recover the previous design.')
    }
    const base = forceBase ?? undo.after
    historySyncHook?.setAiSyncing(true)
    try {
      const { result } = await applyNative(base, undo.before.bytes, undo.previousName)
      useCandidateApply.getState().clearUndo()
      // Rebind restored manual baseline + pinned locks to the new post-undo engine epoch BEFORE loadTree triggers reconcileEpoch
      restoreManualBaseline(undo.preApplyManualBaseline, result.epoch)
      await refreshLiveModel(undo.path, result.epoch)
    } catch (error) {
      if (conflict(error)) throw new CandidateConflict('undo', 'The live model has edits made after applying. Save a copy or explicitly restore the previous snapshot.')
      throw error
    } finally {
      historySyncHook?.setAiSyncing(false)
    }
  })
}

export function saveDesignCopy(bytes: Uint8Array<ArrayBuffer>, label: string) {
  return saveWorkspaceCopy(bytes, label, 'vsp3')
}
