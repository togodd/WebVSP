import { expect, it } from 'vitest'
import type { IsolatedEngine } from './engine'
import { readStability } from './stability'
import type { WorkerRequest } from './types'

const setup = ['Mach = 0.1', 'Beta = 0', 'Sref = 1', 'Bref = 1', 'Cref = 1'].join('\n')

function block(alpha: number, center: number[]) {
  return [
    '',
    '*'.repeat(200),
    '',
    `AoA_ ${alpha.toFixed(7)} deg`,
    '',
    `Aerodynamic Center is at: (${center.map((value) => value.toFixed(7)).join(', ')})`,
    '',
  ].join('\n')
}

function engine(alpha: number[]) {
  const aerocenter = alpha.map((value, index) => block(value + 1, [0.1 + index, 0, 0])).join('\n')
  const ids = ['h', ...alpha.map((_, index) => `s${index}`)]
  const values: Record<string, Record<string, number[]>> = {
    root: { ResultsVec: ids as unknown as number[] },
    h: { 'log10( MaxResidual )': [-4] },
  }
  for (const [index, value] of alpha.entries()) {
    values[`s${index}`] = {
      FC_AoA_: [value + 1], FC_Beta_: [0], FC_Mach_: [0.1],
      FC_Sref_: [1], FC_Bref_: [1], FC_Cref_: [1],
    }
  }
  const call = async (op: string, id: string, field: string) => {
    if (op === 'liveResultName') return id === 'h' ? 'VSPAERO_History' : 'VSPAERO_Stab'
    if (op === 'liveResultNames') return Object.keys(values[id])
    if (op === 'liveResultValues') return { value: values[id][field] }
    throw new Error(`Unexpected native call ${op}`)
  }
  return {
    call,
    launch: { args: ['-omp', '1', '-acstab', '/work/case'], setup, code: 0 },
    fs: {
      readFile: (path: string, options?: { encoding?: string }) => {
        if (!path.endsWith('.aerocenter.stab')) throw new Error('ENOENT')
        return options?.encoding === 'utf8' ? aerocenter : new TextEncoder().encode(aerocenter)
      },
    },
    version: 'test',
  } as unknown as IsolatedEngine
}

it('maps every pitch alpha to its own native aerodynamic center', async () => {
  const mock = engine([-2, 4])
  const result = await readStability(
    mock,
    {
      kind: 'sweep',
      stability_mode: 'pitch',
      conditions: { alpha_start_deg: -2, alpha_end_deg: 4, alpha_points: 2 },
      settings: {},
      name: 'Case',
    } as Extract<WorkerRequest, { kind: 'sweep' }>,
    'a'.repeat(64),
    'root',
    'b'.repeat(64),
    { MachStart: 0.1, BetaStart: 0, ReCref: 1e6, GeomSet: -1, ThinGeomSet: -1 },
    { GeomSet: -1, ThinGeomSet: -1 },
  )
  expect(result.stability).toHaveLength(2)
  expect(result.stability.map((row) => row.fields.requested_alpha_deg)).toEqual([-2, 4])
  expect(result.stability.map((row) => row.fields.AerodynamicCenter)).toEqual([
    [0.1, 0, 0],
    [1.1, 0, 0],
  ])
})
