/**
 * A serial promise queue: each task starts after the previous one settles.
 *
 * Agent tool calls arrive in parallel, and workspace writes must not interleave. A queue
 * keeps that ordering without rejecting the later callers. A failed task never blocks
 * the queue.
 */
export function createSerialQueue() {
  let tail: Promise<unknown> = Promise.resolve()
  return function enqueue<T>(task: () => Promise<T>): Promise<T> {
    const next = tail.then(task, task)
    tail = next.then(() => undefined, () => undefined)
    return next
  }
}
