import { create } from 'zustand'
import { applyAgentDesignSnapshot, captureAgentDesignSnapshot } from '../api/wasmEngine'
import { createBrowserModelingService } from '../modeling'
import { useStore } from '../store'
import { useCandidateView } from './candidateView'
import { candidateSnapshots, SnapshotCacheMiss } from './snapshotStore'

export interface CandidateUndo {
  bytes: Uint8Array<ArrayBuffer>
  label: string
  digest: string
  appliedAt: number
}

interface CandidateApplyState {
  undo: CandidateUndo | null
  setUndo: (undo: CandidateUndo) => void
  clearUndo: () => void
}

export const useCandidateApply = create<CandidateApplyState>((set) => ({
  undo: null,
  setUndo: (undo) => set({ undo }),
  clearUndo: () => set({ undo: null }),
}))

async function candidateBytes() {
  const snapshot = useCandidateView.getState().snapshot
  if (!snapshot) throw new Error('No candidate is being shown.')
  if (snapshot.snapshot_base64) {
    return Uint8Array.from(atob(snapshot.snapshot_base64), char => char.charCodeAt(0))
  }
  try {
    return candidateSnapshots.get(snapshot.snapshot_sha256)
  } catch (error) {
    if (error instanceof SnapshotCacheMiss) throw new Error('The candidate snapshot expired; build it again first.')
    throw error
  }
}

async function refreshLiveModel() {
  useCandidateView.getState().setMode('current')
  await useStore.getState().loadTree()
  useStore.getState().refitAll()
}

/** Apply the previewed candidate as an unsaved live edit, keeping a byte-exact undo. */
export async function applyCandidateToLive() {
  const view = useCandidateView.getState()
  if (!view.snapshot || !view.label) return { ok: false as const, message: 'No candidate is being shown.' }
  if (view.opened) return { ok: false as const, message: 'The candidate is already an opened model file.' }
  const service = createBrowserModelingService()
  try {
    const candidate = await candidateBytes()
    const before = await service.model.getInfo()
    if (before.geometries.some(geom => /^(?:ngon|ngonmesh)$/i.test(geom.type))) {
      return { ok: false as const, message: 'A native NGon mesh cannot round-trip through .vsp3.' }
    }
    const current = await captureAgentDesignSnapshot()
    const base = new Uint8Array(current.bytes)
    await applyAgentDesignSnapshot(base, candidate, before.identity.modelEpoch, before.context.engineRevision)
    const after = await service.model.getInfo()
    if (after.identity.sessionId !== before.identity.sessionId
        || after.identity.modelEpoch === before.identity.modelEpoch
        || after.context.engineRevision <= before.context.engineRevision) {
      return { ok: false as const, message: 'The live model did not confirm the applied candidate.' }
    }
    useCandidateApply.getState().setUndo({
      bytes: base,
      label: view.label,
      digest: view.snapshot.snapshot_sha256,
      appliedAt: Date.now(),
    })
    await refreshLiveModel()
    return { ok: true as const, message: 'Candidate applied as an unsaved live edit.' }
  } catch (error) {
    return { ok: false as const, message: error instanceof Error ? error.message : String(error) }
  } finally { service.close() }
}

/** Restore the exact pre-apply live bytes through the same guarded path. */
export async function undoCandidateApply() {
  const undo = useCandidateApply.getState().undo
  if (!undo) return { ok: false as const, message: 'There is no applied candidate to undo.' }
  const service = createBrowserModelingService()
  try {
    const before = await service.model.getInfo()
    const current = await captureAgentDesignSnapshot()
    const base = new Uint8Array(current.bytes)
    await applyAgentDesignSnapshot(base, undo.bytes, before.identity.modelEpoch, before.context.engineRevision)
    const after = await service.model.getInfo()
    if (after.identity.sessionId !== before.identity.sessionId
        || after.identity.modelEpoch === before.identity.modelEpoch
        || after.context.engineRevision <= before.context.engineRevision) {
      return { ok: false as const, message: 'The live model did not confirm the restored snapshot.' }
    }
    useCandidateApply.getState().clearUndo()
    await refreshLiveModel()
    return { ok: true as const, message: 'Restored the pre-apply model.' }
  } catch (error) {
    return { ok: false as const, message: error instanceof Error ? error.message : String(error) }
  } finally { service.close() }
}
