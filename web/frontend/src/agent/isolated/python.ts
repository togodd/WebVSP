import { runPythonSession, type ConsoleSession } from '../../python/pythonSession'
import type { IsolatedEngine } from './engine'
import type { ChildKind } from './childWorkers'
import type { IsolatedPythonResult, WorkerRequest } from './types'
import { sha256 } from './utils'
import { createModelQueries } from './model'

/** The interpreter is warm only within one owning Agent run. Each execution has
 * fresh Python globals and a freshly loaded native snapshot. Imported package
 * state persists within that run; it is not an independent interpreter per call.
 */
export function createIsolatedPython(engine: IsolatedEngine, create: (kind: ChildKind) => Worker) {
  let session: ConsoleSession | undefined
  let owner = ''
  return {
    close() { session?.close(); session = undefined },
    async run(request: WorkerRequest & { kind: 'python' }): Promise<IsolatedPythonResult> {
      if (owner !== request.owner) { session?.close(); session = undefined; owner = request.owner }
      session ??= await runPythonSession({
        call: async <T,>(op: string, a?: string, b?: string, value?: number): Promise<T> => {
          const result = await engine.call<T>(op, a, b, value)
          // The Python synchronous protocol distinguishes binary replies by an
          // ArrayBuffer, whereas native engine mesh consumers use Uint8Array.
          if (['liveResultBinaryField', 'liveResultObject', 'liveResultObjects'].includes(op) && result instanceof Uint8Array)
            return result.slice().buffer as T
          return result
        }, workspace: async () => engine.fs,
        begin: () => () => {}, persist: async () => {},
        createWorker: () => create('python'), assets: new URL('pyodide/', request.assets).href, sandbox: true,
      }, 'console') as ConsoleSession
      await session.run('import vspkit as vk')
      const result = await session.run(request.code, true)
      if (!result.ok) throw new Error(`${result.error ?? 'Python failed'}${result.stdout ? `\n${result.stdout}` : ''}`)
      await engine.call('liveUpdate')
      const path = '/work/python-candidate.vsp3'
      await engine.call('snapshot', path)
      const bytes = new Uint8Array(engine.fs.readFile(path))
      if (!bytes.byteLength || bytes.byteLength > 32 * 1024 * 1024) throw new Error('Python candidate is empty or exceeds 32 MiB')
      const { geoms } = await createModelQueries(engine.call).geometryTreeWithOrigins()
      let model_summary: unknown = null
      try {
        const summary = await session.run('import json; print(json.dumps(vk.model_summary(), default=str))')
        const line = summary.stdout.trim().split('\n').pop()
        if (line) model_summary = JSON.parse(line)
      } catch { /* the candidate remains valid without the optional summary */ }
      return { bytes, snapshotSha256: await sha256(bytes), geometry_count: geoms.length, geometries: geoms,
        solver_launches: engine.solverLaunches, model_summary,
        geometry_types: await engine.call<string[]>('geomTypes'), stdout: result.stdout, value: result.value, profile: result.profile }
    },
  }
}
