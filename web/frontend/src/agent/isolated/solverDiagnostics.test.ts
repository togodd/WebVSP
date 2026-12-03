import { describe, expect, it } from 'vitest'
import { validateGeometrySets } from './solver'
import type { ModelQueries } from './model'

function model(sets: string[][]) {
  const calls: string[] = []
  return { calls, queries: {
    call: async (op: string, _a: string, _b: string, index: number) => {
      calls.push(op)
      if (op === 'liveNumSets') return sets.length
      if (op === 'liveGeomSetAtIndex') return sets[index]
      if (op === 'liveSetName') return `Set ${index}`
      throw new Error(op)
    },
    geometryTree: async () => ({ geoms: [{ id: 'w', type: 'WING', name: 'Wing' }] }),
  } as unknown as ModelQueries }
}

describe('VSPAERO native geometry-set diagnostics', () => {
  it('rejects disabled, empty, out-of-range and overlapping sets before solving', async () => {
    const { queries, calls } = model([['w'], []])
    for (const [thick, thin, code] of [[-1,-1,'EMPTY_GEOM_SET'],[-1,1,'EMPTY_GEOM_SET'],
      [-1,2,'INVALID_GEOM_SET'],[0,0,'OVERLAPPING_GEOM_SETS']] as const) {
      await expect(validateGeometrySets(queries, thick, thin)).rejects.toMatchObject({ code })
    }
    expect(calls).not.toContain('liveAnalysisRun')
  })

  it('accepts a single representation and disjoint mixed sets', async () => {
    const { queries } = model([['w'], ['body']])
    await expect(validateGeometrySets(queries, -1, 0)).resolves.toMatchObject({ GeomSet: -1, ThinGeomSet: 0 })
    await expect(validateGeometrySets(queries, 1, 0)).resolves.toMatchObject({ GeomSet: 1, ThinGeomSet: 0 })
  })
})
