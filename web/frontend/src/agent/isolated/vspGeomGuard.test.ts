import { describe, expect, it } from 'vitest'
import { vspGeomProblem } from './vspGeomGuard'

describe('VSPAERO geometry integrity guard', () => {
  const encode = (text: string) => new TextEncoder().encode(text)

  it('accepts a clean v3 header', () => {
    expect(vspGeomProblem(encode('# vspgeom v3\n0\n10 4\n'))).toBeNull()
  })

  it('rejects an invalid or contaminated mesh before solve', () => {
    expect(vspGeomProblem(encode('v3\n'))).toMatch(/invalid header/)
    expect(vspGeomProblem(encode('# vspgeom v3\n1 Faces have errors.\n'))).toMatch(/solver diagnostics/)
    expect(vspGeomProblem(new Uint8Array())).toMatch(/empty/)
  })
})
