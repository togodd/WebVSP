import { afterEach, expect, test, vi } from 'vitest'
import { createPollLoop } from './pollLoop'

afterEach(() => vi.useRealTimers())

function harness(pollResult: () => boolean) {
  vi.useFakeTimers()
  const tasks: (() => void)[] = []
  const poll = vi.fn(pollResult)
  const loop = createPollLoop({
    poll,
    busy: () => true,
    queue: (task) => { tasks.push(task) },
  })
  const flush = () => {
    while (tasks.length) tasks.splice(0).forEach((task) => task())
  }
  return { loop, poll, tasks, flush }
}

test('a long empty solve backs off instead of spinning through take()', () => {
  const { loop, poll, flush } = harness(() => false)
  loop.start()
  flush()
  expect(poll).toHaveBeenCalledTimes(8)

  vi.advanceTimersByTime(100)
  expect(poll.mock.calls.length).toBeLessThan(25)

  vi.advanceTimersByTime(1_000)
  expect(poll.mock.calls.length).toBeLessThan(90)
  loop.stop()
})

test('receiving work resets the empty-poll budget to the immediate path', () => {
  let progressed = false
  const { loop, poll, flush } = harness(() => progressed)
  loop.start()
  flush()
  vi.advanceTimersByTime(50)
  expect(loop.emptyPolls).toBeGreaterThan(8)

  const backedOff = poll.mock.calls.length
  progressed = true
  vi.advanceTimersByTime(16)
  expect(loop.emptyPolls).toBe(0)
  expect(poll.mock.calls.length).toBe(backedOff + 1)

  progressed = false
  const before = poll.mock.calls.length
  flush()
  expect(poll).toHaveBeenCalledTimes(before + 8)
  loop.stop()
})

test('wake cancels a pending backoff and polls immediately', () => {
  const { loop, poll, tasks, flush } = harness(() => false)
  loop.start()
  flush()
  vi.advanceTimersByTime(100)
  loop.wake()
  expect(tasks).toHaveLength(1)

  const before = poll.mock.calls.length
  const task = tasks.shift()
  task?.()
  expect(poll).toHaveBeenCalledTimes(before + 1)
  expect(loop.emptyPolls).toBe(1)
  loop.stop()
})

test('stop prevents both queued and timer-driven polls', () => {
  const { loop, poll, flush } = harness(() => false)
  loop.start()
  flush()
  vi.advanceTimersByTime(50)
  loop.stop()
  const stoppedAt = poll.mock.calls.length

  vi.advanceTimersByTime(1_000)
  flush()
  expect(poll).toHaveBeenCalledTimes(stoppedAt)
})
