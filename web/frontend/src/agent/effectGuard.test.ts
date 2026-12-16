import { beforeEach, describe, expect, it, vi } from 'vitest'
import { bindEffectThread, effectGuard, EffectGuardError } from './effectGuard'

const project = { projectId: 'project' as string | null }
const state = { activeThreadId: 'first' as string | null, stopping: false }
const requestMock = vi.fn<() => Promise<{ allowed: boolean }>>()

vi.mock('./store', () => ({ useAgent: { getState: () => project } }))
vi.mock('./httpClient', () => ({
  request: (...args: unknown[]) => requestMock(...(args as [])),
}))

describe('browser effect permission guard', () => {
  beforeEach(() => {
    project.projectId = 'project'
    state.activeThreadId = 'first'
    state.stopping = false
    requestMock.mockReset()
    requestMock.mockResolvedValue({ allowed: true })
    bindEffectThread(() => state)
  })

  it('rejects a delayed operation with EffectGuardError when the active thread or project changes', async () => {
    const check = effectGuard()
    state.activeThreadId = 'second'
    await expect(check('apply_live')).rejects.toThrow(EffectGuardError)
    await expect(check('apply_live')).rejects.toThrow('No current project and thread')

    state.activeThreadId = 'first'
    project.projectId = 'other-project'
    await expect(check('apply_live')).rejects.toThrow(EffectGuardError)
    await expect(check('apply_live')).rejects.toThrow('No current project and thread')
    expect(requestMock).not.toHaveBeenCalled()
  })

  it('rejects run-scoped operations with EffectGuardError while the active run is stopping', async () => {
    const check = effectGuard()
    state.stopping = true
    await expect(check('apply_live', 'run')).rejects.toThrow(EffectGuardError)
    await expect(check('apply_live', 'run')).rejects.toThrow('No current project and thread')
    expect(requestMock).not.toHaveBeenCalled()
  })

  it('rejects automatic live sync with EffectGuardError when server policy denies it', async () => {
    requestMock.mockResolvedValue({ allowed: false })
    const check = effectGuard()
    const promise = check('apply_live', 'run', { eventSeq: 7, candidateRef: 'cand1', sha: 'abc' })
    await expect(promise).rejects.toThrow(EffectGuardError)
    await expect(promise).rejects.toThrow('outside the current task permissions')
    expect(requestMock).toHaveBeenCalledWith(
      expect.stringContaining('/api/agent3/threads/first/effect?project_id=project&action=apply_live&run_id=run&automatic=true&event_seq=7&candidate_ref=cand1&snapshot_sha256=abc'),
      { cache: 'no-store' },
    )
  })

  it('allows operations permitted by the server for the active project and thread', async () => {
    const check = effectGuard()
    await expect(check('save_candidate')).resolves.toBeUndefined()
    expect(requestMock).toHaveBeenCalledTimes(1)
  })
})
