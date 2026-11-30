/**
 * Drives the isolated engine's `take()` loop.
 *
 * Native calls block the engine thread, so the page must keep draining results or
 * Python's `Atomics.wait` never returns. A plain interval adds its whole period to
 * every call; a MessageChannel task yields without the timer clamp. However, a
 * multi-second solve leaves the queue empty for thousands of turns, so after a
 * short burst of immediate polls we back off to a bounded timer. Any received
 * message or newly issued call resets the budget.
 */
export type PollLoopOptions = {
  /** Drain pending output; return true when the poll consumed or produced work. */
  poll: () => boolean
  /** Whether more polling could still make progress. */
  busy: () => boolean
  /** Schedule an immediate task without timer clamping (MessageChannel in the engine). */
  queue: (task: () => void) => void
  /** Consecutive empty polls that stay on the immediate path. */
  immediatePolls?: number
  /** Upper bound for the empty-poll backoff. */
  maxDelayMs?: number
}

export type PollLoop = {
  start(): void
  /** New work arrived: cancel backoff and poll immediately. */
  wake(): void
  stop(): void
  /** Consecutive empty polls; exposed for diagnostics and tests. */
  readonly emptyPolls: number
}

const MAX_BACKOFF_SHIFT = 4

export function createPollLoop({
  poll,
  busy,
  queue,
  immediatePolls = 8,
  maxDelayMs = 16,
}: PollLoopOptions): PollLoop {
  let queued = false
  let timer: ReturnType<typeof setTimeout> | undefined
  let emptyPolls = 0
  let stopped = false

  function schedule() {
    if (stopped || queued || timer !== undefined) return
    if (emptyPolls < immediatePolls) {
      queued = true
      queue(() => {
        queued = false
        run()
      })
      return
    }
    const delay = Math.min(
      maxDelayMs,
      1 << Math.min(MAX_BACKOFF_SHIFT, emptyPolls - immediatePolls),
    )
    timer = setTimeout(() => {
      timer = undefined
      run()
    }, delay)
  }

  function run() {
    if (stopped) return
    const progressed = poll()
    if (stopped) return
    emptyPolls = progressed ? 0 : emptyPolls + 1
    if (busy()) schedule()
  }

  function clearTimer() {
    if (timer === undefined) return
    clearTimeout(timer)
    timer = undefined
  }

  return {
    start() {
      schedule()
    },
    wake() {
      if (stopped) return
      clearTimer()
      emptyPolls = 0
      schedule()
    },
    stop() {
      stopped = true
      clearTimer()
    },
    get emptyPolls() {
      return emptyPolls
    },
  }
}
