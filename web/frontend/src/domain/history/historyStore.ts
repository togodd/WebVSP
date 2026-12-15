/**
 * Dual-Layer History Store (A4):
 * - Layer 1 (Fast Parameter Undo/Redo): backed directly by OpenVSP's native ParmMgr stack
 *   (POST /undo, POST /redo, GET /history). Never reloads .vsp3, never bumps modelEpoch,
 *   and preserves pinned parameters, candidate preview state, and selection.
 * - Layer 2 (Structural / AI / Manual Checkpoints): lightweight .vsp3 snapshots captured on
 *   topology changes (geom add/delete/duplicate) and explicit user checkpoints, restored via
 *   restoreCheckpointModel while rebinding pinned parameters to the new epoch.
 */
import { create } from 'zustand'
import { registerApplyHistorySyncHook, undoCandidateApply, useCandidateApply } from '../../agent/candidateApply'
import { api } from '../../api/client'
import type { ModelTree, NativeUndoStep } from '../../api/types'
import { readEngineFile, restoreCheckpointModel, snapshotModel } from '../../api/wasmEngine'
import { useStore } from '../../store'
import { rebindPinnedEpoch } from '../relay/relayStore'

export type CheckpointKind = 'baseline' | 'structural' | 'ai_apply' | 'manual'

export interface HistoryCheckpoint {
  id: string
  kind: CheckpointKind
  label: string
  createdAt: number
  rev: number
  epoch: string
  geomCount: number
  topologySig: string
  fileName: string
  bytes: Uint8Array<ArrayBuffer>
}

const MAX_CHECKPOINTS = 20
const MAX_CHECKPOINT_BYTES = 48 * 1024 * 1024

let nextCheckpointSeq = 1
let historyGen = 0
let captureInFlight = false
let pendingObserveTree: ModelTree | null = null
let activeModelKey: string | null = null

async function restoreAndSyncEpoch(target: HistoryCheckpoint): Promise<string> {
  const res = await restoreCheckpointModel(target.bytes, target.fileName)
  if (res.epoch) rebindPinnedEpoch(res.epoch)
  return res.epoch || target.epoch
}

function topologySignature(tree: ModelTree): string {
  return tree.geoms.map((g) => `${g.id}:${g.type}`).join('|')
}

function modelIdentityKey(tree: ModelTree): string {
  return `${tree.vehicleId ?? ''}::${tree.rawFileName ?? ''}::${tree.modelEpoch ?? ''}`
}

function pruneCheckpoints(list: HistoryCheckpoint[]): HistoryCheckpoint[] {
  let out = list.slice(-MAX_CHECKPOINTS)
  let total = out.reduce((acc, item) => acc + item.bytes.byteLength, 0)
  while (out.length > 2 && total > MAX_CHECKPOINT_BYTES) {
    const removed = out.shift()!
    total -= removed.bytes.byteLength
  }
  return out
}

interface HistoryState {
  busy: boolean
  restoring: boolean
  aiSyncing: boolean
  parmUndoSteps: NativeUndoStep[]
  parmRedoSteps: NativeUndoStep[]
  checkpoints: HistoryCheckpoint[]
  redoCheckpoints: HistoryCheckpoint[]
  lastTopologySig: string | null
  lastError: string | null

  setAiSyncing: (syncing: boolean) => void
  acknowledgeAiSync: (tree: ModelTree | null) => void
  refreshNativeHistory: () => Promise<void>
  observeModelTree: (tree: ModelTree | null) => void
  captureCheckpoint: (kind: CheckpointKind, label: string) => Promise<HistoryCheckpoint | null>
  restoreCheckpointById: (id: string) => Promise<void>
  revertCandidateApply: () => Promise<boolean>
  performUndo: () => Promise<boolean>
  performRedo: () => Promise<boolean>
  clearCheckpoints: () => void
}

export const useHistoryStore = create<HistoryState>((set, get) => ({
  busy: false,
  restoring: false,
  aiSyncing: false,
  parmUndoSteps: [],
  parmRedoSteps: [],
  checkpoints: [],
  redoCheckpoints: [],
  lastTopologySig: null,
  lastError: null,

  setAiSyncing: (aiSyncing) => set({ aiSyncing }),

  acknowledgeAiSync: (tree) => {
    if (!tree) return
    activeModelKey = modelIdentityKey(tree)
    set({ lastTopologySig: topologySignature(tree) })
  },

  refreshNativeHistory: async () => {
    try {
      const res = await api.history(32)
      set({
        parmUndoSteps: res.undo ?? [],
        parmRedoSteps: res.redo ?? [],
        lastError: null,
      })
    } catch {
      /* ignore when engine not ready */
    }
  },

  observeModelTree: (tree) => {
    if (!tree || get().restoring || get().aiSyncing) return
    if (captureInFlight) {
      pendingObserveTree = tree
      return
    }
    // If a distinct model was opened/reset outside a checkpoint restore or AI candidate apply,
    // reset checkpoints so Ctrl+Z can never overwrite Model B with Model A's .vsp3 bytes.
    const nextKey = modelIdentityKey(tree)
    const prevCkptEpoch = get().checkpoints.at(-1)?.epoch ?? null
    const isAiUndoEpoch = Boolean(useCandidateApply.getState().undo)
    if (
      activeModelKey !== null &&
      nextKey !== activeModelKey &&
      prevCkptEpoch &&
      tree.modelEpoch &&
      tree.modelEpoch !== prevCkptEpoch &&
      !isAiUndoEpoch
    ) {
      get().clearCheckpoints()
    }
    activeModelKey = nextKey
    const sig = topologySignature(tree)
    const prevSig = get().lastTopologySig
    if (sig === prevSig) return
    const kind: CheckpointKind = prevSig === null ? 'baseline' : 'structural'
    const label =
      kind === 'baseline'
        ? tree.geoms.length > 0
          ? `Baseline (${tree.geoms.length} geoms)`
          : 'Empty model'
        : tree.geoms.length > (get().checkpoints.at(-1)?.geomCount ?? 0)
          ? `Added geometry (${tree.geoms.length})`
          : tree.geoms.length < (get().checkpoints.at(-1)?.geomCount ?? 0)
            ? `Removed geometry (${tree.geoms.length})`
            : `Topology change (${tree.geoms.length})`
    set({ lastTopologySig: sig })
    void get().captureCheckpoint(kind, label)
  },

  captureCheckpoint: async (kind, label) => {
    if (captureInFlight) return null
    const tree = useStore.getState().tree
    if (!tree) return null
    const gen = historyGen
    captureInFlight = true
    try {
      const path = tree.rawFileName
      const savedBytes = kind === 'baseline' && tree.dirty === false && path?.startsWith('/work/')
        ? await readEngineFile(path).catch(() => null)
        : null
      const snap = savedBytes ? { bytes: savedBytes, name: path } : await snapshotModel()
      if (gen !== historyGen) return null
      const ckpt: HistoryCheckpoint = {
        id: `ckpt_${nextCheckpointSeq++}`,
        kind,
        label,
        createdAt: Date.now(),
        rev: tree.rev,
        epoch: tree.modelEpoch ?? '',
        geomCount: tree.geoms.length,
        topologySig: topologySignature(tree),
        fileName: tree.rawFileName || snap.name || 'Unnamed.vsp3',
        bytes: snap.bytes,
      }
      activeModelKey = modelIdentityKey(tree)
      set((s) => ({
        checkpoints: pruneCheckpoints([...s.checkpoints, ckpt]),
        redoCheckpoints: kind === 'manual' ? s.redoCheckpoints : [],
        lastTopologySig: ckpt.topologySig,
        lastError: null,
      }))
      return ckpt
    } catch (err) {
      if (gen === historyGen) {
        set({ lastError: err instanceof Error ? err.message : String(err) })
      }
      return null
    } finally {
      captureInFlight = false
      const queued = pendingObserveTree
      pendingObserveTree = null
      if (queued && gen === historyGen && !get().restoring) {
        get().observeModelTree(queued)
      }
    }
  },

  restoreCheckpointById: async (id) => {
    const ckpts = get().checkpoints
    const idx = ckpts.findIndex((c) => c.id === id)
    if (idx < 0 || get().busy) return
    const target = ckpts[idx]
    set({ busy: true, restoring: true, lastError: null })
    try {
      // Save current head onto redo stack and truncate checkpoints to target so subsequent Ctrl+Z goes backward.
      const tail = ckpts.slice(idx + 1).reverse()
      const nextEpoch = await restoreAndSyncEpoch(target)
      useCandidateApply.getState().clearUndo()
      set((s) => ({
        checkpoints: ckpts.slice(0, idx + 1).map((c, i) => (i === idx ? { ...c, epoch: nextEpoch } : c)),
        redoCheckpoints: pruneCheckpoints([...s.redoCheckpoints, ...tail]),
        lastTopologySig: target.topologySig,
      }))
      await useStore.getState().loadTree()
      const after = useStore.getState().tree
      if (after) activeModelKey = modelIdentityKey(after)
      await get().refreshNativeHistory()
    } catch (err) {
      set({ lastError: err instanceof Error ? err.message : String(err) })
    } finally {
      set({ busy: false, restoring: false })
    }
  },

  revertCandidateApply: async () => {
    if (get().busy || !useCandidateApply.getState().undo) return false
    set({ busy: true, restoring: true, lastError: null })
    try {
      await undoCandidateApply()
      const after = useStore.getState().tree
      if (after) {
        activeModelKey = modelIdentityKey(after)
        set({ lastTopologySig: topologySignature(after) })
      }
      await get().refreshNativeHistory()
      return true
    } catch (err) {
      set({ lastError: err instanceof Error ? err.message : String(err) })
      return false
    } finally {
      set({ busy: false, restoring: false })
    }
  },

  performUndo: async () => {
    if (get().busy) return false
    const tree = useStore.getState().tree
    set({ busy: true, lastError: null })
    try {
      // Layer 1: Native ParmMgr undo — zero reload, preserves modelEpoch, pinned params & candidate preview
      if (tree?.undo?.canUndo) {
        const res = await api.undo()
        await get().refreshNativeHistory()
        return Boolean(res.ok)
      }
      // Layer 2a: Pending AI candidate apply undo
      if (useCandidateApply.getState().undo) {
        set({ restoring: true })
        await undoCandidateApply()
        const after = useStore.getState().tree
        if (after) {
          activeModelKey = modelIdentityKey(after)
          set({ lastTopologySig: topologySignature(after) })
        }
        await get().refreshNativeHistory()
        return true
      }
      // Layer 2b: Structural checkpoint undo
      const ckpts = get().checkpoints
      if (ckpts.length >= 2) {
        set({ restoring: true })
        const snap = await snapshotModel()
        const currentTree = useStore.getState().tree
        const currentEntry: HistoryCheckpoint = {
          id: `ckpt_redo_${nextCheckpointSeq++}`,
          kind: 'structural',
          label: ckpts[ckpts.length - 1].label,
          createdAt: Date.now(),
          rev: currentTree?.rev ?? 0,
          epoch: currentTree?.modelEpoch ?? '',
          geomCount: currentTree?.geoms.length ?? 0,
          topologySig: currentTree ? topologySignature(currentTree) : '',
          fileName: currentTree?.rawFileName || snap.name || 'Unnamed.vsp3',
          bytes: snap.bytes,
        }
        const remaining = ckpts.slice(0, -1)
        const prev = remaining[remaining.length - 1]
        const nextEpoch = await restoreAndSyncEpoch(prev)
        const stampedRemaining = remaining.map((c, i) =>
          i === remaining.length - 1 ? { ...c, epoch: nextEpoch } : c,
        )
        set((s) => ({
          checkpoints: stampedRemaining,
          redoCheckpoints: pruneCheckpoints([...s.redoCheckpoints, currentEntry]),
          lastTopologySig: prev.topologySig,
        }))
        await useStore.getState().loadTree()
        const after = useStore.getState().tree
        if (after) activeModelKey = modelIdentityKey(after)
        await get().refreshNativeHistory()
        return true
      }
      return false
    } catch (err) {
      set({ lastError: err instanceof Error ? err.message : String(err) })
      return false
    } finally {
      set({ busy: false, restoring: false })
    }
  },

  performRedo: async () => {
    if (get().busy) return false
    const tree = useStore.getState().tree
    set({ busy: true, lastError: null })
    try {
      // Layer 1: Native ParmMgr redo
      if (tree?.undo?.canRedo) {
        const res = await api.redo()
        await get().refreshNativeHistory()
        return Boolean(res.ok)
      }
      // Layer 2: Structural checkpoint redo
      const redos = get().redoCheckpoints
      if (redos.length >= 1) {
        set({ restoring: true })
        const next = redos[redos.length - 1]
        const nextEpoch = await restoreAndSyncEpoch(next)
        const stampedNext: HistoryCheckpoint = { ...next, epoch: nextEpoch }
        set((s) => ({
          redoCheckpoints: s.redoCheckpoints.slice(0, -1),
          checkpoints: pruneCheckpoints([...s.checkpoints, stampedNext]),
          lastTopologySig: next.topologySig,
        }))
        await useStore.getState().loadTree()
        const after = useStore.getState().tree
        if (after) activeModelKey = modelIdentityKey(after)
        await get().refreshNativeHistory()
        return true
      }
      return false
    } catch (err) {
      set({ lastError: err instanceof Error ? err.message : String(err) })
      return false
    } finally {
      set({ busy: false, restoring: false })
    }
  },

  clearCheckpoints: () => {
    ++historyGen
    pendingObserveTree = null
    activeModelKey = null
    set({
      checkpoints: [],
      redoCheckpoints: [],
      parmUndoSteps: [],
      parmRedoSteps: [],
      lastTopologySig: null,
      lastError: null,
    })
  },
}))

registerApplyHistorySyncHook({
  setAiSyncing: (active) => useHistoryStore.getState().setAiSyncing(active),
  acknowledgeAiSync: (tree) => useHistoryStore.getState().acknowledgeAiSync(tree),
})
