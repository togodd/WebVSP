import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AgentHttpError } from '../httpClient'
import { THREAD_KEY } from '../connectionStorage'
import { ensureThread } from './threadConnection'
import { agent3 } from './api3'

vi.mock('./api3', () => ({ agent3: { thread: vi.fn(), threads: vi.fn(), createThread: vi.fn() } }))
const thread = { id: 'current', project_id: 'project', title: 'thread', status: 'idle', last_seq: 0 }
beforeEach(() => {
  vi.resetAllMocks()
  const values = new Map([[THREAD_KEY, 'deleted']])
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  })
})
afterEach(() => vi.unstubAllGlobals())

it('reuses the latest project thread when the cached thread is gone', async () => {
  vi.mocked(agent3.thread).mockRejectedValueOnce(new AgentHttpError(404, 'missing', ''))
    .mockResolvedValue({ thread, events: [] })
  vi.mocked(agent3.threads).mockResolvedValue([thread])
  const result = await ensureThread('project')
  expect(result.thread.id).toBe('current')
  expect(localStorage.getItem(THREAD_KEY)).toBe('current')
  expect(agent3.createThread).not.toHaveBeenCalled()
})

it('shares bootstrap so concurrent effects create only one thread', async () => {
  vi.mocked(agent3.thread).mockRejectedValue(new AgentHttpError(404, 'missing', ''))
  vi.mocked(agent3.threads).mockResolvedValue([])
  vi.mocked(agent3.createThread).mockResolvedValue(thread)
  const [first, second] = await Promise.all([ensureThread('project'), ensureThread('project')])
  expect(first).toBe(second)
  expect(agent3.createThread).toHaveBeenCalledTimes(1)
})

it('keeps the cached thread on transient errors instead of creating another', async () => {
  vi.mocked(agent3.thread).mockRejectedValue(new AgentHttpError(503, 'offline', ''))
  await expect(ensureThread('project')).rejects.toMatchObject({ status: 503 })
  expect(localStorage.getItem(THREAD_KEY)).toBe('deleted')
  expect(agent3.createThread).not.toHaveBeenCalled()
})
