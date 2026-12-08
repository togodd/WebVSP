import { captureVspaeroCase } from './vspaeroRunFiles'
import type { VspModule } from './engineTypes'
import { useViewer } from '../viewer/store'
import { WORKSPACE_ROOT, workspacePath } from './workspacePersistence'
import { checkedWorkspacePath } from './pythonSharedFs'
import { ProgramOutputGuard } from '../agent/isolated/programOutputGuard'
import { createVspaeroProgressTracker } from '../agent/workbench/solverProgress'
import { useTaskStore } from '../shell/taskStore'

export interface ProcRequest {
  t: 'spawn' | 'kill'
  id: number
  cmd?: string
  args?: string[]
  cwd?: string
}

export const programs = new Map<number, Worker>()
// Kill and worker events share the same once-only completion for each worker.
const programFinishes = new WeakMap<Worker, (code: number, output?: string) => void>()
export function dirname(path: string) {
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

export function runProgramWithDeps(vsp: VspModule, r: ProcRequest, deps: ProgramSpawnDeps, workspace: {
  assertWorkspaceWritable: () => void; persistWorkspaceNow: () => Promise<void>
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
      useTaskStore.getState().finishTask(`vspaero:${r.id}`)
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
    workspace.assertWorkspaceWritable()
    const cwd = r.cwd && (r.cwd === WORKSPACE_ROOT || r.cwd.startsWith(`${WORKSPACE_ROOT}/`))
      ? checkedWorkspacePath(vsp.FS, r.cwd) : WORKSPACE_ROOT
    const argumentDirs = args.filter(a => a.startsWith('/')).map(a => dirname(workspacePath(a)))
    const dirs = [...new Set([cwd, ...argumentDirs])]
    const files: { path: string; data: Uint8Array<ArrayBuffer> }[] = []
    // A live solver only needs the case/geometry files named by its arguments,
    // not every historical .adb/.stl/.vsp3 in the workspace. Stem matching keeps
    // related inputs (base.vspaero, base.vsp3, base.mass) together.
    const stems = new Set(args.filter(arg => arg.startsWith('/'))
      .map(arg => arg.slice(arg.lastIndexOf('/') + 1).replace(/\.[^.]+$/, ''))
      .filter(Boolean))
    const keep = (name: string) => stems.size === 0 ||
      stems.has(name.replace(/\.[^.]+$/, '')) ||
      [...stems].some(stem => name.startsWith(stem + '.')) ||
      args.some(arg => arg.endsWith('/' + name))
    for (const dir of dirs) {
      if (!vsp.FS.analyzePath(dir).exists) continue
      for (const name of vsp.FS.readdir(dir)) {
        const path = (dir === '/' ? '' : dir) + '/' + name
        if (name === '.' || name === '..' || !keep(name) || !vsp.FS.isFile(vsp.FS.stat(path).mode)) continue
        files.push({ path, data: new Uint8Array(vsp.FS.readFile(path)) }) // ordinary (not shared) copies
      }
    }

    const captureCase = cmd === 'vspaero' ? captureVspaeroCase(args, files) : undefined
    worker = deps.createWorker()
    const spawnedWorker = worker
    const outputGuard = new ProgramOutputGuard()
    const vspaeroTracker = cmd === 'vspaero' ? createVspaeroProgressTracker() : null
    deps.programs.set(r.id, spawnedWorker)
    programFinishes.set(spawnedWorker, finish)
    if (cmd === 'vspaero') {
      solverStarted = true
      deps.solverSpawned(r.id)
      useTaskStore.getState().startTask({
        id: `vspaero:${r.id}`,
        kind: 'vspaero',
        label: 'VSPAERO',
        cancel: () => finish(143, 'Stopped.\n'),
      })
    }
    spawnedWorker.onmessage = ({ data }) => {
      if (finished || deps.programs.get(r.id) !== spawnedWorker) return
      let code: number | undefined
      try {
        if (data.type === 'out') {
          if (!outputGuard.push(data.text)) {
            finish(125, `${cmd}: ${outputGuard.error(cmd).message}\n`)
            return
          }
          if (vspaeroTracker && typeof data.text === 'string') {
            const update = vspaeroTracker.push(data.text)
            if (update && (update.text || update.progress !== undefined)) {
              useTaskStore.getState().updateTask(`vspaero:${r.id}`, {
                ...(update.text ? { detail: update.text } : {}),
                ...(update.progress !== undefined ? { progress: update.progress } : {}),
              })
            }
          }
          vsp.processOutput(r.id, data.text)
        }
        else if (data.type === 'exit') {
          // A failure can leave earlier files written; this is not an atomic transaction.
          for (const f of data.files as { path: string; data: Uint8Array }[]) {
            workspace.assertWorkspaceWritable()
            const path = checkedWorkspacePath(vsp.FS, workspacePath(f.path), { missingLeaf: true })
            vsp.FS.writeFile(path, f.data)
          }
          // Keep solver output even if the page is closed before the periodic checkpoint.
          const persist = async () => {
            if (data.code === 0 && captureCase) await captureCase(vsp.FS, data.files).catch(() => {})
            await workspace.persistWorkspaceNow()
          }
          void persist().catch(() => {})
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
export function openViewer(vsp: VspModule, id: number, args: string[], exit: (code: number) => void) {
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
