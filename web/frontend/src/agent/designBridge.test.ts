import { beforeEach, describe, expect, it, vi } from 'vitest'
import { EffectGuardError } from './effectGuard'
import { UnsupportedBrowserRenderError, renderEngineeringViews } from '../viewport/renderEngineeringViews'

const mocks = vi.hoisted(() => ({
  effectCheck: vi.fn(),
  applyGuardedCandidate: vi.fn(),
  renderIsolatedViews: vi.fn(),
  snapshotGet: vi.fn(),
  snapshotPut: vi.fn(),
  openWorkspaceModel: vi.fn(),
  checkedWorkspacePath: vi.fn((_fs: unknown, p: string) => p),
  workspaceEngineFs: vi.fn(async () => ({})),
  fetchBoundedBytes: vi.fn(),
  applyAgentDesignSnapshot: vi.fn(),
}))

vi.mock('./effectGuard', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./effectGuard')>()
  return {
    ...actual,
    effectGuard: () => mocks.effectCheck,
    currentEffectThread: () => 'thread-1',
  }
})

vi.mock('./candidateApply', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./candidateApply')>()
  return {
    ...actual,
    applyGuardedCandidate: (...args: unknown[]) => mocks.applyGuardedCandidate(...args),
    runWithApplyTransaction: async <T,>(fn: () => Promise<T>) => fn(),
    captureLiveBase: vi.fn(async () => ({
      identity: { sessionId: 'sess-1', modelEpoch: 'ep-1' },
      revision: 1,
      bytes: new Uint8Array([1]),
      name: 'a.vsp3',
    })),
  }
})

vi.mock('./isolatedSweep', () => ({
  captureBlankDesignBase: vi.fn(),
  inspectIsolatedDesign: vi.fn(),
  renderIsolatedViews: (...args: unknown[]) => mocks.renderIsolatedViews(...args),
  runIsolatedNativeAnalysis: vi.fn(),
  runIsolatedPython: vi.fn(),
  snapshotVspaeroMeta: vi.fn(),
}))

vi.mock('./snapshotStore', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./snapshotStore')>()
  return {
    ...actual,
    candidateSnapshots: {
      get: (...args: unknown[]) => mocks.snapshotGet(...args),
      put: (...args: unknown[]) => mocks.snapshotPut(...args),
      readChunk: vi.fn(),
    },
  }
})

vi.mock('./httpClient', async (importOriginal) => {
  const actual = await importOriginal<typeof import('./httpClient')>()
  return {
    ...actual,
    fetchBoundedBytes: (...args: unknown[]) => mocks.fetchBoundedBytes(...args),
  }
})

vi.mock('./store', () => ({
  useAgent: { getState: () => ({ projectId: 'proj-1', connected: true }) },
}))

vi.mock('../store', () => ({
  useStore: { getState: () => ({ tree: null, loadTree: vi.fn(async () => {}), refitAll: vi.fn() }) },
}))

vi.mock('../api/wasmEngine', () => ({
  applyAgentDesignSnapshot: (...args: unknown[]) => mocks.applyAgentDesignSnapshot(...args),
  captureAgentDesignSnapshot: vi.fn(),
  engineDeletePath: vi.fn(),
  engineListEntries: vi.fn(),
  engineListFiles: vi.fn(),
  engineMakeDir: vi.fn(),
  engineRenamePath: vi.fn(),
  engineStatFile: vi.fn(),
  engineWriteFile: vi.fn(),
  isWorkspacePersistenceBlocked: () => false,
  pythonEngineCall: vi.fn(),
  readEngineFile: vi.fn(),
  registerWorkspaceMutationHook: () => () => {},
  runWithoutWorkspaceSyncHook: async <T,>(fn: () => Promise<T>) => fn(),
  setEngineModelFileName: vi.fn(),
  WasmEngineError: class WasmEngineError extends Error {
    outcome = 'not_written'
    code = 'WASM_ERR'
  },
  wasmConnect: vi.fn(),
  wasmRequest: vi.fn(),
  workspaceEngineFs: () => mocks.workspaceEngineFs(),
}))

vi.mock('../api/workspacePath', () => ({
  WORKSPACE_ROOT: '/work',
  workspacePath: (p: string) => (p.startsWith('/work/') ? p : `/work/${p}`),
  checkedWorkspacePath: (fs: unknown, p: string) => mocks.checkedWorkspacePath(fs, p),
}))

vi.mock('../workspace/openWorkspaceModel', () => ({
  openWorkspaceModel: (...args: unknown[]) => mocks.openWorkspaceModel(...args),
}))

vi.mock('../modeling', () => ({
  createBrowserModelingService: () => ({
    model: { getInfo: vi.fn() },
    close: vi.fn(),
  }),
  ModelingError: class ModelingError extends Error {},
}))

vi.mock('../kernel/transport/candidateArtifacts', () => ({
  artifactRawPath: (projectId: string, ref: string) => `/api/projects/${projectId}/artifacts/${ref}/raw`,
  previewProjectCandidate: vi.fn(async () => undefined),
  resolveCandidateBytes: vi.fn(),
}))

import { runAgentDesign } from './designBridge'
import { runEngineeringRead } from './engineeringBridge'
import { enqueueCandidateLiveSync } from './liveSync'
import { SnapshotCacheMiss } from './snapshotStore'

const SHA = 'a'.repeat(64)
const TARGET = { project_id: 'proj-1', run_id: 'run_0123456789abcdef', session_id: 'sess-1' }

describe('bridge error classification and liveSync ordering', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.snapshotGet.mockReturnValue(new Uint8Array([1, 2, 3]))
  })

  it('reports PERMISSION_DENIED with no_change when design candidate apply is blocked by effectGuard', async () => {
    mocks.applyGuardedCandidate.mockRejectedValueOnce(new EffectGuardError('Task permissions denied apply_live.'))
    const result = await runAgentDesign('engineering_design_candidate_apply', TARGET, {
      identity: { sessionId: 'sess-1', modelEpoch: 'ep-1' },
      base_revision: 1,
      apply_mode: 'full_model',
      snapshot_sha256: SHA,
      base: { snapshot_sha256: SHA },
    })
    expect(result).toEqual({
      ok: false,
      code: 'PERMISSION_DENIED',
      effect_state: 'no_change',
      message: 'Task permissions denied apply_live.',
    })
  })

  it('reports PERMISSION_DENIED with no_change when engineering_model_open is blocked by effectGuard', async () => {
    mocks.effectCheck.mockRejectedValueOnce(new EffectGuardError('No current project and thread for this operation.'))
    const result = await runEngineeringRead('engineering_model_open', TARGET, { path: '/work/demo.vsp3' })
    expect(result).toEqual({
      ok: false,
      code: 'PERMISSION_DENIED',
      effect_state: 'no_change',
      message: 'No current project and thread for this operation.',
    })
    expect(mocks.openWorkspaceModel).not.toHaveBeenCalled()
  })

  it('reports UNSUPPORTED_IN_BROWSER at stage render for section_sheet browser fallback', async () => {
    await expect(
      renderEngineeringViews([], { length_unit: 'm', view_preset: 'section_sheet' }),
    ).rejects.toThrow(UnsupportedBrowserRenderError)

    mocks.renderIsolatedViews.mockRejectedValueOnce(
      new UnsupportedBrowserRenderError('section_sheet rendering requires the native OpenVSP sidecar (vsp-worker).'),
    )
    const result = await runAgentDesign('engineering_design_render_views', TARGET, {
      snapshot_sha256: SHA,
      annotations: { length_unit: 'm', view_preset: 'section_sheet' },
    })
    expect(result).toMatchObject({
      ok: false,
      code: 'UNSUPPORTED_IN_BROWSER',
      stage: 'render',
      effect_state: 'no_change',
      next_action: 'Enable the native OpenVSP sidecar (vsp-worker) for section_sheet rendering.',
    })
  })

  it('checks effectGuard before fetching candidate bytes in liveSync', async () => {
    const order: string[] = []
    mocks.snapshotGet.mockImplementation(() => {
      throw new SnapshotCacheMiss()
    })
    mocks.effectCheck.mockImplementation(async () => {
      order.push('effect_check')
      throw new EffectGuardError('denied')
    })
    mocks.fetchBoundedBytes.mockImplementation(async () => {
      order.push('fetch_bytes')
      return new Uint8Array([1, 2, 3])
    })

    enqueueCandidateLiveSync('proj-1', 'cand-1', SHA, {
      eventSeq: 4,
      threadId: 'thread-1',
      runId: 'run_0123456789abcdef',
    })
    await vi.waitFor(() => {
      expect(order).toEqual(['effect_check'])
    })
    expect(mocks.fetchBoundedBytes).not.toHaveBeenCalled()
  })
})
