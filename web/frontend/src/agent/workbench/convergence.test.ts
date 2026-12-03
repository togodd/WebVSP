import { describe, expect, it } from 'vitest'
import { acceptableConvergence, convergenceGrade, convergenceLabel } from './convergence'

describe('concept convergence bands', () => {
  it('labels tight, standard and coarse evidence', () => {
    expect(convergenceGrade(-4)).toBe('tight')
    expect(convergenceGrade(-2)).toBe('standard')
    expect(convergenceGrade(-1)).toBe('coarse')
    expect(acceptableConvergence(-1)).toBe(true)
  })

  it('rejects diverged or non-finite values', () => {
    expect(convergenceGrade(-0.05)).toBe('coarse')
    expect(convergenceGrade(-0.04)).toBe('diverged')
    expect(convergenceGrade(Number.NaN)).toBe('unknown')
    expect(acceptableConvergence(-0.04)).toBe(false)
    expect(acceptableConvergence(undefined)).toBe(false)
  })
  it('labels exploratory evidence in both workbench languages', () => {
    expect(convergenceLabel('coarse', true)).toBe('探索性（未达标准收敛）')
    expect(convergenceLabel('coarse', false)).toBe('Exploratory (not standard)')
  })
})
