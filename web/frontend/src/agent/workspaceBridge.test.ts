import { beforeEach, describe, expect, it, vi } from 'vitest'
import { runAgentWorkspace } from './workspaceBridge'

const mocks = vi.hoisted(() => ({ exists: vi.fn(), write: vi.fn(), read: vi.fn(), refresh: vi.fn() }))
vi.mock('../api/wasmEngine', () => ({
  wasmConnect: () => () => {},
  agentWorkspaceChanges: async () => ({ workspaceId: 'workspace', revision: 'work_rev_0' }),
  getEngineSessionId: () => 'session',
  workspaceEngineFs: async () => ({ analyzePath: (path: string) => ({ exists: mocks.exists(path) }) }),
  engineWriteFile: mocks.write,
  readPersistedWorkspaceFile: mocks.read,
}))
vi.mock('../workspace/store', () => ({ useWorkspaceFiles: { getState: () => ({ refresh: mocks.refresh }) } }))

const target = { project_id: 'project', session_id: 'session', run_id: 'run' }
const path = 'candidates/wing.vsp3'
const bytes = new TextEncoder().encode('wing')
const expected = 'c047caef95b4d3e8d7f74cbe12793cc2a98d07369636a457f2313086e02f2753'
const save = (args: Record<string, unknown> = {}) => runAgentWorkspace('agent_workspace_write_bytes', target,
  { path, base64: 'd2luZw==', ...args })

beforeEach(() => {
  vi.resetAllMocks()
  mocks.exists.mockReturnValue(false)
  mocks.write.mockResolvedValue(undefined)
  mocks.refresh.mockResolvedValue(undefined)
})

describe('candidate save readback', () => {
  it('reads the requested persistent file only after the write resolves', async () => {
    let settle!: () => void
    mocks.write.mockReturnValue(new Promise<void>(resolve => { settle = resolve }))
    mocks.read.mockResolvedValue(bytes)
    const result = save({ sha256: expected })
    await vi.waitFor(() => expect(mocks.write).toHaveBeenCalledWith(`/work/${path}`, bytes))
    expect(mocks.read).not.toHaveBeenCalled()
    settle()
    await expect(result).resolves.toMatchObject({ ok: true, path, durability_status: 'verified', effect_state: 'committed',
      expected_sha256: expected, durable_sha256: expected, sha256: expected, file_version: expected })
    expect(mocks.read).toHaveBeenCalledExactlyOnceWith(`/work/${path}`)
  })

  it.each([[null, 'DURABLE_FILE_MISSING'], [new TextEncoder().encode('wrong'), 'DURABLE_DIGEST_MISMATCH']])(
    'does not certify an absent or different durable target (%s)', async (record, code) => {
      mocks.read.mockResolvedValue(record)
      await expect(save()).resolves.toMatchObject({ ok: false, path, code, durability_status: 'mismatch',
        effect_state: 'unknown', expected_sha256: expected,
        durable_sha256: record === null ? null : expect.stringMatching(/^[a-f0-9]{64}$/) })
      expect(mocks.write).toHaveBeenCalledOnce()
    },
  )

  it('distinguishes being unable to read from a known mismatch', async () => {
    mocks.read.mockRejectedValue(new Error('IndexedDB read failed'))
    await expect(save()).resolves.toMatchObject({ ok: false, code: 'DURABLE_VERIFICATION_UNKNOWN', path,
      durability_status: 'unknown', effect_state: 'unknown', expected_sha256: expected, durable_sha256: null })
  })

  it('does not claim no change or retry after a write or checkpoint error', async () => {
    mocks.write.mockRejectedValue(new Error('checkpoint failed'))
    await expect(save()).resolves.toMatchObject({ ok: false, code: 'WRITE_FAILED', path,
      durability_status: 'unknown', effect_state: 'unknown', expected_sha256: expected, durable_sha256: null })
    expect(mocks.write).toHaveBeenCalledOnce()
    expect(mocks.read).not.toHaveBeenCalled()
  })

  it('leaves a protected existing target alone and skips readback', async () => {
    mocks.exists.mockReturnValue(true)
    await expect(save()).resolves.toMatchObject({ ok: false, code: 'FILE_EXISTS', effect_state: 'no_change' })
    expect(mocks.write).not.toHaveBeenCalled()
    expect(mocks.read).not.toHaveBeenCalled()
  })
})
