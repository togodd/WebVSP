import { describe, expect, it, vi } from 'vitest'
import type { ModelQueries } from './model'
import { validateGeometrySets } from './solver'

function model(members: string[]): ModelQueries {
  return {
    call: vi.fn(async (op, _id, _aux, index) => {
      if (op === 'liveNumSets') return 5
      if (op === 'liveSetName') return 'Test set'
      if (op === 'liveGeomSetAtIndex') return index === 3 ? members : []
      throw new Error(op)
    }),
    geometryTree: async () => ({ geoms: [
      { id: 'wing', name: 'Wing', type: 'WING' },
      { id: 'body', name: 'Fuselage', type: 'FUSELAGE' },
      { id: 'pod', name: 'Nacelle', type: 'POD' },
    ] }),
  } as unknown as ModelQueries
}

describe('thin-only VLM preflight', () => {
  it('rejects the mixed AVL-style set before geometry computation', async () => {
    await expect(validateGeometrySets(model(['wing', 'body', 'pod']), -1, 3))
      .rejects.toMatchObject({ code: 'THICK_BODY_IN_THIN_SET', stage: 'preflight' })
  })

  it('accepts the wing-only replacement set', async () => {
    await expect(validateGeometrySets(model(['wing']), -1, 3))
      .resolves.toMatchObject({ thin_members: ['wing'], thick_members: [] })
  })
})
