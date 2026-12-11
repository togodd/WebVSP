/**
 * Real-Time AI-to-Live-WASM & Workspace Sync Coordinator:
 * - Serializes incoming AI modeling snapshots (`vsp_python`, `vsp_edit`) straight into
 *   the live browser OpenVSP WASM engine so the Right Outliner Structure tree & 3D viewport
 *   populate live as the AI builds/refines geometry.
 * - Preserves a single Pre-AI undo baseline in `useCandidateApply.undo`, rebinds pinned
 *   parameters, synchronizes historyStore's topology signature without checkpoint spam,
 *   and avoids jarring camera refits after the first empty -> non-empty build.
 * - Mirrors server-side `/work` files & folders written by headless Agent tools into browser `/work`
 *   using canonical `workspacePath` validation and serialized updates.
 */
import { create } from 'zustand'
import {
  applyAgentDesignSnapshot,
  engineDeletePath,
  engineListEntries,
  engineListFiles,
  engineMakeDir,
  engineRenamePath,
  engineStatFile,
  engineWriteFile,
  readEngineFile,
  registerWorkspaceMutationHook,
  runWithoutWorkspaceSyncHook,
  setEngineModelFileName,
  type WorkspaceMutationEvent,
} from '../api/wasmEngine'
import { WORKSPACE_ROOT, workspacePath } from '../api/workspacePath'
import { useHistoryStore } from '../domain/history/historyStore'
import {
  rebindPinnedEpoch,
  snapshotManualBaseline,
  syncManualBaseline,
  useRelayStore,
} from '../domain/relay/relayStore'
import {
  artifactRawPath,
  previewProjectCandidate,
  type PreviewCandidateHints,
} from '../kernel/transport/candidateArtifacts'
import { useStore } from '../store'
import {
  associateWorkspaceModel,
  computeRenamedAssociationPath,
  markWorkspaceModelDeleted,
  renameWorkspaceModelAssociation,
  useModelAssociation,
} from '../workspace/modelAssociation'
import { useWorkspaceFiles } from '../workspace/store'
import { captureLiveBase, runWithApplyTransaction, useCandidateApply } from './candidateApply'
import { useCandidateView } from './candidateView'
import { agentFetch, fetchBoundedBytes } from './httpClient'
import { candidateSnapshots, SnapshotCacheMiss } from './snapshotStore'
import { useAgent } from './store'

interface LiveSyncState {
  syncing: boolean
  syncedSha: string | null
  syncedProjectId: string | null
  syncedEpoch: string | null
  syncedCandidateRef: string | null
  importedProjectId: string | null
  markImportedProject: (projectId: string | null) => void
  consumeImportedProject: (projectId: string) => boolean
  clearSync: () => void
}

export const useLiveSyncStore = create<LiveSyncState>((set, get) => ({
  syncing: false,
  syncedSha: null,
  syncedProjectId: null,
  syncedEpoch: null,
  syncedCandidateRef: null,
  importedProjectId: null,
  markImportedProject: (importedProjectId) => set({ importedProjectId }),
  consumeImportedProject: (projectId) => {
    if (get().importedProjectId !== projectId) return false
    set({ importedProjectId: null })
    return true
  },
  clearSync: () =>
    set({
      syncing: false,
      syncedSha: null,
      syncedProjectId: null,
      syncedEpoch: null,
      syncedCandidateRef: null,
    }),
}))

interface PendingSyncJob {
  gen: number
  projectId: string
  candidateRef: string
  sha: string
  label?: string
  hints?: PreviewCandidateHints
}

let syncGen = 0
let wsSyncGen = 0
let inFlight = false
let pendingJob: PendingSyncJob | null = null
let wsSyncChain: Promise<void> = Promise.resolve()
const syncedFileFingerprints = new Map<string, string>()

/** Cancel any queued live-sync & workspace-sync jobs (e.g., on project/thread switch). */
export function cancelPendingLiveSync(): void {
  syncGen++
  wsSyncGen++
  pendingJob = null
  syncedFileFingerprints.clear()
  useLiveSyncStore.getState().clearSync()
}

function canonicalWorkspaceTarget(rawPath: string): string | null {
  const trimmed = rawPath.trim()
  if (!trimmed) return null
  const rel = trimmed.startsWith(`${WORKSPACE_ROOT}/`)
    ? trimmed.slice(WORKSPACE_ROOT.length + 1)
    : trimmed.replace(/^\/+/, '')
  if (!rel) return null
  try {
    return workspacePath(rel)
  } catch {
    return null
  }
}

async function fetchCandidateBytesCached(
  projectId: string,
  candidateRef: string,
  sha: string,
): Promise<Uint8Array<ArrayBuffer>> {
  try {
    return candidateSnapshots.get(sha)
  } catch (error) {
    if (!(error instanceof SnapshotCacheMiss)) throw error
  }
  const bytes = await fetchBoundedBytes(
    artifactRawPath(projectId, candidateRef),
    32 * 1024 * 1024,
    undefined,
    'Candidate exceeds 32 MiB limit.',
  )
  await candidateSnapshots.put(bytes, sha)
  return bytes
}

async function runLiveSyncJob(job: PendingSyncJob): Promise<void> {
  if (job.gen !== syncGen || useAgent.getState().projectId !== job.projectId) return
  const curSync = useLiveSyncStore.getState()
  if (curSync.syncedSha === job.sha && curSync.syncedProjectId === job.projectId) {
    return
  }

  useLiveSyncStore.setState({ syncing: true })
  try {
    const bytes = await fetchCandidateBytesCached(job.projectId, job.candidateRef, job.sha)
    if (job.gen !== syncGen || useAgent.getState().projectId !== job.projectId) return

    let fallbackToPreview = false
    await runWithApplyTransaction(async () => {
      const base = await captureLiveBase()
      // Last safe cancellation point BEFORE mutating the live WASM engine!
      if (job.gen !== syncGen || useAgent.getState().projectId !== job.projectId) return

      const liveTree = useStore.getState().tree
      const wasEmpty = (liveTree?.geoms.length ?? 0) === 0
      const assoc = useModelAssociation.getState()
      const currentFile =
        assoc.status === 'present' && assoc.path ? assoc.path : liveTree?.rawFileName

      // Guard concurrent user edits (including within the 180 ms previewDiff debounce window):
      // never silently clobber manual FLTK/3D changes made while AI ran.
      const existingUndo = useCandidateApply.getState().undo
      const relay = useRelayStore.getState()
      const previewDiff = relay.previewDiff
      const hasPendingManualDiff = Boolean(
        previewDiff &&
          ((previewDiff.changed_parms?.length ?? 0) > 0 ||
            (previewDiff.added_geoms?.length ?? 0) > 0 ||
            (previewDiff.removed_geoms?.length ?? 0) > 0),
      )
      const userEditedSinceBaseline = Boolean(
        relay.baselineEpoch === base.identity.modelEpoch &&
          relay.baselineRev !== null &&
          relay.baselineRev !== base.revision,
      )
      const userEditedAfterLastAiSync = Boolean(
        existingUndo &&
          existingUndo.after.identity.modelEpoch === base.identity.modelEpoch &&
          existingUndo.after.revision !== base.revision,
      )
      if (!wasEmpty && (hasPendingManualDiff || userEditedSinceBaseline || userEditedAfterLastAiSync)) {
        fallbackToPreview = true
        return
      }

      // Only reuse an existing pre-AI `before` snapshot if the live model is still at that undo's `after` state
      const undoStillContiguous = Boolean(
        existingUndo &&
          existingUndo.after.identity.modelEpoch === base.identity.modelEpoch &&
          existingUndo.after.revision === base.revision,
      )
      const preApplyManualBaseline = undoStillContiguous
        ? existingUndo!.preApplyManualBaseline
        : snapshotManualBaseline()

      const history = useHistoryStore.getState()
      history.setAiSyncing(true)
      try {
        const modelName =
          currentFile && currentFile.startsWith(`${WORKSPACE_ROOT}/`)
            ? currentFile
            : job.label
              ? `${job.label.replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 48)}.vsp3`
              : undefined
        const result = await applyAgentDesignSnapshot(
          base.bytes,
          bytes,
          base.identity.modelEpoch,
          base.revision,
          modelName,
        )
        // Once WASM has been mutated, ALWAYS complete post-apply bookkeeping so undo/pins/tree never corrupt!
        const after = {
          bytes: result.bytes,
          revision: result.revision,
          identity: { sessionId: base.identity.sessionId, modelEpoch: result.epoch },
        }
        useCandidateApply.setState({
          undo: {
            before: undoStillContiguous ? existingUndo!.before : base,
            after,
            candidateRef: job.candidateRef,
            digest: job.sha,
            path: undoStillContiguous
              ? existingUndo!.path
              : assoc.status === 'present'
                ? assoc.path
                : null,
            previousName: undoStillContiguous ? existingUndo!.previousName : result.previousName,
            preApplyManualBaseline,
          },
        })
        useCandidateView.getState().clear()
        rebindPinnedEpoch(result.epoch)
        await useStore.getState().loadTree().catch(() => {})
        const nextTree = useStore.getState().tree
        // Synchronize historyStore's topology signature BEFORE releasing aiSyncing so React effects don't spam checkpoints
        useHistoryStore.getState().acknowledgeAiSync(nextTree)
        if (assoc.status === 'present' && assoc.path && nextTree?.modelEpoch === result.epoch) {
          associateWorkspaceModel(assoc.path, nextTree)
        }
        await syncManualBaseline().catch(() => {})
        if (wasEmpty && (nextTree?.geoms.length ?? 0) > 0) {
          // Defer refit one animation frame so Three.js meshes/bounds mount first
          window.requestAnimationFrame(() => useStore.getState().refitAll())
        }
        useLiveSyncStore.setState({
          syncedSha: job.sha,
          syncedProjectId: job.projectId,
          syncedEpoch: result.epoch,
          syncedCandidateRef: job.candidateRef,
        })
      } finally {
        useHistoryStore.getState().setAiSyncing(false)
      }
    })
    // Run preview fallback OUTSIDE runWithApplyTransaction so HTTP/isolated WASM work never holds the apply lock.
    if (fallbackToPreview && job.gen === syncGen && useAgent.getState().projectId === job.projectId) {
      await previewProjectCandidate(job.projectId, job.candidateRef, job.hints).catch(() => {})
    }
  } catch {
    if (job.gen !== syncGen || useAgent.getState().projectId !== job.projectId) return
    // Graceful fallback (e.g., AdvLink model requiring native open or NGon mesh)
    await previewProjectCandidate(job.projectId, job.candidateRef, job.hints).catch(() => {})
  }
}

async function drainSyncQueue(): Promise<void> {
  if (inFlight) return
  inFlight = true
  try {
    while (pendingJob) {
      const next = pendingJob
      pendingJob = null
      await runLiveSyncJob(next)
    }
  } finally {
    inFlight = false
    if (!pendingJob) {
      useLiveSyncStore.setState({ syncing: false })
    }
  }
}

/** Queue a latest-wins live WASM sync for an AI-produced `.vsp3` snapshot. */
export function enqueueCandidateLiveSync(
  projectId: string,
  candidateRef: string,
  sha: string,
  opts?: { label?: string; hints?: PreviewCandidateHints },
): void {
  const gen = ++syncGen
  pendingJob = {
    gen,
    projectId,
    candidateRef,
    sha,
    label: opts?.label,
    hints: opts?.hints,
  }
  void drainSyncQueue()
}

function relWorkspacePath(normalizedWorkPath: string): string {
  return normalizedWorkPath.startsWith(`${WORKSPACE_ROOT}/`)
    ? normalizedWorkPath.slice(WORKSPACE_ROOT.length + 1)
    : normalizedWorkPath.replace(/^\/+/, '')
}

function workspaceFileUrl(projectId: string, normalizedWorkPath: string): string {
  return `/api/projects/${encodeURIComponent(projectId)}/workspace/file?path=${encodeURIComponent(relWorkspacePath(normalizedWorkPath))}`
}

function isWorkspaceSyncCurrent(projectId: string, expectedGen: number): boolean {
  return wsSyncGen === expectedGen && useAgent.getState().projectId === projectId
}

function isInternalWorkspacePath(normalizedWorkPath: string): boolean {
  const rel = relWorkspacePath(normalizedWorkPath)
  return !rel || rel === '.blueprints' || rel.startsWith('.blueprints/')
}

function deleteFingerprintPrefix(normalizedPath: string): void {
  syncedFileFingerprints.delete(normalizedPath)
  const prefix = `${normalizedPath}/`
  for (const key of Array.from(syncedFileFingerprints.keys())) {
    if (key.startsWith(prefix)) syncedFileFingerprints.delete(key)
  }
}

function renameFingerprintPrefix(fromPath: string, toPath: string): void {
  const exact = syncedFileFingerprints.get(fromPath)
  if (exact !== undefined) {
    syncedFileFingerprints.delete(fromPath)
    syncedFileFingerprints.set(toPath, exact)
  }
  const prefix = `${fromPath}/`
  for (const [key, val] of Array.from(syncedFileFingerprints.entries())) {
    if (key.startsWith(prefix)) {
      syncedFileFingerprints.delete(key)
      syncedFileFingerprints.set(`${toPath}${key.slice(fromPath.length)}`, val)
    }
  }
}

async function recordSyncedFingerprint(normalizedWorkPath: string): Promise<void> {
  const st = await engineStatFile(normalizedWorkPath).catch(() => null)
  if (st) {
    syncedFileFingerprints.set(normalizedWorkPath, `${st.size}:${st.mtime}`)
  }
}

async function pushBrowserFileBytes(
  projectId: string,
  normalizedWorkPath: string,
  bytes: Uint8Array,
  opts?: { fingerprint?: string; signal?: AbortSignal },
): Promise<boolean> {
  if (bytes.byteLength > 32 * 1024 * 1024 || isInternalWorkspacePath(normalizedWorkPath)) {
    return false
  }
  // Capture pre-PUT stat if caller did not already capture it, so concurrent MEMFS writes
  // occurring while PUT is in flight are NOT falsely stamped as synced.
  const preFp =
    opts?.fingerprint ??
    (await engineStatFile(normalizedWorkPath)
      .then((st) => (st ? `${st.size}:${st.mtime}` : undefined))
      .catch(() => undefined))
  const payload = new Uint8Array(bytes.byteLength)
  payload.set(bytes)
  const resp = await agentFetch(workspaceFileUrl(projectId, normalizedWorkPath), {
    method: 'PUT',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: payload,
    signal: opts?.signal,
  })
  if (!resp.ok) {
    console.warn('[WebVSP] workspace file push failed:', resp.status, normalizedWorkPath)
    return false
  }
  if (preFp) {
    syncedFileFingerprints.set(normalizedWorkPath, preFp)
  }
  return true
}

/**
 * Push user-initiated browser `/work` mutations (uploads, Python saves, Outliner mkdir/rename/delete,
 * FLTK Save/Save As) to the authoritative server `/work` directory when connected to the Agent backend.
 */
export function installWorkspaceServerPush(): () => void {
  return registerWorkspaceMutationHook((event: WorkspaceMutationEvent) => {
    const agent = useAgent.getState()
    if (!agent.connected || !agent.projectId) return
    const projectId = agent.projectId
    const expectedGen = wsSyncGen
    const job = wsSyncChain.then(async () => {
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
      try {
        if (event.kind === 'write') {
          await pushBrowserFileBytes(projectId, event.path, event.bytes)
        } else if (event.kind === 'delete') {
          deleteFingerprintPrefix(event.path)
          const resp = await agentFetch(workspaceFileUrl(projectId, event.path), { method: 'DELETE' })
          if (!resp.ok && resp.status !== 404) {
            console.warn('[WebVSP] workspace delete push failed:', resp.status, event.path)
          }
        } else if (event.kind === 'mkdir') {
          const rel = relWorkspacePath(event.path)
          const resp = await agentFetch(
            `/api/projects/${encodeURIComponent(projectId)}/workspace/mkdir?path=${encodeURIComponent(rel)}`,
            { method: 'POST' },
          )
          if (!resp.ok) {
            console.warn('[WebVSP] workspace mkdir push failed:', resp.status, event.path)
          }
        } else if (event.kind === 'rename') {
          renameFingerprintPrefix(event.from, event.to)
          const fromRel = relWorkspacePath(event.from)
          const toRel = relWorkspacePath(event.to)
          const resp = await agentFetch(
            `/api/projects/${encodeURIComponent(projectId)}/workspace/rename?from_path=${encodeURIComponent(fromRel)}&to_path=${encodeURIComponent(toRel)}`,
            { method: 'POST' },
          )
          if (!resp.ok) {
            console.warn('[WebVSP] workspace rename push failed:', resp.status, event.from, '->', event.to)
          }
        }
      } catch (err) {
        console.warn('[WebVSP] workspace server push error:', err)
      }
    })
    wsSyncChain = job.catch(() => {})
  })
}

/**
 * Flush any pending browser->server `/work` writes (including files created directly in MEMFS
 * by FLTK Save As, browser Pyodide scripts, or browser VSPAERO runs) before an Agent turn starts.
 * Chained onto `wsSyncChain` and aborted on timeout so it can never race with server tool syncs.
 */
export async function flushWorkspaceSync(projectId?: string | null, timeoutMs = 3500): Promise<void> {
  const pid = projectId ?? useAgent.getState().projectId
  if (!pid || !useAgent.getState().connected) return
  const expectedGen = wsSyncGen
  const controller = new AbortController()
  const timer = window.setTimeout(() => controller.abort(), timeoutMs)
  const job = wsSyncChain.then(async () => {
    if (controller.signal.aborted || !isWorkspaceSyncCurrent(pid, expectedGen)) return
    const localFiles = await engineListFiles(WORKSPACE_ROOT).catch(() => [])
    if (controller.signal.aborted || !isWorkspaceSyncCurrent(pid, expectedGen)) return
    for (const file of localFiles) {
      if (controller.signal.aborted || !isWorkspaceSyncCurrent(pid, expectedGen)) return
      if (isInternalWorkspacePath(file.path) || file.size > 32 * 1024 * 1024) continue
      const fp = `${file.size}:${file.mtime}`
      if (syncedFileFingerprints.get(file.path) === fp) continue
      const bytes = await readEngineFile(file.path).catch(() => null)
      if (!bytes || controller.signal.aborted || !isWorkspaceSyncCurrent(pid, expectedGen)) continue
      await pushBrowserFileBytes(pid, file.path, bytes, {
        fingerprint: fp,
        signal: controller.signal,
      }).catch(() => {})
    }
  })
  wsSyncChain = job.catch(() => {})
  try {
    await Promise.race([
      job.catch(() => {}),
      new Promise<void>((resolve) => {
        if (controller.signal.aborted) resolve()
        else controller.signal.addEventListener('abort', () => resolve(), { once: true })
      }),
    ])
  } finally {
    window.clearTimeout(timer)
  }
}

async function ensureBrowserParentDirs(
  projectId: string,
  expectedGen: number,
  normalizedWorkPath: string,
): Promise<boolean> {
  const rel = relWorkspacePath(normalizedWorkPath)
  const parts = rel.split('/').filter(Boolean)
  if (parts.length <= 1) return true
  let current = WORKSPACE_ROOT
  for (const seg of parts.slice(0, -1)) {
    if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
    current = `${current}/${seg}`
    await runWithoutWorkspaceSyncHook(() => engineMakeDir(current)).catch(() => {})
  }
  return isWorkspaceSyncCurrent(projectId, expectedGen)
}

async function pullServerFileToBrowser(
  projectId: string,
  expectedGen: number,
  normalized: string,
): Promise<void> {
  if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
  const bytes = await fetchBoundedBytes(
    workspaceFileUrl(projectId, normalized),
    32 * 1024 * 1024,
    undefined,
    'Workspace file exceeds 32 MiB limit.',
  )
  if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
  if (!(await ensureBrowserParentDirs(projectId, expectedGen, normalized))) return
  if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
  await runWithoutWorkspaceSyncHook(() => engineWriteFile(normalized, bytes))
  if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
  await recordSyncedFingerprint(normalized)
  const tree = useStore.getState().tree
  if (
    normalized.toLowerCase().endsWith('.vsp3') &&
    tree &&
    (tree.rawFileName ?? tree.fileName) === normalized
  ) {
    associateWorkspaceModel(normalized, tree)
  }
}

/**
 * Hydrate server `/work` into browser `/work` on project load/switch.
 * - On genuine project switch (`pruneStale: true`): prune stale files/folders from the previous project.
 * - On page reload / reconnect on the same project (`pruneStale: false`, default): NEVER delete local
 *   browser `/work` files; push any local-only files/dirs up to the server so FLTK Save As, Pyodide,
 *   browser VSPAERO outputs, and offline work survive reload and become visible to the Agent.
 */
export function syncServerWorkspaceToBrowser(
  projectId: string,
  opts?: { pruneStale?: boolean },
): Promise<void> {
  const pruneStale = Boolean(opts?.pruneStale)
  const expectedGen = ++wsSyncGen
  const job = wsSyncChain.then(async () => {
    if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
    if (useWorkspaceFiles.getState().root !== WORKSPACE_ROOT) {
      useWorkspaceFiles.setState({ root: WORKSPACE_ROOT })
    }
    try {
      const resp = await agentFetch(`/api/projects/${encodeURIComponent(projectId)}/workspace`)
      if (!resp.ok || !isWorkspaceSyncCurrent(projectId, expectedGen)) return
      const listing = (await resp.json()) as {
        entries?: Array<{ path: string; kind: 'dir' | 'file'; size_bytes?: number }>
        truncated?: boolean
      }
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
      const entries = Array.isArray(listing.entries) ? listing.entries : []
      const serverKinds = new Map<string, 'dir' | 'file'>()
      for (const entry of entries) {
        const normalized = canonicalWorkspaceTarget(entry.path)
        if (normalized) serverKinds.set(normalized, entry.kind)
      }

      const localEntries = await engineListEntries(WORKSPACE_ROOT).catch(() => [])
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return

      if (pruneStale && listing.truncated !== true) {
        // Genuine project switch: prune stale browser `/work` entries from previous project.
        const stale = localEntries
          .filter((item) => serverKinds.get(item.path) !== (item.isDir ? 'dir' : 'file'))
          .sort((a, b) => b.path.length - a.path.length)
        for (const item of stale) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
          deleteFingerprintPrefix(item.path)
          await runWithoutWorkspaceSyncHook(() => engineDeletePath(item.path)).catch(() => {})
        }
      } else if (!pruneStale) {
        // Same-project reload/reconnect: preserve local-only browser files and push them up to server.
        const localOnlyDirs = localEntries
          .filter((item) => item.isDir && !serverKinds.has(item.path) && !isInternalWorkspacePath(item.path))
          .sort((a, b) => a.path.length - b.path.length)
        for (const dir of localOnlyDirs) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
          const rel = relWorkspacePath(dir.path)
          await agentFetch(
            `/api/projects/${encodeURIComponent(projectId)}/workspace/mkdir?path=${encodeURIComponent(rel)}`,
            { method: 'POST' },
          ).catch(() => {})
        }
        const localOnlyFiles = localEntries.filter(
          (item) =>
            !item.isDir &&
            !serverKinds.has(item.path) &&
            !isInternalWorkspacePath(item.path) &&
            item.size <= 32 * 1024 * 1024,
        )
        for (const file of localOnlyFiles) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
          const bytes = await readEngineFile(file.path).catch(() => null)
          if (!bytes || !isWorkspaceSyncCurrent(projectId, expectedGen)) continue
          await pushBrowserFileBytes(projectId, file.path, bytes, {
            fingerprint: `${file.size}:${file.mtime}`,
          }).catch(() => {})
        }
      }

      for (const entry of entries) {
        if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
        const normalized = canonicalWorkspaceTarget(entry.path)
        if (!normalized) continue
        if (entry.kind === 'dir') {
          if (!(await ensureBrowserParentDirs(projectId, expectedGen, `${normalized}/placeholder`))) return
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
          await runWithoutWorkspaceSyncHook(() => engineMakeDir(normalized)).catch(() => {})
        } else if ((entry.size_bytes ?? 0) <= 32 * 1024 * 1024) {
          await pullServerFileToBrowser(projectId, expectedGen, normalized).catch(() => {})
        }
      }
      if (isWorkspaceSyncCurrent(projectId, expectedGen)) {
        await useWorkspaceFiles.getState().refresh(true).catch(() => {})
      }
    } catch {
      /* best-effort hydrate when backend workspace API is reachable */
    }
  })
  wsSyncChain = job.catch(() => {})
  return job
}

/**
 * Serialized mirror of authoritative server `/work` files & folders into browser WASM workspace FS
 * and immediate refresh of the Outliner Files panel.
 */
export function syncWorkspaceFileFromToolResult(
  projectId: string,
  tool: string,
  data: Record<string, unknown>,
): Promise<void> {
  const expectedGen = wsSyncGen
  const job = wsSyncChain.then(async () => {
    if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
    const action = typeof data.action === 'string' ? data.action : ''
    const rawPath = typeof data.path === 'string' ? data.path.trim() : ''
    const normalized = rawPath ? canonicalWorkspaceTarget(rawPath) : null
    const writtenList = Array.isArray(data.files_written)
      ? data.files_written.filter((p): p is string => typeof p === 'string')
      : []

    if ((tool === 'workspace_mkdir' || (tool === 'fs_write' && action === 'mkdir')) && normalized) {
      if (!(await ensureBrowserParentDirs(projectId, expectedGen, `${normalized}/placeholder`))) return
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
      await runWithoutWorkspaceSyncHook(() => engineMakeDir(normalized)).catch(() => {})
    } else if (tool === 'fs_write' && action === 'rename' && normalized) {
      const rawNew = typeof data.new_path === 'string' ? data.new_path.trim() : ''
      const nextNormalized = rawNew ? canonicalWorkspaceTarget(rawNew) : null
      if (nextNormalized && isWorkspaceSyncCurrent(projectId, expectedGen)) {
        if (await ensureBrowserParentDirs(projectId, expectedGen, nextNormalized)) {
          renameFingerprintPrefix(normalized, nextNormalized)
          const renamedAssocPath = computeRenamedAssociationPath(normalized, nextNormalized)
          let renamedOk = false
          try {
            await runWithoutWorkspaceSyncHook(() => engineRenamePath(normalized, nextNormalized))
            renamedOk = true
          } catch {
            // Destination may already exist (overwrite=true) or source may not yet exist in MEMFS.
            await runWithoutWorkspaceSyncHook(() => engineDeletePath(nextNormalized)).catch(() => {})
            try {
              await runWithoutWorkspaceSyncHook(() => engineRenamePath(normalized, nextNormalized))
              renamedOk = true
            } catch {
              if (data.is_dir === true) {
                // Directory rename fallback: refresh from authoritative server workspace without destroying sibling files.
                void syncServerWorkspaceToBrowser(projectId, { pruneStale: false })
              } else {
                await pullServerFileToBrowser(projectId, expectedGen, nextNormalized).catch(() => {})
                await runWithoutWorkspaceSyncHook(() => engineDeletePath(normalized)).catch(() => {})
                renamedOk = true
              }
            }
          }
          if (renamedOk && renamedAssocPath) {
            await setEngineModelFileName(renamedAssocPath).catch(() => {})
            renameWorkspaceModelAssociation(normalized, nextNormalized)
          }
        }
      }
    } else if (data.deleted === true && normalized) {
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
      deleteFingerprintPrefix(normalized)
      await runWithoutWorkspaceSyncHook(() => engineDeletePath(normalized)).catch(() => {})
      markWorkspaceModelDeleted(normalized)
    } else if (writtenList.length > 0) {
      for (const wPath of writtenList) {
        if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
        const target = canonicalWorkspaceTarget(wPath)
        if (target) await pullServerFileToBrowser(projectId, expectedGen, target).catch(() => {})
      }
    } else if (normalized) {
      await pullServerFileToBrowser(projectId, expectedGen, normalized).catch(async () => {
        if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
        const artifactRef =
          (typeof data.artifact_id === 'string' && data.artifact_id) ||
          (typeof data.candidate_ref === 'string' && data.candidate_ref) ||
          ''
        if (!artifactRef) return
        const bytes = await fetchBoundedBytes(
          artifactRawPath(projectId, artifactRef),
          32 * 1024 * 1024,
          undefined,
          'Workspace file exceeds 32 MiB limit.',
        ).catch(() => null)
        if (!bytes || !isWorkspaceSyncCurrent(projectId, expectedGen)) return
        if (!(await ensureBrowserParentDirs(projectId, expectedGen, normalized))) return
        if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
        await runWithoutWorkspaceSyncHook(() => engineWriteFile(normalized, bytes))
        await recordSyncedFingerprint(normalized)
      })
    }

    if (isWorkspaceSyncCurrent(projectId, expectedGen)) {
      await useWorkspaceFiles.getState().refresh(true).catch(() => {})
    }
  })
  wsSyncChain = job.catch(() => {})
  return job
}
