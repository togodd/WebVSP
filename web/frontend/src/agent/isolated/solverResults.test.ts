import { expect, it } from 'vitest'
import type { IsolatedEngine } from './engine'
import type { ModelQueries } from './model'
import { readSweepResults } from './solverResults'
import type { WorkerRequest } from './types'

const setup = [
  'AoA = 0',
  'Mach = 0.1',
  'Beta = 0',
  'ReCref = 1000000',
  'Sref = 1',
  'Bref = 1',
  'Cref = 1',
  'X_cg = 0',
  'Y_cg = 0',
  'Z_cg = 0',
  'WakeIters = 3',
].join('\n')

const sweepInputs = {
  AlphaStart: 0, AlphaEnd: 0, AlphaNpts: 1,
  BetaStart: 0, BetaEnd: 0, BetaNpts: 1,
  MachStart: 0.1, MachEnd: 0.1, MachNpts: 1,
  ReCref: 1e6, ReCrefEnd: 1e6, ReCrefNpts: 1,
  WakeNumIter: 3, FixedWakeFlag: 0,
}

const histories: Record<string, number[]> = {
  FC_AoA_: [0], FC_Beta_: [0], FC_Mach_: [0.1], FC_ReCref_: [1e6],
  FC_Sref_: [1], FC_Bref_: [1], FC_Cref_: [1],
  FC_Xcg_: [0], FC_Ycg_: [0], FC_Zcg_: [0],
  WakeIter: [1],
  CLtot: [0], CDtot: [0], CDi: [0], CDiw: [0], CMytot: [0],
  CFxtot: [0], CFytot: [0], CFztot: [0], CMxtot: [0], CMztot: [0],
  'L/D': [NaN], 'log10( L2Residual )': [-4], 'log10( MaxResidual )': [-4],
}

const polar: Record<string, number[]> = {
  Alpha: [0], Beta: [0], Mach: [0.1], Re_1e6: [1],
  CLtot: [0], CDtot: [0], CMytot: [0],
  CFxtot: [0], CFytot: [0], CFztot: [0], CMxtot: [0], CMztot: [0],
  L_D: [NaN],
}

function engine() {
  const names: Record<string, string> = { history: 'VSPAERO_History', polar: 'VSPAERO_Polar' }
  const values: Record<string, Record<string, number[]>> = {
    root: { ResultsVec: ['history', 'polar'] as unknown as number[] },
    history: histories,
    polar,
  }
  const call = async (op: string, id: string, field: string) => {
    if (op === 'liveResultName') return names[id]
    if (op === 'liveResultValues') return { value: values[id][field] }
    throw new Error(`Unexpected native call ${op}`)
  }
  return {
    call,
    launch: { args: ['-omp', '1', '/work/case'], setup, code: 0 },
    fs: { readdir: () => [] },
    version: 'test',
  } as unknown as IsolatedEngine
}

it('keeps a single-point inviscid polar when native L/D is 0/0', async () => {
  const mock = engine()
  const result = await readSweepResults(
    mock,
    { call: mock.call } as unknown as ModelQueries,
    { kind: 'sweep', conditions: { alpha_start_deg: 0, alpha_end_deg: 0, alpha_points: 1 }, settings: {}, name: 'Case' } as Extract<WorkerRequest, { kind: 'sweep' }>,
    'a'.repeat(64),
    'root',
    'b'.repeat(64),
    sweepInputs,
    { GeomSet: -1, ThinGeomSet: -1 },
  )
  expect(result.cases).toHaveLength(1)
  expect(result.cases[0].cl).toBe(0)
  expect(result.cases[0].cd).toBe(0)
  expect(Number.isNaN(result.cases[0].ld)).toBe(true)
})
