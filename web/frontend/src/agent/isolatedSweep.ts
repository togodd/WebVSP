export interface IsolatedSweepConditions {
  alpha_start_deg: number
  alpha_end_deg: number
  alpha_points: number
}

export type SweepSettings = Partial<Record<'MachStart' | 'BetaStart' | 'ReCref' | 'Vinf' | 'Rho' |
  'Sref' | 'bref' | 'cref' | 'Xcg' | 'Ycg' | 'Zcg' | 'WakeNumIter', number>>

export interface IsolatedSweepResult {
  snapshotSha256: string
  modelName: string
  solver: { exitCode: 0; args: string[]; setup: string; version: string; meshSha256: string }
  /** Solver reference dimensions and moment center in OpenVSP model units. */
  reference: { sref: number; bref: number; cref: number; xcg: number; ycg: number; zcg: number }
  cases: {
    alpha_deg: number
    beta_deg: number
    mach: number
    reynolds: number
    cl: number
    cd: number
    /** Native CMytot about the reference center, positive nose-up and normalized by q*Sref*Cref. */
    cmy: number
    ld: number
    log10_l2_residual: number
    log10_max_residual: number
    /** Present when this case diverged: the coefficients are not usable. */
    invalid?: string
    wake_iteration: number
    history_id: string
  }[]
  rootId: string
  geometryInputs: Record<string, number | string>
  sweepInputs: Record<string, number | string>
}

export type DesignTarget = { geometry_id: string } | { ref: string } | { name: string }
export type DesignStation = { surface_index: number; section_index: number }
export type DesignOperation =
  | { kind: 'add_geometry'; ref: string; type: string; name?: string; parent?: DesignTarget }
  | { kind: 'set_parameter'; target: DesignTarget; section?: DesignStation;
      parameter: { parameter_ref: string } | { name: string; group?: string }
      value: number
      /** Resolved by the page against the current value; exactly one of these is given. */
      delta?: number; delta_percent?: number }
  | { kind: 'set_airfoil'; target: DesignTarget; section: DesignStation; naca4: string }
  | { kind: 'add_section'; target: DesignTarget; section?: { surface_index: number }; shape?: number; index?: number }
  | { kind: 'rename_geometry'; target: DesignTarget; name: string }
  | { kind: 'reparent_geometry'; target: DesignTarget; parent: DesignTarget | null }
  | { kind: 'delete_geometry'; target: DesignTarget }
  | { kind: 'vspaero_auto_group' }
  | { kind: 'vspaero_group_name'; index: number; name: string }
  | { kind: 'vspaero_add_all'; index: number }
  | { kind: 'vspaero_ref_wing'; target: DesignTarget }
  | { kind: 'delete_section'; target: DesignTarget; section: DesignStation }
  | { kind: 'set_section_shape'; target: DesignTarget; section: DesignStation; shape: number }

export interface DesignReadback {
  kind: DesignOperation['kind']
  /** Absent for operations that touch no geometry (VSPAERO grouping). */
  geometry_id?: string
  ref?: string
  type?: string
  name?: string
  section_id?: string
  /** Exact station used, including conservative inference for a single-panel WING. */
  resolved_section?: DesignStation
  section_resolution?: 'explicit' | 'group_suffix' | 'single_wing_panel' | 'ghost_panel_redirect' | 'ghost_panel_redirect'
  naca4?: string
  parameters?: { parameter_ref: string; name: string; previous: number; actual: number;
    requested?: number; recomputed?: boolean }[]
}

export interface IsolatedDesignResult {
  bytes: Uint8Array<ArrayBuffer>
  snapshotSha256: string
  readback: DesignReadback[]
  geometryCount: number
  /** Parameters whose requested value already matched: a retry cannot change anything. */
  already_at_value?: string[]
  /** Engineering sanity notes: shapes that are probably not what was intended. */
  warnings?: string[]
  /** Wing planform measured from the native tessellation, not from the parameter names. */
  planform?: Array<{ id: string; name: string; span: number; rootChord: number; tipChord: number
    leSweep: number; teSweep: number; shape: string }>
  /** Values a later operation or driver rewrote after they were set. */
  changed_after_write?: { name: string; requested: number; effective: number | null }[]
  changed_after_write_airfoil?: { geometry_id: string; section_index: number; effective_shape: number }[]
  /** Native tessellation, when the caller asked to display the candidate. */
  meshes?: ArrayBuffer[]
}

export interface DesignInspection {
  geometry_id?: string
  section?: DesignStation
  parameter_query?: string
  parameter_names?: string[]
  /** Read several parts in one call; the answer is `parts`. */
  geometry_ids?: string[]
  include?: string[]
  include_analysis_settings?: boolean
  offset: number
  limit: number
}

type DesignGeometry = { id: string; type: string; name: string; parent: string | null
  /** Model-space origin, so a caller can check where a part actually sits. */
  origin?: [number, number, number] }
type DesignParameter = { id: string; name: string; groupName: string; group: string; container: string; active: boolean;
  lower: number | null; upper: number | null; value: number | null; type: number }
type DesignSurface = { id: string; xsecs: string[] }
export interface IsolatedDesignInspection {
  snapshot_sha256: string
  /** Batch read: several parts in one call, each with its drivers and bounding box. */
  parts?: Array<{ geometry: DesignGeometry; surfaces: DesignSurface[]
    drivers?: DesignParameter[]; bbox?: { min: number[]; max: number[] }; bbox_missing?: boolean }>
  geometries?: DesignGeometry[]
  surfaces?: DesignSurface[]
  geometry?: DesignGeometry
  section_id?: string
  parameters?: DesignParameter[]
  analysis_settings?: DesignParameter[]
  fleet?: Array<{ id: string; name: string; type: string; origin?: number[]; totals?: Record<string, number> }>
  total: number
  next_offset: number | null
}

export interface IsolatedDesignPreview {
  snapshotSha256: string
  meshes: ArrayBuffer[]
}

export interface IsolatedBlankBase {
  bytes: Uint8Array<ArrayBuffer>
  snapshotSha256: string
  geometry_count: number
  geometry_types: string[]
}

type IsolatedResult = IsolatedSweepResult | IsolatedDesignResult | IsolatedDesignInspection | IsolatedDesignPreview | IsolatedBlankBase
type IsolatedJob = { kind: 'sweep'; conditions: IsolatedSweepConditions; settings?: SweepSettings } |
  { kind: 'design'; operations: DesignOperation[]; display?: boolean } | { kind: 'inspect'; query: DesignInspection } | { kind: 'preview' } |
  { kind: 'blank' }
type WorkerRequest = { bytes: Uint8Array<ArrayBuffer>; name: string; assets: string } & IsolatedJob
type WorkerResponse = { result: IsolatedResult } | { error: string }
type WorkerOptions = { signal?: AbortSignal; timeoutMs?: number; display?: boolean }
type Snapshot = { bytes: Uint8Array; name: string }

/** Run a steady alpha sweep in a disposable worker with its own engine, filesystem and ResultsMgr. */
export function runIsolatedSweep(
  snapshot: Snapshot, conditions: IsolatedSweepConditions, options: WorkerOptions & { settings?: SweepSettings } = {},
): Promise<IsolatedSweepResult> {
  const { alpha_start_deg: start, alpha_end_deg: end, alpha_points: points } = conditions
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < -180 || end > 180 ||
      !Number.isInteger(points) || points < 1 || points > 41 || (points === 1 ? start !== end : start >= end)) {
    return Promise.reject(new Error('Invalid alpha sweep grid'))
  }
  return runIsolatedJob<IsolatedSweepResult>(snapshot, { kind: 'sweep', conditions: { ...conditions }, settings: options.settings }, options)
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

/**
 * Serialize a genuinely empty native vehicle, for forward design that must not
 * inherit the model currently open in the tab.
 */
export function captureBlankDesignBase(options: WorkerOptions = {}) {
  return runIsolatedJob<IsolatedBlankBase>({ bytes: new Uint8Array(0), name: '' }, { kind: 'blank' }, options)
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
          job.query.parameter_names.length > 32 || job.query.parameter_names.some(name => typeof name !== 'string' || !name.trim() || name.length > 160))) ||
        (job.query.parameter_query !== undefined && job.query.parameter_names !== undefined))) {
      throw new Error('Invalid isolated inspection page or parameter filter')
    }
    if (!Number.isFinite(timeoutMs) || timeoutMs <= 0 || timeoutMs > 2_147_483_647) {
      throw new Error('Invalid VSPAERO timeout')
    }

    const assets = new URL(import.meta.env.BASE_URL, window.location.href).href
    // Scope permits one source file. The worker entry is self-contained and its
    // native dynamic import runs in the worker realm, outside Vite's dev helper.
    const bootstrap = `(${isolatedWorker.toString()})(url => import(url))`
    const source = URL.createObjectURL(new Blob([bootstrap], { type: 'text/javascript' }))
    let worker: Worker
    try {
      worker = new Worker(source, { type: 'module', name: 'WebVSP isolated sweep' })
    } catch (error) {
      URL.revokeObjectURL(source)
      throw error
    }
    const finish = () => {
      clearTimeout(timer)
      signal?.removeEventListener('abort', abort)
      worker.terminate()
      URL.revokeObjectURL(source)
    }
    const abort = () => {
      finish()
      reject(signal?.reason ?? new DOMException('VSPAERO cancelled', 'AbortError'))
    }
    const timer = setTimeout(() => {
      finish()
      reject(new Error('Isolated VSPAERO run timed out'))
    }, timeoutMs)
    signal?.addEventListener('abort', abort, { once: true })
    worker.onmessage = ({ data }: MessageEvent<WorkerResponse>) => {
      finish()
      if ('error' in data) reject(new Error(data.error))
      else resolve(data.result as T)
    }
    worker.onerror = (event) => {
      finish()
      reject(new Error(event.message || 'Isolated VSPAERO worker failed'))
    }
    worker.onmessageerror = () => {
      finish()
      reject(new Error('Could not read isolated VSPAERO results'))
    }
    try {
      const bytes = new Uint8Array(snapshot.bytes)
      const request: WorkerRequest = { ...job, bytes, name: snapshot.name, assets }
      worker.postMessage(request, [bytes.buffer])
    } catch (error) {
      finish()
      reject(error)
    }
  })
}

// Serialized into the dedicated worker. Keep all runtime dependencies inside this function.
function isolatedWorker(importModule: (url: string) => Promise<unknown>) {
  interface FileCopy { path: string; data: Uint8Array<ArrayBuffer> }
  interface ProcessRequest { t: 'spawn' | 'kill'; id: number; cmd?: string; args?: string[]; cwd?: string }
  interface EngineMessage { t?: string; type?: string; id?: number; ok?: boolean; bin?: boolean; error?: string;
    outcome?: string; actual?: unknown; value?: unknown }
  interface VspModule {
    call(id: number, op: string, a: string, b: string, value: number): void
    take(): string
    takeBinary(id: number): Uint8Array<ArrayBuffer> | null
    processOutput(id: number, text: string): void
    processExit(id: number, code: number): void
    FS: {
      mkdirTree(path: string): void
      chdir(path: string): void
      readdir(path: string): string[]
      stat(path: string): { mode: number }
      isFile(mode: number): boolean
      readFile(path: string): Uint8Array
      readFile(path: string, options: { encoding: 'utf8' }): string
      writeFile(path: string, data: Uint8Array): void
    }
  }
  const worker = self as unknown as {
    onmessage: ((event: MessageEvent<WorkerRequest>) => void) | null
    postMessage(response: WorkerResponse, transfer?: Transferable[]): void
  }
  const WORK = '/work'
  const BASE = '/work/case'
  const MESH = 'VSPAEROComputeGeometry'
  const SWEEP = 'VSPAEROSweep'
  const INT = 1, DOUBLE = 2, STRING = 3
  const encoder = new TextEncoder()
  const packet = (...values: (string | number)[]) => `${values.length};${values.map((value) => {
    const text = String(value)
    return `${encoder.encode(text).length}:${text}`
  }).join('')}`
  const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
  const driverPattern = /^(?:Total)?(?:Span|ProjectedSpan|Area|AR|Chord|Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Twist|Twist_Location|Root_Chord|Tip_Chord|Avg_Chord|X_Rel_Location|X_Rel_Rotation|Y_Rel_Location|Y_Rel_Rotation|Z_Rel_Location|Z_Rel_Rotation|Length|Width|Height|XLocPercent|Ellipse_Width|Ellipse_Height|Camber|CamberLoc|ThickChord|CamberInputFlag|Diameter|Radius)$/i

  const near = (a: number, b: number, tolerance: number) => Math.abs(a - b) <= tolerance
  async function sha256(bytes: Uint8Array<ArrayBuffer>) {
    const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
    return Array.from(digest, (value) => value.toString(16).padStart(2, '0')).join('')
  }

  worker.onmessage = ({ data }) => {
    worker.onmessage = null
    void run(data).then(
      (result) => worker.postMessage({ result }, 'bytes' in result ? [result.bytes.buffer] : 'meshes' in result ? result.meshes : []),
      (error: unknown) => worker.postMessage({ error: error instanceof Error
        ? `${error.message}${error.stack ? ` | ${error.stack.split('\n').slice(0, 3).join(' <- ')}` : ''}`
        : String(error) }),
    )
  }

  async function run(request: WorkerRequest): Promise<IsolatedResult> {
    const { bytes, name, assets } = request
    const snapshotSha256 = await sha256(bytes)
    const wasmUrl = new URL('wasm/vsp.js', assets).href
    const { default: createVspModule } = await importModule(wasmUrl) as {
      default: (options: { print: () => void; printErr: () => void; onAbort: (reason: unknown) => void }) => Promise<VspModule>
    }
    let failure: Error | undefined
    const vsp = await createVspModule({ print: () => {}, printErr: () => {}, onAbort: (reason) => {
      failure = new Error(`OpenVSP aborted: ${String(reason)}`)
    } })
    const fs = vsp.FS
    let active: Worker | undefined
    let ready = false, nextId = 1
    let launch: { args: string[]; setup: string; code?: number } | undefined
    let version = ''
    let logTail = ''
    const pending = new Map<number, { resolve(value: unknown): void; reject(error: Error): void; op: string }>()
    let wakeReady: (() => void) | undefined
    let rejectReady: ((error: Error) => void) | undefined

    function fail(error: unknown) {
      failure = error instanceof Error ? error : new Error(String(error))
      rejectReady?.(failure)
      for (const request of pending.values()) request.reject(failure)
      pending.clear()
    }

    function spawn(request: ProcessRequest) {
      const { id, args, cwd } = request
      // A steady sweep with Cp slicing disabled launches exactly one child with
      // the native -omp and model arguments. Check before transferring any files.
      if (launch || request.t !== 'spawn' || !/^vspaero(?:\.exe)?$/i.test(request.cmd?.split('/').pop() ?? '') ||
          cwd !== WORK || args?.length !== 3 || args[0] !== '-omp' || args[1] !== '1' || args[2] !== BASE) {
        vsp.processExit(id, 127)
        throw new Error('Unexpected external process during isolated VSPAERO sweep')
      }
      const process = { args, setup: fs.readFile(`${BASE}.vspaero`, { encoding: 'utf8' }), code: undefined as number | undefined }
      launch = process
      const program = new Worker(new URL('program.worker.js', assets), { type: 'module' })
      active = program
      const files: FileCopy[] = []
      for (const filename of fs.readdir(WORK)) {
        if (filename === '.' || filename === '..') continue
        const path = `${WORK}/${filename}`
        if (path === `${BASE}.vsp3` || !fs.isFile(fs.stat(path).mode)) continue
        files.push({ path, data: new Uint8Array(fs.readFile(path)) })
      }
      const exit = (code: number) => {
        process.code = code
        program.terminate()
        active = undefined
        vsp.processExit(id, code)
        if (code !== 0) fail(new Error(`VSPAERO exited ${code}${logTail.trim() ? `: ${logTail.trim()}` : ''}`))
      }
      program.onerror = (event) => fail(new Error(event.message || 'VSPAERO program worker failed'))
      program.onmessageerror = () => fail(new Error('Could not read VSPAERO program output'))
      program.onmessage = ({ data }: MessageEvent<{ type: 'out'; text: string } | { type: 'exit'; code: number; files: FileCopy[] }>) => {
        try {
          if (data.type === 'out') {
            version ||= /VSPAERO v\.([^\s]+)/.exec(data.text)?.[1] ?? ''
            logTail = (logTail + data.text).slice(-2000)
            vsp.processOutput(id, data.text)
          } else if (data.type === 'exit') {
            if (data.code === 0) {
              const required = new Set([`${BASE}.history`, `${BASE}.polar`])
              // Native result readers only need these files for steady analysis. The
              // program worker also returns large viewer products which we discard.
              for (const output of data.files) {
                if (!output.data.byteLength) continue
                if (required.delete(output.path) || output.path === `${BASE}.lod`) fs.writeFile(output.path, output.data)
              }
              if (required.size) throw new Error('VSPAERO did not produce nonempty history and polar files')
            }
            exit(data.code)
          }
        } catch (error) {
          fail(error)
        }
      }
      program.postMessage({ cmd: 'vspaero', args, cwd: WORK, dirs: [WORK], files }, files.map((file) => file.data.buffer))
    }

    function drain() {
      try {
        if (failure) throw failure
        const batch = JSON.parse(vsp.take()) as { out: EngineMessage[]; proc: ProcessRequest[] }
        for (const request of batch.proc) spawn(request)
        for (const message of batch.out) {
          if (message.type === 'engine_ready') {
            ready = true
            wakeReady?.()
          }
          if (message.t !== 'result' || message.id === undefined) continue
          const request = pending.get(message.id)
          if (!request) continue
          pending.delete(message.id)
          if (message.ok && message.bin) {
            try {
              const bytes = vsp.takeBinary(message.id)
              if (!bytes || bytes.byteLength < 8) throw new Error('OpenVSP did not return a native mesh')
              request.resolve(bytes)
            } catch (error) { request.reject(error instanceof Error ? error : new Error(String(error))) }
          } else if (message.ok) request.resolve(message.value)
          else {
            // A guarded native write reports why it refused. `different` carries the
            // effective value, which the caller can treat as VSP recomputing a derived
            // parameter instead of a failed build.
            const error = new Error(`${request.op}: ${message.error ?? 'OpenVSP request failed'}`) as Error & {
              outcome?: string; actual?: unknown }
            error.outcome = typeof message.outcome === 'string' ? message.outcome : undefined
            error.actual = message.actual
            request.reject(error)
          }
        }
      } catch (error) {
        fail(error)
      }
    }
    const timer = setInterval(drain, 8)

    function call<T>(op: string, a = '', b = '', value = 0) {
      return new Promise<T>((resolve, reject) => {
        if (failure) return reject(failure)
        const id = nextId++
        pending.set(id, { resolve: (result) => resolve(result as T), reject, op })
        vsp.call(id, op, a, b, value)
      })
    }

    const analysisType = { [INT]: 'Int', [DOUBLE]: 'Double', [STRING]: 'String' } as const
    async function bindInputs(analysis: string, changes: (inputs: Record<string, number | string>) => Record<string, number | string>) {
      await call('liveAnalysisDefaults', analysis)
      const names = await call<string[]>('liveAnalysisInputNames', analysis)
      const bindings = await Promise.all(names.map(async (input) => {
        const type = await call<number>('liveAnalysisInputType', analysis, input)
        const suffix = analysisType[type as keyof typeof analysisType]
        if (!suffix) throw new Error(`Unsupported native input type for ${analysis}.${input}`)
        const values = await call<unknown[]>(`liveAnalysisGet${suffix}`, analysis, input)
        if (values.length !== 1 || (type === STRING ? typeof values[0] !== 'string' : !finite(values[0]))) {
          throw new Error(`Invalid native value for ${analysis}.${input}`)
        }
        return { input, suffix, value: values[0] as number | string }
      }))
      const inputs = Object.fromEntries(bindings.map(({ input, value }) => [input, value]))
      const overrides = changes(inputs)
      for (const [input, value] of Object.entries(overrides)) {
        const binding = bindings.find((item) => item.input === input)
        if (!binding) throw new Error(`Missing native input ${analysis}.${input}`)
        await call(`liveAnalysisSet${binding.suffix}`, analysis, packet(input, value))
        const [actual] = await call<(number | string)[]>(`liveAnalysisGet${binding.suffix}`, analysis, input)
        if (actual !== value) throw new Error(`OpenVSP did not bind ${analysis}.${input}`)
        inputs[input] = actual
      }
      return inputs
    }

    async function fields(id: string, names: readonly string[]) {
      const entries = await Promise.all(names.map(async (field) => {
        const { value } = await call<{ value: unknown[] }>('liveResultValues', id, field).catch(error => {
          throw new Error(`VSPAERO field ${field}: ${error instanceof Error ? error.message : String(error)}`)
        })
        if (!Array.isArray(value) || !value.length || !value.every(finite)) {
          throw new Error(`Invalid VSPAERO result field ${field}`)
        }
        return [field, value] as const
      }))
      return Object.fromEntries(entries)
    }

    type Model = { geoms: DesignGeometry[] }
    const getParm = (parm: string) => call<DesignParameter>('liveParmInfo', parm)
    async function geometryTree(): Promise<Model> {
      const { geoms } = await call<Model>('model')
      return { geoms: geoms.map(({ id, type, name, parent }) => ({ id, type, name, parent })) }
    }

    /** The tree plus each part's model-space origin: placement is a design decision. */
    async function geometryTreeWithOrigins(): Promise<Model> {
      const { geoms } = await geometryTree()
      const origins = await Promise.all(geoms.slice(0, 64).map(async geom => {
        try {
          const value = await call<[number, number, number]>('origin', geom.id)
          return Array.isArray(value) && value.length === 3 && value.every(finite)
            ? value as [number, number, number] : undefined
        } catch { return undefined }
      }))
      return { geoms: geoms.map((geom, index) => ({ ...geom, origin: origins[index] })) }
    }
    const getSurfaces = (id: string) => call<DesignSurface[]>('geomXSecs', id)
    const parameterIds = (owner: string, section?: string) => call<string[]>(section ? 'xsecParmIDs' : 'geomParmIDs', section ?? owner)
    const sweepConfigKeys = ['MachStart', 'BetaStart', 'ReCref', 'Vinf', 'Rho', 'Sref', 'bref', 'cref', 'Xcg', 'Ycg', 'Zcg', 'WakeNumIter']
    async function sweepSettingContainer() {
      const ids = await call<string[]>('liveApi', 'FindContainersWithName', `Vs\x1f${packet('VSPAEROSettings')}`)
      if (ids.length !== 1) throw new Error('OpenVSP could not identify the captured VSPAERO settings')
      return ids[0]
    }
    async function settingParm(container: string, key: string) {
      const id = await call<string>('liveParmFind', container, `VSPAERO\x1f${key}`)
      if (!id) throw new Error(`OpenVSP does not expose native VSPAERO parameter ${key}`)
      return getParm(id)
    }

    async function inspect(query: DesignInspection): Promise<IsolatedDesignInspection> {
      const { geoms } = await geometryTreeWithOrigins()
      const page = <T,>(items: T[]) => items.slice(query.offset, query.offset + query.limit)
      const next = (total: number) => query.offset + query.limit < total ? query.offset + query.limit : null
      let analysis_settings: DesignParameter[] | undefined
      if (query.include_analysis_settings) {
        const container = await sweepSettingContainer()
        analysis_settings = await Promise.all(sweepConfigKeys.map(key => settingParm(container, key)))
      }
      if (query.geometry_ids?.length) {
        // One call for the whole aircraft: a caller checking every part should not pay a
        // round trip per part.
        const parts = []
        for (const id of query.geometry_ids.slice(0, 12)) {
          const geom = geoms.find(item => item.id === id)
          if (!geom) continue
          let drivers: DesignParameter[] | undefined
          try {
            const rows = await Promise.all((await parameterIds(geom.id)).map(getParm))
            const usable = rows.filter(p => p.active && p.value !== null && driverPattern.test(p.name))
            if (usable.length) drivers = usable.slice(0, 10)
          } catch { /* no catalogue for this part */ }
          const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
          let bbox: { min: number[]; max: number[] } | undefined
          let bboxMissing = false
          try {
            const [min, max] = await Promise.all([
              call<[number, number, number]>('liveGeomBBoxMin', geom.id, '1', 0),
              call<[number, number, number]>('liveGeomBBoxMax', geom.id, '1', 0),
            ])
            if (Array.isArray(min) && Array.isArray(max)) bbox = { min, max }
            else bboxMissing = true
          } catch { bboxMissing = true }
          if (bboxMissing) {
            // Never let a missing box look like "checked and fine": say the check did not run.
            parts.push({ geometry: geom, surfaces, drivers, bbox_missing: true })
            continue
          }
          parts.push({ geometry: geom, surfaces, drivers, bbox })
        }
        return { snapshot_sha256: snapshotSha256, parts, total: parts.length, next_offset: null }
      }
      if (!query.geometry_id) {
        // Listing the tree is the moment to answer "what can I set here?": probe each part
        // once and return its strongest drivers, so callers stop hunting names one by one.
        const drivers = new Map<string, DesignParameter[]>()
        const boxes = new Map<string, { min: number[]; max: number[] }>()
        const detached = new Set<string>()
        for (const geom of page(geoms)) {
          try {
            const rows = await Promise.all((await parameterIds(geom.id)).map(getParm))
            const usable = rows.filter(p => p.active && p.value !== null && driverPattern.test(p.name))
            if (usable.length) drivers.set(geom.id, usable.slice(0, 10))
          } catch { /* a part without a readable catalogue simply has no drivers */ }
          try {
            const [min, max] = await Promise.all([
              call<[number, number, number]>('liveGeomBBoxMin', geom.id, '1', 0),
              call<[number, number, number]>('liveGeomBBoxMax', geom.id, '1', 0),
            ])
            if (Array.isArray(min) && Array.isArray(max)) boxes.set(geom.id, { min, max })
          } catch { /* no bbox available for this part */ }
        }
        // Parts are placed by transform, never welded: a gap means the numbers do not
        // overlap. Flag it so a detached wing or tail is visible without eyeballing.
        for (const geom of page(geoms)) {
          const own = boxes.get(geom.id)
          const parent = geom.parent ? boxes.get(geom.parent) : undefined
          if (!own || !parent) continue
          const overlap = [0, 1, 2].every(axis => own.min[axis] <= parent.max[axis] && own.max[axis] >= parent.min[axis])
          if (!overlap) detached.add(geom.id)
        }
        return { snapshot_sha256: snapshotSha256,
          geometries: page(geoms).map(geom => ({ ...geom,
            ...(drivers.has(geom.id) ? { drivers: drivers.get(geom.id) } : {}),
            ...(detached.has(geom.id) ? { detached: true } : {}) })),
          analysis_settings, total: geoms.length, next_offset: next(geoms.length) }
      }
      const geometry = geoms.find(item => item.id === query.geometry_id)
      if (!geometry) throw new Error('Geometry does not exist in the frozen candidate')
      const surfaces = await getSurfaces(geometry.id)
      const station = query.section
      const section_id = station && surfaces[station.surface_index]?.xsecs[station.section_index]
      if (station && !section_id) throw new Error('Cross-section does not exist at those native indices')
      const ids = await parameterIds(geometry.id, section_id)
      const term = query.parameter_query?.trim().toLowerCase()
      let selected: DesignParameter[]
      let total: number
      if (query.parameter_names) {
        const requested = query.parameter_names.map(name => name.trim().toLowerCase())
        const catalogue: DesignParameter[] = []
        for (let i = 0; i < ids.length; i += 64) catalogue.push(...await Promise.all(ids.slice(i, i + 64).map(getParm)))
        const byName = new Map(catalogue.map(parameter => [parameter.name.toLowerCase(), parameter]))
        selected = requested.map(name => byName.get(name)).filter((item): item is DesignParameter => !!item)
        total = selected.length
        selected = page(selected)
      } else if (term) {
        const matches: DesignParameter[] = []
        for (let i = 0; i < ids.length; i += 64) {
          matches.push(...(await Promise.all(ids.slice(i, i + 64).map(getParm))).filter(p =>
            `${p.name} ${p.group} ${p.groupName}`.toLowerCase().includes(term)))
        }
        total = matches.length
        selected = page(matches)
      } else {
        // No query: return the parameters that are actually usable inputs, not the first
        // page of a few hundred derived values. This is the one call that answers "what
        // can I set on this geometry?" without the caller guessing names.
        const catalogue: DesignParameter[] = []
        for (let i = 0; i < ids.length; i += 64) catalogue.push(...await Promise.all(ids.slice(i, i + 64).map(getParm)))
        // Additive only: drivers first, then everything else (the previous behaviour),
        // so a geometry whose names the heuristic misses still lists its catalogue.
        const inputs = catalogue.filter(parameter => parameter.active && parameter.value !== null
          && driverPattern.test(parameter.name))
        const rest = catalogue.filter(parameter => !inputs.includes(parameter))
        const list = [...inputs, ...rest]
        total = list.length
        selected = page(list)
      }
      const parms = selected
      let bbox: { min: [number, number, number]; max: [number, number, number] } | undefined
      let children: string[] | undefined
      if (query.include?.length) {
        try {
        if (query.include.includes('bbox')) {
          const [min, max] = await Promise.all([
            call<[number, number, number]>('liveGeomBBoxMin', geometry.id, '1', 0),
            call<[number, number, number]>('liveGeomBBoxMax', geometry.id, '1', 0),
          ])
          if (Array.isArray(min) && Array.isArray(max)) bbox = { min, max }
        }
        if (query.include.includes('children')) {
          const value = await call<unknown>('liveGeomChildren', geometry.id)
          if (Array.isArray(value)) children = value.filter((item): item is string => typeof item === 'string')
        }
        } catch { /* optional extras: never fail the catalogue read for them */ }
      }
      // One inspect should be enough to understand the aircraft: report every part's
      // name, origin and headline totals next to the part that was asked about.
      const fleet = [] as Array<{ id: string; name: string; type: string; origin?: number[]; totals?: Record<string, number> }>
      for (const item of geoms.slice(0, 24)) {
        const totals: Record<string, number> = {}
        try {
          const rows = await Promise.all((await parameterIds(item.id)).map(getParm))
          for (const row of rows) {
            if (row.value !== null && /^(TotalSpan|TotalArea|TotalLength|TotalChord|TotalAR|TotalProjectedSpan)$/.test(row.name)) {
              totals[row.name] = row.value
            }
          }
        } catch { /* no catalogue for this part */ }
        fleet.push({ id: item.id, name: item.name, type: item.type, ...(item.origin ? { origin: item.origin } : {}),
          ...(Object.keys(totals).length ? { totals } : {}) })
      }
      return { snapshot_sha256: snapshotSha256, geometry, surfaces, section_id, parameters: parms, analysis_settings,
        ...(bbox ? { bbox } : {}), ...(children ? { children } : {}), fleet,
        total, next_offset: next(total) }
    }

    async function collectMeshes(): Promise<ArrayBuffer[]> {
      const { geoms } = await geometryTree()
      if (geoms.length > 64) throw new Error('Candidate preview supports at most 64 geometries')
      const meshes: ArrayBuffer[] = []
      let size = 0
      for (const geom of geoms) {
        const mesh = await call<Uint8Array<ArrayBuffer>>('mesh', geom.id)
        const surfaces = new DataView(mesh.buffer, mesh.byteOffset, mesh.byteLength).getUint32(4, true)
        if (!surfaces) continue
        size += mesh.byteLength
        if (size > 16 * 1024 * 1024) throw new Error('Native tessellation exceeds the 16 MiB candidate preview limit')
        meshes.push(mesh.byteOffset === 0 && mesh.byteLength === mesh.buffer.byteLength ? mesh.buffer : mesh.slice().buffer)
      }
      if (!meshes.length) throw new Error('The candidate contains no previewable native surfaces')
      return meshes
    }

    /**
     * Read the planform back from the native tessellation instead of trusting names.
     * Root and tip chord lines give the real leading- and trailing-edge sweep, which is
     * what tells a delta (straight trailing edge) from a swept wing.
     */
    async function measurePlanform(): Promise<Array<{ id: string; name: string; span: number
      rootChord: number; tipChord: number; leSweep: number; teSweep: number; shape: string
      /** True for a surface rotated out of the horizontal plane (a vertical tail). */
      vertical: boolean }>> {
      const { geoms } = await geometryTree()
      const measured = []
      for (const geom of geoms) {
        if (geom.type.toUpperCase() !== 'WING') continue
        // A vertical surface spans Z, not Y: measuring it as a planform would report a
        // meaningless "sweep" and a bogus delta/taper judgement.
        let vertical = false
        try {
          const rows = await Promise.all((await parameterIds(geom.id)).map(getParm))
          const rotation = Number(rows.find(row => row.name === 'X_Rel_Rotation')?.value ?? 0)
          vertical = Math.abs(Math.abs(rotation) - 90) <= 5
        } catch { /* no rotation readable: treat as horizontal */ }
        const mesh = await call<Uint8Array<ArrayBuffer>>('mesh', geom.id)
        if (!mesh?.byteLength) continue
        const view = new DataView(mesh.buffer, mesh.byteOffset, mesh.byteLength)
        let offset = 8
        const surfaces = view.getUint32(4, true)
        const xs: number[] = []; const ys: number[] = []
        for (let s = 0; s < surfaces; s += 1) {
          const nu = view.getUint32(offset, true); offset += 4
          const nw = view.getUint32(offset, true); offset += 4
          const nidx = view.getUint32(offset, true); offset += 4
          const vertices = nw === 0 ? nu : nu * nw
          for (let v = 0; v < vertices; v += 1) {
            xs.push(view.getFloat32(offset + v * 12, true))
            ys.push(view.getFloat32(offset + v * 12 + 4, true))
          }
          offset += vertices * 24 + nidx * 4
        }
        if (!xs.length) continue
        const yMin = Math.min(...ys); const yMax = Math.max(...ys)
        const span = yMax - yMin
        if (!(span > 0)) continue
        const half = span / 2
        const band = half * 0.06
        // Root slices near the centreline; tip slices at the outermost stations.
        const rootX: number[] = []; const tipX: number[] = []
        for (let i = 0; i < xs.length; i += 1) {
          if (Math.abs(ys[i]) <= band) rootX.push(xs[i])
          if (Math.abs(ys[i]) >= yMax - band) tipX.push(xs[i])
        }
        const rootChord = rootX.length ? Math.max(...rootX) - Math.min(...rootX) : 0
        const tipChord = tipX.length ? Math.max(...tipX) - Math.min(...tipX) : 0
        const leSweep = rootX.length && tipX.length
          ? Math.atan2(Math.min(...tipX) - Math.min(...rootX), half) * 180 / Math.PI : NaN
        const teSweep = rootX.length && tipX.length
          ? Math.atan2(Math.max(...tipX) - Math.max(...rootX), half) * 180 / Math.PI : NaN
        const ratio = rootChord > 0 ? tipChord / rootChord : 0
        const shape = vertical ? 'vertical'
          : !Number.isFinite(leSweep) ? 'unknown'
            : Math.abs(teSweep) <= 5 ? 'delta'
              : ratio > 0.85 ? 'rectangular'
                : Math.abs(teSweep) >= 15 || ratio < 0.15 ? 'swept' : 'tapered'
        measured.push({ id: geom.id, name: geom.name, span, rootChord, tipChord, leSweep, teSweep, shape, vertical })
      }
      return measured
    }

    async function preview(): Promise<IsolatedDesignPreview> {
      return { snapshotSha256, meshes: await collectMeshes() }
    }

    let displayMeshes: ArrayBuffer[] | undefined

    async function build(operations: DesignOperation[]): Promise<IsolatedDesignResult> {
      const refs = new Map<string, string>()
      const ids = new Set((await geometryTree()).geoms.map(geom => geom.id))
      const types = await call<string[]>('geomTypes')
      const checks: { id: string; name: string; value: number }[] = []
      const airfoilChecks: { geometry: string; section: DesignStation; shape: number }[] = []
      const readback: DesignReadback[] = []
      const geometryNames = new Map<string, string>()
      // Seed from the base model: an edit addresses parts that already exist, and their
      // names must resolve even though no add_geometry operation created them here.
      for (const geom of (await call<Model>('model')).geoms) geometryNames.set(geom.id, geom.name)
      /** Where a raw id lives: a geometry, or a section inside one. */
      async function locateId(raw: string): Promise<{ geometry: string; section?: DesignStation } | null> {
        if (ids.has(raw)) return { geometry: raw }
        for (const geom of (await call<Model>('model')).geoms) {
          const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
          for (let si = 0; si < surfaces.length; si += 1) {
            const xi = surfaces[si].xsecs.indexOf(raw)
            if (xi >= 0) return { geometry: geom.id, section: { surface_index: si, section_index: xi } }
          }
        }
        return null
      }

      const targetId = (target: DesignTarget) => {
        if ('name' in target) {
          const match = [...geometryNames.entries()].find(([, name]) => name.toLowerCase() === String(target.name).toLowerCase())
          if (!match) throw new Error(`No geometry named ${target.name}; available: ${[...geometryNames.values()].join(', ')}`)
          return match[0]
        }
        const id = 'geometry_id' in target ? target.geometry_id : refs.get(target.ref)
        if (!id || !ids.has(id)) {
          throw new Error('Target geometry does not exist in this build (ids change on every build); '
            + 'address it by {"name": "Wing"} instead, or inspect the candidate again')
        }
        return id
      }
/** A geometry or section id that the model no longer knows, found again by position. */
      async function recoverOwner(owner: string, isSection: boolean): Promise<string | null> {
        try {
          const { geoms } = await call<Model>('model')
          if (!isSection) {
            const name = geometryNames.get(owner)
            const match = name ? geoms.find(geom => geom.name === name) : undefined
            if (match) { ids.add(match.id); geometryNames.set(match.id, match.name); return match.id }
            return null
          }
          // A section: find which geometry lists it, then fall back to the same index.
          for (const geom of geoms) {
            const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
            for (const surface of surfaces) {
              const index = surface.xsecs.indexOf(owner)
              if (index >= 0 && index < surface.xsecs.length) return owner
            }
          }
          return null
        } catch {
          return null
        }
      }

      const sectionId = async (id: string, section: DesignStation) => {
        const surfaces = await call<{ id: string; xsecs: string[] }[]>('geomXSecs', id)
        const xsecs = surfaces[section.surface_index]?.xsecs ?? []
        // Preserve explicit stations: wing station 0 is a ghost panel but its root
        // airfoil is real, and a fuselage's station 0 is its nose.
        const actual = xsecs[section.section_index]
        if (!actual) {
          throw new Error(`Cross-section ${section.section_index} does not exist; this part has `
            + `${xsecs.length} section(s) on surface ${section.surface_index}`)
        }
        return actual
      }
      /** Current value of one parameter, used to resolve a relative adjustment. */
      async function resolveCurrentValue(owner: string, isSection: boolean,
        selector: { parameter_ref: string } | { name: string; group?: string }, geometryOwner?: string): Promise<number> {
        const ids = await call<string[]>(isSection ? 'xsecParmIDs' : 'geomParmIDs', owner)
          .catch(async () => {
            if (!isSection) throw new Error('Cannot read the parameter catalogue for a relative adjustment')
            return await call<string[]>('geomParmIDs', geometryOwner ?? owner)
          })
        const rows = await Promise.all(ids.map(getParm))
        const found = 'name' in selector
          ? rows.find(row => row.name === selector.name
              && (!selector.group || row.group === selector.group || row.groupName === selector.group))
          : rows.find(row => row.id === selector.parameter_ref)
        if (!found || found.value === null) {
          throw new Error(`Cannot resolve a relative adjustment: ${'name' in selector ? selector.name : selector.parameter_ref} `
            + 'is not readable on this target; pass an absolute value instead.')
        }
        return found.value
      }

      const unchanged: string[] = []
      const converted: string[] = []
      async function setParameter(owner: string, isSection: boolean, selector: { parameter_ref: string } | { name: string; group?: string }, value: number, geometryOwner?: string) {
        const readIds = (target: string) => call<string[]>(isSection ? 'xsecParmIDs' : 'geomParmIDs', target)
        let paramIds: string[]
        try {
          paramIds = await readIds(owner)
        } catch (error) {
          // An edit that writes through a section can rebuild the geometry and hand it a
          // new id. Re-read the model and match by name before calling this a failure.
          const detail = error instanceof Error ? error.message : String(error)
          const recovered = await recoverOwner(owner, isSection)
          if (!recovered) {
            throw new Error(`${detail} — this identifier is not part of the current build. `
              + 'Address the part by {"name": "Wing"} and the station by surface_index/section_index, '
              + 'or inspect the candidate again for fresh ids.')
          }
          paramIds = await readIds(recovered)
        }
        // A POINT station has no width or height. Asking for one means "this station
        // should be an ellipse": convert it here instead of failing and inviting a retry.
        if (isSection && 'name' in selector && /^(Ellipse_Width|Ellipse_Height|Circle_Diameter|Diameter)$/.test(selector.name)) {
          const present = await Promise.all(paramIds.map(getParm)).then(rows => rows.some(row => row.name === selector.name))
          const shape = await call<number>('liveXSecShape', owner).catch(() => -1)
          if (!present && shape === 0) {
            await call('liveChangeXSecShape', owner, '2')
            await call('liveUpdate')
            paramIds = await readIds(owner)
            converted.push(selector.name)
          }
        }
        let id: string | undefined
        if ('parameter_ref' in selector) {
          if (paramIds.includes(selector.parameter_ref)) id = selector.parameter_ref
        } else {
          const parms = await Promise.all(paramIds.map(getParm))
          const group = selector.group
          const matches = parms.filter(p => p.name === selector.name && (!group || p.group === group || p.groupName === group))
          if (matches.length > 1) {
            // Two different ambiguities, two different fixes: the same name in several
            // groups (pass group) versus one group with a copy per station (pass section).
            const groups = [...new Set(matches.map(item => item.groupName || item.group))]
            if (groups.length > 1) {
              throw new Error(`${selector.name} exists in several native groups (${groups.join(', ')}); `
                + `pass an exact group or section selector`)
            }
            const surfaces = isSection ? [] : await call<DesignSurface[]>('geomXSecs', owner)
            const where = new Map<string, string>()
            surfaces.forEach((surface, si) => surface.xsecs.forEach((xsec, xi) => where.set(xsec, `surface ${si}, section ${xi}`)))
            const spots = matches.map(item => where.get(item.container) ?? 'unknown station').join('; ')
            throw new Error(`${selector.name} is defined per section (${spots}); `
              + 'pass section {surface_index, section_index}, not group.')
          }
          id = matches[0]?.id
        }
        if (!id) {
          // Tell the caller whether the name lives on the geometry or per section; that is
          // the difference between "wrong section" and "wrong name". A geometry id and a
          // section id are not interchangeable, so each branch reads the right catalogue.
          const otherIds: string[] = isSection
            ? await call<string[]>('geomParmIDs', geometryOwner ?? owner)
            : await (async () => {
                const geometry = geometryOwner ?? owner
                const surfaces = await call<DesignSurface[]>('geomXSecs', geometry)
                const found: string[] = []
                for (const surface of surfaces) {
                  for (const xsec of surface.xsecs) {
                    found.push(...await call<string[]>('xsecParmIDs', xsec))
                  }
                }
                return found
              })()
          const other = 'name' in selector
            ? (await Promise.all(otherIds.map(getParm))).find(p => p.name === selector.name)
            : (await Promise.all(otherIds.map(getParm))).find(p => p.id === selector.parameter_ref)
          // geomParmIDs also lists parameters that belong to nested stations, so finding
          // the name there does not prove it is geometry-level: check the owner container.
          const geometryId = geometryOwner ?? owner
          if (other && other.container !== geometryId) {
            throw new Error(`${other.name} belongs to a station (container ${other.container}), not to ${geometryId}: `
              + 'the station you addressed does not have it. On a fuselage the end stations are POINT and have no '
              + 'width or height — convert the station first with set_section_shape (shape 2) and then set the value.')
          }
          if (other) {
            throw new Error(`${other.name} is a ${isSection ? 'geometry-level' : 'section-level'} parameter; `
              + `${isSection ? 'drop the section' : 'add the section index'} (group ${other.groupName})`)
          }
          if (isSection && /^Ellipse_|^Circle_|^Diameter$/.test('name' in selector ? selector.name : '')) {
            // A point station has no width or height: it must become an ellipse first.
            throw new Error(`${'name' in selector ? selector.name : 'This parameter'} does not exist on this station; `
              + 'a POINT station has no width or height. Change its shape to an ellipse first '
              + 'Use set_section_shape {surface_index, section_index, shape: 2} for an ellipse first.')
          }
          // Name what was asked for and where: an unnamed parameter cannot be fixed.
          const askedName = 'name' in selector ? selector.name : selector.parameter_ref
          const where = isSection ? 'this section' : 'this geometry'
          const names = [...new Set((await Promise.all(paramIds.map(getParm))).map(p => p.name))]
          const sample = names.slice(0, 12)
          // A near miss is the usual reason a name does not exist: point at it.
          const distance = (left: string, right: string) => {
            const a = left.toLowerCase(); const b = right.toLowerCase()
            const rows = Array.from({ length: a.length + 1 }, (_, i) => [i])
            for (let j = 1; j <= b.length; j += 1) rows[0][j] = j
            for (let i = 1; i <= a.length; i += 1) {
              for (let j = 1; j <= b.length; j += 1) {
                rows[i][j] = Math.min(rows[i - 1][j] + 1, rows[i][j - 1] + 1,
                  rows[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1))
              }
            }
            return rows[a.length][b.length]
          }
          // Names a caller reaches for that this build spells differently.
          const synonyms: Record<string, string> = {
            symmetry: 'Sym_Planar_Flag', symmetryflag: 'Sym_Planar_Flag', symmetric: 'Sym_Planar_Flag',
            max_width: 'Diameter', maxwidth: 'Diameter', width: 'Ellipse_Width', height: 'Ellipse_Height',
            thickness: 'ThickChord', area: 'TotalArea', sweep_angle: 'Sweep', dihedral_angle: 'Dihedral',
          }
          const equivalent = synonyms[String(askedName).toLowerCase().replace(/[^a-z0-9_]/g, '')]
          if (equivalent && names.includes(equivalent)) {
            throw new Error(`${askedName} does not exist here; the equivalent parameter in this model is ${equivalent}. `
              + 'Write that name (and its group) instead of retrying the old one.')
          }
          const closest = names
            .map(name => ({ name, score: distance(name, askedName) }))
            .filter(item => item.score <= Math.max(2, Math.floor(askedName.length / 3)))
            .sort((left, right) => left.score - right.score)[0]
          throw new Error(`${askedName} does not exist on ${where}. `
            + (closest ? `Closest available name: ${closest.name}. ` : '')
            + (sample.length ? `Available here: ${sample.join(', ')}. ` : '')
            + 'Read the catalogue with design_candidate_inspect (parameter_names) instead of guessing names.')
        }
        const p = await getParm(id)
        // OpenVSP requires Sweep_Location != Sec_Sweep_Location (tolerance 0.001). A caller
        // that wants the sweep referenced at one end has no meaningful choice for the
        // other: move the partner to the opposite end instead of failing the build and
        // inviting an endless retry loop.
        let coAdjusted: { parameter_ref: string; name: string; previous: number; actual: number
          requested: number; recomputed: boolean } | undefined
        if (p.name === 'Sweep_Location' || p.name === 'Sec_Sweep_Location') {
          const otherName = p.name === 'Sweep_Location' ? 'Sec_Sweep_Location' : 'Sweep_Location'
          const peers = await Promise.all(paramIds.map(getParm))
          const peer = peers.find(row => row.name === otherName && row.container === p.container)
          if (peer && peer.value !== null && Math.abs(peer.value - value) < 0.001) {
            const partner = value >= 0.5 ? 0 : 1
            const moved = peer.value
            await call('liveParmSetUpdate', peer.id, '', partner)
            await call('liveUpdate')
            const after = await getParm(peer.id)
            coAdjusted = { parameter_ref: peer.id, name: peer.name, previous: moved,
              actual: after.value ?? partner, requested: partner, recomputed: false }
          }
        }
        if (p.value !== null && Math.abs(p.value - value) <= 1e-9) unchanged.push(p.name)
        // PARM_TYPE: 4 limited-int, 5 not-equal, 6 power-int. The guarded setter rejects
        // these because their allowed set is not public; SetParmValUpdate runs OpenVSP's
        // own constraint logic, exactly as the desktop does.
        const constrained = typeof p.type === 'number' && (p.type === 4 || p.type === 5 || p.type === 6)
        if (constrained) {
          const updated = await call<number>('liveParmSetUpdate', id, '', value)
          await call('liveUpdate')
          const after = await getParm(id)
          const adjusted = { parameter_ref: id, name: after.name, previous: p.value ?? 0,
            actual: after.value ?? updated, requested: value,
            recomputed: Math.abs((after.value ?? value) - value) > 1e-9 }
          return [adjusted, ...(coAdjusted ? [coAdjusted] : [])]
        }
        if (p.lower !== null && p.upper !== null && p.lower === p.upper && value !== p.lower) {
          throw new Error(`${p.name} is fixed at ${p.lower}; it cannot be adjusted`)
        }
        if (!p.active || !finite(p.value) || !finite(value) || (p.lower !== null && value < p.lower) || (p.upper !== null && value > p.upper)) {
          // Say which rule failed: "inactive" and "out of range" need different fixes.
          const reason = !p.active
            ? `${p.name} is inactive in this configuration — this axis is disabled for the current orientation `
              + 'mode. For a wing use X_Rel_Rotation / Z_Rel_Rotation (a 90° Z rotation makes a vertical surface), '
              + 'or inspect Abs_Or_Relitive_flag before changing the mode.' 
            : !finite(value)
              ? `${p.name} needs a finite number, got ${String(value)}`
              : `${p.name} = ${value} is outside its native limits ${p.lower} … ${p.upper}`
          throw new Error(reason)
        }
        let actual: number
        try {
          const reply = await call<{ actual: number }>(isSection ? 'xsecSetParm' : 'geomSetParm', owner, id, value)
          actual = reply.actual
        } catch (error) {
          const refusal = error as Error & { outcome?: string; actual?: unknown }
          if (refusal.outcome !== 'different' || typeof refusal.actual !== 'number' || !Number.isFinite(refusal.actual)) throw error
          // VSP recomputed the value from a driver; report it rather than aborting.
          actual = refusal.actual
        }
        // OpenVSP recomputes values that are derived from a driver (Taper/Area/Span, a
        // coupled chord, a fuselage section rule). That is not a failed write: report the
        // requested and effective values and let the caller decide, instead of aborting a
        // whole candidate and forcing blind rebuilds.
        // Native round-trips carry float noise: 99 can read back as 99.00000000000001.
        await call('liveUpdate')
        const same = Math.abs(actual - value) <= 1e-9 * Math.max(1, Math.abs(value))
        const recomputed = !same
        if (!recomputed) checks.push({ id, name: p.name, value })
        const written = { parameter_ref: id, name: p.name, previous: p.value, actual, requested: value, recomputed }
        return [written, ...(coAdjusted ? [coAdjusted] : [])]
      }
      const resolutionErrors: string[] = []
      for (const [operationIndex, op] of operations.entries()) {
        try {
        if (op.kind === 'add_geometry') {
          // Whatever this engine build can create is allowed; the listed types are the
          // authority, not a hardcoded subset (Cone, BodyOfRevolution, Stack… vary).
          const type = types.find(name => name.toLowerCase() === op.type.toLowerCase())
          if (!type) {
            throw new Error(`Unsupported geometry type ${op.type}. Available: ${types.join(', ')}`)
          }
          if (refs.has(op.ref)) throw new Error('Duplicate geometry reference')
          const parent = op.parent ? targetId(op.parent) : ''
          const { id } = await call<{ id: string }>('addGeom', type, parent)
          if (!id || ids.has(id)) throw new Error('OpenVSP could not create a unique geometry')
          if (op.name) await call('liveSetGeomName', id, op.name)
          refs.set(op.ref, id)
          ids.add(id)
          const geometry = (await call<Model>('model')).geoms.find(g => g.id === id)
          // The engine created this id from its own type list, so an exact type-string
          // match is not a meaningful check (aliases differ); verify identity, parentage
          // and the name we set.
          if (!geometry || geometry.id !== id || (parent !== '' && (geometry.parent ?? '') !== parent)
              || (op.name && geometry.name !== op.name)) {
            throw new Error(`Native creation readback did not match the requested geometry (${type} → ${geometry ? `${geometry.type}/${geometry.name}` : 'missing'})`)
          }
          geometryNames.set(id, geometry.name)
          readback.push({ kind: op.kind, geometry_id: id, ref: op.ref, name: geometry.name, type: geometry.type })
        } else if (op.kind === 'vspaero_auto_group' || op.kind === 'vspaero_group_name'
                   || op.kind === 'vspaero_add_all' || op.kind === 'vspaero_ref_wing') {
          if (op.kind === 'vspaero_auto_group') {
            await call('liveVSPAEROAutoGroup')
          } else if (op.kind === 'vspaero_group_name') {
            if (!Number.isInteger(op.index) || op.index < 0 || op.index > 99) throw new Error('Group index must be 0…99')
            // Group 0 does not exist until control surfaces are grouped; VSPAERO rejects
            // naming or filling a group that is not there yet.
            const existing = await call<unknown>('liveVSPAEROGetCSName', '', '', op.index)
            if (typeof existing !== 'string' || !existing) await call('liveVSPAEROAutoGroup')
            await call('liveVSPAEROSetCSName', op.name, '', op.index)
            const stored = await call<unknown>('liveVSPAEROGetCSName', '', '', op.index)
            if (typeof stored === 'string' && stored && stored !== op.name) {
              throw new Error(`OpenVSP kept the group name as ${stored}`)
            }
          } else if (op.kind === 'vspaero_add_all') {
            const existing = await call<unknown>('liveVSPAEROGetCSName', '', '', op.index)
            if (typeof existing !== 'string' || !existing) await call('liveVSPAEROAutoGroup')
            await call('liveVSPAEROAddAllCSGroup', '', '', op.index)
          } else {
            await call('liveVSPAEROSetRefWing', targetId(op.target))
            const ref = await call<unknown>('liveVSPAERORefWing')
            if (typeof ref === 'string' && ref !== targetId(op.target)) {
              throw new Error('OpenVSP did not adopt the reference wing')
            }
          }
          // Group operations belong to no geometry: omit the id instead of sending ''.
          readback.push({ kind: op.kind,
            ...(op.kind === 'vspaero_ref_wing' ? { geometry_id: targetId(op.target) } : {}),
            parameters: [] })
        } else {
          const id = targetId(op.target)
          let station = 'section' in op && op.section && 'section_index' in op.section ? op.section : undefined
          let sectionResolution: DesignReadback['section_resolution'] = station ? 'explicit' : undefined
          if (op.kind === 'set_parameter') {
            // A model may name a section id as the target, or spell the station as an
            // `XSec_<n>` group. Both mean "this station"; accept them instead of failing.
            const named = 'geometry_id' in op.target ? String(op.target.geometry_id) : ''
            if (!station && named && !ids.has(named)) {
              const found = await locateId(named)
              if (found?.section) { station = found.section; geometryNames.set(found.geometry, geometryNames.get(found.geometry) ?? '') }
            }
            const spelled = op.parameter && 'group' in op.parameter ? String(op.parameter.group ?? '') : ''
            // `XSec_2`, `XSecCurve_2`, `Sym_1` … name a station inside a known group.
            const match = /^(XSec|XSecCurve|WingSect|Section)_(\d+)$/.exec(spelled)
            if (match) {
              const suffixIndex = Number(match[2])
              if (station && (station.surface_index !== 0 || station.section_index !== suffixIndex)) {
                throw new Error(`Conflicting section selector: ${spelled} and section ${JSON.stringify(station)}`)
              }
              station ??= { surface_index: 0, section_index: suffixIndex }
              sectionResolution ??= 'group_suffix'
              ;(op.parameter as { group?: string }).group = match[1] === 'XSecCurve' ? 'XSecCurve' : 'XSec'
            }
            // Only one real panel: resolve unscoped panel inputs to station 1. Never
            // pick the first matching parameter or guess a station on a multi-panel wing.
            const panelInput = 'name' in op.parameter && /^(Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Root_Chord|Tip_Chord|Avg_Chord|Span|Area|Aspect|Twist|Twist_Location)$/.test(op.parameter.name)
            const geom = (await call<Model>('model')).geoms.find(item => item.id === id)
            const wingPanelDriver = 'name' in op.parameter && /^(Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Root_Chord|Tip_Chord|Avg_Chord|Span|Area|Aspect)$/.test(op.parameter.name)
            if (geom?.type.toUpperCase() === 'WING' && station?.surface_index === 0
                && station.section_index === 0 && wingPanelDriver) {
              // Redirect only the WingGeom panel driver fields. Station 0's root-airfoil
              // data is real; reject other non-curve station fields instead of guessing.
              if ('name' in op.parameter && /^(Twist|Twist_Location)$/.test(op.parameter.name)) {
                throw new Error(`${op.parameter.name} is root-section data and station 0 has no physical panel; `
                  + 'set twist at the actual tip section (section_index: 1), after checking the root-airfoil station.')
              }
              station = { surface_index: 0, section_index: 1 }
              sectionResolution = 'ghost_panel_redirect'
            }
            if (!station && panelInput && (!spelled || spelled === 'XSec')) {
              if (geom?.type.toUpperCase() === 'WING') {
                const surfaces = await call<DesignSurface[]>('geomXSecs', id)
                if (surfaces.length === 1 && surfaces[0].xsecs.length === 2) {
                  station = { surface_index: 0, section_index: 1 }
                  sectionResolution = 'single_wing_panel'
                }
              }
            }
          }
          let section = station ? await sectionId(id, station) : undefined
          if (op.kind === 'set_parameter') {
            // Fine tuning: the caller may ask for a relative change. Resolve it here,
            // where the current value is known, and write the absolute result.
            let target = op.value
            if (op.delta !== undefined || op.delta_percent !== undefined) {
              const current = await resolveCurrentValue(section ?? id, !!section, op.parameter, id)
              target = op.delta_percent !== undefined
                ? current * (1 + op.delta_percent / 100)
                : current + (op.delta ?? 0)
            }
            let written: Awaited<ReturnType<typeof setParameter>>
            try {
              written = await setParameter(section ?? id, !!section, op.parameter, target, id)
            } catch (error) {
              // A driver written just before can rebuild the section list; update, take a
              // fresh station id and try once more instead of failing the whole build.
              const detail = error instanceof Error ? error.message : String(error)
              if (!section || !station || !/not found in the current model/i.test(detail)) throw error
              await call('liveUpdate')
              const fresh = await sectionId(id, station)
              written = await setParameter(fresh, true, op.parameter, target, id)
              section = fresh
            }
            readback.push({ kind: op.kind, geometry_id: id, section_id: section, parameters: [...written],
              ...(station ? { resolved_section: station, section_resolution: sectionResolution } : {}) })
          } else if (op.kind === 'rename_geometry') {
            await call('liveSetGeomName', id, op.name)
            const renamed = (await call<Model>('model')).geoms.find(g => g.id === id)
            if (!renamed || renamed.name !== op.name) throw new Error('OpenVSP did not rename the geometry')
            readback.push({ kind: op.kind, geometry_id: id, name: op.name, parameters: [] })
          } else if (op.kind === 'reparent_geometry') {
            const parent = op.parent ? targetId(op.parent) : ''
            await call('liveSetGeomParent', id, parent)
            await call('liveUpdate')
            const moved = (await call<Model>('model')).geoms.find(g => g.id === id)
            if (!moved || (moved.parent ?? '') !== parent) throw new Error('OpenVSP did not reparent the geometry')
            readback.push({ kind: op.kind, geometry_id: id, parameters: [] })
          } else if (op.kind === 'delete_geometry') {
            await call('liveDeleteGeom', id, '', 0)
            await call('liveUpdate')
            if ((await call<Model>('model')).geoms.some(g => g.id === id)) throw new Error('OpenVSP did not delete the geometry')
            ids.delete(id)
            readback.push({ kind: op.kind, geometry_id: id, parameters: [] })
          } else if (op.kind === 'add_section') {
            const surfaces = await call<DesignSurface[]>('geomXSecs', id)
            const surfaceIndex = op.section?.surface_index ?? 0
            const surface = surfaces[surfaceIndex]
            if (!surface || !surface.xsecs.length) throw new Error(`Geometry has no sections on surface ${surfaceIndex}`)
            // Anchor on a real section id: numeric indices shift as sections are cut and
            // inserted, which is how "InsertXSec ... Out of Range" used to happen.
            const shape = op.shape ?? 7 // four-series airfoil
            let created = ''
            for (let attempt = 0; attempt < 2; attempt += 1) {
              const at = surface.xsecs[Math.max(0, Math.min(op.index ?? surface.xsecs.length - 1, surface.xsecs.length - 1) - attempt)]
              try {
                created = await call<string>('liveInsertXSecByID', at, String(shape))
                break
              } catch (error) {
                if (attempt === 1) throw error
              }
            }
            await call('liveUpdate')
            const after = (await call<DesignSurface[]>('geomXSecs', id))[surfaceIndex]
            if (!after || after.xsecs.length !== surface.xsecs.length + 1) {
              throw new Error('OpenVSP did not add a section')
            }
            const newId = typeof created === 'string' && created ? created : after.xsecs[after.xsecs.length - 1]
            if (!after.xsecs.includes(newId)) throw new Error('The new section is missing from the geometry')
            readback.push({ kind: op.kind, geometry_id: id, section_id: newId, parameters: [] })
          } else if (op.kind === 'delete_section') {
            const surfaces = await call<DesignSurface[]>('geomXSecs', id)
            const surface = surfaces[op.section.surface_index]
            const target = surface?.xsecs[op.section.section_index]
            if (!target) throw new Error('No such section to delete')
            if (surface.xsecs.length <= 1) throw new Error('A geometry must keep at least one section')
            await call('liveDeleteXSecByID', target)
            await call('liveUpdate')
            const after = (await call<DesignSurface[]>('geomXSecs', id))[op.section.surface_index]
            if (!after || after.xsecs.length !== surface.xsecs.length - 1) {
              throw new Error('OpenVSP did not remove the section')
            }
            readback.push({ kind: op.kind, geometry_id: id, section_id: target, parameters: [] })
          } else if (op.kind === 'set_section_shape' && section) {
            const before = await call<number>('liveXSecShape', section)
            if (before !== op.shape) {
              await call('liveChangeXSecShape', section, String(op.shape))
              await call('liveUpdate')
            }
            const after = await call<number>('liveXSecShape', section)
            if (after !== op.shape) {
              throw new Error(`OpenVSP kept the station shape as ${after}, asked ${op.shape} `
                + '(0 point, 1 circle, 2 ellipse, 6/7 airfoil)')
            }
            readback.push({ kind: op.kind, geometry_id: id, section_id: section, parameters: [] })
          } else if (op.kind === 'set_airfoil' && section) {
            if (!/^(?:00|[1-9][1-9])(?:0[1-9]|[1-9][0-9])$/.test(op.naca4)) throw new Error('Invalid NACA 4-digit designation')
            const fourSeries = 7 // OpenVSP XS_FOUR_SERIES, from the native XSEC_CRV_TYPE enum.
            if (await call<number>('liveXSecShape', section) !== fourSeries) {
              await call('liveChangeXSecShape', section, String(fourSeries))
              await call('liveUpdate')
            }
            const station = await sectionId(id, op.section)
            if (await call<number>('liveXSecShape', station) !== fourSeries) throw new Error('OpenVSP did not adopt the four-series shape')
            const parameters = []
            for (const [name, value] of [
              ['CamberInputFlag', 0], ['Camber', Number(op.naca4[0]) / 100],
              ['CamberLoc', Number(op.naca4[1]) / 10 || 0.2], ['ThickChord', Number(op.naca4.slice(2)) / 100],
            ] as const) parameters.push(...await setParameter(station, true, { name }, value))
            // The airfoil shape is verified after all operations, like any other drift.
            airfoilChecks.push({ geometry: id, section: op.section, shape: fourSeries })
            readback.push({ kind: op.kind, geometry_id: id, section_id: station, naca4: op.naca4, parameters })
          } else throw new Error('Unsupported design operation')
        }
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error)
          // These are selector errors detected before a write. Collect them in the
          // disposable worker; never serialize, display or publish a partial candidate.
          if (op.kind !== 'set_parameter' || !/exists in several groups|is defined per section|Conflicting section selector/.test(message)) throw error
          resolutionErrors.push(`operations[${operationIndex}] ${message}`)
        }
      }
      if (resolutionErrors.length) throw new Error(`Parameter selection errors (${resolutionErrors.length}): ${resolutionErrors.join(' | ')}`)
      // A later operation or a driver may legitimately rewrite an earlier write.
      // Report the drift; the caller reconciles instead of losing the whole build.
      const drifted: { name: string; requested: number; effective: number | null }[] = []
      for (const check of checks) {
        const value = await getParm(check.id).then(parameter => parameter.value).catch(() => null)
        if (value === null || Math.abs(value - check.value) > 1e-9 * Math.max(1, Math.abs(check.value))) {
          drifted.push({ name: check.name, requested: check.value, effective: value })
        }
      }
      const airfoilDrift: { geometry_id: string; section_index: number; effective_shape: number }[] = []
      for (const airfoil of airfoilChecks) {
        const shape = await call<number>('liveXSecShape', await sectionId(airfoil.geometry, airfoil.section)).catch(() => NaN)
        if (shape !== airfoil.shape) airfoilDrift.push({ geometry_id: airfoil.geometry,
          section_index: airfoil.section.section_index, effective_shape: shape })
      }
      if ('display' in request && request.display) await collectMeshes().then(meshes => { displayMeshes = meshes })
      const path = '/work/candidate.vsp3'
      await call('snapshot', path)
      // A new fuselage keeps OpenVSP's default ~1 m sections until they are set, so a
      // 2.2 m body ends up with a fineness ratio of 2 and looks like a balloon. Say so.
      const warnings: string[] = []
      for (const geom of (await call<Model>('model')).geoms) {
        if (!/fuselage/i.test(geom.type)) continue
        try {
          const rows = await Promise.all((await parameterIds(geom.id)).map(getParm))
          const length = rows.find(row => row.name === 'Length')?.value ?? 0
          const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
          let widest = 0
          for (const surface of surfaces) {
            for (const xsec of surface.xsecs) {
              const sectionRows = await Promise.all((await call<string[]>('xsecParmIDs', xsec)).map(getParm))
              for (const row of sectionRows) {
                if (/^(Ellipse_Width|Ellipse_Height|Circle_Diameter|Diameter)$/.test(row.name) && typeof row.value === 'number') {
                  widest = Math.max(widest, row.value)
                }
              }
            }
          }
          if (length > 0 && widest > 0) {
            const fineness = length / widest
            if (fineness < 5) {
              warnings.push(`${geom.name}: fineness ratio ${fineness.toFixed(1)} (length ${length.toFixed(2)} / max section ${widest.toFixed(2)}) — `
                + 'sections are probably still at the default size; set Ellipse_Width/Ellipse_Height per section')
            }
          }
        } catch { /* a body without readable sections is reported elsewhere */ }
      }
      // A new WING is 18 m across until its section span is set. A fin or winglet that
      // reports that size will be rotated into an 18 m blade, so say it before analysis.
      for (const geom of (await call<Model>('model')).geoms) {
        if (!/wing|fin|stab/i.test(geom.name)) continue
        try {
          const rows = await Promise.all((await parameterIds(geom.id)).map(getParm))
          const span = rows.find(row => row.name === 'TotalSpan')?.value
          const isSmallPart = /fin|winglet|stab|canard/i.test(geom.name)
          if (isSmallPart && typeof span === 'number' && span > 1.0) {
            warnings.push(`${geom.name}: span ${span.toFixed(2)} m looks like the default wing section size — `
              + 'set the section Span (e.g. 0.35) before rotating it into place')
          }
        } catch { /* no catalogue for this part */ }
      }
      // Measure the wing as built. A requested "delta" is only a delta if the trailing
      // edge comes out roughly perpendicular to the centreline; the numbers say which.
      let planform: Awaited<ReturnType<typeof measurePlanform>> = []
      try { planform = await measurePlanform() } catch { /* preview-only measurement */ }
      // A requested TotalSpan can be silently re-derived when chords are written after
      // it; report the span the model actually has, and the degenerate-tip case that
      // makes a trailing-edge angle meaningless.
      const requestedSpan = new Map<string, number>()
      for (const op of operations) {
        if (op.kind === 'set_parameter' && 'name' in op.parameter && op.parameter.name === 'TotalSpan' && !op.section) {
          try { requestedSpan.set(targetId(op.target), op.value) } catch { /* unresolved ref */ }
        }
      }
      // A delta/taper judgement only applies to the main wing. A tail is sized by volume
      // and is often rectangular or slightly tapered; calling it "not a delta" is noise.
      const tailLike = (name: string) => /tail|stab|fin|canard|winglet/i.test(name)
      for (const wing of planform) {
        if (wing.vertical) continue
        if (tailLike(wing.name)) continue
        const asked = requestedSpan.get(wing.id)
        if (typeof asked === 'number' && asked > 0 && Math.abs(wing.span - asked) > 0.02 * asked) {
          warnings.push(`${wing.name}: span came out ${wing.span.toFixed(3)} m, not the requested ${asked.toFixed(3)} m — `
            + 'writing section chords after a geometry-level TotalSpan re-derives the span. '
            + `Set the section Span (half of ${asked.toFixed(3)}) as the independent input, or set TotalSpan last, `
            + 'then re-read span before analysing.')
        }
        if (wing.rootChord > 0 && wing.tipChord / wing.rootChord < 0.01) {
          warnings.push(`${wing.name}: tip chord collapsed to ${wing.tipChord.toFixed(4)} m (of root ${wing.rootChord.toFixed(3)} m). `
            + 'A point tip is not a straight trailing edge and produces a degenerate panel; '
            + 'for a delta keep a small positive tip chord (about 2% of root) and check the measured teSweep.')
        }
        if (!Number.isFinite(wing.leSweep) || !Number.isFinite(wing.teSweep)) continue
        if (wing.shape === 'swept') {
          // Name the exact number that fixes it for the chords already in place: the
          // caller should not have to re-derive trigonometry from a measured angle.
          const halfSpan = wing.span / 2
          const straightTeSweep = halfSpan > 0
            ? Math.atan2(wing.rootChord - wing.tipChord, halfSpan) * 180 / Math.PI : NaN
          const correction = Number.isFinite(straightTeSweep)
            ? `With root chord ${wing.rootChord.toFixed(3)} m and tip chord ${wing.tipChord.toFixed(3)} m at half-span `
              + `${halfSpan.toFixed(3)} m, a straight trailing edge needs leading-edge sweep `
              + `${straightTeSweep.toFixed(2)}° — set Sweep = ${straightTeSweep.toFixed(2)} and leave `
              + `Sweep_Location / Sec_Sweep_Location at 0 / 1 (leading edge). `
            : ''
          warnings.push(`${wing.name}: as built this is a SWEPT wing, not a delta — measured leading-edge sweep `
            + `${wing.leSweep.toFixed(1)}°, trailing-edge sweep ${wing.teSweep.toFixed(1)}°, `
            + `root chord ${wing.rootChord.toFixed(3)} m, tip chord ${wing.tipChord.toFixed(3)} m. `
            + correction
            + 'A delta keeps the trailing edge within about 5° of perpendicular (|TE sweep| ≤ 5°).')
        }
      }
      // Attachment check from world boxes: every part must touch something. A part whose
      // box misses all others is floating, and the measured gap says by how much.
      try {
        const bodies = (await call<Model>('model')).geoms
        const boxes = new Map<string, { min: number[]; max: number[] }>()
        for (const geom of bodies) {
          try {
            const [min, max] = await Promise.all([
              call<[number, number, number]>('liveGeomBBoxMin', geom.id, '1', 0),
              call<[number, number, number]>('liveGeomBBoxMax', geom.id, '1', 0),
            ])
            if (Array.isArray(min) && Array.isArray(max)) boxes.set(geom.id, { min, max })
          } catch { /* reported as unmeasured below */ }
        }
        const overlaps = (a: { min: number[]; max: number[] }, b: { min: number[]; max: number[] }) =>
          [0, 1, 2].every(axis => a.min[axis] <= b.max[axis] + 1e-6 && a.max[axis] >= b.min[axis] - 1e-6)
        if (bodies.length > 1) {
          for (const geom of bodies) {
            const own = boxes.get(geom.id)
            if (!own) continue
            // The fuselage is the aircraft's reference body: report the part that failed to
            // reach it, not the body itself, or the message names the wrong culprit.
            if (/fuselage/i.test(geom.type) && bodies.some(other => !/fuselage/i.test(other.type))) continue
            const touches = bodies.some(other => {
              if (other.id === geom.id) return false
              const box = boxes.get(other.id)
              return box ? overlaps(own, box) : false
            })
            if (!touches) {
              const fuselage = bodies.find(other => /fuselage/i.test(other.type))
              const host = fuselage ? boxes.get(fuselage.id) : undefined
              const gap = host ? [0, 1, 2].map(axis => Math.max(host.min[axis] - own.max[axis], own.min[axis] - host.max[axis]))
                .reduce((best, value) => Math.abs(value) < Math.abs(best) ? value : best, Infinity) : NaN
              warnings.push(`${geom.name}: its bounding box touches no other part`
                + (Number.isFinite(gap) ? ` (nearest gap to the fuselage ${gap.toFixed(3)} m)` : '')
                + ' — it is placed in space next to the aircraft, not on it. Move it onto the host surface and re-read '
                + 'the boxes; if the value cannot be reconciled in one or two edits, record the residual gap and continue.')
            }
          }
        }
      } catch { /* the attachment check must never fail a build */ }
      if (converted.length) {
        warnings.push(`${converted.length} width/height write(s) landed on POINT stations; those stations were `
          + 'converted to ellipses so the value could exist. Check the resulting profile is what you intended.')
      }
      const candidate = new Uint8Array(fs.readFile(path))
      if (!candidate.byteLength) throw new Error('OpenVSP produced an empty candidate')
      return { bytes: candidate, snapshotSha256: await sha256(candidate), readback, geometryCount: ids.size,
        ...(unchanged.length ? { already_at_value: unchanged } : {}),
        ...(warnings.length ? { warnings } : {}),
        ...(planform.length ? { planform } : {}),
        ...(drifted.length ? { changed_after_write: drifted } : {}),
        ...(airfoilDrift.length ? { changed_after_write_airfoil: airfoilDrift } : {}),
        ...(displayMeshes ? { meshes: displayMeshes } : {}) }
    }

    try {
      await new Promise<void>((resolve, reject) => {
        if (failure) reject(failure)
        else if (ready) resolve()
        else { wakeReady = resolve; rejectReady = reject }
      })
      fs.mkdirTree(WORK)
      fs.chdir(WORK)
      if (request.kind === 'blank') {
        const blankPath = '/work/blank.vsp3'
        await call('snapshot', blankPath)
        const blank = new Uint8Array(fs.readFile(blankPath))
        if (!blank.byteLength) throw new Error('OpenVSP produced an empty .vsp3 for a new model')
        const geoms = await call<{ geoms: unknown[] }>('model')
        const geometry_types = await call<string[]>('geomTypes')
        return { bytes: blank, snapshotSha256: await sha256(blank), geometry_types,
          geometry_count: (geoms as { geoms: unknown[] }).geoms.length }
      }
      fs.writeFile(`${BASE}.vsp3`, bytes)
      const opened = await call<{ ok: boolean }>('readFile', `${BASE}.vsp3`)
      if (!opened?.ok) throw new Error('OpenVSP could not open the frozen snapshot')
      if (request.kind === 'design') return await build(request.operations)
      if (request.kind === 'inspect') return await inspect(request.query)
      if (request.kind === 'preview') return await preview()
      const { conditions, settings = {} } = request
      await call('setVspFileName', `${BASE}.vsp3`)
      const container = await sweepSettingContainer()
      for (const [key, value] of Object.entries(settings)) {
        if (!sweepConfigKeys.includes(key) || !finite(value)) throw new Error(`Unsupported VSPAERO override ${key}`)
        const parm = await settingParm(container, key)
        if ((parm.lower !== null && value < parm.lower) || (parm.upper !== null && value > parm.upper) ||
            (key === 'WakeNumIter' && !Number.isInteger(value))) throw new Error(`Outside native VSPAERO limits: ${key}`)
      }
      const slices = await call<number>('liveParmSet', container, 'VSPAERO\x1fCpSliceFlag', 0)
      if (slices !== 0) throw new Error('OpenVSP could not disable Cp slicing for this sweep')

      const sweepInputs = await bindInputs(SWEEP, (inputs) => {
        if (inputs.UseModeFlag !== 0 || inputs.CGUseModeFlag !== 0) {
          throw new Error('Isolated alpha sweeps require VSPAERO geometry and CG sets instead of modes')
        }
        if (inputs.PropBladesMode !== 0 || inputs.UnsteadyType !== 0 || inputs.NoiseCalcFlag !== 0) {
          throw new Error('Isolated alpha sweeps require the captured steady, static-blade VSPAERO configuration')
        }
        if ((settings.Sref !== undefined || settings.bref !== undefined || settings.cref !== undefined) && inputs.RefFlag !== 0) {
          throw new Error('Explicit reference dimensions require captured manual reference mode')
        }
        if (settings.WakeNumIter !== undefined && inputs.FixedWakeFlag !== 0) {
          throw new Error('A wake iteration override is not effective when the captured model uses a fixed wake')
        }
        return {
          ...settings,
          NCPU: 1, UseModeFlag: 0, StopBeforeRun: 0, RedirectFile: '',
          AlphaStart: conditions.alpha_start_deg, AlphaEnd: conditions.alpha_end_deg, AlphaNpts: conditions.alpha_points,
          BetaEnd: settings.BetaStart ?? inputs.BetaStart, BetaNpts: 1, MachEnd: settings.MachStart ?? inputs.MachStart, MachNpts: 1,
          ReCrefEnd: settings.ReCref ?? inputs.ReCref, ReCrefNpts: 1,
        }
      })
      const geometryInputs = await bindInputs(MESH, () => ({
        UseModeFlag: 0, GeomSet: sweepInputs.GeomSet, ThinGeomSet: sweepInputs.ThinGeomSet, Symmetry: sweepInputs.Symmetry,
      }))
      const meshId = await call<string>('liveAnalysisRun', MESH)
      if (!meshId) throw new Error('OpenVSP did not return VSPAERO geometry results')
      const mesh = new Uint8Array(fs.readFile(`${BASE}.vspgeom`))
      if (!mesh.byteLength) throw new Error('OpenVSP generated an empty VSPAERO mesh')
      const meshSha256 = await sha256(mesh)
      const rootId = await call<string>('liveAnalysisRun', SWEEP)
      if (!rootId || launch?.code !== 0 || !version) throw new Error('VSPAERO did not finish with a verifiable solver result')
      if (await call('liveResultName', rootId) !== 'VSPAERO_Wrapper') throw new Error('Unexpected VSPAERO result root')
      const { value: children } = await call<{ value: string[] }>('liveResultValues', rootId, 'ResultsVec')
      if (!Array.isArray(children) || !children.length || new Set(children).size !== children.length) {
        throw new Error('VSPAERO result root is missing unique child results')
      }
      const childNames = await Promise.all(children.map(async (id) => ({ id, name: await call('liveResultName', id) })))
      const histories = childNames.filter((child) => child.name === 'VSPAERO_History')
      const polars = childNames.filter((child) => child.name === 'VSPAERO_Polar')
      const count = conditions.alpha_points
      if (histories.length !== count || polars.length !== 1) throw new Error('VSPAERO returned an incomplete alpha sweep')

      function setupValues(key: string) {
        const entries = launch!.setup.split('\n').filter((line) => line.startsWith(`${key} = `))
        if (entries.length !== 1) throw new Error(`Missing or ambiguous VSPAERO setup setting ${key}`)
        return entries[0].slice(key.length + 3).split(',').map((text) => {
          const value = Number(text)
          if (!text.trim() || !finite(value)) throw new Error(`Invalid VSPAERO setup setting ${key}`)
          return value
        })
      }
      function scalarSetup(key: string) {
        const values = setupValues(key)
        if (values.length !== 1) throw new Error(`Expected one VSPAERO setup value for ${key}`)
        return values[0]
      }
      const requestedAlpha = Array.from({ length: count }, (_, index) => conditions.alpha_start_deg + index * (
        count === 1 ? 0 : (conditions.alpha_end_deg - conditions.alpha_start_deg) / (count - 1)
      ))
      const setupAlpha = setupValues('AoA')
      const setupMach = scalarSetup('Mach'), setupBeta = scalarSetup('Beta'), setupReynolds = scalarSetup('ReCref')
      if (setupAlpha.length !== count || setupAlpha.some((alpha, index) => !near(alpha, requestedAlpha[index], 1e-10)) ||
          setupMach !== sweepInputs.MachStart || setupBeta !== sweepInputs.BetaStart || setupReynolds !== sweepInputs.ReCref) {
        throw new Error('VSPAERO setup did not match the requested flow conditions')
      }
      const setupReference = {
        sref: scalarSetup('Sref'), bref: scalarSetup('Bref'), cref: scalarSetup('Cref'),
        xcg: scalarSetup('X_cg'), ycg: scalarSetup('Y_cg'), zcg: scalarSetup('Z_cg'),
      }
      const setupChecks = { Vinf: 'Vinf', Rho: 'Rho', Sref: 'Sref', bref: 'Bref', cref: 'Cref',
        Xcg: 'X_cg', Ycg: 'Y_cg', Zcg: 'Z_cg' } as const
      for (const [key, field] of Object.entries(setupChecks)) {
        const requested = settings[key as keyof SweepSettings]
        if (requested !== undefined && scalarSetup(field) !== requested) {
          throw new Error(`Effective VSPAERO setup did not match the ${key} override`)
        }
      }
      const setupWake = scalarSetup('WakeIters')
      if (setupWake !== (sweepInputs.FixedWakeFlag ? 0 : sweepInputs.WakeNumIter)) {
        throw new Error('VSPAERO setup did not match the captured wake settings')
      }

      const polar = await fields(polars[0].id, ['Alpha', 'Beta', 'Mach', 'Re_1e6', 'CLtot', 'CDtot', 'CMytot', 'L_D'])
      if (Object.values(polar).some((column) => column.length !== count)) throw new Error('VSPAERO polar is incomplete')
      const rows = await Promise.all(histories.map(async ({ id }) => {
        // One diverged case must not throw away the whole sweep: read the numeric columns
        // leniently and mark the case invalid, so the caller can report it as unusable.
        let h: Record<string, number[]>
        try {
          h = await fields(id, ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_ReCref_', 'FC_Sref_', 'FC_Bref_', 'FC_Cref_',
            'FC_Xcg_', 'FC_Ycg_', 'FC_Zcg_', 'WakeIter', 'CLtot', 'CDtot', 'CMytot', 'L/D',
            'log10( L2Residual )', 'log10( MaxResidual )'])
        } catch (error) {
          const detail = error instanceof Error ? error.message : String(error)
          if (!/non-finite/.test(detail)) throw error
          const header = await fields(id, ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_ReCref_'])
          return {
            alpha_deg: header.FC_AoA_[0], beta_deg: header.FC_Beta_[0], mach: header.FC_Mach_[0],
            reynolds: header.FC_ReCref_[0], cl: NaN, cd: NaN, cmy: NaN, ld: NaN,
            log10_l2_residual: NaN, log10_max_residual: NaN, wake_iteration: 0, history_id: id,
            invalid: 'VSPAERO produced a non-finite coefficient for this case',
          }
        }
        const index = h.WakeIter.length - 1
        if (['CLtot', 'CDtot', 'CMytot', 'L/D', 'log10( L2Residual )', 'log10( MaxResidual )'].some((key) => h[key].length !== index + 1) ||
            h.WakeIter.some((iteration, i) => !Number.isInteger(iteration) || (i > 0 && iteration <= h.WakeIter[i - 1]))) {
          throw new Error('VSPAERO history has incomplete or invalid iteration data')
        }
        for (const [field, key] of [['FC_Sref_', 'sref'], ['FC_Bref_', 'bref'], ['FC_Cref_', 'cref']] as const) {
          if (h[field].length !== 1 || h[field][0] <= 0 || !near(h[field][0], setupReference[key], 1e-7)) {
            throw new Error('VSPAERO history reference quantities differ from the solver setup')
          }
        }
        for (const [field, key] of [['FC_Xcg_', 'xcg'], ['FC_Ycg_', 'ycg'], ['FC_Zcg_', 'zcg']] as const) {
          // The history header writes 7 decimal places. Keep the full setup precision in the result.
          if (h[field].length !== 1 || !near(h[field][0], setupReference[key], 1e-7)) {
            throw new Error('VSPAERO history moment center differs from the solver setup')
          }
        }
        // The history header stores angles as float and writes 7 decimal places.
        // VSPAERO raises small Mach internally; the polar may retain the setup value.
        const historyMach = h.FC_Mach_[0]
        const smallMach = setupMach < 0.001 && near(historyMach, 0.001, 1e-7)
        if (!near(h.FC_Beta_[0], setupBeta, 2e-5) || (!near(historyMach, setupMach, 1e-7) && !smallMach) ||
            h.FC_ReCref_[0] !== setupReynolds) throw new Error('VSPAERO history flow conditions differ from the solver setup')
        return {
          alpha_deg: h.FC_AoA_[0], beta_deg: h.FC_Beta_[0], mach: historyMach, reynolds: h.FC_ReCref_[0],
          cl: h.CLtot[index], cd: h.CDtot[index], cmy: h.CMytot[index], ld: h['L/D'][index],
          log10_l2_residual: h['log10( L2Residual )'][index], log10_max_residual: h['log10( MaxResidual )'][index],
          wake_iteration: h.WakeIter[index], history_id: id,
        }
      }))
      rows.sort((left, right) => left.alpha_deg - right.alpha_deg)
      const polarAlphas = polar.Alpha.map((alpha, index) => ({ alpha, index })).sort((left, right) => left.alpha - right.alpha)
      for (let i = 0; i < count; i++) {
        const { alpha, index } = polarAlphas[i]
        if (!near(rows[i].alpha_deg, requestedAlpha[i], 2e-5) || !near(alpha, requestedAlpha[i], 2e-5) ||
            !near(polar.Beta[index], setupBeta, 2e-5) || !near(polar.Mach[index], setupMach, 1e-6) ||
            !near(polar.Re_1e6[index] * 1e6, setupReynolds, 1) ||
            (i > 0 && (rows[i].alpha_deg <= rows[i - 1].alpha_deg || alpha <= polarAlphas[i - 1].alpha))) {
          throw new Error('VSPAERO results did not cover the requested alpha grid')
        }
        // An invalid case has no meaningful moment to cross-check against the polar.
        if (Number.isFinite(rows[i].cmy) && !near(rows[i].cmy, polar.CMytot[index], 1e-10)) {
          throw new Error('VSPAERO final history pitching moment differs from the polar')
        }
      }
      return {
        snapshotSha256, modelName: name, rootId, cases: rows, reference: setupReference,
        solver: { exitCode: 0, args: launch.args, setup: launch.setup, version, meshSha256 },
        geometryInputs, sweepInputs,
      }
    } finally {
      clearInterval(timer)
      active?.terminate()
      // The caller terminates this worker and the OpenVSP pthread workers it owns.
    }
  }
}
