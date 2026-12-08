import type { VspModule } from './engineTypes'
import { WORKSPACE_ROOT } from './workspacePath'
import { createWorkspacePersistence } from './workspacePersistence'

const FRAME_MS = 16
const IDLE_MS = 100
const HIDDEN_MS = 500
const DIRTY_MS = 400
const WORKSPACE_SCAN_MS = 5000
const HIDDEN_SCAN_MS = 15000

type SchedulingEffects = {
  persistenceBlocked: () => boolean
  persistWorkspaceNow: () => Promise<void>
  drain: () => boolean
  hasPendingWork: () => boolean
}

export function startEngineScheduling(effects: SchedulingEffects) {
  let drainTimer: ReturnType<typeof setTimeout> | undefined
  let dirtyTimer: ReturnType<typeof setTimeout> | undefined
  let scanTimer: ReturnType<typeof setTimeout> | undefined
  let drainDelay = FRAME_MS
  let emptyFrames = 0
  let saving = false
  let flushAfterSave = false
  const hidden = () => document.visibilityState === 'hidden'

  function scheduleDrain(delay: number) {
    clearTimeout(drainTimer)
    drainDelay = delay
    drainTimer = setTimeout(tick, delay)
  }

  function tick() {
    drainTimer = undefined
    let active = false
    try {
      active = effects.drain()
    } catch (err) {
      console.error('WebVSP engine:', err)
    }
    emptyFrames = active || effects.hasPendingWork() ? 0 : emptyFrames + 1
    const idleDelay = Math.min(IDLE_MS, FRAME_MS + Math.max(0, emptyFrames - 30) * 14)
    scheduleDrain(hidden() ? HIDDEN_MS : idleDelay)
  }

  function wakeDrain() {
    emptyFrames = 0
    // Repeated pointer events must not push back a drain already due this frame.
    if (drainTimer === undefined || drainDelay > FRAME_MS) scheduleDrain(FRAME_MS)
  }

  function flushWorkspaceNow() {
    clearTimeout(dirtyTimer)
    dirtyTimer = undefined
    return effects.persistWorkspaceNow()
  }

  function flushWorkspace() {
    if (effects.persistenceBlocked()) return
    if (saving) {
      flushAfterSave = true
      return
    }
    saving = true
    void flushWorkspaceNow().catch(() => {}).finally(() => {
      saving = false
      if (!flushAfterSave) return
      flushAfterSave = false
      flushWorkspace()
    })
  }

  function markWorkspaceDirty() {
    clearTimeout(dirtyTimer)
    dirtyTimer = setTimeout(flushWorkspace, DIRTY_MS)
  }

  function scheduleScan() {
    clearTimeout(scanTimer)
    scanTimer = setTimeout(() => {
      flushWorkspace()
      scheduleScan()
    }, hidden() ? HIDDEN_SCAN_MS : WORKSPACE_SCAN_MS)
  }

  function onVisibility() {
    if (hidden()) {
      scheduleDrain(HIDDEN_MS)
      flushWorkspace()
    } else {
      wakeDrain()
      // Catch writes made just before or while the page was in the background.
      flushWorkspace()
    }
    scheduleScan()
  }

  document.addEventListener('visibilitychange', onVisibility)
  window.addEventListener('pagehide', flushWorkspace)
  scheduleDrain(hidden() ? HIDDEN_MS : FRAME_MS)
  scheduleScan()

  return { wakeDrain, markWorkspaceDirty, flushWorkspaceNow }
}

export function createModuleLoader(dependencies: Omit<SchedulingEffects, 'drain'> & {
  setPersistence: (persistence: Awaited<ReturnType<typeof createWorkspacePersistence>>) => void
  drain: (vsp: VspModule) => boolean
}) {
  // The engine is one instance per page, so the promise is cached on globalThis:
  // a second evaluation of this module must not boot another 30 MB engine.
  const ENGINE_KEY = '__webvspEnginePromise'
  type EngineGlobal = typeof globalThis & {
    [ENGINE_KEY]?: Promise<VspModule> | null
    __webvspEngineScheduling?: ReturnType<typeof startEngineScheduling>
  }
  const engine = globalThis as EngineGlobal
  let modulePromise = engine[ENGINE_KEY] ?? null

  function load(): Promise<VspModule> {
    // Publish the promise before yielding so another module copy can reuse it.
    const published = engine[ENGINE_KEY]
    if (published) return (modulePromise = published)
    if (modulePromise) return modulePromise
    modulePromise = (async () => {
      // Large optional artifacts are served from public/wasm, outside the bundle.
      const url = new URL(`${import.meta.env.BASE_URL}wasm/vsp.js`, window.location.href).href
      const { default: createVspModule } = await import(/* @vite-ignore */ url)
      const vsp = (await createVspModule()) as VspModule
      vsp.FS.mkdirTree(WORKSPACE_ROOT)
      vsp.FS.chdir?.(WORKSPACE_ROOT)
      dependencies.setPersistence(await createWorkspacePersistence(vsp.FS))
      engine.__webvspEngineScheduling = startEngineScheduling({
        ...dependencies,
        drain: () => dependencies.drain(vsp),
      })
      return vsp
    })()
    engine[ENGINE_KEY] = modulePromise
    return modulePromise
  }

  return {
    load,
    wakeDrain: () => engine.__webvspEngineScheduling?.wakeDrain(),
    markWorkspaceDirty: () => engine.__webvspEngineScheduling?.markWorkspaceDirty(),
    flushWorkspaceNow: () => engine.__webvspEngineScheduling?.flushWorkspaceNow() ?? dependencies.persistWorkspaceNow(),
  }
}
