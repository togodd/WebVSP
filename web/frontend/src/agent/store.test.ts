import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AgentHttpError } from './httpClient'
import { PROJECT_KEY, THREAD_KEY } from './connectionStorage'

vi.mock('./api', () => ({ agentApi: {
  health: vi.fn(), createProject: vi.fn(), getProject: vi.fn(), model: vi.fn(),
} }))

beforeEach(() => {
  vi.resetAllMocks()
  const values = new Map([[PROJECT_KEY, 'old-project'], [THREAD_KEY, 'old-thread']])
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  })
})
afterEach(() => vi.unstubAllGlobals())

async function setup() {
  const { agentApi } = await import('./api')
  const { useAgent } = await import('./store')
  useAgent.setState({ connected: false, projectId: 'old-project', project: null, error: '' })
  vi.mocked(agentApi.health).mockResolvedValue({} as never)
  vi.mocked(agentApi.model).mockResolvedValue(null as never)
  vi.mocked(agentApi.createProject).mockResolvedValue({ id: 'new-project' } as never)
  return { agentApi, useAgent }
}

describe('Agent project recovery', () => {
  it('replaces a missing project once and clears the stale thread', async () => {
    const { agentApi, useAgent } = await setup()
    vi.mocked(agentApi.getProject)
      .mockRejectedValueOnce(new AgentHttpError(404, 'project not found', ''))
      .mockResolvedValue({ project: { id: 'new-project' } } as never)
    await Promise.all([useAgent.getState().connect(), useAgent.getState().connect()])
    expect(agentApi.createProject).toHaveBeenCalledTimes(1)
    expect(useAgent.getState()).toMatchObject({ connected: true, projectId: 'new-project', error: '' })
    expect(localStorage.getItem(PROJECT_KEY)).toBe('new-project')
    expect(localStorage.getItem(THREAD_KEY)).toBeNull()
  })

  it('preserves cached pointers on temporary server failure', async () => {
    const { agentApi, useAgent } = await setup()
    vi.mocked(agentApi.getProject).mockRejectedValue(new AgentHttpError(503, 'offline', ''))
    await useAgent.getState().connect()
    expect(agentApi.createProject).not.toHaveBeenCalled()
    expect(useAgent.getState()).toMatchObject({ connected: false, projectId: 'old-project', error: 'offline' })
    expect(localStorage.getItem(THREAD_KEY)).toBe('old-thread')
  })

  it('recovers a project removed while the page is open', async () => {
    const { agentApi, useAgent } = await setup()
    vi.mocked(agentApi.getProject).mockResolvedValue({ project: { id: 'old-project' } } as never)
    await useAgent.getState().connect()
    vi.mocked(agentApi.getProject)
      .mockRejectedValueOnce(new AgentHttpError(404, 'project not found', ''))
      .mockResolvedValue({ project: { id: 'new-project' } } as never)
    await useAgent.getState().refresh()
    expect(useAgent.getState()).toMatchObject({ connected: true, projectId: 'new-project' })
    expect(localStorage.getItem(THREAD_KEY)).toBeNull()
  })

  it('connects when browser storage is unavailable', async () => {
    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('disabled') },
      setItem: () => { throw new Error('disabled') },
      removeItem: () => { throw new Error('disabled') },
    })
    const { agentApi, useAgent } = await setup()
    useAgent.setState({ projectId: null })
    vi.mocked(agentApi.getProject).mockResolvedValue({ project: { id: 'new-project' } } as never)
    await useAgent.getState().connect()
    expect(useAgent.getState()).toMatchObject({ connected: true, projectId: 'new-project', error: '' })
  })
})
