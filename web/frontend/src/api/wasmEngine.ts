import {
  dirname,
  programs,
  runProgramWithDeps,
  killProgram,
  type ProcRequest,
  type ProgramSpawnDeps,
} from './programRunner'
export { killProgram } from './programRunner'
export type { ProgramSpawnDeps } from './programRunner'
import { WasmEngineError, type VspModule } from './engineTypes'
export { WasmEngineError } from './engineTypes'
import { createRequestBridge } from './requestBridge'
import { createModuleLoader } from './moduleLoader'
import { createWorkspaceFs, type WorkspaceMutationEvent } from './workspaceFs'
export type { EngineFileInfo, EngineEntryInfo, WorkspaceMutationEvent } from './workspaceFs'
/**
 * The engine: OpenVSP compiled to WebAssembly (web/wasm/engine/engine.cpp), running in this tab.
 *
 *   - requests (method + path, e.g. GET /geoms/{id}/mesh; see wasmRequest) are queued to
 *     OpenVSP's thread;
 *   - a fast loop collects their results, model-change events and the mirrored GUI's output,
 *     and hands the events to the page (wasmConnect);
 *   - GUI input and dialog answers go straight to the mirror.
 * File choosers in the GUI use the browser's file pickers; files live in the module's
 * in-memory file system (see answerFileDialog below).
 *
 * OpenVSP runs on its own thread, which needs a cross-origin isolated page (SharedArrayBuffer);
 * main.tsx arranges that before the app starts.
 */
import type { SocketMessage } from './client'
import { solverExited, solverSpawned } from './solverRun'
import { submitPending } from './pendingCall'
import { measureNativeJob, type NativeJobMeasurement } from './bridgeMeasurement'
import { settleBridgeResult } from './settleBridgeResult'
import { emitListeners } from './emitListeners'
import { createSerialQueue } from './mutationQueue'
import { drainBatch } from './drainBatch'
import { facadeSubmit } from './facadeSubmit'
import { stageImportWithMetadata } from './importStaging'
import { safelyNotifyPartialImport } from './partialImportNotice'
import { triggerBytesDownload } from '../lib/download'
import { encodePacket } from '../lib/packet'
import { createWorkspacePersistence } from './workspacePersistence'
import { checkedWorkspacePath, WORKSPACE_ROOT } from './workspacePath'
import {
  createWorkspaceChanges,
  type WorkspaceChanges,
  type WorkspaceChangeOptions,
} from './workspaceChanges'

type Pending = { resolve: (v: unknown) => void; reject: (e: unknown) => void }

// Identity of this engine-module lifetime, not a model/file identity or concurrency token.
let engineSessionId: string | undefined
export function getEngineSessionId(): string {
  if (!engineSessionId) {
    if (!globalThis.crypto?.randomUUID)
      throw new WasmEngineError(
        500,
        'A secure browser context with crypto.randomUUID is required for modeling sessions',
      )
    engineSessionId = globalThis.crypto.randomUUID()
  }
  return engineSessionId
}

let nextId = 1
const pending = new Map<number, Pending>()
let fastDrainOutstanding = 0
let fastDrainDelay = 0
let fastDrainScheduled = false
let fastDrainVsp: VspModule | null = null
const listeners = new Set<(e: SocketMessage) => void>()
let ready: (() => void) | null = null
const readyPromise = new Promise<void>((r) => (ready = r))
let workspacePersistence: Awaited<ReturnType<typeof createWorkspacePersistence>> | undefined
let workspaceChanges: WorkspaceChanges | undefined
let workspaceMutation = false
let pythonRuns = 0

const { load, wakeDrain, markWorkspaceDirty, flushWorkspaceNow } = createModuleLoader({
  setPersistence: (value) => {
    workspacePersistence = value
  },
  persistenceBlocked: () => workspaceMutation || !!workspacePersistence?.blocked,
  hasPendingWork: () => ready !== null || pending.size > 0 || programs.size > 0,
  persistWorkspaceNow: async () => { await workspacePersistence?.save() },
  drain,
})

let workspaceMutationHook: ((event: WorkspaceMutationEvent) => void) | null = null
let workspaceHookSuppressDepth = 0

/** Register a listener notified after user-initiated browser `/work` mutations (zero upward imports). */
export function registerWorkspaceMutationHook(
  hook: ((event: WorkspaceMutationEvent) => void) | null,
): () => void {
  workspaceMutationHook = hook
  return () => {
    if (workspaceMutationHook === hook) workspaceMutationHook = null
  }
}

/** Run server->browser mirror updates without echoing them back through the workspace mutation hook. */
export async function runWithoutWorkspaceSyncHook<T>(fn: () => Promise<T>): Promise<T> {
  workspaceHookSuppressDepth++
  try {
    return await fn()
  } finally {
    workspaceHookSuppressDepth = Math.max(0, workspaceHookSuppressDepth - 1)
  }
}

function notifyWorkspaceMutation(event: WorkspaceMutationEvent): void {
  if (workspaceHookSuppressDepth === 0) workspaceMutationHook?.(event)
}

export const {
  filterExts,
  engineWriteFile,
  saveWorkspaceCopy,
  engineListFiles,
  engineListEntries,
  engineDeletePath,
  engineRenamePath,
  engineMakeDir,
  setEngineModelFileName,
  engineStatFile,
  putEngineFile,
  openEngineModel,
  readEngineFile,
  saveWorkspaceModel,
  assertWorkspaceWritable,
  resolveWorkspaceDialogPath,
} = createWorkspaceFs({
  load,
  call,
  workspaceEngineFs,
  persistWorkspaceNow: persistWorkspaceMutation,
  mutationActive: () => workspaceMutation,
  persistence: () => workspacePersistence,
  onMutation: notifyWorkspaceMutation,
})

export function isWorkspacePersistenceBlocked(): boolean {
  return Boolean(workspacePersistence?.blocked)
}

export function beginPythonWorkspaceUse() {
  if (workspaceMutation) throw new Error('A workspace update is in progress')
  pythonRuns++
  let active = true
  return () => {
    if (active) {
      active = false
      pythonRuns--
    }
  }
}

const workspaceMutations = createSerialQueue()

/**
 * Run one workspace mutation at a time.
 *
 * Agent tool calls arrive in parallel (a plan often creates a folder, saves a file and
 * writes notes together), so a busy workspace must be *waited for*, not rejected: the
 * operations are independent and short. Only a genuinely stuck engine times out.
 */
export async function withAgentWorkspaceMutation<T>(operation: () => Promise<T>): Promise<T> {
  const run = async (): Promise<T> => {
    const deadline = Date.now() + 15000
    while (workspaceMutation || pythonRuns || programs.size || pending.size) {
      if (Date.now() > deadline) {
        throw new WasmEngineError(
          409,
          'Wait for the current workspace or engine operation to finish.',
          'not_written',
          null,
          'WORKSPACE_BUSY',
        )
      }
      await new Promise((resolve) => setTimeout(resolve, 50))
    }
    assertWorkspaceWritable()
    workspaceMutation = true
    try {
      return await operation()
    } finally {
      workspaceMutation = false
      markWorkspaceDirty()
    }
  }
  return workspaceMutations(run)
}

export async function agentWorkspaceChanges(options: WorkspaceChangeOptions) {
  const fs = await workspaceEngineFs()
  const persistence = workspacePersistence
  if (!persistence?.workspaceId)
    throw new WasmEngineError(
      409,
      'Workspace storage is unavailable.',
      'not_written',
      null,
      'PERSISTENCE_UNAVAILABLE',
    )
  workspaceChanges ??= createWorkspaceChanges(fs, persistence, options)
  return {
    changes: workspaceChanges,
    workspaceId: persistence.workspaceId,
    revision: persistence.revision,
  }
}

export async function workspaceEngineFs() {
  return (await load()).FS
}
export async function persistWorkspaceNow() {
  await flushWorkspaceNow()
}

async function persistWorkspaceMutation() {
  markWorkspaceDirty()
  await persistWorkspaceNow()
}

export async function readPersistedWorkspaceFile(
  path: string,
): Promise<Uint8Array<ArrayBuffer> | null> {
  await load()
  if (!workspacePersistence) throw new Error('Workspace storage unavailable')
  return workspacePersistence.readPersistedFile(path)
}

export async function downloadEngineFile(path: string, suggestedName?: string): Promise<void> {
  const bytes = await readEngineFile(path)
  triggerBytesDownload(
    bytes,
    suggestedName ?? path.split('/').pop() ?? 'download.dat',
    'application/octet-stream',
    10000,
  )
}

export async function uploadWorkspaceFiles(
  files: readonly File[],
  targetDir: string = WORKSPACE_ROOT,
): Promise<string[]> {
  const staged = await stageImportWithMetadata(
    files,
    async (file) => new Uint8Array(await file.arrayBuffer()),
    {
      maxCount: 200,
      maxBytes: 256 * 1024 * 1024,
      maxNameLength: 255,
      maxTotalNameLength: 24_000,
    },
  )
  const fs = await workspaceEngineFs()
  assertWorkspaceWritable()
  const baseDir = checkedWorkspacePath(fs, targetDir || WORKSPACE_ROOT)
  let dir = baseDir
  const exists = (path: string) =>
    fs.analyzePath(path).exists ||
    fs.readdir(dirname(path)).includes(path.slice(path.lastIndexOf('/') + 1))
  if (staged.some((file) => exists(baseDir + '/' + file.name))) {
    let n = 2
    while (exists((dir = baseDir + '/upload ' + n++))) {
      /* find a free batch directory */
    }
  }
  fs.mkdirTree(dir)
  const paths = staged.map((file) => dir + '/' + file.name)
  try {
    for (const [i, file] of staged.entries()) fs.writeFile(paths[i], file.data)
  } catch (error) {
    for (const path of paths)
      try {
        if (fs.analyzePath(path).exists) fs.unlink(path)
      } catch {
        safelyNotifyPartialImport()
      }
    throw error
  }
  await persistWorkspaceMutation()
  for (const [i, file] of staged.entries()) {
    notifyWorkspaceMutation({ kind: 'write', path: paths[i], bytes: file.data })
  }
  return paths
}

function emit(e: SocketMessage) {
  emitListeners(listeners, e)
}

// Keep engine error metadata and status handling shared with the result dispatcher.
export function makeBridgeError(result: Record<string, unknown>): WasmEngineError {
  const outcome =
    result.outcome === 'not_written' ||
    result.outcome === 'different' ||
    result.outcome === 'unknown'
      ? result.outcome
      : undefined
  const actual =
    typeof result.actual === 'number' && Number.isFinite(result.actual)
      ? result.actual
      : result.actual === null
        ? null
        : undefined
  const code = typeof result.code === 'string' ? result.code : undefined
  return new WasmEngineError(
    code === 'STALE_MODEL' ? 409 : 400,
    String(result.error),
    outcome,
    actual,
    code,
  )
}

function drain(vsp: VspModule) {
  const batch = JSON.parse(vsp.take()) as {
    out: Record<string, unknown>[]
    mirror: Record<string, unknown>[]
    proc: ProcRequest[]
  }
  drainBatch(
    batch,
    (r) => {
      if (r.t === 'spawn') runProgram(vsp, r)
      else if (r.t === 'kill') killProgram(vsp, r.id)
    },
    (m) => {
      if (m.t === 'result') {
        settleBridgeResult(pending, m, (id) => vsp.takeBinary(id), makeBridgeError)
      } else if (m.type === 'engine_ready') {
        if (m.gui) {
          emit({ type: 'mirror_snapshot', enabled: true, windows: [], widgets: [], dialogs: [] })
          vsp.requestFull()
          wakeDrain()
        }
        ready?.()
        ready = null
      } else {
        if (m.type === 'model_changed') markWorkspaceDirty()
        emit(m as unknown as SocketMessage)
      }
    },
    (mirror) => {
      emit({ type: 'mirror', msgs: mirror })
    },
  )
  return batch.out.length > 0 || batch.mirror.length > 0 || batch.proc.length > 0
}

function submitEngine(id: number, submit: () => void): Promise<unknown> {
  const result = submitPending(pending, id, submit)
  wakeDrain()
  return result
}

async function call(op: string, a = '', b = '', value = 0): Promise<unknown> {
  const vsp = await load()
  await readyPromise
  if (workspaceMutation && op === 'writeFile') assertWorkspaceWritable()
  const id = nextId++
  const result = await submitEngine(id, () => vsp.call(id, op, a, b, value))
  if (op === 'writeFile') markWorkspaceDirty()
  return result
}

/** Fixed diagnostic engine operation; not a general native API surface. */
export async function pythonEngineCall(op: string, a = '', b = '', value = 0): Promise<unknown> {
  const vsp = await load()
  await readyPromise
  const id = nextId++
  fastDrainVsp = vsp
  fastDrainOutstanding++
  // A solver run lasts for minutes; poll it at the same cadence the engine uses
  // to watch the process instead of spinning on zero-delay timers.
  fastDrainDelay = op === 'liveAnalysisRun' || op === 'live_analysis_run' ? 50 : 0
  try {
    const result = submitEngine(id, () => vsp.call(id, op, a, b, value))
    scheduleFastDrain()
    return await result
  } finally {
    fastDrainOutstanding--
    if (!fastDrainOutstanding) fastDrainDelay = 0
  }
}

// Requests still run asynchronously on OpenVSP's owning thread: an immediate
// take() may be empty. While sync calls are pending, schedule another task,
// yielding to rendering/input and to the pthread instead of busy-spinning.
function scheduleFastDrain(): void {
  if (fastDrainScheduled || !fastDrainOutstanding || !fastDrainVsp) return
  fastDrainScheduled = true
  setTimeout(() => {
    fastDrainScheduled = false
    if (!fastDrainOutstanding || !fastDrainVsp) return
    try {
      drain(fastDrainVsp)
    } catch (err) {
      console.error('WebVSP engine:', err)
    }
    scheduleFastDrain()
  }, fastDrainDelay)
}

/** Internal discovery snapshot: no epoch required, but serializer errors are fatal. */
export async function discoverModel<T = unknown>(
  signal: AbortSignal,
  measurement?: NativeJobMeasurement,
): Promise<T> {
  return facadeSubmit(signal, load, readyPromise, (vsp) =>
    measureNativeJob(measurement, () => {
      const id = nextId++
      return submitEngine(id, () =>
        vsp.call(id, 'modelDiscovery', '', '', 0),
      ) as Promise<T>
    }),
  )
}

/** Atomic, read-only Agent3 snapshot. Its returned epoch identifies the model read by this job. */
export async function agentGeometryInspectV1(
  geometryId: string,
  packet: string,
  measurement?: NativeJobMeasurement,
): Promise<unknown> {
  const vsp = await load()
  await readyPromise
  const id = nextId++
  return measureNativeJob(measurement, () =>
    submitEngine(id, () => vsp.call(id, 'agentGeometryInspectV1', geometryId, packet, 0)),
  )
}

/** Fetch the engine's declaration without requiring a model identity or guarded export. */
export async function discoverModelingProtocol(signal: AbortSignal): Promise<unknown> {
  return facadeSubmit(signal, load, readyPromise, (vsp) => {
    const id = nextId++
    return submitEngine(id, () => vsp.call(id, 'modelingProtocol', '', '', 0))
  })
}

/** A model identity token is an opaque decimal string, never a JavaScript number. */
export interface EngineModelEpoch {
  modelEpoch: string
  modelEpochValid: boolean
}

/** Deliberately limited to operations that do not pump the GUI or replace the model. */
export const GUARDED_OPS = [
  'model',
  'geomTypes',
  'bbox',
  'origin',
  'move',
  'addGeom',
  'geomXSecs',
  'fuselageXSecShapes',
  'wingXSecShapes',
  'geomParmIDs',
  'xsecParmIDs',
  'geomParm',
  'xsecParm',
  'parm_value_id',
  'parm_int_value_id',
  'parm_name_id',
  'parm_type_id',
  'fuselageLength',
  'geomSetParm',
  'xsecSetParm',
  'guardedUpdate',
  'guardedSetGeomName',
  'guardedDeleteGeom',
  'agentApplySnapshot',
  'liveNumSets',
  'liveSetName',
  'liveGetSetFlag', 'agentUiSets', 'agentParmSnapshot', 'agentVspaeroMeta',
] as const
export type GuardedOp = (typeof GUARDED_OPS)[number]

/** Submit against the engine's model identity, checked atomically on its owning thread. */
export async function callGuarded<T = unknown>(
  op: GuardedOp,
  a: string,
  b: string,
  value: number,
  expectedEpoch: string,
  signal?: AbortSignal,
  measurement?: NativeJobMeasurement,
): Promise<T> {
  if (!(GUARDED_OPS as readonly string[]).includes(op)) {
    throw new WasmEngineError(
      400,
      'Operation is not permitted by the guarded bridge',
      'not_written',
    )
  }
  if (typeof expectedEpoch !== 'string' || expectedEpoch.length === 0) {
    throw new WasmEngineError(400, 'expectedEpoch is required', 'not_written')
  }
  if (signal)
    return facadeSubmit(signal, load, readyPromise, (vsp) =>
      submitGuardedTo<T>(vsp, op, a, b, value, expectedEpoch, measurement),
    )
  return submitGuarded<T>(op, a, b, value, expectedEpoch, measurement)
}

// The dev-only hook bypasses bridge validation so browser tests exercise engine parsing itself.
async function submitGuarded<T = unknown>(
  op: string,
  a: string,
  b: string,
  value: number,
  expectedEpoch: string,
  measurement?: NativeJobMeasurement,
): Promise<T> {
  const vsp = await load()
  await readyPromise
  return submitGuardedTo(vsp, op, a, b, value, expectedEpoch, measurement)
}

function submitGuardedTo<T>(
  vsp: VspModule,
  op: string,
  a: string,
  b: string,
  value: number,
  expectedEpoch: string,
  measurement?: NativeJobMeasurement,
): Promise<T> {
  const id = nextId++
  return measureNativeJob(
    measurement,
    () =>
      submitEngine(id, () =>
        vsp.callGuarded(id, op, a, b, value, expectedEpoch),
      ) as Promise<T>,
  )
}

export async function focusGeomEditor(geomId: string): Promise<void> {
  await call('focusGeomEditor', geomId)
}

export const wasmRequest = createRequestBridge(call)

// For the browser console and tests: __webvspEngine.request('POST', '/geoms', { type: 'WING' })
window.__webvspEngine = {
  request: wasmRequest,
  ...(import.meta.env.DEV
    ? {
        testCall: call,
        testCallGuarded: submitGuarded,
      }
    : {}),
}

/** Stand-in for the WebSocket: "connected" once OpenVSP has started, then its events. */
export function wasmConnect(
  onEvent: (e: SocketMessage) => void,
  onStatus: (connected: boolean) => void,
) {
  listeners.add(onEvent)
  let closed = false
  load()
    .then(() => readyPromise)
    .then(
      () => !closed && onStatus(true),
      (err) => {
        console.error('WebVSP: the in-browser engine failed to load', err)
        onStatus(false)
      },
    )
  return {
    close: () => {
      closed = true
      listeners.delete(onEvent)
    },
    send: (msg: unknown) => {
      const m = msg as { type?: string; event?: Record<string, unknown> }
      if (m.type !== 'mirror_event' || !m.event) return
      // The mirror reads flat JSON: numbers and strings only.
      const flat: Record<string, string | number> = {}
      for (const [k, v] of Object.entries(m.event))
        flat[k] = typeof v === 'number' || typeof v === 'string' ? v : String(v)
      void load().then((vsp) => {
        vsp.mirrorEvent(JSON.stringify(flat))
        wakeDrain()
      })
    },
  }
}

/** Engine events (model changes and the like), for the page's own bookkeeping. */
export function onEngineEvent(listener: (event: SocketMessage) => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

// Scratch paths in the module's file system for autosave copies; not user files.
const SNAPSHOT_PATH = '/tmp/webvsp-autosave.vsp3'
const RESTORE_PATH = '/tmp/webvsp-restore.vsp3'

/**
 * A copy of the current model for autosave, with the model's own name and unsaved state left
 * as they are. The bytes are copied out of the module's memory.
 */
export async function snapshotModel(): Promise<{ bytes: Uint8Array<ArrayBuffer>; name: string }> {
  return captureModelSnapshot(SNAPSHOT_PATH)
}

// The native Agent apply compares a freshly serialized base at this same path,
// because OpenVSP can derive export settings from the write path. Calls to this
// helper are serialized by the Agent bridge.
const AGENT_DESIGN_CAPTURE = '/tmp/webvsp-agent-design-base.vsp3'
let agentSnapshotTurn: Promise<unknown> = Promise.resolve()
function serializeAgentSnapshotIO<T>(work: () => Promise<T>): Promise<T> {
  const result = agentSnapshotTurn.then(work)
  agentSnapshotTurn = result.catch(() => {})
  return result
}

export function captureAgentDesignSnapshot() {
  return serializeAgentSnapshotIO(() => captureModelSnapshot(AGENT_DESIGN_CAPTURE, true))
}

/** A dedicated engine-thread compare-and-apply. Never fall back to unguarded restore. */
export function applyAgentDesignSnapshot(
  base: Uint8Array<ArrayBuffer>,
  candidate: Uint8Array<ArrayBuffer>,
  epoch: string,
  revision: number,
  modelName?: string,
) {
  return serializeAgentSnapshotIO(async () => {
    const vsp = await load()
    await readyPromise
    const prefix = `/tmp/webvsp-agent-design-${crypto.randomUUID()}`
    const expectedPath = `${prefix}-expected.vsp3`, candidatePath = `${prefix}-candidate.vsp3`
    try {
      vsp.FS.writeFile(expectedPath, base)
      vsp.FS.writeFile(candidatePath, candidate)
      const receipt = await submitGuardedTo<{ epoch: string; revision: number; geometryCount: number; previousName: string }>(
        vsp, 'agentApplySnapshot', candidatePath, modelName ? `${expectedPath}\x1f${modelName}` : expectedPath, revision, epoch,
      )
      if (!receipt?.epoch || !Number.isSafeInteger(receipt.revision) || !Number.isSafeInteger(receipt.geometryCount) ||
          typeof receipt.previousName !== 'string') {
        throw new Error('The engine did not return a verified apply receipt.')
      }
      return { ...receipt, bytes: new Uint8Array(vsp.FS.readFile(candidatePath)) }
    } finally {
      for (const path of [expectedPath, candidatePath]) {
        if (vsp.FS.analyzePath(path).exists) vsp.FS.unlink(path)
      }
    }
  })
}

async function captureModelSnapshot(path: string, temporary = false) {
  const vsp = await load()
  try {
    const r = (await call('snapshot', path)) as { name: string }
    return { bytes: new Uint8Array(vsp.FS.readFile(path)), name: r.name }
  } finally {
    if (temporary && vsp.FS.analyzePath(path).exists) vsp.FS.unlink(path)
  }
}

/** Replace the model with an autosave copy, giving it back its name; it is marked unsaved. */
export async function restoreModel(bytes: Uint8Array<ArrayBuffer>, name: string): Promise<void> {
  const vsp = await load()
  vsp.FS.writeFile(RESTORE_PATH, bytes)
  await call('restoreSnapshot', RESTORE_PATH, name)
  markWorkspaceDirty()
}

/** Restore a structural/manual checkpoint preserving display filename, selection, and branch state. */
export async function restoreCheckpointModel(
  bytes: Uint8Array<ArrayBuffer>,
  origFileName: string,
): Promise<{ ok: boolean; epoch: string; rev: number; undo: unknown }> {
  const vsp = await load()
  const path = `${RESTORE_PATH}.ckpt.${Date.now()}.vsp3`
  vsp.FS.writeFile(path, bytes)
  try {
    const res = (await call('restoreCheckpoint', path, origFileName)) as {
      ok: boolean
      epoch: string
      rev: number
      undo: unknown
    }
    markWorkspaceDirty()
    return res
  } finally {
    if (vsp.FS.analyzePath(path).exists) vsp.FS.unlink(path)
  }
}

export interface BlueprintPlaneSync {
  view: 'top_ortho' | 'side_ortho' | 'front_ortho'
  projectId: string
  sha8: string
  pngBytes: Uint8Array<ArrayBuffer>
  orientedWidth: number
  orientedHeight: number
  widthWorld: number
  datumPx: [number, number]
  datumWorld: [number, number, number]
}

const BLUEPRINT_DIR = `${WORKSPACE_ROOT}/.blueprints`
const BG3D_VIEW_ENUM: Record<BlueprintPlaneSync['view'], number> = {
  side_ortho: 0, // vsp::VIEW_LEFT
  top_ortho: 2, // vsp::VIEW_TOP
  front_ortho: 4, // vsp::VIEW_FRONT
}

async function setBg3dParm(bgId: string, name: string, value: number): Promise<void> {
  if (!Number.isFinite(value)) return
  const parmId = (await call('liveParmFind', bgId, `Background3D\x1f${name}`, 0)) as string
  if (parmId) {
    await call('liveParmSetById', parmId, '', value)
  }
}

async function deleteManagedBlueprintBg3ds(): Promise<number> {
  const allIds = (await call('liveApi', 'GetAllBackground3Ds', `V0\x1f${encodePacket([])}`, 0)) as string[]
  let removed = 0
  for (const id of Array.isArray(allIds) ? allIds : []) {
    try {
      const absPath = (await call('liveApi', 'GetBackground3DAbsolutePath', `S\x1f${encodePacket([id])}`, 0)) as string
      if (typeof absPath === 'string' && absPath.includes('/.blueprints/')) {
        await call('liveApi', 'DelBackground3D', `s\x1f${encodePacket([id])}`, 0)
        removed++
      }
    } catch {
      /* skip non-managed or already removed plane */
    }
  }
  return removed
}

/** Remove all WebVSP-managed calibrated blueprint Background3D planes from the active model. */
export async function clearManagedBlueprintBackground3Ds(projectId?: string): Promise<number> {
  const vsp = await load()
  await readyPromise
  assertWorkspaceWritable()
  const removed = await deleteManagedBlueprintBg3ds()
  // Prune orphaned /work/.blueprints/ files (either for the specified project or unreferenced ones).
  let pruned = false
  try {
    if (vsp.FS.analyzePath(BLUEPRINT_DIR).exists) {
      const safePid = projectId ? projectId.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 32) : ''
      const prefix = safePid ? `${safePid}_` : ''
      for (const name of vsp.FS.readdir(BLUEPRINT_DIR)) {
        if (name === '.' || name === '..') continue
        if (prefix && !name.startsWith(prefix)) continue
        try {
          vsp.FS.unlink(`${BLUEPRINT_DIR}/${name}`)
          pruned = true
        } catch {
          /* ignore */
        }
      }
    }
  } catch {
    /* ignore */
  }
  if (removed > 0) {
    await call('liveUpdate')
  }
  if (removed > 0 || pruned) {
    markWorkspaceDirty()
    await persistWorkspaceMutation()
  }
  return removed
}

/**
 * Write cropped/oriented blueprint PNGs to `/work/.blueprints/` and recreate managed native
 * OpenVSP Background3D planes (Del -> Add -> SetBackground3DAbsolutePath guarantees fresh
 * `m_ImageReady` & Three.js GPU texture reload with zero stale cache).
 */
export async function syncBlueprintBackground3Ds(planes: BlueprintPlaneSync[]): Promise<string[]> {
  const vsp = await load()
  await readyPromise
  assertWorkspaceWritable()

  if (!vsp.FS.analyzePath(BLUEPRINT_DIR).exists) {
    const dirPath = checkedWorkspacePath(vsp.FS, BLUEPRINT_DIR, { missingLeaf: true })
    vsp.FS.mkdir(dirPath)
  }

  const keptPaths = new Set<string>()
  const written: Array<{ plane: BlueprintPlaneSync; absPath: string }> = []
  for (const plane of planes) {
    const safePid = plane.projectId.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 32) || 'proj'
    const safeSha = plane.sha8.replace(/[^a-fA-F0-9]/g, '').slice(0, 8) || '00000000'
    const targetPath = `${BLUEPRINT_DIR}/${safePid}_${plane.view}_${safeSha}.png`
    const absPath = checkedWorkspacePath(vsp.FS, targetPath, { missingLeaf: true })
    vsp.FS.writeFile(absPath, plane.pngBytes)
    keptPaths.add(absPath)
    written.push({ plane, absPath })
  }

  // Delete previously managed .blueprints/ planes before creating fresh ones.
  await deleteManagedBlueprintBg3ds()

  const createdIds: string[] = []
  for (const { plane, absPath } of written) {
    const bgId = (await call('liveApi', 'AddBackground3D', `S0\x1f${encodePacket([])}`, 0)) as string
    if (!bgId) continue
    await call('liveApi', 'SetBackground3DAbsolutePath', `ss\x1f${encodePacket([bgId, absPath])}`, 0)
    // Exact parameter values matching src/geom_core/Background3D.cpp & APIDefines.h
    await setBg3dParm(bgId, 'Direction', BG3D_VIEW_ENUM[plane.view])
    await setBg3dParm(bgId, 'DepthPos', 1) // vsp::DEPTH_REAR
    await setBg3dParm(bgId, 'Scaletype', 0) // vsp::SCALE_WIDTH
    await setBg3dParm(bgId, 'W', plane.widthWorld)
    await setBg3dParm(bgId, 'HAlign', 3) // vsp::ALIGN_PIXEL
    await setBg3dParm(bgId, 'VAlign', 3) // vsp::ALIGN_PIXEL
    await setBg3dParm(bgId, 'ImageX', Math.round(plane.datumPx[0]))
    await setBg3dParm(bgId, 'ImageY', Math.round(plane.datumPx[1]))
    await setBg3dParm(bgId, 'X', plane.datumWorld[0])
    await setBg3dParm(bgId, 'Y', plane.datumWorld[1])
    await setBg3dParm(bgId, 'Z', plane.datumWorld[2])
    await setBg3dParm(bgId, 'VisAlign', 1)
    await setBg3dParm(bgId, 'VisTol', 15)
    await setBg3dParm(bgId, 'ImageAutoTransparent', 1)
    createdIds.push(bgId)
  }

  // Prune stale blueprint PNGs for the same project so /work/.blueprints stays tidy.
  try {
    if (vsp.FS.analyzePath(BLUEPRINT_DIR).exists && planes.length > 0) {
      const safePid = planes[0].projectId.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 32) || 'proj'
      const prefix = `${safePid}_`
      for (const name of vsp.FS.readdir(BLUEPRINT_DIR)) {
        if (name === '.' || name === '..' || !name.startsWith(prefix)) continue
        const full = `${BLUEPRINT_DIR}/${name}`
        if (!keptPaths.has(full)) {
          try {
            vsp.FS.unlink(full)
          } catch {
            /* ignore */
          }
        }
      }
    }
  } catch {
    /* ignore cleanup error */
  }

  await call('liveUpdate')
  markWorkspaceDirty()
  // Single batched IndexedDB checkpoint instead of per-file persists.
  await persistWorkspaceMutation()
  return createdIds
}

// ------------------------------------------------------------------ files

/** Folder in the module's file system for files the user opens or saves. */
// ------------------------------------------------------------------ programs

export type ProgramHostHooks = Pick<
  ProgramSpawnDeps,
  'openViewer' | 'onVspaeroStart' | 'onVspaeroOutput' | 'onVspaeroFinish'
>

let programHostHooks: ProgramHostHooks = {
  openViewer(vsp, id, _args, exit) {
    vsp.processOutput(id, 'vspviewer: viewer host is not registered\n')
    exit(1)
  },
}

/** Register shell-level viewer and VSPAERO progress hooks without coupling src/api/ upward. */
export function registerProgramHostHooks(hooks: ProgramHostHooks) {
  programHostHooks = hooks
}

/**
 * OpenVSP "starting" one of VSPAERO's programs (src/util/WebProcess.h): each run is a worker
 * (public/program.worker.js) with a fresh instance of the program, compiled to WebAssembly.
 * It gets copies of the files in the working folders, its output is fed back as it runs, and
 * the files it wrote are copied back before OpenVSP is told it has exited.
 */
export function runProgram(
  vsp: VspModule,
  request: ProcRequest,
  deps: ProgramSpawnDeps = {
    programs,
    createWorker: () =>
      new Worker(new URL(`${import.meta.env.BASE_URL}program.worker.js`, window.location.href), {
        type: 'module',
      }),
    solverSpawned,
    solverExited,
    ...programHostHooks,
  },
) {
  return runProgramWithDeps(vsp, request, deps, { assertWorkspaceWritable, persistWorkspaceNow: persistWorkspaceMutation })
}
