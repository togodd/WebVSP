import { sha256Hex } from '../../lib/crypto'
import { runPythonSession, type ConsoleSession } from '../../python/pythonSession'
import type { IsolatedEngine } from './engine'
import type { ChildKind } from './childWorkers'
import type { IsolatedPythonResult, WorkerRequest } from './types'
import { createModelQueries } from './model'
import { createAdvLinkReadback } from './advLinkReadback'

const SAFE_COMPONENT_ID = /^[a-z0-9][a-z0-9_-]{0,63}$/

function decodeBase64Bytes(encoded: string): Uint8Array {
  const binary = atob(encoded)
  const out = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i)
  return out
}

function stageComponentsInFs(
  fs: IsolatedEngine['fs'],
  components: NonNullable<(WorkerRequest & { kind: 'python' })['components']>,
): string[] {
  const written: string[] = []
  const ensureDir = (dir: string) => {
    try { fs.mkdirTree(dir) } catch { /* already exists */ }
  }
  ensureDir('/work/components')
  for (const item of components.slice(0, 20)) {
    if (!item || (item.scope !== 'project' && item.scope !== 'global')) continue
    if (!SAFE_COMPONENT_ID.test(item.component_id) || !item.content_base64) continue
    const scopeDir = `/work/components/${item.scope}`
    ensureDir(scopeDir)
    const filePath = `${scopeDir}/${item.component_id}.vsp3`
    fs.writeFile(filePath, decodeBase64Bytes(item.content_base64))
    written.push(filePath)
  }
  return written
}

/** The interpreter is warm only within one owning Agent run. Each execution has
 * fresh Python globals and a freshly loaded native snapshot. Imported package
 * state persists within that run; it is not an independent interpreter per call.
 */
export function createIsolatedPython(engine: IsolatedEngine, create: (kind: ChildKind) => Worker) {
  let session: ConsoleSession | undefined
  let owner = ''
  let trace: Awaited<ReturnType<typeof createAdvLinkReadback>> | undefined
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
        }, observeMutation: (op, a, b, value) => trace ? trace.observe(op, a, b, value) : engine.call(op, a, b, value),
        prepareNativeTrim: engine.prepareNativeTrim, workspace: async () => engine.fs,
        begin: () => () => {}, persist: async () => {},
        createWorker: () => create('python'), assets: new URL('pyodide/', request.assets).href, sandbox: true,
      }, 'console') as ConsoleSession
      // Compare two native serializations of the same isolated instance. Never
      // treat a file import's normalization as a user design change.
      const path = '/work/python-candidate.vsp3'
      await engine.call('liveUpdate')
      await engine.call('snapshot', path)
      const serializedBaseSha256 = await sha256Hex(new Uint8Array(engine.fs.readFile(path)))
      engine.fs.unlink(path)
      const stagedPaths = request.components?.length ? stageComponentsInFs(engine.fs, request.components) : []
      const readback = await createAdvLinkReadback(engine.call)
      trace = readback
      let result
      const effectiveCode = request.params
        ? `import json as _webvsp_json\nPARAMS = _webvsp_json.loads(${JSON.stringify(JSON.stringify(request.params))})\ndel _webvsp_json\n${request.code}`
        : request.code
      try { result = await session.run(effectiveCode, true) }
      catch (error) {
        if (session.isClosed()) { session.close(); session = undefined }
        throw error
      } finally {
        trace = undefined
        for (const p of stagedPaths) {
          try { engine.fs.unlink(p) } catch { /* ignore */ }
        }
      }
      if (!result.ok) throw new Error(`${result.error ?? 'Python failed'}${result.stdout ? `\n${result.stdout}` : ''}`)
      await readback.observe('liveUpdate')
      await engine.call('snapshot', path)
      const bytes = new Uint8Array(engine.fs.readFile(path))
      if (!bytes.byteLength || bytes.byteLength > 32 * 1024 * 1024) throw new Error('Python candidate is empty or exceeds 32 MiB')
      const { geoms } = await createModelQueries(engine.call).geometryTreeWithOrigins()
      const parameter_readback = await readback.finish(geoms)
      let model_summary: unknown = null
      let summary_error: string | undefined
      try {
        // A returned value is independent of the console's per-line quota.
        const summary = await session.run(`import json, vspkit
_summary = json.dumps(vspkit.model_summary(), ensure_ascii=True, allow_nan=False)
_summary if len(_summary) <= 60_000 else 'null'`)
        if (!summary.ok) throw new Error(summary.error)
        model_summary = JSON.parse(summary.value)
        if (model_summary === null) summary_error = 'Native model summary exceeds 60,000 bytes.'
      } catch (error) {
        summary_error = error instanceof Error ? error.message : String(error)
        if (session.isClosed()) { session.close(); session = undefined }
      }
      return { bytes, serializedBaseSha256, snapshotSha256: await sha256Hex(bytes), geometry_count: geoms.length, geometries: geoms,
        solver_launches: engine.solverLaunches, model_summary, summary_error, parameter_readback,
        geometry_types: await engine.call<string[]>('geomTypes'), stdout: result.stdout, value: result.value, profile: result.profile }
    },
  }
}
