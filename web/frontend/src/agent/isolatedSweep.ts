import { IsolatedEnginePool } from './isolated/pool'
import type { CompMassOptions,IsolatedCompMass,DesignInspection,DesignOperation,IsolatedBlankBase,IsolatedDesignInspection,IsolatedDesignPreview,IsolatedDesignResult,IsolatedJob,IsolatedResult,IsolatedSweepConditions,IsolatedSweepResult,Snapshot,SweepSettings,WorkerOptions,WorkerRequest } from './isolated/types'
export type * from './isolated/types'

/** Run a steady alpha sweep in a disposable worker with its own engine, filesystem and ResultsMgr. */
export function runIsolatedSweep(
  snapshot: Snapshot, conditions: IsolatedSweepConditions, options: WorkerOptions & { settings?: SweepSettings } = {},
): Promise<IsolatedSweepResult> {
  const { alpha_start_deg: start, alpha_end_deg: end, alpha_points: points } = conditions
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < -180 || end > 180 ||
      !Number.isInteger(points) || points < 1 || points > 41 || (points === 1 ? start !== end : start >= end)) {
    return Promise.reject(new Error('Invalid alpha sweep grid'))
  }
  return runIsolatedJob<IsolatedSweepResult>(snapshot, { kind: 'sweep', conditions: { ...conditions }, settings: options.settings, products: options.products }, options)
}

export function runIsolatedStability(snapshot: Snapshot, conditions: IsolatedSweepConditions, options: WorkerOptions & { settings?: SweepSettings } = {}) {
  const { alpha_start_deg: start, alpha_end_deg: end, alpha_points: points } = conditions
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < -180 || end > 180 || !Number.isInteger(points) || points < 1 || points > 41 || (points === 1 ? start !== end : start >= end)) return Promise.reject(new Error('Invalid stability alpha grid'))
  return runIsolatedJob<import('./isolated/types').IsolatedStabilityResult>(snapshot, { kind: 'sweep', conditions, settings: options.settings, stability: true }, { timeoutMs: 240_000, ...options })
}

/** Build and serialize a candidate without accessing the live engine or running a solver. */
export function buildIsolatedDesign(snapshot: Snapshot, operations: DesignOperation[], options: WorkerOptions = {}) {
  return runIsolatedJob<IsolatedDesignResult>(snapshot, { kind: 'design', operations, display: options.display }, options)
}

export function inspectIsolatedDesign(snapshot: Snapshot, query: DesignInspection | null | undefined, options: WorkerOptions = {}) {
  // An omitted query means "list the geometries"; never forward null into the worker.
  query ??= { offset: 0, limit: 20 }
  return runIsolatedJob<IsolatedDesignInspection>(snapshot, { kind: 'inspect', query: query as DesignInspection }, options)
}

export function previewIsolatedDesign(snapshot: Snapshot, options: WorkerOptions = {}) {
  return runIsolatedJob<IsolatedDesignPreview>(snapshot, { kind: 'preview' }, options)
}

export async function renderIsolatedViews(snapshot: Snapshot, annotations: import('../viewport/renderEngineeringViews').ViewAnnotations, options: WorkerOptions = {}) {
  const preview = await previewIsolatedDesign(snapshot, options)
  options.signal?.throwIfAborted()
  const { renderEngineeringViews } = await import('../viewport/renderEngineeringViews')
  return { ...await renderEngineeringViews(preview.meshes, annotations, 512, preview.control_outlines),
    snapshot_sha256: preview.snapshotSha256, warnings: preview.warnings }
}

/**
 * Serialize a genuinely empty native vehicle, for forward design that must not
 * inherit the model currently open in the tab.
 */
export function captureBlankDesignBase(options: WorkerOptions = {}) {
  return runIsolatedJob<IsolatedBlankBase>({ bytes: new Uint8Array(0), name: '' }, { kind: 'blank' }, options)
}

export function inspectCompMass(snapshot: Snapshot, options: CompMassOptions, workerOptions: WorkerOptions = {}) {
  if (!['m', 'ft', 'native'].includes(options.length_unit) ||
      (options.reference_area !== undefined && (!Number.isFinite(options.reference_area) || options.reference_area <= 0)) ||
      (options.slices !== undefined && (!Number.isInteger(options.slices) || options.slices < 10 || options.slices > 200))) {
    return Promise.reject(new Error('Invalid CompGeom/MassProps options'))
  }
  return runIsolatedJob<IsolatedCompMass>(snapshot, { kind: 'comp_mass', options }, { timeoutMs: 120_000, ...workerOptions })
}

function runIsolatedJob<T extends IsolatedResult>(snapshot: Snapshot, job: IsolatedJob, options: WorkerOptions): Promise<T> {
  const timeoutMs = options.timeoutMs ?? (job.kind === 'sweep' ? 180_000 : 35_000)
  const { signal } = options
  return new Promise((resolve, reject) => {
    signal?.throwIfAborted()
    if (!globalThis.crossOriginIsolated) throw new Error('VSPAERO requires a cross-origin isolated browser')
    if (job.kind !== 'blank' && !snapshot.bytes.byteLength) throw new Error('An isolated job requires a nonempty .vsp3 snapshot')
    if (job.kind === 'inspect') {
      // Absent paging means "first page", not an error: a caller asking for a batch by
      // geometry id should not have to repeat the defaults.
      job.query.offset = job.query.offset ?? 0
      job.query.limit = job.query.limit ?? 20
    }
    if (job.kind === 'inspect' && (!Number.isSafeInteger(job.query.offset) || job.query.offset < 0 ||
        !Number.isSafeInteger(job.query.limit) || job.query.limit < 1 || job.query.limit > 50 ||
        (job.query.parameter_query !== undefined && (typeof job.query.parameter_query !== 'string' || job.query.parameter_query.length > 160)) ||
        (job.query.parameter_names !== undefined && (!Array.isArray(job.query.parameter_names) || job.query.parameter_names.length < 1 ||
          job.query.parameter_names.length > 32 || job.query.parameter_names.some(name => typeof name !== 'string' || !name.trim() || name.length > 160))))) {
      throw new Error('Invalid isolated inspection page or parameter filter')
    }
    if (!Number.isFinite(timeoutMs) || timeoutMs <= 0 || timeoutMs > 2_147_483_647) {
      throw new Error('Invalid VSPAERO timeout')
    }

    const assets = new URL(import.meta.env.BASE_URL, window.location.href).href
    const bytes = new Uint8Array(snapshot.bytes)
    const request: WorkerRequest = { ...job, bytes, name: snapshot.name, assets }
    const solver = ['sweep', 'comp_mass', 'native_analysis'].includes(job.kind) || job.kind === 'python' && job.solver
    const pool = solver ? solverPool : designPool
    // Keep one warm native heap, not two: Emscripten linear memory never shrinks.
    ;(solver ? designPool : solverPool).retireIfIdle()
    void pool.run(request, timeoutMs, signal, options.onProgress).then(result => resolve(result as T), reject)
  })
}

const createWorker = () => new Worker(new URL('./isolated/worker.ts', import.meta.url), {
  type: 'module', name: 'WebVSP isolated engine',
})

export function runIsolatedPython(snapshot: Snapshot, code: string, owner: string, options: WorkerOptions & { solver?: boolean; max_solver_launches?: number } = {}) {
  if (typeof code !== 'string' || !code.trim() || code.length > 64_000 || !owner) return Promise.reject(new Error('Invalid isolated Python request'))
  return runIsolatedJob<import('./isolated/types').IsolatedPythonResult>(snapshot, { kind: 'python', code, owner, solver: options.solver ?? true, max_solver_launches: options.max_solver_launches }, { timeoutMs: 120_000, ...options })
}

export function runIsolatedNativeAnalysis(snapshot: Snapshot, analysis: import('./isolated/types').NativeAnalysisOptions, options: WorkerOptions = {}) {
  return runIsolatedJob<import('./isolated/types').IsolatedNativeAnalysis>(snapshot, { kind: 'native_analysis', options: analysis }, { timeoutMs: 180_000, ...options })
}
const createChild = (kind: 'python' | 'program') => kind === 'python'
  ? new Worker(new URL('./isolated/sandbox.worker.ts', import.meta.url), { type: 'module', name: 'WebVSP Python sandbox' })
  : new Worker(new URL(`${import.meta.env.BASE_URL}program.worker.js`, window.location.href), { type: 'module' })
const designPool = new IsolatedEnginePool(createWorker, 15_000, createChild, 8)
// Emscripten keeps native heap high-water marks. Retire solver engines earlier so
// long benchmark/eVTOL turns do not accumulate several hundred MiB per browser tab.
const solverPool = new IsolatedEnginePool(createWorker, 15_000, createChild, 6)
export function disposeIsolatedEngines() { designPool.dispose(); solverPool.dispose() }
