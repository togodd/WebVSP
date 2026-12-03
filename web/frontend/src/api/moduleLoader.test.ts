import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { startEngineScheduling } from './moduleLoader'

function setup() {
  const document = Object.assign(new EventTarget(), { visibilityState: 'visible' })
  const window = new EventTarget()
  vi.stubGlobal('document', document)
  vi.stubGlobal('window', window)
  const drains: number[] = []
  const effects = {
    drain: vi.fn(() => { drains.push(Date.now()); return false }),
    hasPendingWork: vi.fn(() => false),
    persistenceBlocked: vi.fn(() => false),
    persistWorkspaceNow: vi.fn(async () => {}),
  }
  return { ...startEngineScheduling(effects), effects, drains, document, window }
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(0)
})

afterEach(() => {
  vi.clearAllTimers()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Engine scheduling', () => {
  it('drains at 16 ms while active, ramps to 100 ms idle, and wakes without postponing a frame', async () => {
    const { drains, effects, wakeDrain } = setup()
    await vi.advanceTimersByTimeAsync(480)
    expect(drains).toHaveLength(30)
    expect(drains.slice(-2)).toEqual([464, 480])
    await vi.advanceTimersByTimeAsync(510)
    expect(drains.slice(-3)).toEqual([786, 886, 986])

    effects.hasPendingWork.mockReturnValue(true)
    wakeDrain()
    await vi.advanceTimersByTimeAsync(8)
    wakeDrain()
    await vi.advanceTimersByTimeAsync(8)
    expect(drains.at(-1)).toBe(1006)
    await vi.advanceTimersByTimeAsync(32)
    expect(drains.slice(-3)).toEqual([1006, 1022, 1038])
  })

  it('uses 500 ms when hidden and wakes immediately after visibility returns', async () => {
    const { document, drains, effects } = setup()
    document.visibilityState = 'hidden'
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(499)
    expect(drains).toEqual([])
    await vi.advanceTimersByTimeAsync(1)
    expect(drains).toEqual([500])
    document.visibilityState = 'visible'
    document.dispatchEvent(new Event('visibilitychange'))
    await vi.advanceTimersByTimeAsync(16)
    expect(drains).toEqual([500, 516])
    expect(effects.persistWorkspaceNow).toHaveBeenCalledTimes(2)
  })

  it('debounces dirty writes and retains a five-second scan for untracked /work changes', async () => {
    const { effects, markWorkspaceDirty } = setup()
    await vi.advanceTimersByTimeAsync(500)
    expect(effects.persistWorkspaceNow).not.toHaveBeenCalled()
    markWorkspaceDirty()
    await vi.advanceTimersByTimeAsync(300)
    markWorkspaceDirty()
    await vi.advanceTimersByTimeAsync(399)
    expect(effects.persistWorkspaceNow).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(effects.persistWorkspaceNow).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(3800)
    expect(effects.persistWorkspaceNow).toHaveBeenCalledTimes(2)
  })

  it('flushes pending changes on pagehide and leaves blocked storage alone', async () => {
    const { effects, markWorkspaceDirty, window, document } = setup()
    markWorkspaceDirty()
    window.dispatchEvent(new Event('pagehide'))
    await vi.advanceTimersByTimeAsync(400)
    expect(effects.persistWorkspaceNow).toHaveBeenCalledTimes(1)
    effects.persistenceBlocked.mockReturnValue(true)
    document.visibilityState = 'hidden'
    document.dispatchEvent(new Event('visibilitychange'))
    markWorkspaceDirty()
    await vi.advanceTimersByTimeAsync(15000)
    expect(effects.persistWorkspaceNow).toHaveBeenCalledTimes(1)
  })
})
