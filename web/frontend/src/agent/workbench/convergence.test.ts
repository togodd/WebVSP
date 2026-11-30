import { describe, expect, it } from 'vitest'
import { acceptableConvergence, convergenceGrade } from './convergence'

describe('concept convergence bands', () => {
  it('labels tight, standard and coarse evidence', () => {
    expect(convergenceGrade(-4)).toBe('tight')
    expect(convergenceGrade(-2)).toBe('standard')
    expect(convergenceGrade(-1)).toBe('coarse')
    expect(acceptableConvergence(-1)).toBe(true)
  })

  it('rejects diverged or non-finite values', () => {
    expect(convergenceGrade(-0.5)).toBe('diverged')
    expect(convergenceGrade(Number.NaN)).toBe('unknown')
    expect(acceptableConvergence(-0.5)).toBe(false)
    expect(acceptableConvergence(undefined)).toBe(false)
  })
})
