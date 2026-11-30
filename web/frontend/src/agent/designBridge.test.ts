import { beforeEach, describe, expect, it, vi } from 'vitest'
import { openCandidateAsModel, runAgentDesign } from './designBridge'
import { candidateSnapshots } from './snapshotStore'
import { useCandidateView } from './candidateView'

const mocks = vi.hoisted(() => ({ python: vi.fn(), getInfo: vi.fn(), listTypes: vi.fn(), close: vi.fn(), capture: vi.fn(),
  apply: vi.fn(), preview: vi.fn(), build: vi.fn(), analyze: vi.fn(), native: vi.fn(), inspect: vi.fn(), open: vi.fn(), write: vi.fn(), read: vi.fn(),
  applyCapture: vi.fn() }))
vi.mock('../api/wasmEngine', () => ({
  captureAgentDesignSnapshot: mocks.capture,
  applyAgentDesignSnapshot: mocks.apply,
  captureCandidateApplySnapshot: mocks.applyCapture,
  wasmConnect: vi.fn(),
  wasmRequest: vi.fn(),
  WasmEngineError: class extends Error {},
  engineWriteFile: mocks.write,
  readEngineFile: mocks.read,
}))
vi.mock('../api/openWorkspaceModel', () => ({ openWorkspaceModel: mocks.open }))
vi.mock('../modeling', () => ({
  createBrowserModelingService: () => ({ model: { getInfo: mocks.getInfo }, geometry: { listTypes: mocks.listTypes }, close: mocks.close }),
  ModelingError: class extends Error {},
}))
vi.mock('./analysisBridge', () => ({ startIsolatedAnalysis: mocks.analyze }))
vi.mock('./isolatedSweep', () => ({ runIsolatedPython: mocks.python, buildIsolatedDesign: mocks.build, previewIsolatedDesign: mocks.preview, inspectIsolatedDesign: mocks.inspect, runIsolatedNativeAnalysis: mocks.native }))

const target = { session_id: 'session', project_id: 'project', run_id: 'run' }
const identity = { sessionId: 'session', modelEpoch: '1' }
const context = { sessionId: 'session', engineRevision: 3, engineVersion: 'native' }
const current = { identity, context, fileName: 'Test Wing.vsp3', geometries: [] }
const bytes = new TextEncoder().encode('base')
const snapshot = { snapshot_sha256: 'cae662172fd450bb0cd710a769079c05bfc5d8e35efa6576edc7d0377afdd4a2', snapshot_base64: 'YmFzZQ==' }
const args = { ...snapshot, identity, base_revision: 3, base: snapshot }

function assertChunk(result: unknown, size: number, eof: boolean) {
  expect(result).toMatchObject({ eof, size })
  expect(typeof (result as { data_base64?: unknown }).data_base64).toBe('string')
}

beforeEach(() => {
  vi.resetAllMocks()
  useCandidateView.getState().clear()
  mocks.preview.mockResolvedValue({ meshes: [] })
  mocks.getInfo.mockResolvedValue(current)
  mocks.listTypes.mockResolvedValue(['FUSELAGE', 'WING', 'CUSTOM'])
  mocks.capture.mockResolvedValue({ bytes, name: current.fileName })
})

describe('Agent design bridge', () => {
  it('preserves native solver counts on explicit Python failures without inventing usage on a crash', async () => {
    mocks.python.mockRejectedValueOnce(Object.assign(new Error('ValueError: bad script'), { solver_launches: 0 }))
    const result = await runAgentDesign('engineering_design_python', target, { ...snapshot, code: 'bad()' })
    expect(result).toMatchObject({ ok: false, effect_state: 'no_change', solver_launches: 0 })
    mocks.python.mockRejectedValueOnce(new Error('Worker crashed'))
    const unknown = await runAgentDesign('engineering_design_python', target, { ...snapshot, code: 'bad()' })
    expect(unknown).not.toHaveProperty('solver_launches')
  })
  it('encodes binary analysis products without leaking cache protocol fields into strict receipts', async () => {
    mocks.native.mockResolvedValue({ snapshot_sha256: snapshot.snapshot_sha256, products: [{ name: 'model.stl', bytes }] })
    const result = await runAgentDesign('engineering_design_native_analysis', target, { ...snapshot, options: { analysis: 'export_cad' } })
    expect(result).toMatchObject({ products: [{ name: 'model.stl', snapshot_sha256: snapshot.snapshot_sha256, snapshot_size: 4, snapshot_base64: 'YmFzZQ==' }] })
    expect((result as { products: object[] }).products[0]).not.toHaveProperty('snapshot_cache_protocol')
  })
  it('captures a stable native base and reports the engine geometry type list', async () => {
    expect(await runAgentDesign('engineering_design_snapshot', target, {})).toEqual({
      ...snapshot, snapshot_size: 4, snapshot_cache_protocol: 1, identity, context, model_name: current.fileName,
      geometry_count: 0, geometry_types: ['FUSELAGE', 'WING', 'CUSTOM'],
    })
    expect(mocks.apply).not.toHaveBeenCalled()
    expect(mocks.close).toHaveBeenCalledOnce()
  })

  it('rejects a live NGon mesh that cannot round-trip through a native snapshot', async () => {
    mocks.getInfo.mockResolvedValueOnce({ ...current, geometries: [{ type: 'NGonMesh' }] })
    expect(await runAgentDesign('engineering_design_snapshot', target, {}))
      .toMatchObject({ ok: false, code: 'UNSUPPORTED_GEOMETRY' })
    expect(mocks.capture).not.toHaveBeenCalled()
  })

  it('does not accept a base if capture observes a changed revision', async () => {
    mocks.getInfo.mockResolvedValueOnce(current).mockResolvedValueOnce({ ...current, context: { ...context, engineRevision: 4 } })
    expect(await runAgentDesign('engineering_design_snapshot', target, {})).toMatchObject({ ok: false, code: 'STALE_BASE' })
  })

  it('serves large snapshots in bounded chunks from the tab cache', async () => {
    const bytes = new Uint8Array(2 * 1024 * 1024 + 7).fill(7)
    const digest = await candidateSnapshots.put(bytes)
    const first = await runAgentDesign('engineering_design_snapshot_read', target, {
      snapshot_sha256: digest, offset: 0, length: 1024 * 1024,
    })
    assertChunk(first, 2 * 1024 * 1024 + 7, false)
    const second = await runAgentDesign('engineering_design_snapshot_read', target, {
      snapshot_sha256: digest, offset: 1024 * 1024, length: 1024 * 1024,
    })
    assertChunk(second, 2 * 1024 * 1024 + 7, false)
    const third = await runAgentDesign('engineering_design_snapshot_read', target, {
      snapshot_sha256: digest, offset: 2 * 1024 * 1024, length: 7,
    })
    assertChunk(third, 2 * 1024 * 1024 + 7, true)
    const expired = await runAgentDesign('engineering_design_snapshot_read', target, {
      snapshot_sha256: '0'.repeat(64), offset: 0, length: 1,
    })
    expect(expired).toMatchObject({ ok: false, code: 'SNAPSHOT_MISS' })
  })

  it('fetches a frozen artifact only on cache miss and verifies its digest', async () => {
    const bytes = new Uint8Array(4 * 1024 * 1024).fill(9)
    const digest = await candidateSnapshots.put(bytes)
    candidateSnapshots.clear()
    const fetcher = vi.fn().mockResolvedValue(new Response(bytes))
    vi.stubGlobal('fetch', fetcher)
    try {
      mocks.inspect.mockResolvedValue({ snapshot_sha256: digest })
      const input = { snapshot_sha256: digest, snapshot_artifact: 'candidate', query: {} }
      await runAgentDesign('engineering_design_candidate_inspect', target, input)
      expect(fetcher).toHaveBeenCalledOnce()
      expect(fetcher.mock.calls[0][0]).toContain('/api/projects/project/artifacts/candidate/raw')
      await runAgentDesign('engineering_design_candidate_inspect', target, input)
      expect(fetcher).toHaveBeenCalledOnce()
      candidateSnapshots.clear()
      fetcher.mockResolvedValueOnce(new Response(new Uint8Array([1])))
      expect(await runAgentDesign('engineering_design_candidate_inspect', target, input)).toMatchObject({ ok: false })
    } finally { vi.unstubAllGlobals() }
  })

  it('rejects unbound, stale, or corrupt applies before dispatch', async () => {
    expect(await runAgentDesign('engineering_design_candidate_apply', { ...target, session_id: 'other' }, args))
      .toMatchObject({ ok: false, code: 'INVALID_ARGUMENT', effect_state: 'no_change' })
    expect(await runAgentDesign('engineering_design_candidate_apply', target, { ...args, base_revision: 2 }))
      .toMatchObject({ ok: false, code: 'STALE_BASE', effect_state: 'no_change' })
    expect(await runAgentDesign('engineering_design_candidate_apply', target, { ...args, snapshot_sha256: '0'.repeat(64) }))
      .toMatchObject({ ok: false, code: 'INVALID_ARGUMENT', effect_state: 'no_change' })
    expect(mocks.apply).not.toHaveBeenCalled()
  })

  it('requires a verified new epoch and revision after guarded apply', async () => {
    mocks.getInfo.mockResolvedValueOnce(current).mockResolvedValueOnce({ ...current,
      identity: { ...identity, modelEpoch: '2' }, context: { ...context, engineRevision: 4 }, geometries: [{ id: 'new' }],
    })
    expect(await runAgentDesign('engineering_design_candidate_apply', target, args)).toMatchObject({ geometry_count: 1 })
    expect(mocks.apply).toHaveBeenCalledWith(bytes, bytes, '1', 3)
    expect(await runAgentDesign('engineering_design_candidate_apply', target, args))
      .toMatchObject({ ok: false, code: 'OUTCOME_UNKNOWN', effect_state: 'unknown' })
  })

  it('dispatches up to 128 operations and rejects larger batches before building', async () => {
    const operations = Array.from({ length: 128 }, (_, index) => ({ kind: 'add_geometry', ref: `g${index}`, type: 'WING' }))
    const readback = operations.map(op => ({ ...op, geometry_id: op.ref }))
    mocks.build.mockResolvedValue({ bytes, snapshotSha256: snapshot.snapshot_sha256, readback, geometryCount: 128 })
    expect(await runAgentDesign('engineering_design_candidate_create', target, { ...snapshot, operations }))
      .toMatchObject({ readback, geometry_count: 128 })
    // The build also returns the native mesh so the viewport can show it immediately.
    expect(mocks.build).toHaveBeenCalledWith({ bytes, name: '' }, operations, { display: true })
    expect(await runAgentDesign('engineering_design_candidate_create', target, {
      ...snapshot, operations: [...operations, { ...operations[0], ref: 'overflow' }],
    })).toMatchObject({ ok: false, code: 'INVALID_ARGUMENT' })
    expect(mocks.build).toHaveBeenCalledOnce()
  })

  it('only replaces the active model after a separate explicit open, never on build or iteration', async () => {
    const operations = [{ kind: 'add_geometry', ref: 'wing', type: 'WING' }]
    const mesh = new ArrayBuffer(16)
    new Uint8Array(mesh).set([86,83,80,77]) // empty, structurally valid VSPM
    mocks.build.mockResolvedValue({ bytes, snapshotSha256: snapshot.snapshot_sha256, geometryCount: 1,
      readback: [], meshes: [mesh] })
    mocks.read.mockRejectedValue(new Error('not found'))
    const build = (label: string, model_ref?: string) => runAgentDesign('engineering_design_candidate_create', target,
      { ...snapshot, operations, label, model_ref })

    // Include the old blank-base marker to prevent reintroducing this behavior
    // even when an older backend sends it.
    expect(await build('Blank-based', 'blank')).toMatchObject({ geometry_count: 1 })
    expect(useCandidateView.getState()).toMatchObject({ label: 'Blank-based', meshes: [mesh], opened: false })
    expect(mocks.open).not.toHaveBeenCalled()
    expect(mocks.write).not.toHaveBeenCalled()
    expect(mocks.apply).not.toHaveBeenCalled()

    expect(await openCandidateAsModel()).toMatchObject({ ok: true, path: '/work/Blank-based.vsp3' })
    expect(mocks.open).toHaveBeenCalledOnce()
    expect(mocks.write).toHaveBeenCalledOnce()

    await build('Iteration')
    await runAgentDesign('engineering_design_candidate_create', { ...target, run_id: 'next-run' },
      { ...snapshot, operations, label: 'Other base', model_ref: 'captured' })
    expect(useCandidateView.getState()).toMatchObject({ label: 'Other base', meshes: [mesh], opened: false })
    expect(mocks.open).toHaveBeenCalledOnce()
    expect(mocks.write).toHaveBeenCalledOnce()
    expect(mocks.apply).not.toHaveBeenCalled()

    mocks.build.mockRejectedValueOnce(new Error('native worker rejected the edit'))
    expect(await build('Failed')).toMatchObject({ ok: false, code: 'BUILD_FAILED', effect_state: 'no_change' })
    expect(useCandidateView.getState().label).toBe('Other base')
    expect(mocks.open).toHaveBeenCalledOnce()
    expect(mocks.write).toHaveBeenCalledOnce()
  })

  it('retains the frozen receipt and its pagination after a full catalogue read', async () => {
    const geometry = { id: 'wing', name: 'Wing', type: 'WING', parent: null }
    const surfaces = [{ id: 'surface', xsecs: ['station'] }]
    const parameters = ['Span', 'Sweep'].map((name, id) => ({ id: `p${id}`, name, groupName: 'XSec_1', group: 'XSec',
      container: 'station', active: true, lower: 0, upper: 40, value: id + 1, type: 0 }))
    const context = { snapshot_sha256: snapshot.snapshot_sha256, geometry, surfaces, section_id: 'station', total: 2 }
    mocks.inspect.mockResolvedValueOnce({ ...context, parameters, next_offset: null })
      .mockResolvedValueOnce({ ...context, parameters: [parameters[0]], next_offset: 1 })
      .mockResolvedValueOnce({ ...context, parameters: [parameters[1]], next_offset: null })
    const scope = { geometry_id: 'wing', section: { surface_index: 0, section_index: 0 } }
    const inspect = (query: Record<string, unknown>) => runAgentDesign('engineering_design_candidate_inspect', target,
      { ...snapshot, query: { ...scope, ...query } })
    expect(await inspect({ offset: 0, limit: 10 })).toEqual({ ...context, parameters, next_offset: null })
    expect(await inspect({ offset: 0, limit: 1, parameter_names: ['Span', 'Sweep'] }))
      .toEqual({ ...context, parameters: [parameters[0]], next_offset: 1 })
    expect(await inspect({ offset: 1, limit: 1, parameter_names: ['Span', 'Sweep'] }))
      .toEqual({ ...context, parameters: [parameters[1]], next_offset: null })
    expect(mocks.inspect).toHaveBeenCalledTimes(3)
  })

  it('never gives corrupt bytes to a worker', async () => {
    expect(await runAgentDesign('engineering_design_candidate_create', target, {
      ...snapshot, snapshot_base64: 'b3RoZXI=', operations: [{ kind: 'add_geometry', ref: 'wing', type: 'WING' }],
    })).toMatchObject({ ok: false, code: 'BUILD_FAILED' })
    expect(mocks.build).not.toHaveBeenCalled()
  })
})
