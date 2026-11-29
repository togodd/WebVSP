import { runPythonSession, type ConsoleSession } from '../../python/pythonSession'
import { createDesignBuilder } from './designBuilder'
import type { IsolatedEngine } from './engine'
import type { Measurements } from './measurements'
import type { ModelQueries } from './model'
import type { IsolatedPythonResult, WorkerRequest } from './types'

export async function runPythonCandidate(engine: IsolatedEngine, model: ModelQueries, measurements: Measurements,
  request: WorkerRequest & { kind: 'python' }): Promise<IsolatedPythonResult> {
  const session = await runPythonSession({
    call: engine.call, workspace: async () => engine.fs,
    begin: () => () => {}, persist: async () => {},
    createWorker: () => new Worker(new URL('../../python/sandbox.worker.ts', import.meta.url), { type: 'module' }),
    assets: new URL('pyodide/', request.assets).href, sandbox: true,
  }, 'console') as ConsoleSession
  try {
    const result = await session.run(request.script)
    if (!result.ok) throw new Error(`Isolated Python failed; candidate discarded: ${result.error}`)
    const candidate = await createDesignBuilder(model, measurements, engine.fs, request)([])
    return { ...candidate, python: { stdout: result.stdout, value: result.value } }
  } finally { session.close() }
}
