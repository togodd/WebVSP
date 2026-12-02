import { beforeEach, describe, expect, it, vi } from 'vitest'
import { agentGeometryInspectV1, pythonEngineCall, WasmEngineError } from '../api/wasmEngine'
import { runGeometryInspectV1 } from './geometryInspect'

vi.mock('../api/wasmEngine', () => ({
  agentGeometryInspectV1: vi.fn(),
  pythonEngineCall: vi.fn().mockRejectedValue(new Error("No semantic read fixture")),
  WasmEngineError: class extends Error {
    readonly code: string | undefined
    constructor(_status: number, message: string, _outcome?: string, _actual?: number | null, code?: string) {
      super(message)
      this.code = code
    }
  },
}))

const native = vi.mocked(agentGeometryInspectV1)
const target = { project_id: 'project-飞行, x\n"', session_id: 'session-123', run_id: 'run_1234567890abcdef' }
const epoch = '18446744073709551615'
// Python's json.dumps([project_id, session_id, epoch], ensure_ascii=False), hashed as UTF-8.
const modelRef = 'model_837d51b841ca954c484bdbb253e92b440b6699669020882e6298358f5d29d815'
const geometry = { id: 'wing1', name: 'Wing', type: 'Wing', parentId: null, childIds: [], shown: true }
const argumentsForRead = { model_ref: modelRef, geometry_id: geometry.id, include: ['sections'] }
const snapshot = { modelEpoch: epoch, engineRevision: 239, engineVersion: '3.55.0', geometry, section_id: null, missing: [] }

beforeEach(() => { native.mockReset().mockResolvedValue(snapshot) })

describe('Agent3 atomic geometry inspection', () => {
  it('packs an indexed read and returns the bound atomic data, not native metadata', async () => {
    const measurement = { native_jobs: 0, native_wait_ms: 0 }
    const parameters = [{ id: 'parm1', name: 'Sweep', group: 'XSec', container: 'station5', type: 0, value: 32,
      lowerLimit: -89, upperLimit: 89, active: true }]
    const sections = [{ id: 'surface2', xsecs: ['station4', 'station5'] }]
    const dimensions = [{ name: 'Span', value: 12.3, parameter_ref: 'parm2', section_id: 'station5' }]
    native.mockResolvedValueOnce({ ...snapshot, section_id: 'station5', sections, parameters, dimensions,
      missing: ['parameter_scan_truncated'], ambiguous_parameter_names: ['sweep'], unmatched_parameters: ['不存在'], parameter_id_sample: ['parm1'] })
    const result = await runGeometryInspectV1(target, {
      ...argumentsForRead,
      section: { surface_index: 1, section_index: 2 },
      include: ['sections', 'parameters', 'dimensions', 'constraints'],
      parameter_names: ['Sweep', 'Å:翼'],
      parameter_query: ' É:翼 ',
      parameter_refs: ['ref:1', '引用'],
    }, measurement)
    expect(native).toHaveBeenCalledExactlyOnceWith('wing1', '13;5:index1:11:21:11:11:16:é:翼1:25:sweep6:å:翼1:25:ref:16:引用', measurement)
    expect(result).toEqual({
      identity: { sessionId: target.session_id, modelEpoch: epoch },
      context: { sessionId: target.session_id, engineRevision: 239, engineVersion: '3.55.0' },
      geometry, section_id: 'station5', sections, parameters, dimensions,
      missing: ['parameter_scan_truncated', 'driver_constraints'], ambiguous_parameter_names: ['sweep'],
      unmatched_parameters: ['不存在'], parameter_id_sample: ['parm1'],
    })
  })

  it.each([
    ['without a selector or filters', {}, null, '9;4:none0:0:1:11:01:00:1:01:0'],
    ['with a station ID', { include: ['parameters'], section_id: '翼:1' }, '翼:1', '9;2:id5:翼:10:1:01:11:00:1:01:0'],
    ['with dimensions only', { include: ['dimensions'] }, null, '9;4:none0:0:1:01:01:10:1:01:0'],
  ])('packs a read %s', async (_label, args, sectionId, packet) => {
    native.mockResolvedValueOnce({ ...snapshot, section_id: sectionId })
    await expect(runGeometryInspectV1(target, { ...argumentsForRead, ...args })).resolves.toMatchObject({ section_id: sectionId })
    expect(native).toHaveBeenCalledExactlyOnceWith('wing1', packet, undefined)
  })

  it.each([
    { section: { surface_index: 0, section_index: 0 }, section_id: 'two-selectors' },
    { section: { surface_index: -1, section_index: 0 } },
    { section: { surface_index: 0 } },
    { parameter_names: [1] },
    { parameter_refs: 'not a list' },
  ])('rejects invalid selector and filter arguments before submission: %o', async args => {
    await expect(runGeometryInspectV1(target, { ...argumentsForRead, ...args })).resolves.toMatchObject({ ok: false, code: 'INVALID_ARGUMENT' })
    expect(native).not.toHaveBeenCalled()
  })

  it('uses the verified target instead of attacker-supplied project or session fields', async () => {
    await expect(runGeometryInspectV1({ ...target, project_id: 'different project' }, {
      ...argumentsForRead, project_id: target.project_id, session_id: target.session_id,
    })).resolves.toMatchObject({ ok: false, code: 'STALE_MODEL' })
    await expect(runGeometryInspectV1({ ...target, session_id: 'different session' }, argumentsForRead))
      .resolves.toMatchObject({ ok: false, code: 'STALE_MODEL' })
    expect(native).toHaveBeenCalledTimes(2)
  })

  it('discards stale data and classifies a replacement model’s lookup errors as stale', async () => {
    native.mockResolvedValueOnce({ ...snapshot, modelEpoch: '10' })
    native.mockResolvedValueOnce({ ok: false, code: 'GEOMETRY_NOT_FOUND', message: 'Missing', modelEpoch: '10' })
    for (let i = 0; i < 2; i++) {
      const result = await runGeometryInspectV1(target, argumentsForRead)
      expect(result).toMatchObject({ ok: false, code: 'STALE_MODEL' })
      expect(result).not.toHaveProperty('geometry')
    }
    expect(native).toHaveBeenCalledTimes(2)
  })

  it('preserves a current native failure or a failure without an available epoch', async () => {
    native.mockResolvedValueOnce({ ok: false, code: 'CROSS_SECTION_NOT_FOUND', message: 'No station', modelEpoch: epoch })
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toEqual({ ok: false, code: 'CROSS_SECTION_NOT_FOUND', message: 'No station' })
    native.mockResolvedValueOnce({ ok: false, code: 'STALE_MODEL', message: 'No model epoch' })
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toEqual({ ok: false, code: 'STALE_MODEL', message: 'No model epoch' })
  })

  it.each([
    { modelEpoch: undefined }, { modelEpoch: 15 }, { modelEpoch: '18446744073709551616' }, { engineRevision: -1 },
    { geometry: { id: 'other-wing' } }, { section_id: 'unrequested' },
  ])('fails closed on broken native readback: %o', async fields => {
    native.mockResolvedValueOnce({ ...snapshot, ...fields })
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toMatchObject({ ok: false, code: 'INVALID_HOST_RESPONSE' })
  })

  it('signals compatibility fallback only for the exact old-engine rejection', async () => {
    native.mockRejectedValueOnce(new WasmEngineError(400, 'unknown request: agentGeometryInspectV1'))
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toMatchObject({ ok: false, code: 'UNSUPPORTED_BRIDGE' })
    native.mockRejectedValueOnce(new WasmEngineError(400, 'unknown request: agentGeometryInspectV10'))
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toMatchObject({ ok: false, code: 'ENGINE_ERROR' })
    native.mockRejectedValueOnce(new Error('Unknown engineering operation'))
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toMatchObject({ ok: false, code: 'ENGINE_ERROR' })
    native.mockResolvedValueOnce({ ok: false, code: 'UNSUPPORTED_BRIDGE', message: 'Not a transport rejection' })
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toMatchObject({ ok: false, code: 'ENGINE_ERROR' })
    expect(native).toHaveBeenCalledTimes(4)
  })
})

it('publishes a live semantic card only if the native model revision still matches', async () => {
  const calls = vi.mocked(pythonEngineCall)
  calls.mockImplementation(async (op) => {
    switch (op) {
      case 'geomParmIDs': return ['span']
      case 'batchParmInfo': return [{ name: 'TotalProjectedSpan', group: 'WingGeom', value: 5 }]
      case 'liveSubSurfs': return []
      case 'geomXSecs': return []
      case 'liveNumSets': return 3
      default: throw new Error(`Unexpected engine call ${op}`)
    }
  })
  try {
    await expect(runGeometryInspectV1(target, argumentsForRead)).resolves.toMatchObject({
      semantic_summary: { dimensions: { TotalProjectedSpan: 5 } },
    })
    native.mockResolvedValueOnce(snapshot).mockResolvedValueOnce({ ...snapshot, engineRevision: 240 })
    const changed = await runGeometryInspectV1(target, argumentsForRead)
    expect(changed).toMatchObject({ missing: ['semantic_summary_revision_changed'] })
    expect(changed).not.toHaveProperty('semantic_summary')
  } finally {
    calls.mockReset().mockRejectedValue(new Error('No semantic read fixture'))
  }
})
