import type { EngineMessage, FileCopy, ProcessRequest, VspModule } from './engineTypes'
import type { WorkerRequest, NativeProgress } from './types'
import { BASE, WORK } from './utils'
import type { ChildKind } from './childWorkers'
import { createPollLoop } from './pollLoop'
import { ProgramOutputGuard } from './programOutputGuard'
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
    return request.kind === 'sweep' ? request.settings
      : request.kind === 'native_analysis' ? request.options.settings : undefined
  }

  function spawn(request: ProcessRequest) {
    const { id, args, cwd } = request
    // Python studies may launch sequential bounded solves. Never allow two
    // simultaneous children or arbitrary program paths/arguments.
    const base = args?.[args.length - 1]
    if (
      active || (launch && !pythonStudy) ||
      request.t !== 'spawn' ||
      !/^vspaero(?:\.exe)?$/i.test(request.cmd?.split('/').pop() ?? '') ||
      cwd !== WORK ||
      !args || (args.length !== 3 && args.length !== 4) ||
      args[0] !== '-omp' ||
      args[1] !== '1' ||
      !base || (pythonStudy ? !/^\/work\/[\w-]+$/.test(base) : base !== BASE) || (args.length === 4 && args[2] !== '-stab') ||
      ++launches > 40
    ) {
      vsp.processExit(id, 127)
      throw new Error(`Unexpected external process during isolated VSPAERO sweep: ${JSON.stringify({ cmd: request.cmd, args, cwd, active: !!active, pythonStudy })}`)
    }
    const requestSettings = requestOptions()
    const process = {
      args,
      setup: fs.readFile(`${base}.vspaero`, { encoding: 'utf8' }),
      code: undefined as number | undefined,
    }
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
      if (['.history', '.polar', '.stab', '.lod', '.adb', '.adb.cases'].some(suffix => path === base + suffix)) continue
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
            const required = new Set([`${base}.history`, `${base}${args.includes('-stab') ? '.stab' : '.polar'}`])
            let outputSize = 0
            for (const output of data.files) {
              if (!output.data.byteLength) continue
              outputSize += output.data.byteLength
              if (outputSize > 128 * 1024 * 1024) throw new Error('VSPAERO output exceeds 128 MiB')
              if (required.delete(output.path) || ['.lod','.adb','.adb.cases'].some(suffix => output.path === base + suffix))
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
    async reset(python = false) {
      if (active || pending.size) throw new Error('Cannot reset an active native engine')
      pythonStudy = python
      launch = undefined
      launches = 0
      version = ''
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
    },
  }
}
export type IsolatedEngine = Awaited<ReturnType<typeof createEngine>>
