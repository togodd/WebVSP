import type { IsolatedResult, WorkerRequest, WorkerResponse, NativeProgress } from './types'
import type { ChildCommand, ChildKind, ChildReply } from './childWorkers'

const MAX_QUEUED_SNAPSHOT_BYTES = 64 * 1024 * 1024

type WorkerPolicy = { lane: 'design' | 'solver'; recycleAfter: number }

type Lease = {
  request: WorkerRequest
  resolve(result: IsolatedResult): void
  reject(error: unknown): void
  signal?: AbortSignal
  abort(): void
  timer: ReturnType<typeof setTimeout>
  timeoutMs: number
  onProgress?: (progress: NativeProgress) => void
  policy?: WorkerPolicy
}

/** One warm native engine per lane. Execution deadlines start only after dispatch; queue waits are separately bounded.
 * Aborting an active operation kills the whole Worker and its native threads.
 * A failed native job never returns a potentially dirty engine to the pool.
 */
export class IsolatedEnginePool {
  private worker?: Worker
  private lane?: WorkerPolicy['lane']
  private active?: Lease
  private queue: Lease[] = []
  private idle?: ReturnType<typeof setTimeout>
  private jobs = 0
  private children = new Map<number, Worker>()

  private readonly create: () => Worker
  private readonly idleMs: number
  private readonly createChild?: (kind: ChildKind) => Worker
  private readonly recycleAfter: number
  constructor(create: () => Worker, idleMs = 60_000, createChild?: (kind: ChildKind) => Worker, recycleAfter = 24) {
    this.create = create
    this.idleMs = idleMs
    this.createChild = createChild
    this.recycleAfter = Math.max(1, Math.floor(recycleAfter))
  }

  run(request: WorkerRequest, timeoutMs: number, signal?: AbortSignal, onProgress?: (progress: NativeProgress) => void, policy?: WorkerPolicy): Promise<IsolatedResult> {
    signal?.throwIfAborted()
    if (this.queue.length >= 16) return Promise.reject(new Error('Isolated engine queue is full'))
    const queuedBytes = this.queue.reduce((total, lease) => total + lease.request.bytes.byteLength, 0)
    if (queuedBytes + request.bytes.byteLength > MAX_QUEUED_SNAPSHOT_BYTES)
      return Promise.reject(new Error('Isolated snapshot queue exceeds 64 MiB'))
    return new Promise((resolve, reject) => {
      const lease: Lease = {
        request, resolve, reject, signal, onProgress, policy,
        abort: () => this.cancel(lease, signal?.reason ?? new DOMException('Isolated job cancelled', 'AbortError')),
        timeoutMs, timer: setTimeout(() => this.cancel(lease, new Error('Isolated engine queue deadline exceeded')), 240_000),
      }
      signal?.addEventListener('abort', lease.abort, { once: true })
      this.queue.push(lease)
      this.pump()
    })
  }

  dispose() {
    const error = new Error('Isolated engine pool closed')
    if (this.active) this.finish(undefined, error)
    for (const lease of this.queue.splice(0)) {
      this.cleanup(lease)
      lease.reject(error)
    }
    this.retire()
  }

  private cleanup(lease: Lease) {
    clearTimeout(lease.timer)
    lease.signal?.removeEventListener('abort', lease.abort)
  }

  private retire() {
    clearTimeout(this.idle)
    this.worker?.terminate()
    for (const child of this.children.values()) child.terminate()
    this.children.clear()
    this.worker = undefined
    this.lane = undefined
    this.jobs = 0
  }

  private cancel(lease: Lease, error: unknown) {
    if (lease === this.active) {
      this.finish(undefined, error)
      this.pump()
    } else {
      this.queue = this.queue.filter(item => item !== lease)
      this.cleanup(lease)
      lease.reject(error)
    }
  }

  private finish(result?: IsolatedResult, error?: unknown) {
    const lease = this.active
    if (!lease) return
    this.active = undefined
    this.cleanup(lease)
    if (error !== undefined) {
      this.retire()
      lease.reject(error)
    } else {
      this.jobs++
      lease.resolve(result!)
      // Native heaps cannot shrink. Bound retention even after successful jobs.
      if (this.jobs >= (lease.policy?.recycleAfter ?? this.recycleAfter)) this.retire()
    }
  }

  private pump() {
    if (this.active) return
    clearTimeout(this.idle)
    const lease = this.queue.shift()
    if (!lease) {
      this.idle = setTimeout(() => this.retire(), this.idleMs)
      return
    }
    if (this.worker && this.lane !== lease.policy?.lane) this.retire()
    this.lane = lease.policy?.lane
    this.active = lease
    clearTimeout(lease.timer)
    lease.timer = setTimeout(() => this.cancel(lease, new Error('Isolated job deadline exceeded')), lease.timeoutMs)
    try {
      const worker = this.worker ??= this.create()
      worker.onmessage = ({ data }: MessageEvent<WorkerResponse | ChildCommand>) => {
        if (worker !== this.worker) return
        if ('channel' in data && data.channel === 'child') {
          try { this.childCommand(worker, data) }
          catch (error) { this.finish(undefined, error); this.pump() }
          return
        }
        if ('progress' in data) { lease.onProgress?.(data.progress); return }
        if ('error' in data) {
          const error = new Error(data.error)
          if (Number.isInteger(data.solver_launches) && data.solver_launches! >= 0 && data.solver_launches! <= 40) {
            Object.assign(error, { solver_launches: data.solver_launches })
          }
          if (data.retire === false) {
            // A user-level Python/validation failure leaves the native engine
            // healthy, but repeated retries still grow the Wasm heap. Count the
            // attempt so recycleAfter applies to both success and failure paths.
            this.active = undefined
            this.cleanup(lease)
            this.jobs += 1
            if (this.jobs >= (lease.policy?.recycleAfter ?? this.recycleAfter)) this.retire()
            lease.reject(error)
          } else this.finish(undefined, error)
        }
        else if ('result' in data) this.finish(data.result)
        this.pump()
      }
      worker.onerror = event => {
        if (worker !== this.worker) return
        this.finish(undefined, new Error(event.message || 'Isolated engine failed'))
        this.pump()
      }
      worker.onmessageerror = () => {
        if (worker !== this.worker) return
        this.finish(undefined, new Error('Could not read isolated results'))
        this.pump()
      }
      worker.postMessage(lease.request, [lease.request.bytes.buffer])
    } catch (error) {
      this.finish(undefined, error)
      this.pump()
    }
  }

  private childCommand(owner: Worker, command: ChildCommand) {
    if (!Number.isSafeInteger(command.id) || command.id < 1) throw new Error('Invalid child worker identity')
    if (command.type === 'open') {
      if (!this.active || !this.createChild || this.children.has(command.id) || this.children.size >= 2 ||
          !['python', 'program'].includes(command.kind)) throw new Error('Invalid child worker creation')
      const child = this.createChild(command.kind)
      this.children.set(command.id, child)
      const reply = (message: ChildReply) => {
        if (this.worker !== owner) return
        const data = 'data' in message ? message.data as { files?: Array<{ data?: unknown }> } | null : null
        const files = data?.files
        const transfer = Array.isArray(files)
          ? files.map(file => file.data).filter((buffer): buffer is ArrayBuffer => buffer instanceof ArrayBuffer)
          : []
        if (transfer.length) owner.postMessage(message, transfer)
        else owner.postMessage(message)
      }
      child.onmessage = event => reply({ channel: 'child', id: command.id, type: 'message', data: event.data })
      child.onerror = event => reply({ channel: 'child', id: command.id, type: 'error', message: event.message || 'Child worker failed' })
      child.onmessageerror = () => reply({ channel: 'child', id: command.id, type: 'error', message: 'Invalid child worker message' })
    } else if (command.type === 'close') {
      this.children.get(command.id)?.terminate()
      this.children.delete(command.id)
    } else {
      const child = this.children.get(command.id)
      if (!child || !this.active) throw new Error('Child worker is unavailable')
      child.postMessage(command.data, command.transfer ?? [])
    }
  }
}
