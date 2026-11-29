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
import { useViewer } from '../viewer/store'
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
import { createWorkspacePersistence, WORKSPACE_ROOT, workspacePath, type WorkspaceFs } from './workspacePersistence'
import { checkedWorkspacePath } from './pythonSharedFs'
import { createWorkspaceChanges, type WorkspaceChanges, type WorkspaceChangeOptions } from './workspaceChanges'

interface VspModule {
  call(id: number, op: string, a: string, b: string, value: number): void
  callGuarded(id: number, op: string, a: string, b: string, value: number, expectedEpoch: string): void
  mirrorEvent(json: string): void
  take(): string
  takeBinary(id: number): Uint8Array | null
  requestFull(): void
  processOutput(id: number, text: string): void
  processExit(id: number, code: number): void
  FS: {
    writeFile(path: string, data: Uint8Array): void
    readFile(path: string): Uint8Array
    stat(path: string): { mtime: Date; size: number; mode: number }
    mkdirTree(path: string): void
    chdir?(path: string): void
    lstat?(path: string): ReturnType<WorkspaceFs['stat']>
    analyzePath(path: string): { exists: boolean }
    readdir(path: string): string[]
    isFile(mode: number): boolean
    unlink(path: string): void
    rmdir(path: string): void
    rename(from: string, to: string): void
    mkdir(path: string): void
  }
}

export class WasmEngineError extends Error {
  status: number
  readonly outcome?: 'not_written' | 'different' | 'unknown'
  readonly actual?: number | null
  readonly code?: string
  constructor(status: number, message: string, outcome?: 'not_written' | 'different' | 'unknown', actual?: number | null, code?: string) {
    super(message)
    this.status = status
    this.outcome = outcome
    this.actual = actual
    this.code = code
  }
}

type Pending = { resolve: (v: unknown) => void; reject: (e: unknown) => void }

// Identity of this engine-module lifetime, not a model/file identity or concurrency token.
let engineSessionId: string | undefined
export function getEngineSessionId(): string {
  if (!engineSessionId) {
    if (!globalThis.crypto?.randomUUID) throw new WasmEngineError(500, 'A secure browser context with crypto.randomUUID is required for modeling sessions')
    engineSessionId = globalThis.crypto.randomUUID()
  }
  return engineSessionId
}

// The engine is one instance per page, so the promise is cached on globalThis:
// a second evaluation of this module (dev-server module duplication, or a
// lazily imported copy) must not boot another 30 MB engine next to it.
const ENGINE_KEY = '__webvspEnginePromise'
type EngineGlobal = typeof globalThis & { [ENGINE_KEY]?: Promise<VspModule> | null }
let modulePromise: Promise<VspModule> | null = (globalThis as EngineGlobal)[ENGINE_KEY] ?? null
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

export function beginPythonWorkspaceUse() {
  if (workspaceMutation) throw new Error('A workspace update is in progress')
  pythonRuns++
  let active = true
  return () => { if (active) { active = false; pythonRuns-- } }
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
        throw new WasmEngineError(409, 'Wait for the current workspace or engine operation to finish.', 'not_written', null, 'WORKSPACE_BUSY')
      }
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    assertWorkspaceWritable()
    workspaceMutation = true
    try { return await operation() } finally { workspaceMutation = false }
  }
  return workspaceMutations(run)
}

export async function agentWorkspaceChanges(options: WorkspaceChangeOptions) {
  const fs = await workspaceEngineFs()
  const persistence = workspacePersistence
  if (!persistence?.workspaceId) throw new WasmEngineError(409, 'Workspace storage is unavailable.', 'not_written', null, 'PERSISTENCE_UNAVAILABLE')
  workspaceChanges ??= createWorkspaceChanges(fs, persistence, options)
  return { changes: workspaceChanges, workspaceId: persistence.workspaceId, revision: persistence.revision }
}

export async function workspaceEngineFs() { return (await load()).FS }
export async function persistWorkspaceNow() { await workspacePersistence?.save() }

export async function readPersistedWorkspaceFile(path: string): Promise<Uint8Array<ArrayBuffer> | null> {
  await load()
  if (!workspacePersistence) throw new Error('Workspace storage unavailable')
  return workspacePersistence.readPersistedFile(path)
}

export async function downloadEngineFile(path: string, suggestedName?: string): Promise<void> {
  const bytes = await readEngineFile(path)
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([bytes]))
  a.download = suggestedName ?? path.split('/').pop() ?? 'download.dat'
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 10000)
}

export async function uploadWorkspaceFiles(files: readonly File[]): Promise<string[]> {
  const staged = await stageImportWithMetadata(files, async file => new Uint8Array(await file.arrayBuffer()), {
    maxCount: 200, maxBytes: 256 * 1024 * 1024, maxNameLength: 255, maxTotalNameLength: 24_000,
  })
  const fs = await workspaceEngineFs()
  assertWorkspaceWritable()
  let dir = WORKSPACE_ROOT
  const exists = (path: string) => fs.analyzePath(path).exists || fs.readdir(dirname(path)).includes(path.slice(path.lastIndexOf('/') + 1))
  if (staged.some(file => exists(WORKSPACE_ROOT + '/' + file.name))) {
    let n = 2
    while (exists(dir = WORKSPACE_ROOT + '/upload ' + n++)) { /* find a free batch directory */ }
  }
  fs.mkdirTree(dir)
  const paths = staged.map(file => dir + '/' + file.name)
  try {
    for (const [i, file] of staged.entries()) fs.writeFile(paths[i], file.data)
  } catch (error) {
    for (const path of paths) try { if (fs.analyzePath(path).exists) fs.unlink(path) } catch { safelyNotifyPartialImport() }
    throw error
  }
  await persistWorkspaceNow()
  return paths
}

function emit(e: SocketMessage) {
  emitListeners(listeners, e)
}

function load(): Promise<VspModule> {
  // One engine per page. The promise is published on globalThis before the await
  // so a second module copy cannot start a competing instance.
  const published = (globalThis as EngineGlobal)[ENGINE_KEY]
  if (published) return (modulePromise = published)
  if (modulePromise) return modulePromise
  modulePromise = (async () => {
    // Served as static files (web/frontend/public/wasm), not bundled: large and optional.
    const url = new URL(`${import.meta.env.BASE_URL}wasm/vsp.js`, window.location.href).href
    const { default: createVspModule } = await import(/* @vite-ignore */ url)
    const vsp = (await createVspModule()) as VspModule
    vsp.FS.mkdirTree(WORKSPACE_ROOT)
    vsp.FS.chdir?.(WORKSPACE_ROOT)
    workspacePersistence = await createWorkspacePersistence(vsp.FS)
    let saving = false
    setInterval(() => {
      if (saving || workspacePersistence?.blocked) return
      saving = true
      void persistWorkspaceNow().catch(() => {}).finally(() => { saving = false })
    }, 500)
    const tick = () => {
      try {
        drain(vsp)
      } catch (err) {
        console.error('WebVSP engine:', err)
      }
    }
    // Faster than the GUI's 30 Hz refresh; keeps going in background tabs (unlike rAF).
    setInterval(tick, 16)
    return vsp
  })()
  ;(globalThis as EngineGlobal)[ENGINE_KEY] = modulePromise
  return modulePromise
}

// Keep engine error metadata and status handling shared with the result dispatcher.
export function makeBridgeError(result: Record<string, unknown>): WasmEngineError {
  const outcome = result.outcome === 'not_written' || result.outcome === 'different' || result.outcome === 'unknown' ? result.outcome : undefined
  const actual = typeof result.actual === 'number' && Number.isFinite(result.actual) ? result.actual : result.actual === null ? null : undefined
  const code = typeof result.code === 'string' ? result.code : undefined
  return new WasmEngineError(code === 'STALE_MODEL' ? 409 : 400, String(result.error), outcome, actual, code)
}

function drain(vsp: VspModule) {
  const batch = JSON.parse(vsp.take()) as {
    out: Record<string, unknown>[]
    mirror: Record<string, unknown>[]
    proc: ProcRequest[]
  }
  drainBatch(batch, (r) => {
    if (r.t === 'spawn') runProgram(vsp, r)
    else if (r.t === 'kill') killProgram(vsp, r.id)
  }, (m) => {
    if (m.t === 'result') {
      settleBridgeResult(pending, m, (id) => vsp.takeBinary(id), makeBridgeError)
    } else if (m.type === 'engine_ready') {
      if (m.gui) {
        emit({ type: 'mirror_snapshot', enabled: true, windows: [], widgets: [], dialogs: [] })
        vsp.requestFull()
      }
      ready?.()
    } else {
      emit(m as unknown as SocketMessage)
    }
  }, (mirror) => {
    emit({ type: 'mirror', msgs: mirror })
  })
}

async function call(op: string, a = '', b = '', value = 0): Promise<unknown> {
  const vsp = await load()
  await readyPromise
  if (workspaceMutation && op === 'writeFile') assertWorkspaceWritable()
  const id = nextId++
  return submitPending(pending, id, () => vsp.call(id, op, a, b, value))
}

/** Fixed diagnostic engine operation; not a general native API surface. */
export async function syncProbeEngineCall(op: string, a = '', b = '', value = 0): Promise<unknown> {
  const vsp = await load()
  await readyPromise
  const id = nextId++
  fastDrainVsp = vsp
  fastDrainOutstanding++
  // A solver run lasts for minutes; poll it at the same cadence the engine uses
  // to watch the process instead of spinning on zero-delay timers.
  fastDrainDelay = op === 'live_analysis_run' ? 50 : 0
  try {
    const result = submitPending(pending, id, () => vsp.call(id, op, a, b, value))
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
    try { drain(fastDrainVsp) } catch (err) { console.error('WebVSP engine:', err) }
    scheduleFastDrain()
  }, fastDrainDelay)
}

/** Internal discovery snapshot: no epoch required, but serializer errors are fatal. */
export async function discoverModel<T = unknown>(signal: AbortSignal, measurement?: NativeJobMeasurement): Promise<T> {
  return facadeSubmit(signal, load, readyPromise, (vsp) => measureNativeJob(measurement, () => {
    const id = nextId++
    return submitPending(pending, id, () => vsp.call(id, 'modelDiscovery', '', '', 0)) as Promise<T>
  }))
}

/** Atomic, read-only Agent3 snapshot. Its returned epoch identifies the model read by this job. */
export async function agentGeometryInspectV1(geometryId: string, packet: string, measurement?: NativeJobMeasurement): Promise<unknown> {
  const vsp = await load()
  await readyPromise
  const id = nextId++
  return measureNativeJob(measurement,
    () => submitPending(pending, id, () => vsp.call(id, 'agentGeometryInspectV1', geometryId, packet, 0)))
}

/** Fetch the engine's declaration without requiring a model identity or guarded export. */
export async function discoverModelingProtocol(signal: AbortSignal): Promise<unknown> {
  return facadeSubmit(signal, load, readyPromise, (vsp) => {
    const id = nextId++
    return submitPending(pending, id, () => vsp.call(id, 'modelingProtocol', '', '', 0))
  })
}

/** A model identity token is an opaque decimal string, never a JavaScript number. */
export interface EngineModelEpoch {
  modelEpoch: string
  modelEpochValid: boolean
}

/** Deliberately limited to operations that do not pump the GUI or replace the model. */
export const GUARDED_OPS = ['model', 'geomTypes', 'bbox', 'origin', 'move', 'addGeom', 'geomXSecs', 'fuselageXSecShapes', 'wingXSecShapes', 'geomParmIDs', 'xsecParmIDs', 'geomParm', 'xsecParm', 'parm_value_id', 'parm_int_value_id', 'parm_name_id', 'parm_type_id', 'fuselageLength', 'geomSetParm', 'xsecSetParm', 'guardedUpdate', 'guardedSetGeomName', 'guardedDeleteGeom', 'agentApplySnapshot'] as const
export type GuardedOp = (typeof GUARDED_OPS)[number]

/** Submit against the engine's model identity, checked atomically on its owning thread. */
export async function callGuarded<T = unknown>(op: GuardedOp, a: string, b: string, value: number, expectedEpoch: string, signal?: AbortSignal, measurement?: NativeJobMeasurement): Promise<T> {
  if (!(GUARDED_OPS as readonly string[]).includes(op)) {
    throw new WasmEngineError(400, 'Operation is not permitted by the guarded bridge', 'not_written')
  }
  if (typeof expectedEpoch !== 'string' || expectedEpoch.length === 0) {
    throw new WasmEngineError(400, 'expectedEpoch is required', 'not_written')
  }
  if (signal) return facadeSubmit(signal, load, readyPromise, (vsp) => submitGuardedTo<T>(vsp, op, a, b, value, expectedEpoch, measurement))
  return submitGuarded<T>(op, a, b, value, expectedEpoch, measurement)
}

// The dev-only hook bypasses bridge validation so browser tests exercise engine parsing itself.
async function submitGuarded<T = unknown>(op: string, a: string, b: string, value: number, expectedEpoch: string, measurement?: NativeJobMeasurement): Promise<T> {
  const vsp = await load()
  await readyPromise
  return submitGuardedTo(vsp, op, a, b, value, expectedEpoch, measurement)
}

function submitGuardedTo<T>(vsp: VspModule, op: string, a: string, b: string, value: number, expectedEpoch: string, measurement?: NativeJobMeasurement): Promise<T> {
  const id = nextId++
  return measureNativeJob(measurement,
    () => submitPending(pending, id, () => vsp.callGuarded(id, op, a, b, value, expectedEpoch)) as Promise<T>)
}

/** Same contract as the HTTP request(): JSON results as objects, meshes as ArrayBuffers. */
export async function wasmRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  const b = (body ?? {}) as Record<string, unknown>
  const route = `${method} ${path.split('?')[0]}`
  let m: RegExpMatchArray | null

  if (route === 'GET /model') {
    const tree = (await call('model')) as { fileName: string }
    // A model never saved has OpenVSP's bare default name: no file name at all. A file the user
    // opened or saved is in HOME, so one actually called Unnamed.vsp3 still shows.
    return { ...tree, rawFileName: tree.fileName, fileName: tree.fileName === 'Unnamed.vsp3' ? '' : displayName(tree.fileName) }
  }
  if ((m = route.match(/^GET \/geoms\/([^/]+)\/fuselage-length$/))) return call('fuselageLength', decodeURIComponent(m[1]))
  if ((m = route.match(/^GET \/geoms\/([^/]+)\/xsecs$/))) return call('geomXSecs', decodeURIComponent(m[1]))
  if ((m = route.match(/^GET \/(geoms|xsecs)\/([^/]+)\/parms(?:\/([^/]+))?$/))) {
    const owner = decodeURIComponent(m[2])
    const isXSec = m[1] === 'xsecs'
    return call(m[3] ? (isXSec ? 'xsecParm' : 'geomParm') : (isXSec ? 'xsecParmIDs' : 'geomParmIDs'), owner, m[3] ? decodeURIComponent(m[3]) : '')
  }
  if ((m = route.match(/^PUT \/(geoms|xsecs)\/([^/]+)\/parms\/([^/]+)$/))) {
    if (typeof b.value !== 'number' || !Number.isFinite(b.value)) throw new WasmEngineError(400, 'Parameter value must be finite', 'not_written')
    return call(m[1] === 'geoms' ? 'geomSetParm' : 'xsecSetParm', decodeURIComponent(m[2]), decodeURIComponent(m[3]), b.value)
  }
  if (route === 'GET /geom-types') return call('geomTypes')
  if (route === 'GET /bbox') return call('bbox')
  if (route === 'GET /bbox/all') return call('bbox', 'all')
  if ((m = route.match(/^GET \/geoms\/([^/]+)\/mesh$/))) return call('mesh', decodeURIComponent(m[1]))
  if (route === 'POST /geoms') return call('addGeom', String(b.type), b.parent ? String(b.parent) : '')
  if (route === 'POST /geoms/delete') return call('deleteGeoms', (b.ids as string[]).join(','))
  if ((m = route.match(/^PUT \/parms\/([^/]+)$/))) return call('setParm', decodeURIComponent(m[1]), '', Number(b.value))
  if (route === 'POST /file/new') return call('newModel')
  if (route === 'POST /pick') return call('pick', String(b.id ?? ''), b.toggle ? '1' : '')
  if ((m = route.match(/^GET \/geoms\/([^/]+)\/origin$/))) return call('origin', decodeURIComponent(m[1]))
  if (route === 'POST /geoms/move') return call('move', (b.ids as string[]).join(','), (b.delta as number[]).join(','))
  if (route === 'POST /geoms/duplicate') return call('duplicate', (b.ids as string[]).join(','))
  if (route === 'POST /geoms/draw-type') return call('drawType', (b.ids as string[]).join(','), '', Number(b.type))
  if (route === 'POST /geoms/rotate') return call('rotate', (b.ids as string[]).join(','), (b.axis as number[]).join(','), Number(b.angle))
  throw new WasmEngineError(501, `Not available in the in-browser engine: ${method} ${path}`)
}

// For the browser console and tests: __webvspEngine.request('POST', '/geoms', { type: 'WING' })
(window as unknown as Record<string, unknown>).__webvspEngine = {
  request: wasmRequest,
  ...(import.meta.env.DEV ? {
    testCall: call, testCallGuarded: submitGuarded,
  } : {}),
}

/** Stand-in for the WebSocket: "connected" once OpenVSP has started, then its events. */
export function wasmConnect(onEvent: (e: SocketMessage) => void, onStatus: (connected: boolean) => void) {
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
      for (const [k, v] of Object.entries(m.event)) flat[k] = typeof v === 'number' || typeof v === 'string' ? v : String(v)
      void load().then((vsp) => vsp.mirrorEvent(JSON.stringify(flat)))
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

/** Fixed scratch-file experiment, not a general file API. Never accesses user or linked files. */
export async function syncProbeFileExperiment(input: string): Promise<string> {
  if (input !== 'python-to-openvsp\n') throw new Error('Unexpected diagnostic input')
  const vsp = await load()
  const path = `/tmp/webvsp-sync-probe-${crypto.randomUUID().replaceAll('-', '')}.txt`
  try {
    vsp.FS.writeFile(path, new TextEncoder().encode(input))
    await call('syncProbeFile', path)
    return new TextDecoder('utf-8', { fatal: true }).decode(vsp.FS.readFile(path))
  } finally {
    if (vsp.FS.analyzePath(path).exists) vsp.FS.unlink(path)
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

/** Agent bridge calls are serialized; a stable path keeps path-derived fields comparable. */
export function captureAnalysisSnapshot() {
  return captureModelSnapshot('/tmp/webvsp-analysis.vsp3', true)
}

// The native Agent apply compares a freshly serialized base at this same path,
// because OpenVSP can derive export settings from the write path. Calls to this
// helper are serialized by the Agent bridge.
const AGENT_DESIGN_CAPTURE = '/tmp/webvsp-agent-design-base.vsp3'
export function captureAgentDesignSnapshot() {
  return captureModelSnapshot(AGENT_DESIGN_CAPTURE, true)
}

/** A dedicated engine-thread compare-and-apply. Never fall back to unguarded restore. */
export async function applyAgentDesignSnapshot(base: Uint8Array<ArrayBuffer>, candidate: Uint8Array<ArrayBuffer>, epoch: string, revision: number) {
  const vsp = await load()
  await readyPromise
  const prefix = `/tmp/webvsp-agent-design-${crypto.randomUUID()}`
  const expectedPath = `${prefix}-expected.vsp3`, candidatePath = `${prefix}-candidate.vsp3`
  try {
    vsp.FS.writeFile(expectedPath, base)
    vsp.FS.writeFile(candidatePath, candidate)
    await submitGuardedTo(vsp, 'agentApplySnapshot', candidatePath, expectedPath, revision, epoch)
  } finally {
    for (const path of [expectedPath, candidatePath]) {
      if (vsp.FS.analyzePath(path).exists) vsp.FS.unlink(path)
    }
  }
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
}

// ------------------------------------------------------------------ files

/** Folder in the module's file system for files the user opens or saves. */
const HOME = '/work'

function displayName(path: string) {
  return path.startsWith(HOME + '/') ? path.slice(HOME.length + 1) : path.replace(/^\//, '')
}

/** Extensions in an FLTK filter like "*.vsp3", "*.{af,dat}" or "Images (*.{jpg,png})". */
export function filterExts(filter?: string): string[] {
  const exts: string[] = []
  for (const m of (filter ?? '').matchAll(/\*\.(\{[^}]*\}|[\w]+)/g)) {
    exts.push(...m[1].replace(/[{}]/g, '').split(',').map((e) => e.trim()))
  }
  return exts.filter((e) => e && e !== '*')
}

/** Engine file-system helpers used by the Python workspace (see pythonWorkspace.ts). */
export async function engineWriteFile(path: string, bytes: Uint8Array): Promise<void> {
  const vsp = await load()
  assertWorkspaceWritable()
  path = workspacePath(path)
  const dir = dirname(path)
  const segments = dir.slice(WORKSPACE_ROOT.length + 1).split('/').filter(Boolean)
  let parent = WORKSPACE_ROOT
  for (const part of segments) {
    parent = checkedWorkspacePath(vsp.FS, `${parent}/${part}`, { missingLeaf: true })
    vsp.FS.mkdirTree(parent)
  }
  vsp.FS.writeFile(checkedWorkspacePath(vsp.FS, path, { missingLeaf: true }), new Uint8Array(bytes))
  await persistWorkspaceNow()
}

export interface EngineFileInfo { path: string; name: string; size: number; mtime: number }

/** List ordinary files below a directory of the engine file system. */
export async function engineListFiles(root: string): Promise<EngineFileInfo[]> {
  const vsp = await load()
  const out: EngineFileInfo[] = []
  const walk = (dir: string) => {
    if (!vsp.FS.analyzePath(dir).exists) return
    checkedWorkspacePath(vsp.FS, dir)
    for (const name of vsp.FS.readdir(dir)) {
      if (name === '.' || name === '..') continue
      const path = `${dir === '/' ? '' : dir}/${name}`
      const st = (vsp.FS.lstat ?? vsp.FS.stat).call(vsp.FS, path)
      if (vsp.FS.isFile(st.mode)) out.push({ path, name, size: st.size, mtime: st.mtime.getTime() })
      else if ((st.mode & 0o170000) === 0o040000) walk(path)
    }
  }
  walk(root)
  return out
}

export interface EngineEntryInfo extends EngineFileInfo { isDir: boolean }

/** Files and folders below a directory of the engine file system. */
export async function engineListEntries(root: string): Promise<EngineEntryInfo[]> {
  const vsp = await load()
  const out: EngineEntryInfo[] = []
  const walk = (dir: string) => {
    if (!vsp.FS.analyzePath(dir).exists) return
    checkedWorkspacePath(vsp.FS, dir)
    for (const name of vsp.FS.readdir(dir)) {
      if (name === '.' || name === '..') continue
      const path = `${dir === '/' ? '' : dir}/${name}`
      const st = (vsp.FS.lstat ?? vsp.FS.stat).call(vsp.FS, path)
      if (vsp.FS.isFile(st.mode)) out.push({ path, name, size: st.size, mtime: st.mtime.getTime(), isDir: false })
      else if ((st.mode & 0o170000) === 0o040000) {
        out.push({ path, name, size: 0, mtime: st.mtime.getTime(), isDir: true })
        walk(path)
      }
    }
  }
  walk(root)
  return out
}

/** Remove a file, or a folder and everything under it, from the workspace. */
export async function engineDeletePath(path: string): Promise<void> {
  const vsp = await load()
  assertWorkspaceWritable()
  const target = checkedWorkspacePath(vsp.FS, workspacePath(path), { allowRoot: false })
  if (!vsp.FS.analyzePath(target).exists) throw new Error(`File not found: ${path}`)
  const remove = (item: string) => {
    const st = (vsp.FS.lstat ?? vsp.FS.stat).call(vsp.FS, item)
    if (vsp.FS.isFile(st.mode)) { vsp.FS.unlink(item); return }
    for (const name of vsp.FS.readdir(item)) {
      if (name === '.' || name === '..') continue
      remove(`${item}/${name}`)
    }
    vsp.FS.rmdir(item)
  }
  remove(target)
  await persistWorkspaceNow()
}

/** Remove a file from the engine file system (the workspace's delete). */
export async function engineDeleteFile(path: string): Promise<void> {
  const vsp = await load()
  assertWorkspaceWritable()
  const target = checkedWorkspacePath(vsp.FS, workspacePath(path), { allowRoot: false })
  if (!vsp.FS.isFile(vsp.FS.stat(target).mode)) throw new Error(`File not found: ${path}`)
  vsp.FS.unlink(target)
  await persistWorkspaceNow()
}

/** Rename a file or folder inside the workspace. */
export async function engineRenamePath(from: string, to: string): Promise<string> {
  const vsp = await load()
  assertWorkspaceWritable()
  const source = checkedWorkspacePath(vsp.FS, workspacePath(from), { allowRoot: false })
  const target = checkedWorkspacePath(vsp.FS, workspacePath(to), { missingLeaf: true, allowRoot: false })
  if (vsp.FS.analyzePath(source).exists === false) throw new Error(`File not found: ${from}`)
  if (vsp.FS.analyzePath(target).exists) throw new Error(`Already exists: ${to}`)
  if (!vsp.FS.analyzePath(dirname(target)).exists) throw new Error(`Folder not found: ${dirname(target)}`)
  vsp.FS.rename(source, target)
  await persistWorkspaceNow()
  return target
}

/** Create one folder inside the workspace; its parent must already exist. */
export async function engineMakeDir(path: string): Promise<string> {
  const vsp = await load()
  assertWorkspaceWritable()
  const target = checkedWorkspacePath(vsp.FS, workspacePath(path), { missingLeaf: true, allowRoot: false })
  if (vsp.FS.analyzePath(target).exists) throw new Error(`Already exists: ${path}`)
  if (!vsp.FS.analyzePath(dirname(target)).exists) throw new Error(`Folder not found: ${dirname(target)}`)
  vsp.FS.mkdir(target)
  await persistWorkspaceNow()
  return target
}

/** Point the live model at a new workspace path without writing anything. */
export async function setEngineModelFileName(path: string): Promise<void> {
  await load()
  assertWorkspaceWritable()
  await call('setVspFileName', workspacePath(path))
}

export async function engineStatFile(path: string): Promise<{ size: number; mtime: number } | null> {
  const vsp = await load()
  const target = checkedWorkspacePath(vsp.FS, workspacePath(path), { missingLeaf: true, allowRoot: false })
  if (!vsp.FS.analyzePath(target).exists) return null
  const st = vsp.FS.stat(target)
  return { size: st.size, mtime: st.mtime.getTime() }
}

/** Browser-test fixture helper. */
export async function putEngineFile(name: string, bytes: Uint8Array): Promise<string> {
  const path = workspacePath(name)
  await engineWriteFile(path, bytes)
  return path
}

export async function openEngineModel(path: string): Promise<void> {
  await call('readFile', await resolveWorkspaceDialogPath(path, false))
}

export async function readEngineFile(path: string): Promise<Uint8Array<ArrayBuffer>> {
  const fs = await workspaceEngineFs()
  path = await resolveWorkspaceDialogPath(path, false)
  return new Uint8Array(fs.readFile(path))
}

export async function saveWorkspaceModel(path: string): Promise<void> {
  path = await resolveWorkspaceDialogPath(path, true)
  await call('writeFile', path)
  await workspacePersistence?.save(true)
}

export function assertWorkspaceWritable() {
  if (workspaceMutation) throw new WasmEngineError(409, 'A workspace update is in progress.', 'not_written', null, 'WORKSPACE_BUSY')
  if (workspacePersistence?.blocked) throw new Error('Workspace storage is unavailable or another tab has changed it.')
}

export async function resolveWorkspaceDialogPath(path: string, writing: boolean) {
  const fs = await workspaceEngineFs()
  if (writing) assertWorkspaceWritable()
  const target = checkedWorkspacePath(fs, workspacePath(path), { missingLeaf: writing, allowRoot: false })
  if ((!writing || fs.analyzePath(target).exists) && !fs.isFile(fs.stat(target).mode)) throw new Error('Expected a regular file')
  return target
}

// ------------------------------------------------------------------ programs

/**
 * OpenVSP "starting" one of VSPAERO's programs (src/util/WebProcess.h): each run is a worker
 * (public/program.worker.js) with a fresh instance of the program, compiled to WebAssembly.
 * It gets copies of the files in the working folders, its output is fed back as it runs, and
 * the files it wrote are copied back before OpenVSP is told it has exited.
 */
interface ProcRequest {
  t: 'spawn' | 'kill'
  id: number
  cmd?: string
  args?: string[]
  cwd?: string
}

const programs = new Map<number, Worker>()
// Kill and worker events share the same once-only completion for each worker.
const programFinishes = new WeakMap<Worker, (code: number, output?: string) => void>()
function dirname(path: string) {
  const i = path.lastIndexOf('/')
  return i <= 0 ? '/' : path.slice(0, i)
}

// Inject the external spawn effects so failures in the actual spawn path can be tested.
export interface ProgramSpawnDeps {
  programs: Map<number, Worker>
  createWorker: () => Worker
  solverSpawned: (id: number) => void
  solverExited: (id: number, code: number) => void
  openViewer: (vsp: VspModule, id: number, args: string[], exit: (code: number) => void) => void
}

export function runProgram(vsp: VspModule, r: ProcRequest, deps: ProgramSpawnDeps = {
  programs,
  createWorker: () => new Worker(new URL(`${import.meta.env.BASE_URL}program.worker.js`, window.location.href), { type: 'module' }),
  solverSpawned,
  solverExited,
  openViewer,
}) {
  let worker: Worker | undefined
  let solverStarted = false
  let finished = false
  let cmd = ''
  const finish = (initialCode: number, output?: string) => {
    if (finished) return
    finished = true // Even if processExit throws, do not try it twice.
    let code = initialCode
    if (worker && deps.programs.get(r.id) === worker) deps.programs.delete(r.id)
    try { worker?.terminate() } catch { code = 127 }
    if (output) try { vsp.processOutput(r.id, output) } catch { code = 127 }
    if (cmd === 'vspaero') {
      if (!solverStarted) {
        try { deps.solverSpawned(r.id) } catch { code = 127 }
      }
      // The callback may have already recorded code before throwing; do not change it.
      try { deps.solverExited(r.id, code) } catch (error) {
        try { console.error('solverExited failed', error) } catch { /* best effort */ }
      }
    }
    // processExit can itself throw; delivery to the engine cannot be guaranteed.
    vsp.processExit(r.id, code)
  }
  const exit = (code: number) => finish(code)
  try {
    cmd = (r.cmd ?? '').split('/').pop()!.replace(/\.exe$/i, '')
    const args = r.args ?? []
    if (cmd === 'vspviewer') return deps.openViewer(vsp, r.id, args, exit)
    assertWorkspaceWritable()
    const cwd = r.cwd && (r.cwd === WORKSPACE_ROOT || r.cwd.startsWith(`${WORKSPACE_ROOT}/`))
      ? checkedWorkspacePath(vsp.FS, r.cwd) : WORKSPACE_ROOT
    const argumentDirs = args.filter(a => a.startsWith('/')).map(a => dirname(workspacePath(a)))
    const dirs = [...new Set([cwd, ...argumentDirs])]
    const files: { path: string; data: Uint8Array }[] = []
    for (const dir of dirs) {
      if (!vsp.FS.analyzePath(dir).exists) continue
      for (const name of vsp.FS.readdir(dir)) {
        const path = (dir === '/' ? '' : dir) + '/' + name
        if (name === '.' || name === '..' || !vsp.FS.isFile(vsp.FS.stat(path).mode)) continue
        files.push({ path, data: new Uint8Array(vsp.FS.readFile(path)) }) // ordinary (not shared) copies
      }
    }

    worker = deps.createWorker()
    const spawnedWorker = worker
    deps.programs.set(r.id, spawnedWorker)
    programFinishes.set(spawnedWorker, finish)
    if (cmd === 'vspaero') {
      solverStarted = true
      deps.solverSpawned(r.id)

    }
    spawnedWorker.onmessage = ({ data }) => {
      if (finished || deps.programs.get(r.id) !== spawnedWorker) return
      let code: number | undefined
      try {
        if (data.type === 'out') vsp.processOutput(r.id, data.text)
        else if (data.type === 'exit') {
          // A failure can leave earlier files written; this is not an atomic transaction.
          for (const f of data.files as { path: string; data: Uint8Array }[]) {
            assertWorkspaceWritable()
            const path = checkedWorkspacePath(vsp.FS, workspacePath(f.path), { missingLeaf: true })
            vsp.FS.writeFile(path, f.data)
          }
          // Keep solver output even if the page is closed before the periodic checkpoint.
          void persistWorkspaceNow().catch(() => {})
          code = data.code
        }
      } catch {
        code = 127
      }
      if (code !== undefined) finish(code)
    }
    spawnedWorker.onerror = (e) => {
      if (finished || deps.programs.get(r.id) !== spawnedWorker) return
      finish(127, `${cmd}: ${e.message || 'failed to start'}\n`)
    }
    spawnedWorker.postMessage({ cmd, args, cwd, dirs, files }, files.map((f) => f.data.buffer))
  } catch (error) {
    if (finished) throw error
    finish(127, `${cmd || 'program'}: failed to start\n`)
  }
}

export function killProgram(_vsp: VspModule, id: number, activePrograms = programs) {
  const worker = activePrograms.get(id)
  if (!worker) return
  programFinishes.get(worker)?.(143, 'Stopped.\n')
}

/**
 * VSPAERO's viewer: shown in the page (src/viewer) instead of a desktop program. OpenVSP sees
 * it running until it's closed. Its last argument is the model's base path (<base>.adb).
 */
function openViewer(vsp: VspModule, id: number, args: string[], exit: (code: number) => void) {
  const base = (args[args.length - 1] ?? '').replace(/\.adb$/, '')
  const read = (path: string) => (vsp.FS.analyzePath(path).exists ? new Uint8Array(vsp.FS.readFile(path)) : null)
  const adb = read(`${base}.adb`)
  const cases = read(`${base}.adb.cases`)
  const polar = read(`${base}.polar`)
  if (!adb) {
    vsp.processOutput(id, `vspviewer: ${base}.adb not found\n`)
    exit(1)
    return
  }
  const name = base.split('/').pop() || base
  const text = (b: Uint8Array | null) => (b ? new TextDecoder().decode(b) : '')
  useViewer.getState().show(name, adb.buffer, text(cases), text(polar), () => exit(0))
}
