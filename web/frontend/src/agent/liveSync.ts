/**
 * Real-Time AI-to-Live-WASM & Workspace Sync Coordinator:
 * - Serializes incoming AI modeling snapshots (`run_python`) straight into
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
  isWorkspacePersistenceBlocked,
  readEngineFile,
  registerWorkspaceMutationHook,
  runWithoutWorkspaceSyncHook,
  setEngineModelFileName,
  type WorkspaceMutationEvent,
} from '../api/wasmEngine'
import { WORKSPACE_ROOT, workspacePath } from '../api/workspacePath'
import { deferredMessage } from '../i18n'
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
import {
  captureLiveBase,
  registerApplyLiveSyncHook,
  runWithApplyTransaction,
  useCandidateApply,
} from './candidateApply'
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

registerApplyLiveSyncHook({
  markSynced: ({ sha, projectId, epoch, candidateRef }) =>
    useLiveSyncStore.setState({
      syncing: false,
      syncedSha: sha,
      syncedProjectId: projectId,
      syncedEpoch: epoch,
      syncedCandidateRef: candidateRef ?? null,
    }),
})

import { currentEffectThread, effectGuard } from './effectGuard'

interface PendingSyncJob {
  eventSeq: number
  threadId: string
  runId: string | null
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

/** Cancel only queued 3D candidate live-sync jobs without aborting in-flight `/work` file syncs. */
export function cancelPendingCandidateLiveSync(): void {
  syncGen++
  pendingJob = null
  useLiveSyncStore.getState().clearSync()
}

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
  const current = () => job.gen === syncGen && useAgent.getState().projectId === job.projectId && currentEffectThread() === job.threadId
  if (!job.runId || !current()) return
  const check = effectGuard(job.projectId, job.threadId)
  const runId = job.runId
  const curSync = useLiveSyncStore.getState()
  if (curSync.syncedSha === job.sha && curSync.syncedProjectId === job.projectId) {
    return
  }

  useLiveSyncStore.setState({ syncing: true })
  try {
    await check('apply_live', runId, { eventSeq: job.eventSeq, candidateRef: job.candidateRef, sha: job.sha })
    if (!current()) return
    const bytes = await fetchCandidateBytesCached(job.projectId, job.candidateRef, job.sha)
    if (job.gen !== syncGen || useAgent.getState().projectId !== job.projectId) return

    let fallbackToPreview = false
    await runWithApplyTransaction(async () => {
      if (!current()) return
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
        if (!current()) return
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
    if (fallbackToPreview && current()) {
      await previewProjectCandidate(job.projectId, job.candidateRef, job.hints).catch(() => {})
    }
  } catch {
    if (job.gen !== syncGen || useAgent.getState().projectId !== job.projectId) return
    // Graceful fallback (e.g., AdvLink model requiring native open or NGon mesh)
    if (current()) await previewProjectCandidate(job.projectId, job.candidateRef, job.hints).catch(() => {})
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
  opts: { eventSeq: number; threadId: string; runId: string | null; label?: string; hints?: PreviewCandidateHints },
): void {
  const gen = ++syncGen
  pendingJob = {
    eventSeq: opts.eventSeq, threadId: opts.threadId, runId: opts.runId,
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

interface SyncManifestEntry {
  localFp: string
  serverMtime: number
  size: number
}

const SYNC_MANIFEST_PREFIX = 'webvsp.wsSyncManifest.'

function loadSyncManifest(projectId: string): Record<string, SyncManifestEntry> {
  try {
    const raw = window.localStorage.getItem(`${SYNC_MANIFEST_PREFIX}${projectId}`)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Record<string, unknown>
    if (!parsed || typeof parsed !== 'object') return {}
    const out: Record<string, SyncManifestEntry> = {}
    for (const [k, v] of Object.entries(parsed)) {
      if (
        v &&
        typeof v === 'object' &&
        typeof (v as SyncManifestEntry).localFp === 'string' &&
        typeof (v as SyncManifestEntry).serverMtime === 'number' &&
        typeof (v as SyncManifestEntry).size === 'number'
      ) {
        out[k] = v as SyncManifestEntry
      }
    }
    return out
  } catch {
    return {}
  }
}

function saveSyncManifest(projectId: string, manifest: Record<string, SyncManifestEntry>): void {
  try {
    window.localStorage.setItem(`${SYNC_MANIFEST_PREFIX}${projectId}`, JSON.stringify(manifest))
  } catch {
    /* ignore storage quota / privacy mode */
  }
}

function updateManifestEntry(
  projectId: string | null | undefined,
  normalizedPath: string,
  entry: SyncManifestEntry,
): void {
  if (!projectId) return
  const manifest = loadSyncManifest(projectId)
  manifest[normalizedPath] = entry
  saveSyncManifest(projectId, manifest)
}

function deleteFingerprintPrefix(normalizedPath: string, projectId?: string | null): void {
  syncedFileFingerprints.delete(normalizedPath)
  const prefix = `${normalizedPath}/`
  for (const key of Array.from(syncedFileFingerprints.keys())) {
    if (key.startsWith(prefix)) syncedFileFingerprints.delete(key)
  }
  if (projectId) {
    const manifest = loadSyncManifest(projectId)
    let changed = false
    if (normalizedPath in manifest) {
      delete manifest[normalizedPath]
      changed = true
    }
    for (const key of Object.keys(manifest)) {
      if (key.startsWith(prefix)) {
        delete manifest[key]
        changed = true
      }
    }
    if (changed) saveSyncManifest(projectId, manifest)
  }
}

function renameFingerprintPrefix(fromPath: string, toPath: string, projectId?: string | null): void {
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
  if (projectId) {
    const manifest = loadSyncManifest(projectId)
    let changed = false
    if (fromPath in manifest) {
      manifest[toPath] = manifest[fromPath]
      delete manifest[fromPath]
      changed = true
    }
    for (const key of Object.keys(manifest)) {
      if (key.startsWith(prefix)) {
        manifest[`${toPath}${key.slice(fromPath.length)}`] = manifest[key]
        delete manifest[key]
        changed = true
      }
    }
    if (changed) saveSyncManifest(projectId, manifest)
  }
}

async function recordSyncedFingerprint(
  normalizedWorkPath: string,
  meta?: { projectId?: string; serverMtime?: number; size?: number },
): Promise<void> {
  const st = await engineStatFile(normalizedWorkPath).catch(() => null)
  if (st) {
    const localFp = `${st.size}:${st.mtime}`
    syncedFileFingerprints.set(normalizedWorkPath, localFp)
    if (meta?.projectId && typeof meta.serverMtime === 'number' && meta.serverMtime > 0) {
      updateManifestEntry(meta.projectId, normalizedWorkPath, {
        localFp,
        serverMtime: meta.serverMtime,
        size: typeof meta.size === 'number' ? meta.size : st.size,
      })
    }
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
  const body = (await resp.json().catch(() => null)) as { mtime_ms?: number; size_bytes?: number } | null
  if (preFp) {
    syncedFileFingerprints.set(normalizedWorkPath, preFp)
    if (body && typeof body.mtime_ms === 'number' && body.mtime_ms > 0) {
      updateManifestEntry(projectId, normalizedWorkPath, {
        localFp: preFp,
        serverMtime: body.mtime_ms,
        size: typeof body.size_bytes === 'number' ? body.size_bytes : bytes.byteLength,
      })
    }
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
          deleteFingerprintPrefix(event.path, projectId)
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
          renameFingerprintPrefix(event.from, event.to, projectId)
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
  serverMeta?: { serverMtime?: number; size?: number },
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
  await recordSyncedFingerprint(normalized, {
    projectId,
    serverMtime: serverMeta?.serverMtime,
    size: serverMeta?.size ?? bytes.byteLength,
  })
  const tree = useStore.getState().tree
  if (
    normalized.toLowerCase().endsWith('.vsp3') &&
    tree &&
    (tree.rawFileName ?? tree.fileName) === normalized
  ) {
    associateWorkspaceModel(normalized, tree)
  }
}

function reportReadonlyIfBlocked(): boolean {
  if (!isWorkspacePersistenceBlocked()) return false
  useWorkspaceFiles.setState({
    message: deferredMessage('bridge.readonlyConflict'),
  })
  return true
}

/**
 * Hydrate server `/work` into browser `/work` on project load/switch.
 * Returns `true` ONLY when authoritative sync completes without error so callers
 * never advance `LAST_SYNCED_PROJECT_KEY` on a failed/aborted/blocked sync.
 * - On genuine project switch (`pruneStale: true`): prune stale files/folders from the previous project.
 * - On page reload / reconnect on the same project (`pruneStale: false`, default): use the persisted
 *   per-project 3-way sync manifest (clock-skew-free!) to skip unchanged files, push genuine local-only
 *   and offline-edited files, and pull newer server updates cleanly.
 */
export function syncServerWorkspaceToBrowser(
  projectId: string,
  opts?: { pruneStale?: boolean },
): Promise<boolean> {
  const pruneStale = Boolean(opts?.pruneStale)
  const expectedGen = ++wsSyncGen
  const job = wsSyncChain.then(async (): Promise<boolean> => {
    if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
    if (useWorkspaceFiles.getState().root !== WORKSPACE_ROOT) {
      useWorkspaceFiles.setState({ root: WORKSPACE_ROOT })
    }
    let hadFailure = false
    try {
      const resp = await agentFetch(`/api/projects/${encodeURIComponent(projectId)}/workspace`)
      if (!resp.ok || !isWorkspaceSyncCurrent(projectId, expectedGen)) return false
      const listing = (await resp.json()) as {
        entries?: Array<{ path: string; kind: 'dir' | 'file'; size_bytes?: number; mtime_ms?: number }>
        truncated?: boolean
      }
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
      const entries = Array.isArray(listing.entries) ? listing.entries : []
      const serverKinds = new Map<string, 'dir' | 'file'>()
      for (const entry of entries) {
        const normalized = canonicalWorkspaceTarget(entry.path)
        if (normalized) serverKinds.set(normalized, entry.kind)
      }

      const localEntries = await engineListEntries(WORKSPACE_ROOT).catch(() => [])
      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
      const localByPath = new Map(localEntries.map((item) => [item.path, item]))
      const manifest = loadSyncManifest(projectId)

      if (reportReadonlyIfBlocked()) return false

      if (pruneStale && listing.truncated !== true) {
        // Genuine project switch: prune stale browser `/work` entries from previous project.
        const stale = localEntries
          .filter((item) => serverKinds.get(item.path) !== (item.isDir ? 'dir' : 'file'))
          .sort((a, b) => b.path.length - a.path.length)
        for (const item of stale) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
          deleteFingerprintPrefix(item.path, projectId)
          try {
            await runWithoutWorkspaceSyncHook(() => engineDeletePath(item.path))
          } catch {
            hadFailure = true
            if (reportReadonlyIfBlocked()) return false
          }
        }
      } else if (!pruneStale) {
        // Same-project reload/reconnect: preserve local-only browser files and push them up to server.
        const localOnlyDirs = localEntries
          .filter((item) => item.isDir && !serverKinds.has(item.path) && !isInternalWorkspacePath(item.path))
          .sort((a, b) => a.path.length - b.path.length)
        for (const dir of localOnlyDirs) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
          const rel = relWorkspacePath(dir.path)
          const mkResp = await agentFetch(
            `/api/projects/${encodeURIComponent(projectId)}/workspace/mkdir?path=${encodeURIComponent(rel)}`,
            { method: 'POST' },
          ).catch(() => null)
          if (!mkResp?.ok) hadFailure = true
        }
        const localOnlyFiles = localEntries.filter(
          (item) =>
            !item.isDir &&
            !serverKinds.has(item.path) &&
            !isInternalWorkspacePath(item.path) &&
            item.size <= 32 * 1024 * 1024,
        )
        for (const file of localOnlyFiles) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
          const bytes = await readEngineFile(file.path).catch(() => null)
          if (!bytes || !isWorkspaceSyncCurrent(projectId, expectedGen)) continue
          const pushed = await pushBrowserFileBytes(projectId, file.path, bytes, {
            fingerprint: `${file.size}:${file.mtime}`,
          }).catch(() => false)
          if (!pushed) hadFailure = true
        }
      }

      for (const entry of entries) {
        if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
        const normalized = canonicalWorkspaceTarget(entry.path)
        if (!normalized) continue
        if (entry.kind === 'dir') {
          if (!localByPath.get(normalized)?.isDir) {
            if (!(await ensureBrowserParentDirs(projectId, expectedGen, `${normalized}/placeholder`))) return false
            if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return false
            try {
              await runWithoutWorkspaceSyncHook(() => engineMakeDir(normalized))
            } catch {
              hadFailure = true
              if (reportReadonlyIfBlocked()) return false
            }
          }
        } else if ((entry.size_bytes ?? 0) <= 32 * 1024 * 1024) {
          const local = localByPath.get(normalized)
          const serverMtime = typeof entry.mtime_ms === 'number' ? entry.mtime_ms : 0
          const serverSize = typeof entry.size_bytes === 'number' ? entry.size_bytes : -1
          if (!pruneStale && local && !local.isDir) {
            const localFp = `${local.size}:${local.mtime}`
            const rec = manifest[normalized]
            if (rec && serverMtime > 0 && rec.serverMtime === serverMtime && rec.size === serverSize) {
              if (rec.localFp === localFp) {
                // Both browser and server match the last synced revision — skip cleanly (zero clock-skew risk).
                syncedFileFingerprints.set(normalized, localFp)
                continue
              }
              // Only the local browser copy changed while offline; push it up to the server.
              if (local.size <= 32 * 1024 * 1024) {
                const bytes = await readEngineFile(normalized).catch(() => null)
                if (bytes && isWorkspaceSyncCurrent(projectId, expectedGen)) {
                  const pushed = await pushBrowserFileBytes(projectId, normalized, bytes, {
                    fingerprint: localFp,
                  }).catch(() => false)
                  if (pushed) continue
                  hadFailure = true
                  continue
                }
              }
            }
          }
          try {
            await pullServerFileToBrowser(projectId, expectedGen, normalized, {
              serverMtime,
              size: serverSize >= 0 ? serverSize : undefined,
            })
          } catch {
            hadFailure = true
            if (reportReadonlyIfBlocked()) return false
          }
        }
      }
      if (reportReadonlyIfBlocked()) return false
      if (isWorkspaceSyncCurrent(projectId, expectedGen)) {
        await useWorkspaceFiles.getState().refresh(true).catch(() => {})
        return !hadFailure
      }
      return false
    } catch {
      reportReadonlyIfBlocked()
      return false
    }
  })
  wsSyncChain = job.then(() => {}, () => {})
  return job
}

function adjustWorkspaceRootAfterMutation(
  oldPath: string,
  replacementPath: string | null,
): void {
  const curRoot = useWorkspaceFiles.getState().root
  if (curRoot !== oldPath && !curRoot.startsWith(`${oldPath}/`)) return
  if (replacementPath) {
    useWorkspaceFiles.setState({ root: `${replacementPath}${curRoot.slice(oldPath.length)}` })
    return
  }
  const idx = oldPath.lastIndexOf('/')
  const parent = idx > WORKSPACE_ROOT.length ? oldPath.slice(0, idx) : WORKSPACE_ROOT
  useWorkspaceFiles.setState({ root: parent })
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
    if (reportReadonlyIfBlocked()) return
    try {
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
            renameFingerprintPrefix(normalized, nextNormalized, projectId)
            const renamedAssocPath = computeRenamedAssociationPath(normalized, nextNormalized)
            let renamedOk = false
            try {
              await runWithoutWorkspaceSyncHook(() => engineRenamePath(normalized, nextNormalized))
              renamedOk = true
            } catch {
              if (reportReadonlyIfBlocked()) return
              // Destination may already exist (overwrite=true) or source may not yet exist in MEMFS.
              await runWithoutWorkspaceSyncHook(() => engineDeletePath(nextNormalized)).catch(() => {})
              try {
                await runWithoutWorkspaceSyncHook(() => engineRenamePath(normalized, nextNormalized))
                renamedOk = true
              } catch {
                if (reportReadonlyIfBlocked()) return
                if (data.is_dir === true) {
                  // Directory rename fallback: remove the old browser subtree first, then pull ONLY
                  // the renamed subtree from server inside this job (never bump wsSyncGen or push back!).
                  deleteFingerprintPrefix(normalized, projectId)
                  await runWithoutWorkspaceSyncHook(() => engineDeletePath(normalized)).catch(() => {})
                  await runWithoutWorkspaceSyncHook(() => engineMakeDir(nextNormalized)).catch(() => {})
                  const resp = await agentFetch(`/api/projects/${encodeURIComponent(projectId)}/workspace`).catch(() => null)
                  if (resp?.ok && isWorkspaceSyncCurrent(projectId, expectedGen)) {
                    const listing = (await resp.json().catch(() => ({}))) as {
                      entries?: Array<{ path: string; kind: 'dir' | 'file'; size_bytes?: number; mtime_ms?: number }>
                    }
                    const entries = Array.isArray(listing.entries) ? listing.entries : []
                    const prefix = `${nextNormalized}/`
                    for (const entry of entries) {
                      if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
                      const entryNorm = canonicalWorkspaceTarget(entry.path)
                      if (!entryNorm || (entryNorm !== nextNormalized && !entryNorm.startsWith(prefix))) continue
                      if (entry.kind === 'dir') {
                        if (!(await ensureBrowserParentDirs(projectId, expectedGen, `${entryNorm}/placeholder`))) return
                        await runWithoutWorkspaceSyncHook(() => engineMakeDir(entryNorm)).catch(() => {})
                      } else if ((entry.size_bytes ?? 0) <= 32 * 1024 * 1024) {
                        await pullServerFileToBrowser(projectId, expectedGen, entryNorm, {
                          serverMtime: entry.mtime_ms,
                          size: entry.size_bytes,
                        }).catch(() => {})
                      }
                      if (reportReadonlyIfBlocked()) return
                    }
                    renamedOk = true
                  }
                } else {
                  await pullServerFileToBrowser(projectId, expectedGen, nextNormalized).catch(() => {})
                  await runWithoutWorkspaceSyncHook(() => engineDeletePath(normalized)).catch(() => {})
                  renamedOk = true
                }
              }
            }
            if (renamedOk) {
              adjustWorkspaceRootAfterMutation(normalized, nextNormalized)
              if (renamedAssocPath) {
                await setEngineModelFileName(renamedAssocPath).catch(() => {})
                renameWorkspaceModelAssociation(normalized, nextNormalized)
              }
            }
          }
        }
      } else if (data.deleted === true && normalized) {
        if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
        deleteFingerprintPrefix(normalized, projectId)
        await runWithoutWorkspaceSyncHook(() => engineDeletePath(normalized)).catch(() => {})
        markWorkspaceModelDeleted(normalized)
        adjustWorkspaceRootAfterMutation(normalized, null)
      } else if (writtenList.length > 0) {
        for (const wPath of writtenList) {
          if (!isWorkspaceSyncCurrent(projectId, expectedGen)) return
          const target = canonicalWorkspaceTarget(wPath)
          if (target) await pullServerFileToBrowser(projectId, expectedGen, target).catch(() => {})
          if (reportReadonlyIfBlocked()) return
        }
      } else if (normalized) {
        await pullServerFileToBrowser(projectId, expectedGen, normalized).catch(async () => {
          if (reportReadonlyIfBlocked() || !isWorkspaceSyncCurrent(projectId, expectedGen)) return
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
          await recordSyncedFingerprint(normalized, { projectId, size: bytes.byteLength })
        })
      }

      if (isWorkspaceSyncCurrent(projectId, expectedGen)) {
        await useWorkspaceFiles.getState().refresh(true).catch(() => {})
      }
    } finally {
      reportReadonlyIfBlocked()
    }
  })
  wsSyncChain = job.catch(() => {})
  return job
}
