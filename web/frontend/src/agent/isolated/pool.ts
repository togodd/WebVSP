import type { IsolatedResult, WorkerRequest, WorkerResponse } from './types'

type Lease = {
  request: WorkerRequest
  resolve(result: IsolatedResult): void
  reject(error: unknown): void
  signal?: AbortSignal
  abort(): void
  timer: ReturnType<typeof setTimeout>
  timeoutMs: number
}

/** One warm native engine per lane. Execution deadlines start only after dispatch; queue waits are separately bounded.
 * Aborting an active operation kills the whole Worker and its native threads.
 * A failed native job never returns a potentially dirty engine to the pool.
 */
export class IsolatedEnginePool {
  private worker?: Worker
  private active?: Lease
  private queue: Lease[] = []
  private idle?: ReturnType<typeof setTimeout>
  private jobs = 0

  private readonly create: () => Worker
  private readonly idleMs: number
  constructor(create: () => Worker, idleMs = 60_000) {
    this.create = create
    this.idleMs = idleMs
  }

  run(request: WorkerRequest, timeoutMs: number, signal?: AbortSignal): Promise<IsolatedResult> {
    signal?.throwIfAborted()
    if (this.queue.length >= 16) return Promise.reject(new Error('Isolated engine queue is full'))
    return new Promise((resolve, reject) => {
      const lease: Lease = {
        request, resolve, reject, signal,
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
    this.worker = undefined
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
      if (this.jobs >= 24) this.retire()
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
    this.active = lease
    clearTimeout(lease.timer)
    lease.timer = setTimeout(() => this.cancel(lease, new Error('Isolated job deadline exceeded')), lease.timeoutMs)
    try {
      const worker = this.worker ??= this.create()
      worker.onmessage = ({ data }: MessageEvent<WorkerResponse>) => {
        if (worker !== this.worker) return
        if ('error' in data) this.finish(undefined, new Error(data.error))
        else this.finish(data.result)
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
}
