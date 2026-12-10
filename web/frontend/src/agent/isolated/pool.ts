import type { IsolatedResult, WorkerRequest, WorkerResponse, NativeProgress } from './types'
import type { ChildCommand, ChildKind, ChildReply } from './childWorkers'

const MAX_QUEUED_SNAPSHOT_BYTES = 64 * 1024 * 1024

/** Controlled coarse-grained concurrency bound to avoid browser WASM OOM. */
export function defaultIsolatedConcurrency(
  cores = typeof navigator !== 'undefined' ? navigator.hardwareConcurrency : 2,
): number {
  const usable = Number.isFinite(cores) && cores > 0 ? cores : 2
  return Math.min(4, Math.max(1, Math.floor(usable / 2)))
}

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

type Slot = {
  worker?: Worker
  lane?: WorkerPolicy['lane']
  active?: Lease
  idle?: ReturnType<typeof setTimeout>
  jobs: number
  children: Map<number, Worker>
}

/** Bounded pool of warm isolated native engine workers.
 * Supports controlled coarse-grained concurrency (capped at min(4, floor(cores/2))) for
 * independent isolated analyses/candidates while keeping strict lane isolation and memory bounds.
 * Aborting an active operation kills only that slot's Worker and its native threads.
 * A failed native job never returns a potentially dirty engine to the pool.
 */
export class IsolatedEnginePool {
  private readonly slots: Slot[]
  private queue: Lease[] = []

  private readonly create: () => Worker
  private readonly idleMs: number
  private readonly createChild?: (kind: ChildKind) => Worker
  private readonly recycleAfter: number
  constructor(
    create: () => Worker,
    idleMs = 60_000,
    createChild?: (kind: ChildKind) => Worker,
    recycleAfter = 24,
    maxConcurrency = 1,
  ) {
    this.create = create
    this.idleMs = idleMs
    this.createChild = createChild
    this.recycleAfter = Math.max(1, Math.floor(recycleAfter))
    const count = Math.min(4, Math.max(1, Math.floor(maxConcurrency)))
    this.slots = Array.from({ length: count }, () => ({ jobs: 0, children: new Map() }))
  }

  get concurrency(): number {
    return this.slots.length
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
    for (const slot of this.slots) {
      if (slot.active) this.finish(slot, undefined, error)
      this.retire(slot)
    }
    for (const lease of this.queue.splice(0)) {
      this.cleanup(lease)
      lease.reject(error)
    }
  }

  private cleanup(lease: Lease) {
    clearTimeout(lease.timer)
    lease.signal?.removeEventListener('abort', lease.abort)
  }

  private retire(slot: Slot) {
    clearTimeout(slot.idle)
    slot.idle = undefined
    slot.worker?.terminate()
    for (const child of slot.children.values()) child.terminate()
    slot.children.clear()
    slot.worker = undefined
    slot.lane = undefined
    slot.jobs = 0
  }

  private cancel(lease: Lease, error: unknown) {
    const slot = this.slots.find(item => item.active === lease)
    if (slot) {
      this.finish(slot, undefined, error)
      this.pump()
    } else {
      this.queue = this.queue.filter(item => item !== lease)
      this.cleanup(lease)
      lease.reject(error)
    }
  }

  private finish(slot: Slot, result?: IsolatedResult, error?: unknown) {
    const lease = slot.active
    if (!lease) return
    slot.active = undefined
    this.cleanup(lease)
    if (error !== undefined) {
      this.retire(slot)
      lease.reject(error)
    } else {
      slot.jobs++
      lease.resolve(result!)
      // Native heaps cannot shrink. Bound retention even after successful jobs.
      if (slot.jobs >= (lease.policy?.recycleAfter ?? this.recycleAfter)) this.retire(slot)
    }
  }

  private pickSlot(lane: WorkerPolicy['lane'] | undefined): Slot | undefined {
    const free = this.slots.filter(slot => !slot.active)
    if (!free.length) return undefined
    // Prefer an already-warm worker on the same lane, then an unused slot, then any idle slot.
    return (
      free.find(slot => slot.worker && slot.lane === lane)
      ?? free.find(slot => !slot.worker)
      ?? free[0]
    )
  }

  private pump() {
    while (this.queue.length > 0) {
      const pythonBusy = this.slots.some(slot => slot.active?.request.kind === 'python')
      // Pyodide carries ~150 MiB per sandbox; keep python jobs serialized across slots
      // while allowing non-python inspect/render/analysis jobs behind them to proceed.
      let dispatched = false
      for (let i = 0; i < this.queue.length; i += 1) {
        const candidate = this.queue[i]
        if (candidate.request.kind === 'python' && pythonBusy) continue
        const slot = this.pickSlot(candidate.policy?.lane)
        if (!slot) continue
        this.queue.splice(i, 1)
        this.dispatch(slot, candidate)
        dispatched = true
        break
      }
      if (!dispatched) break
    }
    for (const slot of this.slots) {
      if (!slot.active && slot.worker && !slot.idle) {
        slot.idle = setTimeout(() => this.retire(slot), this.idleMs)
      }
    }
  }

  private dispatch(slot: Slot, lease: Lease) {
    clearTimeout(slot.idle)
    slot.idle = undefined
    if (slot.worker && slot.lane !== lease.policy?.lane) this.retire(slot)
    slot.lane = lease.policy?.lane
    slot.active = lease
    clearTimeout(lease.timer)
    lease.timer = setTimeout(() => this.cancel(lease, new Error('Isolated job deadline exceeded')), lease.timeoutMs)
    try {
      const worker = slot.worker ??= this.create()
      worker.onmessage = ({ data }: MessageEvent<WorkerResponse | ChildCommand>) => {
        if (worker !== slot.worker) return
        if ('channel' in data && data.channel === 'child') {
          try { this.childCommand(slot, worker, data) }
          catch (error) { this.finish(slot, undefined, error); this.pump() }
          return
        }
        if ('progress' in data) { lease.onProgress?.(data.progress); return }
        if ('error' in data) {
          const error = Object.assign(new Error(data.error), data)
          if (data.retire === false) {
            slot.active = undefined
            this.cleanup(lease)
            slot.jobs += 1
            if (slot.jobs >= (lease.policy?.recycleAfter ?? this.recycleAfter)) this.retire(slot)
            lease.reject(error)
          } else this.finish(slot, undefined, error)
        }
        else if ('result' in data) this.finish(slot, data.result)
        this.pump()
      }
      worker.onerror = event => {
        if (worker !== slot.worker) return
        this.finish(slot, undefined, new Error(event.message || 'Isolated engine failed'))
        this.pump()
      }
      worker.onmessageerror = () => {
        if (worker !== slot.worker) return
        this.finish(slot, undefined, new Error('Could not read isolated results'))
        this.pump()
      }
      worker.postMessage(lease.request, [lease.request.bytes.buffer])
    } catch (error) {
      this.finish(slot, undefined, error)
      this.pump()
    }
  }

  private childCommand(slot: Slot, owner: Worker, command: ChildCommand) {
    if (!Number.isSafeInteger(command.id) || command.id < 1) throw new Error('Invalid child worker identity')
    if (command.type === 'open') {
      if (!slot.active || !this.createChild || slot.children.has(command.id) || slot.children.size >= 2 ||
          !['python', 'program'].includes(command.kind)) throw new Error('Invalid child worker creation')
      const child = this.createChild(command.kind)
      slot.children.set(command.id, child)
      const reply = (message: ChildReply) => {
        if (slot.worker !== owner) return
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
      slot.children.get(command.id)?.terminate()
      slot.children.delete(command.id)
    } else {
      const child = slot.children.get(command.id)
      if (!child || !slot.active) throw new Error('Child worker is unavailable')
      child.postMessage(command.data, command.transfer ?? [])
    }
  }
}
