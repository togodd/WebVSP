import type { VspModule } from './engineTypes'
import { createWorkspacePersistence, WORKSPACE_ROOT } from './workspacePersistence'
export function createModuleLoader(dependencies: {
  setPersistence: (persistence: Awaited<ReturnType<typeof createWorkspacePersistence>>) => void
  persistenceBlocked: () => boolean
  persistWorkspaceNow: () => Promise<void>
  drain: (vsp: VspModule) => void
}) {
  // The engine is one instance per page, so the promise is cached on globalThis:
  // a second evaluation of this module (dev-server module duplication, or a
  // lazily imported copy) must not boot another 30 MB engine next to it.
  const ENGINE_KEY = '__webvspEnginePromise'
  type EngineGlobal = typeof globalThis & { [ENGINE_KEY]?: Promise<VspModule> | null }
  let modulePromise: Promise<VspModule> | null = (globalThis as EngineGlobal)[ENGINE_KEY] ?? null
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
      dependencies.setPersistence(await createWorkspacePersistence(vsp.FS))
      let saving = false
      setInterval(() => {
        if (saving || dependencies.persistenceBlocked()) return
        saving = true
        void dependencies
          .persistWorkspaceNow()
          .catch(() => {})
          .finally(() => {
            saving = false
          })
      }, 500)
      const tick = () => {
        try {
          dependencies.drain(vsp)
        } catch (err) {
          console.error('WebVSP engine:', err)
        }
      }
      // Faster than the GUI's 30 Hz refresh, but background tabs get a slow
      // maintenance cadence instead of a 60 Hz timer that keeps the CPU hot.
      let timer: ReturnType<typeof setTimeout> | undefined
      const schedule = () => {
        timer = setTimeout(() => { tick(); schedule() }, document.visibilityState === 'hidden' ? 500 : 16)
      }
      const wake = () => {
        if (timer !== undefined) clearTimeout(timer)
        schedule()
      }
      document.addEventListener('visibilitychange', wake)
      schedule()
      return vsp
    })()
    ;(globalThis as EngineGlobal)[ENGINE_KEY] = modulePromise
    return modulePromise
  }

  return load
}
