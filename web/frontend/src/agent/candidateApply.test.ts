import { beforeEach, describe, expect, test, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  apply: vi.fn(),
  capture: vi.fn(),
  getInfo: vi.fn(),
  loadTree: vi.fn(),
  refitAll: vi.fn(),
  close: vi.fn(),
}))
vi.mock('../api/wasmEngine', () => ({
  applyAgentDesignSnapshot: mocks.apply,
  captureAgentDesignSnapshot: mocks.capture,
}))
vi.mock('../modeling', () => ({
  createBrowserModelingService: () => ({ model: { getInfo: mocks.getInfo }, close: mocks.close }),
}))
vi.mock('../store', () => ({
  useStore: { getState: () => ({ loadTree: mocks.loadTree, refitAll: mocks.refitAll }) },
}))

import { useCandidateView } from './candidateView'
import { applyCandidateToLive, undoCandidateApply, useCandidateApply } from './candidateApply'

const before = { identity: { sessionId: 's', modelEpoch: 'e1' }, context: { engineRevision: 3 }, geometries: [] }
const after = { identity: { sessionId: 's', modelEpoch: 'e2' }, context: { engineRevision: 4 }, geometries: [] }

beforeEach(() => {
  vi.clearAllMocks()
  useCandidateApply.setState({ undo: null })
  useCandidateView.getState().clear()
  useCandidateView.getState().show({
    label: 'candidate', digest: 'd', meshes: [],
    snapshot: { snapshot_sha256: 'd', snapshot_base64: btoa('candidate') },
  })
  mocks.capture.mockResolvedValue({ bytes: new TextEncoder().encode('base') })
  mocks.apply.mockResolvedValue(undefined)
  mocks.getInfo.mockResolvedValueOnce(before).mockResolvedValueOnce(after)
    .mockResolvedValueOnce(after).mockResolvedValueOnce({ ...after, identity: { ...after.identity, modelEpoch: 'e3' }, context: { engineRevision: 5 } })
})

describe('candidate apply/undo', () => {
  test('applies through the guarded path and keeps byte-exact undo', async () => {
    const result = await applyCandidateToLive()
    expect(result.ok).toBe(true)
    expect(mocks.apply).toHaveBeenCalledWith(expect.any(Uint8Array), expect.any(Uint8Array), 'e1', 3)
    expect(useCandidateApply.getState().undo?.digest).toBe('d')
    expect(useCandidateView.getState().mode).toBe('current')
    expect(mocks.loadTree).toHaveBeenCalled()
    expect(mocks.refitAll).toHaveBeenCalled()
  })

  test('undo restores the stored bytes through the same guarded path', async () => {
    await applyCandidateToLive()
    const result = await undoCandidateApply()
    expect(result.ok).toBe(true)
    expect(mocks.apply).toHaveBeenCalledTimes(2)
    expect(useCandidateApply.getState().undo).toBeNull()
  })
})
