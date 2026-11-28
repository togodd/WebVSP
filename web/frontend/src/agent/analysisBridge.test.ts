import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { runAgentAnalysis } from './analysisBridge'

const mocks = vi.hoisted(() => ({ getInfo: vi.fn(), capture: vi.fn(), close: vi.fn(), run: vi.fn() }))
vi.mock('../api/wasmEngine', () => ({ captureAnalysisSnapshot: mocks.capture }))
vi.mock('../modeling', () => ({ createBrowserModelingService: () => ({ model: { getInfo: mocks.getInfo }, close: mocks.close }) }))
vi.mock('./isolatedSweep', () => ({ runIsolatedSweep: mocks.run }))

const target = { session_id: 'tab', project_id: 'project', run_id: 'run' }
const identity = { sessionId: 'tab', modelEpoch: '5' }
const state = { identity, context: { engineRevision: 1 }, geometries: [{}], fileName: 'Wing.vsp3' }
const capture = (text: string) => ({ bytes: new TextEncoder().encode(text), name: state.fileName })
const conditions = { alpha_start_deg: 0, alpha_end_deg: 2, alpha_points: 3 }

beforeEach(() => {
  vi.resetAllMocks()
  vi.stubGlobal('window', { location: { href: 'http://localhost/' } })
  vi.stubGlobal('fetch', vi.fn(async () => new Response('solver asset')))
  mocks.getInfo.mockResolvedValue(state)
  mocks.capture.mockResolvedValue(capture('v1'))
  mocks.run.mockResolvedValue({})
})
afterEach(() => vi.unstubAllGlobals())

function snapshot() {
  return runAgentAnalysis('engineering_analysis_snapshot', target, { identity })
}

describe('scoped analysis capture', () => {
  it('checks that the bytes dispatched are exactly the ones checked for reuse', async () => {
    const first = await snapshot()
    expect(first).toEqual({ snapshot_sha256: expect.stringMatching(/^[a-f0-9]{64}$/), solver_build: expect.stringMatching(/^[a-f0-9]{64}$/) })
    const args = { ...first, identity, conditions }
    mocks.capture.mockResolvedValue(capture('v2'))
    expect(await runAgentAnalysis('engineering_analysis_start', target, args)).toMatchObject({ ok: false, code: 'STALE_BASE' })
    expect(mocks.run).not.toHaveBeenCalled()
    const second = await snapshot()
    expect(second).not.toEqual(first)
    expect(await runAgentAnalysis('engineering_analysis_start', target, { ...second, identity, conditions }))
      .toMatchObject({ ...second, status: 'running' })
    expect(mocks.run).toHaveBeenCalledOnce()
  })

  it('cancels an owned job even without a job receipt and refuses a late start', async () => {
    const owned = { ...target, run_id: 'cancel-this-run' }
    const frozen = await snapshot()
    mocks.run.mockImplementationOnce(() => new Promise(() => {}))
    const result = await runAgentAnalysis('engineering_analysis_start', owned, { ...frozen, identity, conditions })
    expect(result).toMatchObject({ status: 'running' })
    const signal = mocks.run.mock.calls[0][2].signal as AbortSignal
    expect(await runAgentAnalysis('engineering_analysis_stop_run', target, {})).toEqual({ cancelled: 0 })
    expect(signal.aborted).toBe(false)
    expect(await runAgentAnalysis('engineering_analysis_stop_run', owned, {})).toEqual({ cancelled: 1 })
    expect(signal.aborted).toBe(true)
    expect(await runAgentAnalysis('engineering_analysis_start', owned, { ...frozen, identity, conditions }))
      .toMatchObject({ ok: false, code: 'CANCELLED' })
    expect(mocks.run).toHaveBeenCalledOnce()
  })

  it('rejects a live edit during capture even if it did not replace the model', async () => {
    mocks.getInfo.mockResolvedValueOnce(state).mockResolvedValueOnce({ ...state, context: { engineRevision: 2 } })
    expect(await snapshot()).toMatchObject({ ok: false, code: 'STALE_BASE' })
    expect(mocks.run).not.toHaveBeenCalled()
  })
})
