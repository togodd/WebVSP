import { defaultIsolatedConcurrency, IsolatedEnginePool } from './isolated/pool'
import type { DesignInspection,DesignOperation,IsolatedBlankBase,IsolatedDesignInspection,IsolatedDesignPreview,IsolatedDesignResult,IsolatedJob,IsolatedResult,NativeParmSnapshot,NativeVspaeroMeta,Snapshot,WorkerOptions,WorkerRequest } from './isolated/types'
export type * from './isolated/types'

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

export async function snapshotParameters(bytes: Uint8Array) {
  const result = await runIsolatedJob<{ parameters: NativeParmSnapshot }>({ bytes, name: '' }, { kind: 'parm_snapshot' }, {})
  return new Map(Object.entries(result.parameters))
}

export async function snapshotVspaeroMeta(bytes: Uint8Array, options: WorkerOptions = {}) {
  const result = await runIsolatedJob<{ vspaero: NativeVspaeroMeta }>({ bytes, name: '' }, { kind: 'vspaero_meta' }, options)
  return result.vspaero
}

export async function renderIsolatedViews(
  snapshot: Snapshot,
  annotations: import('../viewport/renderEngineeringViews').ViewAnnotations,
  options: WorkerOptions & {
    snapshotRef?: string
    modelLabel?: string
    tile?: number
    frameBounds?: import('../viewport/renderEngineeringViews').RenderFrameBounds
    alphaBg?: boolean
  } = {},
) {
  const preview = await previewIsolatedDesign(snapshot, options)
  options.signal?.throwIfAborted()
  const partNames: string[] = Array.from({ length: preview.meshes.length }, (_, idx) => `Part ${idx + 1}`)
  const partTypes: string[] = Array.from({ length: preview.meshes.length }, () => '')
  const partMeta: import('../viewport/renderAuditSlice').PartRenderMeta[] = Array.from(
    { length: preview.meshes.length },
    (_, idx) => ({ name: `Part ${idx + 1}`, type: '', sets: [] }),
  )
  for (const gm of preview.geometry_meshes ?? []) {
    if (typeof gm.mesh_index === 'number' && gm.mesh_index >= 0 && gm.mesh_index < partNames.length) {
      if (gm.name) partNames[gm.mesh_index] = gm.name
      if (gm.type) partTypes[gm.mesh_index] = gm.type
      partMeta[gm.mesh_index] = {
        geom_id: gm.geom_id,
        name: gm.name || partNames[gm.mesh_index],
        type: gm.type || '',
        parent_id: gm.parent_id,
        sets: gm.sets ?? [],
        is_negative: gm.is_negative,
        has_mixed_polarity: gm.has_mixed_polarity,
      }
    }
  }
  const { renderEngineeringViews } = await import('../viewport/renderEngineeringViews')
  const provenance = {
    snapshot_ref: options.snapshotRef,
    model_label: options.modelLabel || snapshot.name || undefined,
    snapshot_sha256: preview.snapshotSha256,
  }
  const effTile = options.tile ?? annotations.tile ?? (annotations.view_preset === 'section_sheet' ? 768 : 512)
  const rendered = await renderEngineeringViews(
    preview.meshes,
    annotations,
    effTile,
    preview.control_outlines,
    [],
    partNames,
    provenance,
    partTypes,
    {
      partMeta,
      frameBounds: options.frameBounds,
      alphaBg: options.alphaBg,
    },
  )
  const { render_warnings, ...viewResult } = rendered
  return {
    ...viewResult,
    snapshot_sha256: preview.snapshotSha256,
    warnings: [...(preview.warnings ?? []), ...(render_warnings ?? [])],
  }
}

/**
 * Serialize a genuinely empty native vehicle, for forward design that must not
 * inherit the model currently open in the tab.
 */
export function captureBlankDesignBase(options: WorkerOptions = {}) {
  return runIsolatedJob<IsolatedBlankBase>({ bytes: new Uint8Array(0), name: '' }, { kind: 'blank' }, options)
}

function runIsolatedJob<T extends IsolatedResult>(snapshot: Snapshot, job: IsolatedJob, options: WorkerOptions): Promise<T> {
  const timeoutMs = options.timeoutMs ?? 35_000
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
    const solver = job.kind === 'native_analysis' || job.kind === 'python' && job.solver
    const policy = solver ? { lane: 'solver', recycleAfter: 6 } as const : { lane: 'design', recycleAfter: 8 } as const
    void pool.run(request, timeoutMs, signal, options.onProgress, policy).then(result => resolve(result as T), reject)
  })
}

const createWorker = () => new Worker(new URL('./isolated/worker.ts', import.meta.url), {
  type: 'module', name: 'WebVSP isolated engine',
})

export function runIsolatedPython(
  snapshot: Snapshot,
  code: string,
  owner: string,
  options: WorkerOptions & {
    solver?: boolean
    max_solver_launches?: number
    components?: import('./isolated/types').StagedComponentFile[]
  } = {},
) {
  if (typeof code !== 'string' || !code.trim() || code.length > 64_000 || !owner) return Promise.reject(new Error('Invalid isolated Python request'))
  return runIsolatedJob<import('./isolated/types').IsolatedPythonResult>(
    snapshot,
    {
      kind: 'python',
      code,
      owner,
      solver: options.solver ?? true,
      max_solver_launches: options.max_solver_launches,
      ...(options.components?.length ? { components: options.components } : {}),
    },
    { timeoutMs: 120_000, ...options },
  )
}

export function runIsolatedNativeAnalysis(snapshot: Snapshot, analysis: import('./isolated/types').NativeAnalysisOptions, options: WorkerOptions = {}) {
  return runIsolatedJob<import('./isolated/types').IsolatedNativeAnalysis>(snapshot, { kind: 'native_analysis', options: analysis }, { timeoutMs: 180_000, ...options })
}
const createChild = (kind: 'python' | 'program') => kind === 'python'
  ? new Worker(new URL('./isolated/sandbox.worker.ts', import.meta.url), { type: 'module', name: 'WebVSP Python sandbox' })
  : new Worker(new URL(`${import.meta.env.BASE_URL}program.worker.js`, window.location.href), { type: 'module' })
// Controlled coarse-grained concurrency: up to min(4, max(1, floor(cores/2))) isolated workers
// for independent solver/candidate batches, while Python sandboxes stay serialized to cap RAM.
const pool = new IsolatedEnginePool(createWorker, 180_000, createChild, 24, defaultIsolatedConcurrency())
export function isolatedEngineConcurrency() { return pool.concurrency }
export function disposeIsolatedEngines() { pool.dispose() }
