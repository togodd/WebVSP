import { describe, expect, it } from 'vitest'
import { ProgramOutputGuard } from './programOutputGuard'

describe('program receiver output guard', () => {
  it('accepts bounded output and rejects the first oversized message', () => {
    const guard = new ProgramOutputGuard(10)
    expect(guard.push('12345')).toBe(true)
    expect(guard.push('12345')).toBe(true)
    expect(guard.push('x')).toBe(false)
    expect(guard.error('vspaero').message).toMatch(/exceeded the 10 byte output limit/)
  })
})
