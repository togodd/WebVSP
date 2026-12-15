/**
 * Shell-level host wiring for native engine child programs (`vspviewer` and `vspaero`).
 * Injected into `src/api/wasmEngine.ts` so `src/api/` never imports `viewer/`, `shell/`, or `agent/`.
 */
import { createVspaeroProgressTracker } from '../agent/workbench/solverProgress'
import type { VspModule } from '../api/engineTypes'
import { registerProgramHostHooks } from '../api/wasmEngine'
import { useStore } from '../store'
import { useViewer } from '../viewer/store'
import { useTaskStore } from './taskStore'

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
  const model = useStore.getState().tree
  const version = model?.modelEpochValid && model.modelEpoch && !model.dirty
    ? { epoch: model.modelEpoch, revision: model.rev }
    : undefined
  useViewer.getState().show(name, adb.buffer, text(cases), text(polar), () => exit(0), 0, version)
}

let installed = false

export function installProgramHostHooks() {
  if (installed) return
  installed = true
  const trackers = new Map<number, ReturnType<typeof createVspaeroProgressTracker>>()

  registerProgramHostHooks({
    openViewer,
    onVspaeroStart(id, cancel) {
      trackers.set(id, createVspaeroProgressTracker())
      useTaskStore.getState().startTask({
        id: `vspaero:${id}`,
        kind: 'vspaero',
        label: 'VSPAERO',
        cancel,
      })
    },
    onVspaeroOutput(id, text) {
      const tracker = trackers.get(id)
      if (!tracker) return
      const update = tracker.push(text)
      if (update && (update.text || update.progress !== undefined)) {
        useTaskStore.getState().updateTask(`vspaero:${id}`, {
          ...(update.text ? { detail: update.text } : {}),
          ...(update.progress !== undefined ? { progress: update.progress } : {}),
        })
      }
    },
    onVspaeroFinish(id) {
      trackers.delete(id)
      useTaskStore.getState().finishTask(`vspaero:${id}`)
    },
  })
}
