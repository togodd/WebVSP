import { sha256Hex } from '../../lib/crypto'
import { createDesignBuilder } from './designBuilder'
import { createEngine } from './engine'
import { createInspector } from './inspection'
import { createMeasurements } from './measurements'
import { createModelQueries } from './model'
import type { IsolatedResult, NativeParmSnapshot, NativeVspaeroMeta, WorkerRequest, WorkerResponse } from './types'
import { BASE, WORK } from './utils'
import { createChildBroker, type ChildCommand, type ChildReply } from './childWorkers'
import { createIsolatedPython } from './python'
import { runNativeAnalysis } from './analyses'
import { serializeWorkerError } from './workerErrors'
const worker = self as unknown as {
  onmessage: ((event: MessageEvent<WorkerRequest | ChildReply>) => void) | null
  postMessage(response: WorkerResponse | ChildCommand, transfer?: Transferable[]): void
}
const children = createChildBroker((message, transfer) => worker.postMessage(message, transfer))
let busy = false
let session: ReturnType<typeof createEngine> | undefined
let python: ReturnType<typeof createIsolatedPython> | undefined
worker.onmessage = ({ data }) => {
  if ('channel' in data && data.channel === 'child') { children.receive(data); return }
  if (!('kind' in data)) return
  if (busy) {
    worker.postMessage({ error: 'Concurrent jobs on one native engine are forbidden' })
    return
  }
  busy = true
  void run(data).then(
    (result) =>
      {
        busy = false
        const transfers = new Set<ArrayBuffer>()
        if ('bytes' in result) transfers.add(result.bytes.buffer)
        if ('meshes' in result) for (const mesh of result.meshes ?? []) transfers.add(mesh)
        if ('products' in result) for (const product of result.products ?? []) transfers.add(product.bytes.buffer)
        worker.postMessage({ result }, [...transfers])
      },
    (error: unknown) =>
      { busy = false; worker.postMessage(serializeWorkerError(error)) },
  )
}

async function run(request: WorkerRequest): Promise<IsolatedResult> {
  worker.postMessage({ progress: { stage: 'loading' } })
  const engine = await (session ??= createEngine(request, kind => children.create(kind)))
  let lastProgress = 0
  engine.setProgress(progress => {
    const now = performance.now()
    if (progress.stage === 'solver_output' && now-lastProgress < 1000) return
    lastProgress = now
    worker.postMessage({ progress })
  })
  const { fs, call } = engine
  let resetComplete = false
  try {
    await engine.ready()
    await engine.reset(request.kind === 'python', request.kind === 'python' ? request.max_solver_launches ?? 0 : 40)
    resetComplete = true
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
        snapshotSha256: await sha256Hex(bytes),
        geometry_types,
        geometry_count: geoms.length,
      }
    }
    fs.writeFile(`${BASE}.vsp3`, request.bytes)
    const opened = await call<{ ok: boolean }>('readFile', `${BASE}.vsp3`)
    if (!opened?.ok) throw new Error('OpenVSP could not open the frozen snapshot')
    worker.postMessage({ progress: { stage: 'model', detail: request.kind } })
    const hash = await sha256Hex(request.bytes)
    if (request.kind === 'parm_snapshot') return { parameters: await call<NativeParmSnapshot>('agentParmSnapshot') }
    if (request.kind === 'vspaero_meta') return { vspaero: await call<NativeVspaeroMeta>('agentVspaeroMeta') }
    const model = createModelQueries(call)
    const measurements = createMeasurements(model)
    if (request.kind === 'native_analysis') return await runNativeAnalysis(engine, hash, request.options)
    if (request.kind === 'python') {
      python ??= createIsolatedPython(engine, kind => children.create(kind))
      return await python.run(request)
    }
    if (request.kind === 'design')
      return await createDesignBuilder(model, measurements, fs, request)(request.operations)
    if (request.kind === 'inspect') return await createInspector(model, hash)(request.query)
    if (request.kind === 'preview') {
      const preview = await measurements.collectGeometryMeshes()
      let control_outlines: import('./types').IsolatedDesignPreview['control_outlines'] = []
      const warnings: string[] = []
      try {
        control_outlines = await call('nativeControlOutlines')
      } catch (error) {
        warnings.push(`Control outlines were omitted: ${error instanceof Error ? error.message : String(error)}`)
      }
      return {
        snapshotSha256: hash,
        meshes: preview.meshes,
        geometry_meshes: preview.geometry_meshes,
        control_outlines,
        warnings,
      }
    }
    throw new Error("Unknown isolated job")
  } catch (error) {
    if (request.kind === 'python' && resetComplete && error instanceof Error) {
      Object.assign(error, { solver_launches: engine.solverLaunches })
    }
    // A rejected request (user Python exception, refused write) does not itself
    // make the native session dirty; the next request still begins with
    // engine.reset(). Only an engine-level failure destroys the warm session.
    const fatal = !engine.healthy
    if (error instanceof Error) Object.assign(error, { retire: fatal })
    if (fatal) {
      engine.dispose()
      python?.close()
      python = undefined
      session = undefined
    }
    throw error
  }
}
