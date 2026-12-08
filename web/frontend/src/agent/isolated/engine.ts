import type { EngineMessage, FileCopy, ProcessRequest, VspModule } from './engineTypes'
import type { WorkerRequest, NativeProgress } from './types'
import { BASE, WORK, packet } from './utils'
import type { ChildKind } from './childWorkers'
import { createPollLoop } from './pollLoop'
import { ProgramOutputGuard } from '../../lib/programOutputGuard'
import { ProgramDiagnostics } from './programDiagnostics'
export async function createEngine(request: WorkerRequest, createChild?: (kind: ChildKind) => Worker) {
  const { assets } = request
  let pythonStudy = false
  let onProgress: ((progress: NativeProgress) => void) | undefined
  const wasmUrl = new URL('wasm/vsp_worker.js', assets).href
  const { default: createVspModule } = (await import(/* @vite-ignore */ wasmUrl)) as {
    default: (options: {
      print: () => void
      printErr: () => void
      onAbort: (reason: unknown) => void
    }) => Promise<VspModule>
  }
  let failure: Error | undefined
  const vsp = await createVspModule({
    print: () => {},
    printErr: () => {},
    onAbort: (reason) => {
      failure = new Error(`OpenVSP aborted: ${String(reason)}`)
    },
  })
  const fs = vsp.FS
  let active: Worker | undefined
  let ready = false,
    nextId = 1
  let launch: { args: string[]; setup: string; code?: number } | undefined
  let version = ''
  let launches = 0
  let solverLimit = 40
  let setupGuard: ((setup: string) => void) | undefined
  let nativeTrim: { required_cl: number; iterations: number; tolerance: number } | undefined
  const pending = new Map<
    number,
    { resolve(value: unknown): void; reject(error: Error): void; op: string }
  >()
  let wakeReady: (() => void) | undefined
  let rejectReady: ((error: Error) => void) | undefined

  function fail(error: unknown) {
    failure = error instanceof Error ? error : new Error(String(error))
    pollLoop.stop()
    rejectReady?.(failure)
    for (const request of pending.values()) request.reject(failure)
    pending.clear()
  }

  function requestOptions() {
    return request.kind === 'native_analysis' ? request.options.settings : undefined
  }

  function spawn(request: ProcessRequest) {
    const { id, cwd } = request
    let { args } = request
    // Python studies may launch sequential bounded solves. Never allow two
    // simultaneous children or arbitrary program paths/arguments.
    const base = args?.[args.length - 1]
    if (launches >= solverLimit) {
      vsp.processExit(id, 127)
      throw new Error(`SOLVER_BUDGET_EXHAUSTED: used ${launches} of ${solverLimit} authorized launches`)
    }
    if (
      active || (launch && !pythonStudy) ||
      request.t !== 'spawn' ||
      !/^vspaero(?:\.exe)?$/i.test(request.cmd?.split('/').pop() ?? '') ||
      cwd !== WORK ||
      !args || (args.length !== 3 && args.length !== 4) ||
      args[0] !== '-omp' ||
      args[1] !== '1' ||
      !base || (pythonStudy ? !/^\/work\/[\w-]+$/.test(base) : base !== BASE) || (args.length === 4 && !['-stab','-acstab','-adjoint','-pstab','-qstab','-rstab'].includes(args[2]))
    ) {
      vsp.processExit(id, 127)
      throw new Error(`Unexpected external process during isolated VSPAERO sweep: ${JSON.stringify({ cmd: request.cmd, args, cwd, active: !!active, pythonStudy })}`)
    }
    const trim = nativeTrim
    nativeTrim = undefined
    if (trim) {
      try {
        if (!pythonStudy || args.length !== 3) throw new Error('Native trim requires one ordinary isolated sweep')
        const path = `${base}.vspaero`
        let setup = fs.readFile(path, { encoding: 'utf8' })
        for (const axis of ['Mach', 'AoA', 'Beta', 'ReCref']) {
          const values = setup.split('\n').filter(line => line.startsWith(`${axis} = `))
          if (values.length !== 1 || values[0].split('=')[1].split(',').length !== 1) throw new Error('Native trim requires a single flight case')
        }
        for (const [key, value] of Object.entries({ TrimNumberOfIterations: trim.iterations, TrimCLRequired: trim.required_cl, TrimTolerance: trim.tolerance })) {
          setup = setup.replace(new RegExp(`^${key}\\s*=.*$`, 'gm'), '') + `\n${key} = ${value}\n`
        }
        fs.writeFile(path, new TextEncoder().encode(setup))
        args = ['-omp', '1', '-trim', base!]
      } catch (error) {
        // The Python study is waiting on this process ID. Without an explicit
        // exit it would hang after a malformed trim setup or launch request.
        vsp.processExit(id, 127)
        throw error
      }
    }
    const requestSettings = requestOptions()
    const process = {
      args,
      setup: fs.readFile(`${base}.vspaero`, { encoding: 'utf8' }),
      code: undefined as number | undefined,
    }
    try { setupGuard?.(process.setup) }
    catch (error) { vsp.processExit(id, 127); throw error }
    launches++
    launch = process
    const outputGuard = new ProgramOutputGuard()
    const diagnostics = new ProgramDiagnostics()
    const program = createChild?.('program') ?? new Worker(new URL('program.worker.js', assets), {
      type: 'module',
    })
    active = program
    onProgress?.({ stage: 'solver', solver_launches: launches })
    const files: FileCopy[] = []
    for (const filename of fs.readdir(WORK)) {
      if (filename === '.' || filename === '..') continue
      const path = `${WORK}/${filename}`
      if (path.endsWith('.vsp3') || !fs.isFile(fs.stat(path).mode)) continue
      // Old result files must never satisfy a subsequent solve's output gate.
      if (['.history', '.polar', '.stab', '.aerocenter.stab', '.adjoint.stab', '.pstab', '.qstab', '.rstab', '.trim', '.lod', '.adb', '.adb.cases'].some(suffix => path === base + suffix)) continue
      files.push({ path, data: new Uint8Array(fs.readFile(path)) })
    }
    const exit = (code: number) => {
      process.code = code
      program.terminate()
      active = undefined
      vsp.processExit(id, code)
      if (code !== 0)
        fail(new Error(`VSPAERO exited ${code}: ${diagnostics.summary(process.setup, requestSettings)}`))
    }
    program.onerror = (event) => fail(new Error(event.message || 'VSPAERO program worker failed'))
    program.onmessageerror = () => fail(new Error('Could not read VSPAERO program output'))
    program.onmessage = ({
      data,
    }: MessageEvent<
      { type: 'out'; text: string } | { type: 'exit'; code: number; files: FileCopy[] }
    >) => {
      try {
        if (data.type === 'out') {
          if (!outputGuard.push(data.text)) {
            diagnostics.push(`\n${outputGuard.error('VSPAERO').message}\n`)
            exit(125)
            return
          }
          version ||= /VSPAERO v\.([^\s]+)/.exec(data.text)?.[1] ?? ''
          diagnostics.push(data.text)
          onProgress?.({ stage: 'solver_output', solver_launches: launches, detail: data.text.trim().slice(-240) })
          vsp.processOutput(id, data.text)
        } else if (data.type === 'exit') {
          if (data.code === 0) {
            const suffix = ({ '-stab': '.stab', '-acstab': '.aerocenter.stab', '-adjoint': '.adjoint.stab', '-pstab': '.pstab', '-qstab': '.qstab', '-rstab': '.rstab', '-trim': '.trim' } as Record<string, string>)[args[2]] ?? '.polar'
            const required = new Set([`${base}.history`, base + suffix])
            let outputSize = 0
            for (const output of data.files) {
              if (!output.data.byteLength) continue
              outputSize += output.data.byteLength
              if (outputSize > 128 * 1024 * 1024) throw new Error('VSPAERO output exceeds 128 MiB')
              if (required.delete(output.path) || ['.lod','.adb','.adb.cases','.polar'].some(suffix => output.path === base + suffix))
                fs.writeFile(output.path, output.data)
            }
            if (required.size)
              throw new Error('VSPAERO did not produce the required nonempty history and polar/stability files')
          }
          exit(data.code)
        }
      } catch (error) {
        fail(error)
      }
    }
    program.postMessage(
      { cmd: 'vspaero', args, cwd: WORK, dirs: [WORK], files },
      files.map((file) => file.data.buffer),
    )
  }

  function drain(): boolean {
    try {
      if (failure) throw failure
      const batch = JSON.parse(vsp.take()) as {
        out: EngineMessage[]
        proc: ProcessRequest[]
      }
      const progressed = batch.out.length > 0 || batch.proc.length > 0
      for (const request of batch.proc) spawn(request)
      for (const message of batch.out) {
        if (message.type === 'engine_ready') {
          ready = true
          waitingReady = false
          wakeReady?.()
        }
        if (message.t !== 'result' || message.id === undefined) continue
        const request = pending.get(message.id)
        if (!request) continue
        pending.delete(message.id)
        if (message.ok && message.bin) {
          try {
            const bytes = vsp.takeBinary(message.id)
            if (!bytes || bytes.byteLength < 8)
              throw new Error('OpenVSP did not return a native mesh')
            request.resolve(bytes)
          } catch (error) {
            request.reject(error instanceof Error ? error : new Error(String(error)))
          }
        } else if (message.ok) request.resolve(message.value)
        else {
          // A guarded native write reports why it refused. `different` carries the
          // effective value, which the caller can treat as VSP recomputing a derived
          // parameter instead of a failed build.
          const error = new Error(
            `${request.op}: ${message.error ?? 'OpenVSP request failed'}`,
          ) as Error & {
            outcome?: string
            actual?: unknown
          }
          error.outcome = typeof message.outcome === 'string' ? message.outcome : undefined
          error.actual = message.actual
          request.reject(error)
        }
      }
      return progressed
    } catch (error) {
      fail(error)
      return false
    }
  }
  // Native calls are synchronous on the engine thread: the Python worker blocks in
  // Atomics.wait until this thread drains the result. A fixed interval therefore
  // adds its full period to every call. Drive take() from a MessageChannel task
  // instead, which yields without the timer clamp, and back off once the queue
  // stays empty during a long solve.
  const channel = new MessageChannel()
  let channelTask: (() => void) | undefined
  let disposed = false
  let waitingReady = false
  channel.port1.onmessage = () => {
    const task = channelTask
    channelTask = undefined
    task?.()
  }
  const pollLoop = createPollLoop({
    poll: drain,
    busy: () =>
      !failure && !disposed && (pending.size > 0 || waitingReady || !ready),
    queue: (task) => {
      channelTask = task
      channel.port2.postMessage(0)
    },
  })

  function call<T>(op: string, a = '', b = '', value = 0) {
    return new Promise<T>((resolve, reject) => {
      if (failure) return reject(failure)
      const id = nextId++
      pending.set(id, { resolve: (result) => resolve(result as T), reject, op })
      vsp.call(id, op, a, b, value)
      pollLoop.wake()
    })
  }
  pollLoop.start()

  return {
    fs,
    call,
    setProgress(callback: typeof onProgress) { onProgress = callback },
    prepareNativeTrim(raw: string) {
      const cfg = JSON.parse(raw) as { required_cl: number; iterations: number; tolerance: number }
      if (!pythonStudy || active || nativeTrim || !Number.isInteger(cfg.iterations) || cfg.iterations < 1 || cfg.iterations > 8 || !Number.isFinite(cfg.required_cl) || cfg.required_cl <= 0 || cfg.required_cl > 5 || !Number.isFinite(cfg.tolerance) || cfg.tolerance <= 0 || cfg.tolerance > .01) throw new Error('Invalid native trim request')
      nativeTrim = cfg
      return true
    },
    get solverLaunches() { return launches },
    get launch() {
      return launch
    },
    get version() {
      return version
    },
    get healthy() {
      return failure === undefined
    },
    ready: () =>
      new Promise<void>((resolve, reject) => {
        if (failure) reject(failure)
        else if (ready) resolve()
        else {
          waitingReady = true
          wakeReady = resolve
          rejectReady = reject
          pollLoop.wake()
        }
      }),
    setSetupGuard(guard: (setup: string) => void) { setupGuard = guard },
    async reset(python = false, maxSolverLaunches = 40) {
      if (!Number.isInteger(maxSolverLaunches) || maxSolverLaunches < 0 || maxSolverLaunches > 40) throw new Error('Invalid solver launch budget')
      solverLimit = maxSolverLaunches
      nativeTrim = undefined
      setupGuard = undefined
      if (active || pending.size) throw new Error('Cannot reset an active native engine')
      pythonStudy = python
      launch = undefined
      launches = 0
      version = ''
      // GearGeom's upstream destructor does not release its Bogie containers.
      // Release them while their owning GEAR is still addressable, so pooled
      // snapshot reloads do not remap otherwise stable native container IDs.
      const previous = await call<{ geoms: { id: string; type: string }[] }>('model')
      for (const geom of previous.geoms) if (geom.type.toUpperCase() === 'GEAR') {
        await call('liveApi', 'DelAllBogies', `s\x1f${packet(geom.id)}`)
        const remaining = await call<string[]>('liveApi', 'GetAllBogies', `Vs\x1f${packet(geom.id)}`)
        if (remaining.length) throw new Error('Native GEAR bogie cleanup failed before snapshot reset')
      }
      await call('newModel')
      await call('liveDeleteAllResults')
      fs.chdir('/')
      const remove = (path: string) => {
        if (fs.isFile(fs.stat(path).mode)) fs.unlink(path)
        else {
          for (const name of fs.readdir(path)) {
            if (name !== '.' && name !== '..') remove(`${path}/${name}`)
          }
          fs.rmdir(path)
        }
      }
      fs.mkdirTree(WORK)
      for (const name of fs.readdir(WORK)) {
        if (name !== '.' && name !== '..') remove(`${WORK}/${name}`)
      }
    },
    dispose() {
      disposed = true
      pollLoop.stop()
      channel.port1.close()
      channel.port2.close()
      active?.terminate()
      // Emscripten threads keep their linear-memory views alive until the
      // runtime releases them. Ask it explicitly before the worker is retired.
      try {
        ;(vsp as VspModule & { PThread?: { terminateAllThreads?: () => void } }).PThread?.terminateAllThreads?.()
      } catch { /* the worker is going away regardless */ }
    },
  }
}
export type IsolatedEngine = Awaited<ReturnType<typeof createEngine>>
