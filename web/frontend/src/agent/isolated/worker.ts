import { createDesignBuilder } from './designBuilder'
import { computeCompMass } from './compMass'
import { createEngine } from './engine'
import { createInspector } from './inspection'
import { createMeasurements } from './measurements'
import { createModelQueries } from './model'
import { runSweep } from './solver'
import { runPythonCandidate } from './python'
import type { IsolatedResult, WorkerRequest, WorkerResponse } from './types'
import { BASE, WORK, sha256 } from './utils'
const worker = self as unknown as {
  onmessage: ((event: MessageEvent<WorkerRequest>) => void) | null
  postMessage(response: WorkerResponse, transfer?: Transferable[]): void
}
let busy = false
let session: ReturnType<typeof createEngine> | undefined
worker.onmessage = ({ data }) => {
  if (busy) {
    worker.postMessage({ error: 'Concurrent jobs on one native engine are forbidden' })
    return
  }
  busy = true
  void run(data).then(
    (result) =>
      { busy = false; worker.postMessage(
        { result },
        'bytes' in result ? [result.bytes.buffer] : 'meshes' in result ? result.meshes : [],
      ) },
    (error: unknown) =>
      { busy = false; worker.postMessage({
        error:
          error instanceof Error
            ? `${error.message}${error.stack ? ` | ${error.stack.split('\n').slice(0, 3).join(' <- ')}` : ''}`
            : String(error),
      }) },
  )
}

async function run(request: WorkerRequest): Promise<IsolatedResult> {
  const engine = await (session ??= createEngine(request))
  const { fs, call } = engine
  try {
    await engine.ready()
    await engine.reset()
    fs.mkdirTree(WORK)
    fs.chdir(WORK)
    if (request.kind === 'blank') {
      const path = '/work/blank.vsp3'
      await call('snapshot', path)
      const bytes = new Uint8Array(fs.readFile(path))
      if (!bytes.byteLength) throw new Error('OpenVSP produced an empty .vsp3 for a new model')
      const { geoms } = await call<{ geoms: unknown[] }>('model')
      const geometry_types = await call<string[]>('geomTypes')
      return {
        bytes,
        snapshotSha256: await sha256(bytes),
        geometry_types,
        geometry_count: geoms.length,
      }
    }
    if (request.bytes.byteLength) fs.writeFile(`${BASE}.vsp3`, request.bytes)
    const opened = request.bytes.byteLength ? await call<{ ok: boolean }>('readFile', `${BASE}.vsp3`) : { ok: request.kind === 'python' }
    if (!opened?.ok) throw new Error('OpenVSP could not open the frozen snapshot')
    const hash = await sha256(request.bytes)
    const model = createModelQueries(call)
    const measurements = createMeasurements(model)
    if (request.kind === 'python') return await runPythonCandidate(engine, model, measurements, request)
    if (request.kind === 'comp_mass') return await computeCompMass(engine, model, hash, request.options)
    if (request.kind === 'design')
      return await createDesignBuilder(model, measurements, fs, request)(request.operations)
    if (request.kind === 'inspect') return await createInspector(model, hash)(request.query)
    if (request.kind === 'preview')
      return {
        snapshotSha256: hash,
        meshes: await measurements.collectMeshes(),
      }
    return await runSweep(engine, model, request, hash)
  } catch (error) {
    engine.dispose()
    session = undefined
    throw error
  }
}
