import { afterEach, expect, test, vi } from 'vitest'
import { IsolatedEnginePool } from './pool'
import type { WorkerRequest } from './types'

const request = (): WorkerRequest => ({ kind: 'blank', bytes: new Uint8Array(), name: '', assets: 'http://local/' })
const result = { bytes: new Uint8Array([1]), snapshotSha256: 'hash', geometry_types: [], geometry_count: 0 }
class FakeWorker {
  onmessage: ((event: unknown) => void) | null = null
  onerror: ((event: unknown) => void) | null = null
  onmessageerror: (() => void) | null = null
  postMessage = vi.fn()
  terminate = vi.fn()
  answer(value: unknown = { result }) { this.onmessage?.({ data: value }) }
}
afterEach(() => vi.useRealTimers())

test('progress belongs to active lease and does not complete or dispatch queued work', async () => {
  const worker = new FakeWorker(), progress = vi.fn(), next = vi.fn()
  const pool = new IsolatedEnginePool(() => worker as unknown as Worker)
  const first = pool.run(request(),1000,undefined,progress)
  const second = pool.run(request(),1000,undefined,next)
  worker.answer({progress:{stage:'solver',solver_launches:1}})
  expect(progress).toHaveBeenCalledWith({stage:'solver',solver_launches:1})
  expect(next).not.toHaveBeenCalled()
  expect(worker.postMessage).toHaveBeenCalledTimes(1)
  worker.answer(); await first
  worker.answer({progress:{stage:'model'}})
  expect(next).toHaveBeenCalledWith({stage:'model'})
  worker.answer(); await second
  pool.dispose()
})

test('completed worker failures preserve verified solver counts; transport failures do not invent zero', async () => {
  const workers: FakeWorker[] = []
  const pool = new IsolatedEnginePool(() => {
    const worker = new FakeWorker(); workers.push(worker); return worker as unknown as Worker
  })
  const first = pool.run(request(), 1000)
  const checked = expect(first).rejects.toMatchObject({ solver_launches: 0 })
  workers[0].answer({ error: 'Python ValueError', solver_launches: 0 })
  await checked
  const second = pool.run(request(), 1000)
  const unknown = second.catch(error => error)
  workers[1].onerror?.({ message: 'Worker crashed' })
  expect(await unknown).not.toHaveProperty('solver_launches')
  pool.dispose()
})

test('recoverable job failures keep the warm engine and reset it before the next request', async () => {
  const workers: FakeWorker[] = []
  const pool = new IsolatedEnginePool(() => {
    const worker = new FakeWorker(); workers.push(worker); return worker as unknown as Worker
  })
  const first = pool.run(request(), 1000)
  const rejected = expect(first).rejects.toThrow('Python ValueError')
  workers[0].answer({ error: 'Python ValueError', solver_launches: 0, retire: false })
  await rejected
  expect(workers[0].terminate).not.toHaveBeenCalled()
  const second = pool.run(request(), 1000)
  expect(workers[0].postMessage).toHaveBeenCalledTimes(2)
  workers[0].answer()
  await second
  expect(workers).toHaveLength(1)
  pool.dispose()
})

test('successful jobs reuse one worker and never overlap native requests', async () => {
  vi.useFakeTimers()
  const worker = new FakeWorker()
  const create = vi.fn(() => worker as unknown as Worker)
  const pool = new IsolatedEnginePool(create)
  const a = pool.run(request(), 1000)
  const b = pool.run(request(), 1000)
  expect(worker.postMessage).toHaveBeenCalledTimes(1)
  worker.answer()
  await a
  expect(worker.postMessage).toHaveBeenCalledTimes(2)
  worker.answer()
  await b
  expect(create).toHaveBeenCalledTimes(1)
  vi.advanceTimersByTime(60_000)
  expect(worker.terminate).toHaveBeenCalledOnce()
})

test('recycleAfter bounds completed native jobs on one worker', async () => {
  const workers: FakeWorker[] = []
  const pool = new IsolatedEnginePool(() => {
    const worker = new FakeWorker(); workers.push(worker); return worker as unknown as Worker
  }, 60_000, undefined, 2)
  const first = pool.run(request(), 1000)
  workers[0].answer()
  await first
  const second = pool.run(request(), 1000)
  workers[0].answer()
  await second
  expect(workers[0].terminate).toHaveBeenCalledOnce()
  const third = pool.run(request(), 1000)
  expect(workers).toHaveLength(2)
  workers[1].answer()
  await third
  pool.dispose()
})

test('queued abort preserves active work; native errors retire the engine', async () => {
  vi.useFakeTimers()
  const workers: FakeWorker[] = []
  const pool = new IsolatedEnginePool(() => {
    const worker = new FakeWorker(); workers.push(worker)
    return worker as unknown as Worker
  })
  const a = pool.run(request(), 1000)
  const controller = new AbortController()
  const b = pool.run(request(), 1000, controller.signal)
  const rejected = expect(b).rejects.toThrow('cancelled')
  controller.abort(new Error('cancelled'))
  await rejected
  expect(workers[0].terminate).not.toHaveBeenCalled()
  const failed = expect(a).rejects.toThrow('native failure')
  workers[0].answer({ error: 'native failure' })
  await failed
  expect(workers[0].terminate).toHaveBeenCalledOnce()
  const c = pool.run(request(), 1000)
  expect(workers).toHaveLength(2)
  workers[1].answer()
  await c
  pool.dispose()
})

test('active timeout destroys threads and permits queued work on a fresh worker', async () => {
  vi.useFakeTimers()
  const workers: FakeWorker[] = []
  const pool = new IsolatedEnginePool(() => {
    const worker = new FakeWorker(); workers.push(worker)
    return worker as unknown as Worker
  })
  const a = pool.run(request(), 10)
  const b = pool.run(request(), 100)
  const expired = expect(a).rejects.toThrow('deadline')
  vi.advanceTimersByTime(10)
  await expired
  expect(workers[0].terminate).toHaveBeenCalledOnce()
  expect(workers[1].postMessage).toHaveBeenCalledOnce()
  workers[1].answer()
  await b
  pool.dispose()
})

test('a queued job receives its full execution budget after its predecessor', async () => {
  vi.useFakeTimers()
  const worker = new FakeWorker()
  const pool = new IsolatedEnginePool(() => worker as unknown as Worker)
  const a = pool.run(request(), 1000)
  const b = pool.run(request(), 100)
  vi.advanceTimersByTime(900)
  worker.answer()
  await a
  vi.advanceTimersByTime(99)
  expect(worker.terminate).not.toHaveBeenCalled()
  worker.answer()
  await b
  pool.dispose()
})

test('queue wait has its own bound and does not kill the active engine', async () => {
  vi.useFakeTimers()
  const worker = new FakeWorker()
  const pool = new IsolatedEnginePool(() => worker as unknown as Worker)
  const a = pool.run(request(), 300_000)
  const b = pool.run(request(), 100)
  const expired = expect(b).rejects.toThrow('queue deadline')
  vi.advanceTimersByTime(240_000)
  await expired
  expect(worker.terminate).not.toHaveBeenCalled()
  worker.answer()
  await a
  pool.dispose()
})

test('cancellation kills brokered children; their messages cannot create other children', async () => {
  vi.useFakeTimers()
  const worker = new FakeWorker()
  const child = new FakeWorker()
  const createChild = vi.fn(() => child as unknown as Worker)
  const pool = new IsolatedEnginePool(() => worker as unknown as Worker, 60_000, createChild)
  const controller = new AbortController()
  const pending = pool.run(request(), 1000, controller.signal)
  worker.answer({ channel: 'child', id: 1, type: 'open', kind: 'python' })
  child.answer({ channel: 'child', id: 2, type: 'open', kind: 'program' })
  expect(createChild).toHaveBeenCalledOnce()
  expect(worker.postMessage).toHaveBeenLastCalledWith({ channel: 'child', id: 1, type: 'message', data: {
    channel: 'child', id: 2, type: 'open', kind: 'program',
  } })
  const failed = expect(pending).rejects.toThrow()
  controller.abort()
  await failed
  expect(worker.terminate).toHaveBeenCalledOnce()
  expect(child.terminate).toHaveBeenCalledOnce()
  pool.dispose()
})

test('recoverable failures count toward recycling so retries cannot grow one heap forever', async () => {
  const workers: FakeWorker[] = []
  const pool = new IsolatedEnginePool(() => {
    const worker = new FakeWorker(); workers.push(worker); return worker as unknown as Worker
  }, 60_000, undefined, 2)
  const first = pool.run(request(), 1000)
  const firstFailed = expect(first).rejects.toThrow('validation')
  workers[0].answer({ error: 'validation', retire: false })
  await firstFailed
  expect(workers[0].terminate).not.toHaveBeenCalled()
  const second = pool.run(request(), 1000)
  const secondFailed = expect(second).rejects.toThrow('validation')
  workers[0].answer({ error: 'validation', retire: false })
  await secondFailed
  expect(workers[0].terminate).toHaveBeenCalledOnce()
  const third = pool.run(request(), 1000)
  expect(workers).toHaveLength(2)
  workers[1].answer()
  await third
  pool.dispose()
})

test('child exit files are transferred instead of cloned to the native worker', async () => {
  const worker = new FakeWorker(), child = new FakeWorker()
  const pool = new IsolatedEnginePool(() => worker as unknown as Worker, 60_000, () => child as unknown as Worker)
  const pending = pool.run(request(), 1000)
  worker.answer({ channel: 'child', id: 1, type: 'open', kind: 'program' })
  const buffer = new ArrayBuffer(8)
  child.answer({ type: 'exit', code: 0, files: [{ path: '/work/a', data: buffer }] })
  const [, transfer] = worker.postMessage.mock.calls.at(-1)!
  expect(transfer).toEqual([buffer])
  worker.answer()
  await pending
  pool.dispose()
})

test('queued solver work starts only after the design heap and its Python child retire', async () => {
  const designWorker = new FakeWorker(), solverWorker = new FakeWorker(), python = new FakeWorker()
  const create = vi.fn()
    .mockReturnValueOnce(designWorker as unknown as Worker)
    .mockImplementationOnce(() => {
      expect(designWorker.terminate).toHaveBeenCalledOnce()
      expect(python.terminate).toHaveBeenCalledOnce()
      return solverWorker as unknown as Worker
    })
  const pool = new IsolatedEnginePool(create, 60_000, () => python as unknown as Worker)
  const design = pool.run(request(), 1000, undefined, undefined, { lane: 'design', recycleAfter: 8 })
  designWorker.answer({ channel: 'child', type: 'open', id: 1, kind: 'python' })
  const solve = pool.run(request(), 1000, undefined, undefined, { lane: 'solver', recycleAfter: 6 })
  expect(create).toHaveBeenCalledOnce()
  designWorker.answer()
  await design
  expect(create).toHaveBeenCalledTimes(2)
  solverWorker.answer()
  await solve
  pool.dispose()
})

test('a queue of native snapshots is bounded by bytes as well as job count', async () => {
  const worker = new FakeWorker()
  const pool = new IsolatedEnginePool(() => worker as unknown as Worker)
  const active = pool.run(request(), 1000).catch(() => {})
  const bytes = new Uint8Array(32 * 1024 * 1024)
  const waiting = Array.from({ length: 2 }, () => pool.run({ ...request(), bytes }, 1000).catch(() => {}))
  await expect(pool.run({ ...request(), bytes: new Uint8Array(1) }, 1000)).rejects.toThrow('64 MiB')
  pool.dispose()
  await Promise.all([active, ...waiting])
})
