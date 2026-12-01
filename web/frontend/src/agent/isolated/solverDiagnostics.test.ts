import { describe, expect, it } from 'vitest'
import { geometrySetProblem } from './solver'

describe('VSPAERO geometry-set diagnostics', () => {
  it('distinguishes an empty pair from a generic duplicate set', () => {
    expect(geometrySetProblem(-1, -1)).toMatch(/Both GeomSet and ThinGeomSet are -1/)
    expect(geometrySetProblem(0, 0)).toMatch(/both use set 0/)
    expect(geometrySetProblem(0, -1)).toBeNull()
    expect(geometrySetProblem(-1, 0)).toBeNull()
  })
})
