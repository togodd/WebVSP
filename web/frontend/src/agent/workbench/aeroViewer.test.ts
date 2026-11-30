import { describe, expect, it } from 'vitest'
import { aeroBestSummary } from './aeroViewer'

const cases = '0.1 0 0\n0.1 2 0\n0.1 4 0'
const polar = `Beta Mach AoA CLtot CDtot Cm L/D
0 0.1 0 0.30 0.020 -0.02 15
0 0.1 2 0.40 0.020 -0.01 20
0 0.1 4 0.58 0.0235 -0.0012 24.75`

describe('aero Results Viewer metadata', () => {
  it('reads total-force polar aliases for the best-L/D case', () => {
    expect(aeroBestSummary(cases, polar)).toEqual({
      alpha: 4, cl: 0.58, cd: 0.0235, cdTotal: 0.0235, cm: -0.0012, ld: 24.75,
    })
  })

  it('also accepts short CL/CD column names', () => {
    expect(aeroBestSummary(cases, `Beta Mach AoA CL CD CMy L/D
0 0.1 4 0.58 0.0235 -0.0012 24.75`)).toMatchObject({ cl: .58, cd: .0235, cm: -.0012 })
  })
})
